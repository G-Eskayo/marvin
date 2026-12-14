#!/usr/bin/env python3
"""auto_merge_executor.py — MARVIN merges fully eligible PRs itself (ADR 0064, marvin#343).

Auto-merge was switched on 2026-11-10 (auto_merge_shadow.json mode "on"), but nothing acted on it: every PR still
waited for an Approve. This is the part that acts. It never merges anything itself: it queues one PR in the merge
server (POST /approve, by "auto"), and the normal gate does the rest (checks, rebase and retest, required checks).

When it queues a PR — all of these, or nothing:
- auto-merge is switched on, and this Mac is the primary (the first "desktop" in marvin-network.json): a standby that
  runs the same scan never acts, so two Macs can't both merge;
- nothing else is merging or queued in the repo, and the last PR it queued has merged or left the queue: one at a time;
- GitHub CI on main's head is green (ADR 0064 amendment 2026-12-02: CI is the one judge; pending or unreadable = wait);
- it isn't paused by a red main (below);
- the PR: not from a fork, its author on the allowlist (the owner and the ramp_authors bot logins of
  config/auto_merge.json, nobody else), not a draft, no conflict, every check passed, and auto_merge_shadow's verdict
  is "auto" (the path rules, the author's own trust ramp, a mutation score of 80 % or more). Oldest first. A PR the
  queue sent back is not queued again until it has a new commit.

Right before the merge server merges a PR it queued, it runs `recheck` (dashboard/webhook-server/index.js): the same
checks on the PR as GitHub has it now. A new push that makes it ask, main going red, or the switch going off: dropped.

Red main (GitHub CI failing on main's head): all auto-merging pauses, and Gil is told once per incident, naming the
PR it auto-merged last if that was within 30 min. If main's red commit IS that PR's merge commit (it was queued only
on a green main, so its parent was green: its own change broke main), it opens one revert PR, naming main's open
main-red ticket so the queue lets it through while main is red, and queues it. Once per incident, never retried; a
revert that fails tells Gil. When main is green again it resumes by itself, unless an auto-merge caused the red:
then it waits for Gil (`resume`).

Runs from the ticket scan (hourly and after every merge, lib/ticket_pipeline.py), right after the shadow run.

    python auto_merge_executor.py run              queue the next eligible PR, if any
    python auto_merge_executor.py recheck URL      exit 0 if URL may still auto-merge (the merge server asks)
    python auto_merge_executor.py status           the state, as JSON
    python auto_merge_executor.py resume           after an auto-merge broke main: let it go on
    python auto_merge_executor.py revert URL [--reason TEXT]  one-click revert from dashboard
    python auto_merge_executor.py dependents URL   list PRs that depend on this one (file overlaps)

State: ~/.claude/logs/auto-merge-executor.json. A state file that can't be read stops it (fails closed).
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

STATE_PATH = Path.home() / ".claude" / "logs" / "auto-merge-executor.json"
import instance  # noqa: E402  (the owner and the engine repo, never hard-coded)

REVERT_WINDOW = 30 * 60
MERGE_SERVER = os.environ.get("MARVIN_MERGE_SERVER", "http://localhost:7878")
_GREEN_RUN = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_RED_RUN = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}


class StateUnreadable(Exception):
    pass


# ── pure rules ───────────────────────────────────────────────────────────────

def checks_green(rollup) -> bool:
    """Every check on the PR's head passed (skipped and neutral count), and there is at least one."""
    if not isinstance(rollup, list) or not rollup:
        return False
    for c in rollup:
        if not isinstance(c, dict):
            return False
        if "status" not in c:                          # a commit status (StatusContext): state only
            if str(c.get("state") or "").upper() != "SUCCESS":
                return False
        elif str(c.get("status") or "").upper() != "COMPLETED" or str(c.get("conclusion") or "").upper() not in _GREEN_RUN:
            return False
    return True


def main_ci(check_runs) -> str:
    """GitHub's check runs on main's head -> green / red / pending. None posted yet = pending."""
    runs = [r for r in (check_runs or []) if isinstance(r, dict)]
    if any(str(r.get("conclusion") or "").upper() in _RED_RUN for r in runs):
        return "red"
    if not runs or any(str(r.get("status") or "").lower() != "completed" for r in runs):
        return "pending"
    return "green" if all(str(r.get("conclusion") or "").upper() in _GREEN_RUN for r in runs) else "red"


def allowed_authors(rules: dict) -> set[str]:
    """The owner and MARVIN's own bot logins (ramp_authors). Anyone else asks, whatever the paths (#1284)."""
    bots = rules.get("ramp_authors") if isinstance(rules, dict) else None
    out = {instance.owner().lower()}
    if isinstance(bots, list):
        out |= {b.strip().lower() for b in bots if isinstance(b, str) and b.strip()}
    return out


def blockers(pr: dict, verdict: dict, allowed: set[str]) -> list[str]:
    """Why this PR may not auto-merge now; [] = it may."""
    out = []
    if pr.get("isCrossRepository") is not False:
        out.append("from a fork (or GitHub didn't say)")
    login = ((pr.get("author") or {}).get("login") or "").strip().lower()
    if login not in allowed:
        out.append(f"author {login or '(unreadable)'} is not one of MARVIN's own accounts")
    if pr.get("isDraft"):
        out.append("a draft")
    if str(pr.get("mergeable") or "").upper() == "CONFLICTING":
        out.append("has a conflict")
    if not checks_green(pr.get("statusCheckRollup")):
        out.append("checks not all passed")
    if (verdict or {}).get("verdict") != "auto":
        out.append("; ".join((verdict or {}).get("reasons") or ["the verdict is ask"]))
    return out


# ── state ────────────────────────────────────────────────────────────────────

def _empty() -> dict:
    return {"enqueued": [], "merges": [], "tried": {}, "paused": None, "incidents": {}}


def read_state(path: Path = STATE_PATH) -> dict:
    if not path.exists():
        return _empty()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise StateUnreadable(f"executor state unreadable ({path}): {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("enqueued"), list) or not isinstance(data.get("merges"), list):
        raise StateUnreadable(f"executor state malformed ({path})")
    return {**_empty(), **data}


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{path}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        st = read_state(path)
        yield st
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=1))
        tmp.replace(path)


def resume(path: Path = STATE_PATH, by: str = "owner", now: float | None = None) -> str:
    with _locked(path) as st:
        if st["paused"] is None:
            return "not paused"
        st["paused"] = None
        st["resumed"] = {"by": by, "at": now or time.time()}
    return "resumed"


# ── one run ──────────────────────────────────────────────────────────────────

def _reconcile(io, st: dict, busy: bool, now: float) -> None:
    """Move what it queued earlier to merges (with the merge commit) or out (closed, or left the queue unmerged)."""
    still = []
    for e in st["enqueued"]:
        info = io.pr_merge(e["url"]) or {}
        state = str(info.get("state") or "").upper()
        if state == "MERGED":
            st["merges"].append({"url": e["url"], "number": e["number"],
                                 "sha": ((info.get("mergeCommit") or {}).get("oid")), "at": now})
        elif state == "CLOSED":
            pass
        elif busy:
            still.append(e)                          # in the queue (or merging): wait
        else:
            st["tried"][e["url"]] = e.get("head")    # the queue is idle and it's open: sent back; not this commit again
    st["enqueued"] = still
    st["merges"] = st["merges"][-50:]


def _watch_main(io, st: dict, main: str, sha, repo: str, now: float) -> None:
    paused = st["paused"]
    if main == "red":
        key = sha or "unknown"
        if paused is not None and paused.get("sha") == key:
            return
        if paused is not None:                       # a later red commit in the same red spell: same incident
            paused["sha"] = key
            return
        last = st["merges"][-1] if st["merges"] else None
        recent = last if last and now - last["at"] <= REVERT_WINDOW else None
        caused = bool(recent and recent.get("sha") and recent["sha"] == sha)
        st["paused"] = {"sha": key, "since": now, "caused_by": recent["url"] if caused else None,
                        "likely": recent["url"] if recent else None, "revert": None}
        likely = f" The last auto-merge was #{recent['number']}, {int((now - recent['at']) / 60)} min before." if recent else ""
        if not caused:
            io.notify("Auto-merge paused: main is red",
                      f"{repo} main is red at {str(sha)[:8]}.{likely} Auto-merge waits until main is green.",
                      recent["url"] if recent else None)
            return
        try:
            url = io.open_revert(recent, io.open_red_tickets(repo))
        except Exception as e:  # noqa: BLE001 -- once per incident: never retried; Gil decides
            st["paused"]["revert"] = {"failed": str(e)[:300]}
            io.notify("Auto-merge paused: the revert failed",
                      f"#{recent['number']} auto-merged and main went red on its merge commit. Reverting it failed: "
                      f"{str(e)[:200]}. It needs you.", recent["url"])
            return
        st["paused"]["revert"] = {"url": url}
        io.notify("Auto-merge paused: reverting an auto-merge",
                  f"#{recent['number']} auto-merged and main went red on its merge commit, so it is being reverted "
                  f"({url}). Auto-merge stays paused until you resume it.", url)
        try:
            io.approve(url)
        except Exception as e:  # noqa: BLE001 -- the revert PR is open; Gil can Approve it
            st["paused"]["revert"]["queue_error"] = str(e)[:200]
    elif main == "green" and paused is not None and not paused.get("caused_by"):
        st["paused"] = None


def run(io, repo: str | None = None) -> dict:
    """Queue at most one eligible PR. Returns {"queued": url|None, "why": str}."""
    repo = repo or instance.engine_repo()
    if io.mode() != "on":
        return {"queued": None, "why": "auto-merge is not switched on"}
    if not io.is_primary():
        return {"queued": None, "why": "not the primary Mac: only the primary auto-merges"}
    now = io.now()
    try:
        with _locked(io.state_path) as st:
            busy = io.queue_busy(repo)
            main, sha = io.main_status(repo)
            _reconcile(io, st, busy, now)
            _watch_main(io, st, main, sha, repo, now)
            if st["paused"] is not None:
                why = ("paused: an auto-merge broke main; say resume" if st["paused"].get("caused_by")
                       else "paused: main is red")
                return {"queued": None, "why": why}
            if main != "green":
                return {"queued": None, "why": f"main is {main}"}
            if busy or st["enqueued"]:
                return {"queued": None, "why": "one at a time: the merge queue is busy"}
            allowed = allowed_authors(io.rules)
            for p in sorted(io.open_prs(repo), key=lambda p: p["number"]):
                if st["tried"].get(p["url"]) == p.get("headRefOid"):
                    continue
                if blockers(p, io.verdict(p), allowed):
                    continue
                try:
                    io.approve(p["url"])
                except Exception as e:  # noqa: BLE001 -- the next run tries again
                    return {"queued": None, "why": f"queueing #{p['number']} failed: {str(e)[:200]}"}
                st["enqueued"].append({"url": p["url"], "number": p["number"], "head": p.get("headRefOid"), "at": now})
                return {"queued": p["url"], "why": f"#{p['number']} is eligible"}
            return {"queued": None, "why": "no eligible PR"}
    except StateUnreadable as e:
        return {"queued": None, "why": str(e)}


def recheck(io, url: str, repo: str | None = None) -> tuple[bool, str]:
    """Right before the merge server merges a PR this queued: is it still eligible, as GitHub has it now?"""
    repo = repo or instance.engine_repo()
    try:
        st = read_state(io.state_path)
    except StateUnreadable as e:
        return False, str(e)
    revert = ((st.get("paused") or {}).get("revert") or {}).get("url")
    if revert and revert == url:
        return True, "this incident's revert"
    if io.mode() != "on":
        return False, "auto-merge is not switched on"
    if st.get("paused") is not None:
        return False, "auto-merge is paused (main went red)"
    main, _ = io.main_status(repo)
    if main != "green":
        return False, f"main is {main}"
    p = io.pr(url)
    if not p:
        return False, "the PR is no longer open"
    reasons = blockers(p, io.verdict(p), allowed_authors(io.rules))
    return (False, "; ".join(reasons)) if reasons else (True, "eligible")


# ── the real world ───────────────────────────────────────────────────────────

_PR_FIELDS = "number,url,title,body,files,author,isCrossRepository,isDraft,mergeable,statusCheckRollup,headRefOid,headRefName"


class RealIO:
    state_path = STATE_PATH

    def __init__(self):
        import auto_merge_policy as amp
        self.rules = amp.load_rules()
        self._facts = None

    def _gh(self, args):
        from auto_merge_shadow import _gh
        return _gh(args)

    def mode(self):
        import auto_merge_shadow
        return auto_merge_shadow.mode()

    def is_primary(self):
        import machine_profile
        try:
            me = machine_profile.registry_id()
            devices = json.loads((Path.home() / ".claude" / "marvin-network.json").read_text()).get("devices", {})
        except Exception:  # noqa: BLE001 -- can't tell who I am: not the primary (fails closed)
            return False
        first_desktop = next((i for i, d in devices.items() if isinstance(d, dict) and d.get("kind") == "desktop"), None)
        return me is not None and me == first_desktop

    def queue_busy(self, repo):
        import urllib.request
        try:
            with urllib.request.urlopen(f"{MERGE_SERVER}/merge-queue", timeout=10) as r:
                q = (json.loads(r.read()).get("repos") or {}).get(repo) or {}
        except Exception:  # noqa: BLE001 -- can't see the queue: treat as busy (fails closed)
            return True
        return bool(q.get("running") or q.get("items"))

    def main_status(self, repo):
        try:
            sha = self._gh(["api", f"repos/{repo}/commits/main", "--jq", ".sha"]).strip()
            runs = json.loads(self._gh(["api", f"repos/{repo}/commits/{sha}/check-runs?per_page=100",
                                        "--jq", ".check_runs"]))
        except Exception:  # noqa: BLE001 -- GitHub unreadable: wait
            return "unreachable", None
        return main_ci(runs), sha

    def open_prs(self, repo):
        return json.loads(self._gh(["pr", "list", "--repo", repo, "--state", "open", "--limit", "100", "--json", _PR_FIELDS]))

    def pr(self, url):
        try:
            p = json.loads(self._gh(["pr", "view", url, "--json", _PR_FIELDS + ",state"]))
        except Exception:  # noqa: BLE001
            return None
        return p if p.get("state") == "OPEN" else None

    def verdict(self, p):
        import auto_merge_shadow as sh
        import trust_ramp
        repo = "/".join(p["url"].split("/")[3:5])
        if self._facts is None:
            tops = set(subprocess.run(["git", "ls-tree", "--name-only", "-d", "origin/main"], cwd=Path.home() / ".agents",
                                      capture_output=True, text=True).stdout.split())
            self._facts = {"existing_top_level": tops, "new_top_level_this_week": 0,
                           "ramp_open": trust_ramp.is_open(repo), "render_check_passed": False}
        shaped = {"number": p["number"], "repo": repo, "url": p["url"], "title": p.get("title", ""),
                  "body": p.get("body") or "", "author": (p.get("author") or {}).get("login") or "",
                  "files": [{"path": f["path"], "additions": f.get("additions", 0), "deletions": f.get("deletions", 0),
                             "status": "modified", "previous_path": None} for f in p.get("files") or []]}
        return sh.verdict(shaped, sh.author_facts(self._facts, shaped, self.rules))

    def approve(self, url):
        import urllib.request
        req = urllib.request.Request(f"{MERGE_SERVER}/approve", method="POST",
                                     data=json.dumps({"pr_url": url, "by": "auto"}).encode(),
                                     headers={"Content-Type": "application/json"})
        # The answer is the PR's place in the queue, or (when it runs at once) the merge's result. Only "not taken" fails.
        with urllib.request.urlopen(req, timeout=60 * 60) as r:
            if r.status >= 500:
                raise RuntimeError(f"merge server answered {r.status}")

    def notify(self, title, message, url=None):
        import notify
        notify.notify(title, message, url)

    def pr_merge(self, url):
        try:
            return json.loads(self._gh(["pr", "view", url, "--json", "state,mergeCommit"]))
        except Exception:  # noqa: BLE001 -- unknown: treated like open
            return {}

    def open_red_tickets(self, repo):
        try:
            return sorted(i["number"] for i in json.loads(self._gh(
                ["issue", "list", "--repo", repo, "--state", "open", "--label", "main-red", "--json", "number"])))
        except Exception:  # noqa: BLE001
            return []

    def open_revert(self, merge, fixes):
        """A revert of the merge commit on a new branch, and its PR. Raises on any failure (never retried)."""
        import tempfile
        clone = Path.home() / ".agents"
        branch = f"revert/auto-{merge['number']}"
        scratch = Path(tempfile.mkdtemp(prefix="auto-revert-"))
        def git(*a, cwd=scratch):
            subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True, timeout=300)
        try:
            git("fetch", "-q", "origin", "main", cwd=clone)
            git("worktree", "add", "-q", "-b", branch, str(scratch), "origin/main", cwd=clone)
            git("revert", "-m", "1", "--no-edit", merge["sha"])
            git("push", "-q", "-u", "origin", branch)
            fixes_line = "\n".join(f"Fixes #{n}" for n in fixes) or f"Part of #{merge['number']}"
            body = (f"Main went red on the merge commit of #{merge['number']}, which MARVIN auto-merged "
                    f"(ADR 0064, marvin#343). This reverts it: the one automatic revert for this incident.\n\n"
                    f"{fixes_line}\n")
            return self._gh(["pr", "create", "--repo", instance.engine_repo(), "--head", branch, "--base", "main",
                             "--title", f"Revert #{merge['number']}: main went red on its auto-merge",
                             "--body", body]).strip().splitlines()[-1]
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"{' '.join(e.cmd[:3])}: {(e.stderr or '').strip()[:200]}") from e
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(scratch)], cwd=clone, capture_output=True, timeout=60)

    def revert_one_click(self, pr_url, reason=None):
        """One-click revert: open a revert PR, record in trust-ramp and shadow, send ticket back, notify.

        Returns (success: bool, message: str).
        """
        import re
        import tempfile

        try:
            # Extract PR number and repo from URL
            m = re.match(r"https://github.com/([^/]+/[^/]+)/pull/(\d+)", pr_url)
            if not m:
                return False, "Invalid PR URL"
            repo, pr_number = m.group(1), int(m.group(2))

            # Check if already reverted
            existing_reverts = self._find_existing_reverts(pr_url)
            if existing_reverts:
                return False, f"Already reverted by {existing_reverts[0]}"

            # Get PR details
            pr_data = self.pr(pr_url)
            if not pr_data:
                return False, "PR not found or not open"

            # Extract ticket number from PR body
            ticket_number = self._extract_ticket_number(pr_data.get("body", ""))

            # Attempt revert
            clone = Path.home() / ".agents"
            branch = f"revert/manual-{pr_number}-{int(time.time())}"
            scratch = Path(tempfile.mkdtemp(prefix="manual-revert-"))

            def git(*a, cwd=scratch):
                result = subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, timeout=300)
                if result.returncode != 0:
                    return result.returncode, result.stderr
                return 0, result.stdout

            revert_conflicts = False
            try:
                ok, out = git("fetch", "-q", "origin", "main", cwd=clone)
                if not ok:
                    return False, f"fetch failed: {out[:100]}"

                ok, out = git("worktree", "add", "-q", "-b", branch, str(scratch), "origin/main", cwd=clone)
                if not ok:
                    return False, f"worktree add failed: {out[:100]}"

                returncode, msg = git("revert", "-m", "1", "--no-edit", pr_data.get("headRefOid", "HEAD"))
                if returncode != 0:
                    revert_conflicts = True
                    # Draft PR path for conflict fallback (conflict_fallback: A)
                    pr_body = f"Revert of #{pr_number} encountered a conflict and needs manual resolution.\n\nOriginal: {pr_url}\n\nConflict details:\n{msg[:500]}"
                else:
                    ok, out = git("push", "-q", "-u", "origin", branch)
                    if not ok:
                        return False, f"push failed: {out[:100]}"
                    pr_body = f"This reverts #{pr_number}: {pr_data.get('title', '')}\n\nReason: {reason or 'Reverted via dashboard'}\n\nOriginal: {pr_url}"

                # Create the revert PR
                draft_flag = ["--draft"] if revert_conflicts else []
                revert_pr_url = self._gh(["pr", "create", "--repo", repo, "--head", branch, "--base", "main",
                                         "--title", f"Revert #{pr_number}: {pr_data.get('title', '')}",
                                         "--body", pr_body] + draft_flag).strip().splitlines()[-1]
            except subprocess.CalledProcessError as e:
                return False, f"Git command failed: {str(e)[:200]}"
            finally:
                subprocess.run(["git", "worktree", "remove", "--force", str(scratch)], cwd=clone, capture_output=True, timeout=60)

            # Record in trust-ramp
            try:
                import trust_ramp
                trust_ramp.record(repo, pr_number, "revert", reason=reason)
            except Exception as e:
                # Non-fatal: log but continue
                pass

            # Record in shadow
            try:
                import auto_merge_shadow
                auto_merge_shadow.record_outcome(pr_url, "reverted")
            except Exception as e:
                # Non-fatal: log but continue
                pass

            # Send ticket back
            if ticket_number:
                try:
                    feedback = f"Reverted via one-click dashboard action.\n\nReason: {reason or 'No reason provided'}\n\nThis PR has been reverted. Please review and resubmit if appropriate."
                    self._gh(["pr", "comment", pr_url, "--body", feedback])
                    self._gh(["issue", "comment", str(ticket_number), "--repo", repo, "--body", feedback])
                    # Add needs-reengagement label
                    try:
                        self._gh(["issue", "edit", str(ticket_number), "--repo", repo, "--add-label", "needs-reengagement"])
                    except:
                        pass
                except Exception as e:
                    # Non-fatal
                    pass

            # Notify
            try:
                self.notify("PR Reverted", f"#{pr_number} has been reverted.", pr_url)
            except Exception as e:
                # Non-fatal
                pass

            return True, f"Revert PR opened: {revert_pr_url}"

        except Exception as e:
            return False, f"Revert failed: {str(e)[:300]}"

    def get_dependents(self, pr_url):
        """List PRs merged after this one that have file overlaps within 30 days.

        Returns list of PR numbers.
        """
        import re

        try:
            # Extract PR number and repo
            m = re.match(r"https://github.com/([^/]+/[^/]+)/pull/(\d+)", pr_url)
            if not m:
                return []
            repo, pr_number = m.group(1), int(m.group(2))

            # Get PR files
            pr_data = self.pr(pr_url)
            if not pr_data:
                return []

            pr_files = {f.get("path") for f in pr_data.get("files", [])}
            if not pr_files:
                return []

            # Get merge history
            history_path = Path.home() / ".claude" / "logs" / "merge-history.jsonl"
            if not history_path.exists():
                return []

            # Find the merge time of this PR
            this_pr_time = None
            dependents = []
            now = time.time()
            cutoff_time = now - 30 * 24 * 60 * 60  # 30 days

            with open(history_path) as f:
                lines = f.readlines()
                for line in lines:
                    try:
                        record = json.loads(line)
                        if record.get("url") == pr_url:
                            this_pr_time = record.get("merged_at", 0)
                        elif (record.get("repo") == repo and
                              record.get("merged_at", 0) > (this_pr_time or 0) and
                              record.get("merged_at", 0) > cutoff_time):
                            # Check file overlap
                            other_files = {f.get("name") if isinstance(f, dict) else f
                                          for f in record.get("files", [])}
                            if pr_files & other_files:  # intersection
                                dependents.append(record.get("number"))
                    except json.JSONDecodeError:
                        continue

            return dependents

        except Exception as e:
            return []

    def _find_existing_reverts(self, pr_url):
        """Find any existing revert PR for this PR."""
        import re
        try:
            m = re.match(r"https://github.com/([^/]+/[^/]+)/pull/(\d+)", pr_url)
            if not m:
                return []
            repo, pr_number = m.group(1), int(m.group(2))

            # Search for revert PRs
            prs = json.loads(self._gh(["pr", "list", "--repo", repo, "--state", "all", "--limit", "50",
                                       "--json", "number,title,url"]))
            reverts = []
            for pr in prs:
                if f"Revert #{pr_number}" in pr.get("title", ""):
                    reverts.append(pr.get("url"))
            return reverts
        except:
            return []

    def _extract_ticket_number(self, body):
        """Extract ticket number from PR body (Closes/Fixes/Part of #N)."""
        import re
        m = re.search(r"(?:Closes|Fixes|Part of)\s+#(\d+)", body or "")
        return int(m.group(1)) if m else None

    def now(self):
        return time.time()


def brief_line() -> str | None:
    """Brief line for auto-merged PRs in the last 24h (marvin#344).

    Returns a string like "auto-merged since yesterday: N, all green" or a trouble variant,
    or None if no auto-merges in the past 24h.
    """
    try:
        history_path = Path.home() / ".claude" / "logs" / "merge-history.jsonl"
        if not history_path.exists():
            return None

        now = time.time()
        cutoff = now - 24 * 60 * 60
        auto_merged = []
        reverted_count = 0

        with open(history_path) as f:
            for line in f:
                try:
                    record = json.loads(line)
                    if record.get("by") == "auto" and record.get("merged_at", 0) > cutoff:
                        auto_merged.append(record)
                        # Check if reverted
                        if record.get("reverted_by"):
                            reverted_count += 1
                except json.JSONDecodeError:
                    continue

        if not auto_merged:
            return None

        if reverted_count > 0:
            return f"auto-merged since yesterday: {len(auto_merged)}, {reverted_count} reverted"

        return f"auto-merged since yesterday: {len(auto_merged)}, all green"
    except Exception:
        return None


def main(argv) -> int:
    if argv[:1] == ["run"]:
        print(json.dumps(run(RealIO())))
    elif argv[:1] == ["recheck"] and len(argv) == 2:
        ok, why = recheck(RealIO(), argv[1])
        print(why)
        return 0 if ok else 1
    elif argv[:1] == ["status"]:
        try:
            print(json.dumps(read_state()))
        except StateUnreadable as e:
            print(e)
            return 1
    elif argv[:1] == ["resume"]:
        print(resume(by=instance.owner()))
    elif argv[:1] == ["revert"] and len(argv) >= 2:
        io = RealIO()
        pr_url = argv[1]
        reason = None
        if "--reason" in argv:
            reason_idx = argv.index("--reason")
            if reason_idx + 1 < len(argv):
                reason = argv[reason_idx + 1][:300]  # Truncate long reasons
        success, message = io.revert_one_click(pr_url, reason)
        print(message)
        return 0 if success else 1
    elif argv[:1] == ["dependents"] and len(argv) == 2:
        io = RealIO()
        dependents = io.get_dependents(argv[1])
        print(json.dumps(dependents))
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
