#!/usr/bin/env python3
"""check_rerun.py — detect and rerun checks that failed due to runner availability, not code.

When GitHub couldn't run a check (no runner assigned, runner capacity, cancelled by GitHub), the merge
gate's merge attempt would succeed anyway, so the code doesn't block merges. But the dashboard was
claiming the PR was "sent back for rework" when actually it was GitHub's infra, not the code.

Before declaring a check a real failure that needs code work:

  1. read the check's annotations from GitHub to look for "no runner" / "cancelled by GitHub" markers
  2. if found, request a rerun once per head sha (state file tracks this, same pattern as conflict_repair.py)
  3. if the rerun itself fails (no runner again or refused), classify as `still_no_runner` / `rerun_refused`
  4. exclude these from the "code failed, send back for rework" logic

Outcomes (per check per scan): {"classification": "no_runner"|"real_failure"|"still_no_runner"|"rerun_refused", ...}
"""
from __future__ import annotations
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import required_checks  # noqa: E402

HOME = Path.home()
STATE_PATH = HOME / ".claude" / "logs" / "check-rerun.json"

NO_RUNNER_RE = re.compile(
    r"(The job was not acquired by Runner|"
    r"This check was cancelled by GitHub|"
    r"Runner capacity exceeded)",
    re.IGNORECASE
)


def _git(cwd, *args, check=True, timeout=300):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check, timeout=timeout)


def where(repo: str) -> tuple[str | None, str]:
    """(clone on this machine, base branch) for a project, the same answer the merge gate uses."""
    MARVIN = "G-Eskayo/marvin"
    if repo.lower() == MARVIN.lower():
        return str(HOME / ".agents"), "main"
    try:
        import project_profile as pp
        prof = pp.load_profile(repo)
        if prof is None:
            return None, "main"
        clone = pp.resolve_clone(prof)
        return (str(clone) if clone else None), prof.get("base_branch", "main")
    except Exception:  # noqa: BLE001
        return None, "main"


def classify_check(repo: str, name: str, details_url: str, gh=subprocess.run) -> str:
    """Classify a failing check: 'no_runner' (GitHub couldn't run it), 'real_failure' (code is broken).

    Calls `gh api` to fetch annotations; if that fails or returns no annotations, falls back to 'real_failure'.
    """
    if not details_url or "/job/" not in details_url:
        return "real_failure"

    # Extract job id from details_url: .../runs/{run_id}/job/{job_id}
    parts = details_url.rstrip("/").split("/")
    try:
        job_idx = parts.index("job")
        if job_idx + 1 < len(parts):
            job_id = parts[job_idx + 1]
        else:
            return "real_failure"
    except (ValueError, IndexError):
        return "real_failure"

    # Fetch annotations for this job
    try:
        p = gh(["gh", "api", f"repos/{repo}/check-runs/{job_id}/annotations"],
               capture_output=True, text=True, timeout=10)
        if p.returncode != 0:
            return "real_failure"

        annotations = json.loads(p.stdout) if p.stdout else []
        if not isinstance(annotations, list) or not annotations:
            return "real_failure"

        # Only classify as no_runner if ALL annotations match the no_runner pattern
        has_no_runner = False
        for ann in annotations:
            if isinstance(ann, dict):
                msg = ann.get("message", "")
                if NO_RUNNER_RE.search(msg):
                    has_no_runner = True
                else:
                    # Found a non-no-runner message, this is a real failure
                    return "real_failure"

        return "no_runner" if has_no_runner else "real_failure"
    except (subprocess.SubprocessError, ValueError, json.JSONDecodeError, OSError):
        return "real_failure"


def _load(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def _save(state: dict, path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=1))
    except OSError:
        pass


def attempt(repo: str, pr: dict, gate_covers: list[str] | None, gh=subprocess.run,
            state_path: Path | None = None) -> dict:
    """One PR: try to rerun any no-runner checks (once per head SHA) and classify them.

    Returns a dict keyed by check name: {"classification": "no_runner"|"real_failure"|..., "rerun": "requested"|"refused"|...}

    state_path is read at call time: bound as a default, it pinned the real file, so tests could not move it.
    """
    state_path = STATE_PATH if state_path is None else state_path
    gate_covers = gate_covers or []

    pr_number = pr.get("number")
    sha = pr.get("headRefOid") or ""
    rollup = pr.get("statusCheckRollup") or []

    if not pr_number or not sha or not rollup:
        return {}

    state = _load(state_path)
    pr_key = f"{repo}#{pr_number}"

    result = {}

    # Only look at failing checks
    for check in rollup:
        if not isinstance(check, dict):
            continue

        check_name = check.get("name") or ""
        status = check.get("status")
        conclusion = check.get("conclusion")
        details_url = check.get("detailsUrl") or ""

        if not check_name or status != "COMPLETED" or conclusion != "FAILURE":
            continue

        # Gate-covered checks are never our business (gate reruns them at merge time)
        if check_name in gate_covers:
            continue

        # Classify this check
        classification = classify_check(repo, check_name, details_url, gh)
        result[check_name] = {"classification": classification}

        if classification == "no_runner":
            # Try to rerun once per sha+check_name
            check_key = f"{pr_key}/{sha}/{check_name}"
            prev_state = state.get(check_key, {})

            # Extract job id from current details_url to verify a rerun actually ran
            current_job_id = None
            if "/job/" in details_url:
                try:
                    parts = details_url.rstrip("/").split("/")
                    job_idx = parts.index("job")
                    if job_idx + 1 < len(parts):
                        current_job_id = parts[job_idx + 1]
                except (ValueError, IndexError):
                    pass

            if prev_state.get("state") in ("rerun_requested", "rerun_refused", "still_no_runner"):
                # Already attempted; check if it resolved
                if prev_state.get("state") == "still_no_runner":
                    result[check_name]["rerun"] = "still_no_runner"
                elif prev_state.get("state") == "rerun_refused":
                    result[check_name]["rerun"] = "refused"
                    result[check_name]["reason"] = prev_state.get("reason", "")
                elif prev_state.get("state") == "rerun_requested":
                    # Rerun was requested on a prior scan. Check if a new attempt actually ran
                    # by comparing the job_id: if it's the same, the rerun hasn't executed yet.
                    prev_job_id = prev_state.get("job_id")
                    if current_job_id and prev_job_id and current_job_id != prev_job_id:
                        # Job id changed, a new attempt ran and is still failing with no runner
                        state[check_key] = {"state": "still_no_runner", "sha": sha, "job_id": current_job_id}
                        result[check_name]["rerun"] = "still_no_runner"
                    elif not current_job_id or not prev_job_id:
                        # Can't compare job ids, conservatively assume rerun hasn't happened yet
                        result[check_name]["rerun"] = "still_no_runner"
                    else:
                        # Job id is the same, rerun request still hasn't executed
                        result[check_name]["rerun"] = "still_no_runner"
                continue

            # Extract run id from details_url: .../runs/{run_id}/job/...
            if "/runs/" not in details_url:
                continue
            try:
                parts = details_url.split("/runs/")[1].split("/")
                # parts might be ["789", "job", "456"] after split
                run_id = parts[0] if parts else ""
                if not run_id:
                    continue
            except IndexError:
                continue

            # Request rerun (with -R repo for non-MARVIN repos), wrapped in try/except
            try:
                rerun_result = gh(["gh", "run", "rerun", run_id, "--failed", "-R", repo],
                                capture_output=True, text=True, timeout=10)

                if rerun_result.returncode == 0:
                    state[check_key] = {"state": "rerun_requested", "sha": sha, "job_id": current_job_id}
                    result[check_name]["rerun"] = "requested"
                else:
                    reason = rerun_result.stderr or rerun_result.stdout or "unknown error"
                    state[check_key] = {"state": "rerun_refused", "sha": sha, "reason": reason[:300]}
                    result[check_name]["rerun"] = "refused"
                    result[check_name]["reason"] = reason[:300]
            except (subprocess.TimeoutExpired, OSError) as e:
                reason = str(e)[:300]
                state[check_key] = {"state": "rerun_refused", "sha": sha, "reason": reason}
                result[check_name]["rerun"] = "refused"
                result[check_name]["reason"] = reason

    if result:
        _save(state, state_path)

    return result
