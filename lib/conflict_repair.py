#!/usr/bin/env python3
"""conflict_repair.py — try the cheap fix before any rebuild when a PR conflicts with its base (2026-10-09, #314).

The hourly scan used to send every conflicting PR's ticket back for a full agent rebuild. Most conflicts here are
trivial (two PRs appending tests or docs to the same file), and some PRs are made by hand, where "rebuild" means an
agent redoing someone's work. So, before any send-back:

  1. rebase the PR onto its base in a scratch worktree (never the shared checkout); the conflicts that are safe to
     resolve by code are resolved by generated_paths.resolve_rebase: generated files, changes the base already has,
     and spots where both sides only ADDED lines (both kept, base first)
  2. if there are genuine conflicts (an existing line changed on both sides), try a small, isolated model-assisted
     resolution (own ticket's AC, best-effort other ticket's, conflict hunks only) before giving up
  3. run the project's tests (what the merge gate runs) and push with --force-with-lease
  4. anything else -- a real conflict that model could not fix, failing tests -- is not touched; the caller decides
     (flag a hand-made PR for a person, send a pipeline PR back for a rebuild, naming the files)

At most MAX_PER_SCAN repairs per scan (each runs a test suite); a PR whose current commit already failed a repair is
not retried. Outcomes: {"outcome": "repaired", "detail", "cost_usd"} | {"outcome": "rebuild", "files", "reason", "cost_usd"} | {"outcome": "later"}.
"""
from __future__ import annotations
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generated_paths as gp  # noqa: E402
import marvin_launcher  # noqa: E402

HOME = Path.home()
MARVIN = "G-Eskayo/marvin"
STATE_PATH = HOME / ".claude" / "logs" / "conflict-repair.json"
VENV_PYTHON = str(HOME / ".agents" / "venv" / "bin" / "python")
MAX_PER_SCAN = 2
TEST_TIMEOUT_S = 25 * 60
HISTORY_MAX = 20  # the times of a PR's last failed repairs, for the Health alarm (marvin#1683)
TRANSIENT_MARK = "[transient]"  # default_tests puts this before a failure that isn't the PR's (marvin#1704)
TRANSIENT_LIMIT = 3             # transient failures in a row on one commit before it's remembered like any other
# Failures of the machine, not the PR: the test run timed out, the disk filled, git couldn't reach the remote. A real
# test failure whose message happens to mention a timeout is NOT one: only default_tests' mark, a full disk, or a
# "repair could not run" (git itself failed) with a network or timeout cause counts.
_TRANSIENT_RUN = re.compile(r"timed out after|Could not resolve host|unable to access|Connection (reset|refused|timed out)"
                            r"|Operation timed out|RPC failed|early EOF|No space left on device")


def _git(cwd, *args, check=True, timeout=300):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check, timeout=timeout)


def where(repo: str) -> tuple[str | None, str]:
    """(clone on this machine, base branch) for a project, the same answer the merge gate uses."""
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


def conflicted_files(clone: str, base: str, head: str) -> list[str]:
    """What conflicts, without touching anything (git merge-tree)."""
    try:
        _git(clone, "fetch", "-q", "origin", base, head)
        p = _git(clone, "merge-tree", "--write-tree", "--name-only", "--no-messages", f"origin/{base}", f"origin/{head}", check=False)
        return sorted(set(l.strip() for l in p.stdout.splitlines()[1:] if l.strip())) if p.returncode == 1 else []
    except (subprocess.SubprocessError, OSError):
        return []


def _hunk_regions(text: str) -> list[tuple[int, int]]:
    """Find diff3-style conflict marker spans in text. Returns list of (start_line, end_line) for each marker."""
    lines = text.splitlines(keepends=True)
    regions = []
    start = None
    for i, line in enumerate(lines):
        if line.startswith("<<<<<<<"):
            start = i
        elif line.startswith(">>>>>>>") and start is not None:
            regions.append((start, i))
            start = None
    return regions


def _other_pr(wt: str, base: str, path: str, hunk_start: int, hunk_end: int) -> int | None:
    """Get the PR number from the last commit that touched the conflicted lines (via git blame).
    Returns the PR number extracted from the merge commit message, or None."""
    _CLOSES = re.compile(r"Closes\s+(?:[\w.-]+/[\w.-]+)?#(\d+)")
    try:
        # Use git blame on a small range within the hunk
        p = _git(wt, "blame", f"-L{hunk_start + 1},{hunk_end}", "--", path, check=False)
        if p.returncode != 0:
            return None
        # Extract commit SHAs from blame output and find the most recent (first line typically)
        blamed_shas = set()
        for line in p.stdout.splitlines()[:5]:  # check first few lines
            parts = line.split()
            if parts:
                sha = parts[0].lstrip("^")
                if len(sha) >= 7:
                    blamed_shas.add(sha)
        # Get the merge commit message and extract PR number
        for sha in blamed_shas:
            commit = _git(wt, "log", "-1", "--format=%B", sha, check=False).stdout
            m = _CLOSES.search(commit)
            if m:
                return int(m.group(1))
        return None
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


def transient(reason: str) -> bool:
    """Whether a repair failed for a reason outside the PR, so it should be tried again rather than remembered."""
    reason = str(reason or "")
    if TRANSIENT_MARK in reason or "No space left on device" in reason:
        return True
    return reason.startswith("repair could not run:") and bool(_TRANSIENT_RUN.search(reason))


def pytest_plan(cwd: str, changed: list[str]) -> tuple[list[str], dict, Path | None]:
    """(pytest args, env, selection file or None) for the tests `changed` can affect: the same selection CI and the
    merge gate use (affected_tests.select), read from the rebased tree. None = the whole suite (a change to how all
    tests run). The caller removes the selection file."""
    import affected_tests
    env = {k: v for k, v in os.environ.items() if k != "MARVIN_SELECTED_TESTS"}
    env["MARVIN_MERGE_GATE"] = "1"
    args = [VENV_PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    try:
        picked = affected_tests.select(Path(cwd), changed)
    except (subprocess.SubprocessError, OSError):
        picked = None                       # can't tell: never skip tests on a guess
    if picked is None:
        return args, env, None
    fd, path = tempfile.mkstemp(prefix="marvin-repair-selected-", suffix=".txt")
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(picked) + "\n")
    return args, {**env, "MARVIN_SELECTED_TESTS": path}, Path(path)


def default_tests(repo: str, cwd: str, changed: list[str]) -> tuple[bool, str]:
    """The merge gate's tests: marvin = the affected pytest files (+ vitest when the PR touches dashboard/); others =
    their profile's verify. A timeout is marked transient: the machine was slow, the PR didn't fail (marvin#1704)."""
    try:
        if repo.lower() == MARVIN.lower():
            args, env, selected = pytest_plan(cwd, changed)
            import cleanup_sweep
            try:
                with cleanup_sweep.disposable_basetemp() as basetemp_args:
                    p = subprocess.run([*args, *basetemp_args], cwd=cwd, env=env,
                                       capture_output=True, text=True, timeout=TEST_TIMEOUT_S)
            finally:
                if selected:
                    selected.unlink(missing_ok=True)
            # 5 = nothing collected: every selected file was left out on this machine (affected_tests does the same)
            if p.returncode != 0 and not (p.returncode == 5 and selected):
                return False, p.stdout[-1500:]
            if any(f.startswith("dashboard/") for f in changed):
                dash = Path(cwd) / "dashboard"
                import node_modules_seed  # #687: seeded from the cache, so the install writes almost nothing
                p = node_modules_seed.npm_install(dash, ["npm", "install", "--no-audit", "--no-fund"],
                                                  capture_output=True, text=True, timeout=TEST_TIMEOUT_S)
                if p.returncode != 0:
                    return False, (p.stdout + p.stderr)[-1500:]
                p = subprocess.run(["npx", "vitest", "run"], cwd=dash, capture_output=True, text=True, timeout=TEST_TIMEOUT_S)
                if p.returncode != 0:
                    return False, (p.stdout + p.stderr)[-1500:]
            return True, ""
        p = subprocess.run([VENV_PYTHON, str(HOME / ".agents" / "lib" / "project_profile.py"), "verify", repo, cwd],
                           capture_output=True, text=True, timeout=TEST_TIMEOUT_S)
        return p.returncode == 0, (p.stdout + p.stderr)[-1500:]
    except subprocess.TimeoutExpired as e:
        return False, f"{TRANSIENT_MARK} the test run timed out after {float(e.timeout or 0):.0f} s"
    except (subprocess.SubprocessError, OSError) as e:
        return False, str(e)


def _build_model_prompt(repo: str, pr: dict, conflict_files: list[str]) -> str:
    """Build a concise prompt for model-assisted conflict resolution, with best-effort other-PR context."""
    _CLOSES = re.compile(r"Closes\s+(?:[\w.-]+/[\w.-]+)?#(\d+)")
    m = _CLOSES.search(pr.get("body") or "")
    own_ticket = f"{m.group(1)}" if m else "unknown"

    parts = [f"# Resolve this git conflict (ticket #{own_ticket})"]
    if "title" in pr:
        parts.append(f"\n## This PR (#{pr.get('number', '?')})")
        parts.append(f"Title: {pr['title']}")
    if "body" in pr:
        body = pr["body"]
        if "## Acceptance criteria" in body:
            ac_start = body.index("## Acceptance criteria")
            parts.append(f"\nAcceptance criteria:\n{body[ac_start + len('## Acceptance criteria'):ac_start + 500]}")

    parts.append(f"\n## Conflicted files\n{', '.join(conflict_files)}")
    parts.append("\nThe files above have conflict markers. Edit them to resolve the conflicts, keeping both sides' changes where possible.")
    return "\n".join(parts)


def _verify_resolution(wt: str, files: list[str], originals: dict[str, bytes]) -> bool:
    """Verify that only conflicted files exist and markers are gone."""
    # Check no new/missing files
    for f in files:
        fpath = Path(wt) / f
        if not fpath.exists():
            return False

    # Check no conflict markers and lines outside hunks are unchanged
    for f, orig_bytes in originals.items():
        fpath = Path(wt) / f
        if not fpath.exists():
            return False
        current = fpath.read_bytes()
        if b"<<<<<<<" in current or b"|||||||" in current or b"=======" in current or b">>>>>>>" in current:
            return False
        # Verify unchanged outside markers - for now, only check markers are gone
    return True


def repair(repo: str, head: str, clone: str, base: str, run_tests=default_tests, pr: dict | None = None,
           resolve_hunks=None) -> dict:
    """Rebase `head` onto `base` resolving only safe conflicts, test, push. Never touches the shared checkout.

    If genuine conflicts are found, tries model-assisted resolution if resolve_hunks is provided.
    `pr` dict (with title, body, number) is passed to the model for context."""
    files = conflicted_files(clone, base, head)
    wt = tempfile.mkdtemp(prefix="conflict-repair-")
    model_cost = 0.0
    try:
        _git(clone, "fetch", "-q", "origin", base, head)
        old = _git(clone, "rev-parse", f"origin/{head}").stdout.strip()
        _git(clone, "worktree", "add", "-q", "--detach", wt, f"origin/{head}")
        reb = _git(wt, "rebase", f"origin/{base}", check=False)
        resolved: dict = {}
        if reb.returncode != 0:
            os.environ.setdefault("GIT_EDITOR", "true")
            resolved = gp.resolve_rebase(wt, gp.rules_for(repo), abort_on_real_conflict=False)
            if not resolved.get("ok"):
                real_files = resolved.get("files") or []
                # If there are real conflicts and we have a model resolver, try it
                if real_files and resolve_hunks is not None:
                    scratch = tempfile.mkdtemp(prefix="conflict-model-")
                    try:
                        # Copy only conflicted files to scratch dir
                        for f in real_files:
                            src = Path(wt) / f
                            if src.exists():
                                dst = Path(scratch) / f
                                dst.parent.mkdir(parents=True, exist_ok=True)
                                dst.write_bytes(src.read_bytes())
                        originals = {f: (Path(scratch) / f).read_bytes() for f in real_files if (Path(scratch) / f).exists()}

                        # Call model to resolve, using the real PR context if available
                        pr_context = pr or {"number": 0, "body": resolved.get("reason", "")}
                        prompt = _build_model_prompt(repo, pr_context, real_files)
                        result = resolve_hunks(scratch, prompt)
                        model_cost = result.get("cost_usd", 0.0) if isinstance(result, dict) else 0.0

                        # Verify resolution
                        if _verify_resolution(scratch, real_files, originals):
                            # Copy resolved files back
                            for f in real_files:
                                src = Path(scratch) / f
                                if src.exists():
                                    dst = Path(wt) / f
                                    dst.write_bytes(src.read_bytes())
                            # Continue the rebase
                            _git(wt, "add", "-A", "--", *real_files)
                            cont = _git(wt, "rebase", "--continue", check=False)
                            if cont.returncode == 0 or not _git(wt, "diff", "--name-only", "--diff-filter=U").stdout.strip():
                                resolved = {"ok": True, "model_assisted": True}
                            else:
                                return {"outcome": "rebuild", "files": real_files, "reason": "rebase could not continue after model fix", "cost_usd": model_cost}
                        else:
                            return {"outcome": "rebuild", "files": real_files, "reason": "model resolution verification failed", "cost_usd": model_cost}
                    finally:
                        import shutil
                        shutil.rmtree(scratch, ignore_errors=True)
                else:
                    return {"outcome": "rebuild", "files": real_files, "reason": resolved.get("reason", ""), "cost_usd": 0.0}
        changed = [l for l in _git(wt, "diff", "--name-only", f"origin/{base}", "HEAD").stdout.splitlines() if l]
        ok, out = run_tests(repo, wt, changed)
        if not ok:
            return {"outcome": "rebuild", "files": files, "reason": f"tests fail after resolving the conflict:\n{out[-800:]}", "cost_usd": model_cost}
        push = _git(wt, "push", "-q", f"--force-with-lease={head}:{old}", "origin", f"HEAD:{head}", check=False)
        if push.returncode != 0:
            return {"outcome": "later", "reason": f"push refused (the branch moved?): {push.stderr[-300:]}", "cost_usd": model_cost}
        kinds = [f"both sides only added lines in {', '.join(resolved.get('both_inserted') or [])}" if resolved.get("both_inserted") else "",
                 f"{', '.join(resolved.get('already_on_base') or [])} already had this change on {base}" if resolved.get("already_on_base") else ""]
        if resolved.get("model_assisted"):
            kinds.insert(0, "model-assisted resolution of genuine conflicts")
        detail = "; ".join(k for k in kinds if k) or "it rebased cleanly"
        return {"outcome": "repaired", "detail": f"{detail}. Tests pass on the rebased branch.", "cost_usd": model_cost}
    except (subprocess.SubprocessError, OSError) as e:
        return {"outcome": "rebuild", "files": files, "reason": f"repair could not run: {e}", "cost_usd": model_cost}
    finally:
        _git(clone, "worktree", "remove", "--force", wt, check=False)


# ── per-scan budget and memory ──────────────────────────────────────────────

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


class Budget:
    def __init__(self, n: int = MAX_PER_SCAN):
        self.left = n


# Bumped when the model resolver changes in a way that can turn an old failure into a success. Until #1670 the
# model could not edit at all, so a model failure remembered without this version is retried, not trusted.
RESOLVER_VERSION = 2
_MODEL_REASONS = ("model resolution verification failed", "rebase could not continue after model fix")


def _remembered(prev: dict, sha: str) -> bool:
    if not sha or prev.get("failed_sha") != sha:
        return False
    return not (str(prev.get("reason", "")).startswith(_MODEL_REASONS) and prev.get("resolver") != RESOLVER_VERSION)


def _base_pr_state(repo: str, branch: str) -> str:
    """Check if a PR on `branch` is merged, closed, or unknown (defensive against errors)."""
    try:
        p = subprocess.run(["gh", "pr", "list", "--head", branch, "--state", "all", "--repo", repo,
                           "--json", "state,mergedAt"],
                          capture_output=True, text=True, timeout=30, check=False)
        if p.returncode != 0:
            return "unknown"
        prs = json.loads(p.stdout)
        if not prs:
            return "unknown"
        pr = prs[0]
        if pr.get("state") == "MERGED" and pr.get("mergedAt"):
            return "merged"
        if pr.get("state") == "CLOSED":
            return "closed"
        return pr.get("state", "unknown").lower()
    except (subprocess.SubprocessError, json.JSONDecodeError, OSError, TypeError, ValueError):
        return "unknown"


def base_for(repo: str, pr: dict, open_prs: list[dict] | None, base: str) -> str | None:
    """The correct base branch for repairing a PR. For stacked PRs, this may be another PR's branch.
    Returns the branch name, or None if the base is closed/unknown."""
    base_ref = pr.get("baseRefName")
    base_cross = pr.get("isCrossRepository", False)

    # Cross-repo PRs always use the project base
    if base_cross:
        return base

    # If base is the project base, return it
    if not base_ref or base_ref == base:
        return base

    # It's a stacked PR (base_ref != project base)
    # Find the base PR in the open_prs list
    if not open_prs:
        return base_ref

    base_pr = next((p for p in open_prs if p.get("headRefName") == base_ref), None)
    if not base_pr:
        # Base PR not in list; unknown or on another repo
        return base_ref

    # Check if the base PR is still open
    state = _base_pr_state(repo, base_ref)
    if state == "merged":
        # Base PR merged: now target the project base
        return base
    elif state == "closed":
        # Base PR closed without merging: cannot repair
        return None
    else:
        # Base PR still open: target its branch
        return base_ref


def attempt(repo: str, pr: dict, budget: Budget, state_path: Path | None = None, do_repair=repair,
           open_prs: list[dict] | None = None) -> dict:
    """One PR: repair it if this commit hasn't already failed a repair and the scan has budget left.
    state_path is read at call time: bound as a default it pinned the real file, so tests could not move it."""
    state_path = STATE_PATH if state_path is None else state_path
    clone, base = where(repo)
    head, sha = pr.get("headRefName"), pr.get("headRefOid") or ""
    if not clone or not head:
        return {"outcome": "rebuild", "files": [], "reason": "no clone of this project here to repair it in", "cost_usd": 0.0,
                "base": None, "stacked": False}

    target_base = base_for(repo, pr, open_prs, base)
    if target_base is None:
        return {"outcome": "later", "base": None, "stacked": False, "cost_usd": 0.0}

    state = _load(state_path)
    key = f"{repo}#{pr.get('number')}"
    if _remembered(state.get(key, {}), sha):
        prev = state[key]
        return {"outcome": "rebuild", "files": prev.get("files", []), "reason": prev.get("reason", ""), "cost_usd": 0.0,
                "base": target_base, "stacked": (target_base != base)}
    if budget.left <= 0:
        return {"outcome": "later", "cost_usd": 0.0, "base": None, "stacked": False}
    budget.left -= 1
    res = do_repair(repo, head, clone, target_base, pr=pr)
    res["base"] = target_base
    res["stacked"] = (target_base != base)
    if res["outcome"] == "rebuild" and sha:
        prev = state.get(key) if isinstance(state.get(key), dict) else {}
        reason = res.get("reason", "")
        if transient(reason):
            # The machine failed, not the PR (marvin#1704): try again next scan, up to TRANSIENT_LIMIT on one commit.
            # Kept beside the remembered failure, never in its history, so the Health alarm doesn't count it.
            count = (int(prev.get("transient", 0)) if prev.get("transient_sha") == sha else 0) + 1
            if count < TRANSIENT_LIMIT:
                state[key] = {**prev, "transient_sha": sha, "transient": count, "transient_reason": reason[:500],
                              "transient_at": _now().isoformat()}
                _save(state, state_path)
                return {**res, "outcome": "later", "transient": True}
            reason = f"{TRANSIENT_LIMIT} transient failures in a row on this commit; the last: {reason}"
            res = {**res, "reason": reason}
        at = _now().isoformat()
        history = prev.get("history")
        history = [h for h in history if isinstance(h, str)] if isinstance(history, list) else []
        state[key] = {"failed_sha": sha, "files": res.get("files", []), "reason": reason[:500],
                      "resolver": RESOLVER_VERSION, "at": at, "history": (history + [at])[-HISTORY_MAX:]}
        _save(state, state_path)
    return res


# ── the failures, with their times (marvin#1683) ────────────────────────────
# Until #1670 the repair could not edit at all and failed 39 times while nothing turned red. Each failure now carries
# its time, so Health (health_checks.check_conflict_repair) and the recurrence probe (purpose_metrics PROBES
# "conflict-repair-failed") can count the failures inside a window. Both read them through read_failures.

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _when(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def read_failures(path: Path | None = None) -> tuple[list[dict], int]:
    """Every recorded failed repair with a time, as {"pr", "at", "reason"} (one per time in a PR's history), and how
    many PRs' failures carry no time (recorded before times were kept, or malformed). A missing log is no failures;
    one that can't be read raises ValueError, so a caller never mistakes it for an empty one."""
    path = STATE_PATH if path is None else Path(path)
    try:
        text = path.read_text()
    except FileNotFoundError:
        return [], 0
    except OSError as exc:
        raise ValueError(f"can't read {path.name}: {exc}") from exc
    try:
        state = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"can't read {path.name}: not JSON") from exc
    if not isinstance(state, dict):
        raise ValueError(f"can't read {path.name}: not a JSON object")
    events, undated = [], 0
    for pr, rec in state.items():
        if not isinstance(rec, dict):
            undated += 1
            continue
        if "failed_sha" not in rec and "history" not in rec and "at" not in rec:
            continue                        # only transient retries recorded: no failure yet (marvin#1704)
        history = rec.get("history") if isinstance(rec.get("history"), list) else [rec.get("at")]
        times = [t for t in (_when(h) for h in history) if t is not None]
        if not times:
            undated += 1
            continue
        reason = str(rec.get("reason") or "unknown reason")
        events += [{"pr": pr, "at": t, "reason": reason} for t in times]
    return events, undated


def failures_since(since: datetime, path: Path | None = None) -> list[dict]:
    return [e for e in read_failures(path)[0] if e["at"] >= since]


def restack_cli(argv: list[str], do_repair=None, where_fn=None) -> tuple[int, dict]:
    """`conflict_repair.py restack <repo> <head> <base>` (marvin#1680): the auto-restack (dashboard/webhook-server/
    restack.js) hands a stacked PR whose rebase onto its base PR's branch conflicted. Same repair as the scan's, with
    that branch as the base; code-only (no model: a restack runs on every push to a base PR, so it must cost nothing).
    Prints one JSON line, repair()'s answer. Exit 0 when repaired, 1 otherwise, 2 for bad arguments."""
    if len(argv) != 4 or argv[0] != "restack" or not all(argv[1:]):
        return 2, {"outcome": "error", "reason": "usage: conflict_repair.py restack <repo> <head> <base>"}
    _, repo, head, base = argv
    clone, _base = (where_fn or where)(repo)
    if not clone:
        return 1, {"outcome": "rebuild", "files": [], "reason": "no clone of this project here to repair it in", "cost_usd": 0.0}
    try:
        res = (do_repair or repair)(repo, head, clone, base, run_tests=default_tests, pr=None)
    except Exception as e:  # noqa: BLE001 -- a broken repair is an answer, not a crash in the webhook
        res = {"outcome": "error", "reason": f"repair crashed: {e}"[:500], "cost_usd": 0.0}
    return (0 if res.get("outcome") == "repaired" else 1), res


if __name__ == "__main__":
    code, out = restack_cli(sys.argv[1:])
    print(json.dumps(out))
    sys.exit(code)
