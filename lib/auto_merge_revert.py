#!/usr/bin/env python3
"""auto_merge_revert.py — revert an auto-merged PR, with ramp reset and ticket feedback (marvin#1123).

The one-click Revert action on the Auto-merged list in MR Review:
- Looks up the PR in auto-merge-executor's merges list (refuses if not found).
- Reverts the merge commit via open_revert() (reuses the incident path's git logic).
- Queues the revert PR via /approve.
- Resets the trust ramp via trust_ramp.record(..., "revert", ...).
- Sends the ticket back via a comment/label (mirrors deny.js::sendFeedback's pattern).
- Notifies Gil (via notify.notify) naming the revert and the ramp reset.

If git revert itself conflicts, falls back to a draft PR with the error in the body,
rather than silently failing.

    python auto_merge_revert.py revert <pr_url> [--reason TEXT]
    python auto_merge_revert.py impact <pr_url>
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import auto_merge_executor as ex
import instance
import trust_ramp

MERGE_SERVER = os.environ.get("MARVIN_MERGE_SERVER", "http://localhost:7878")
LABEL_REVERTED = "needs-reengagement"


class RealIO:
    """GitHub, the merge server, trust_ramp, notify and git."""

    def __init__(self):
        self.executor_state_path = ex.STATE_PATH
        self.ramp_state_path = trust_ramp.STATE_PATH

    def _gh(self, args):
        from auto_merge_shadow import _gh
        return _gh(args)

    def is_primary(self):
        import machine_profile
        try:
            me = machine_profile.registry_id()
            devices = json.loads((Path.home() / ".claude" / "marvin-network.json").read_text()).get("devices", {})
        except Exception:  # noqa: BLE001
            return False
        first_desktop = next((i for i, d in devices.items() if isinstance(d, dict) and d.get("kind") == "desktop"), None)
        return me is not None and me == first_desktop

    def pr(self, url: str):
        try:
            fields = "number,url,title,body,files,author,isCrossRepository,isDraft,mergeable,statusCheckRollup,headRefOid,headRefName"
            return json.loads(self._gh(["pr", "view", url, "--json", fields + ",state"]))
        except Exception:  # noqa: BLE001
            return None

    def merge_info(self, url: str):
        """Get the merge commit info for a PR."""
        try:
            return json.loads(self._gh(["pr", "view", url, "--json", "mergeCommit"]))
        except Exception:  # noqa: BLE001
            return {}

    def open_red_tickets(self, repo):
        try:
            return sorted(i["number"] for i in json.loads(self._gh(
                ["issue", "list", "--repo", repo, "--state", "open", "--label", "main-red", "--json", "number"])))
        except Exception:  # noqa: BLE001
            return []

    def approve(self, url):
        """Queue a PR to merge (via the merge server /approve endpoint)."""
        import urllib.request
        req = urllib.request.Request(f"{MERGE_SERVER}/approve", method="POST",
                                     data=json.dumps({"pr_url": url, "by": "you"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60 * 60) as r:
            if r.status >= 500:
                raise RuntimeError(f"merge server answered {r.status}")

    def open_revert(self, merge, fixes):
        """Open a revert PR. Raises on conflict; falls back to a draft PR with error details."""
        import tempfile
        clone = Path.home() / ".agents"
        branch = f"revert/manual-{merge['number']}"
        scratch = Path(tempfile.mkdtemp(prefix="manual-revert-"))

        def git(*a, cwd=scratch):
            subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True, timeout=300)

        try:
            git("fetch", "-q", "origin", "main", cwd=clone)
            git("worktree", "add", "-q", "-b", branch, str(scratch), "origin/main", cwd=clone)
            git("revert", "-m", "1", "--no-edit", merge["sha"])
            git("push", "-q", "-u", "origin", branch)
            fixes_line = "\n".join(f"Fixes #{n}" for n in fixes) or f"Part of #{merge['number']}"
            body = (f"Reverting #{merge['number']}: {merge['title']}\n\n"
                    f"{fixes_line}\n")
            return self._gh(["pr", "create", "--repo", instance.engine_repo(), "--head", branch, "--base", "main",
                             "--title", f"Revert #{merge['number']}: {merge['title']}",
                             "--body", body]).strip().splitlines()[-1]
        except subprocess.CalledProcessError as e:
            error_msg = (e.stderr or "").strip()[:200]
            if "conflict" in error_msg.lower():
                body = (f"Reverting #{merge['number']}: {merge['title']}\n\n"
                        f"**Git revert conflict** — needs manual resolution:\n\n```\n{error_msg}\n```\n\n"
                        f"{fixes_line}\n" if fixes else f"Part of #{merge['number']}\n")
                try:
                    return self._gh(["pr", "create", "--repo", instance.engine_repo(), "--head", branch, "--base", "main",
                                     "--title", f"Revert #{merge['number']} (conflict): needs manual resolution",
                                     "--body", body, "--draft"]).strip().splitlines()[-1]
                except Exception:  # noqa: BLE001
                    raise RuntimeError(f"revert conflict and draft PR creation failed: {error_msg}") from e
            raise RuntimeError(f"{' '.join(e.cmd[:3])}: {error_msg}") from e
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(scratch)], cwd=clone, capture_output=True, timeout=60)

    def send_ticket_comment(self, ticket_number: int, reason: str):
        """Send a comment to the ticket, mirroring deny.js::sendFeedback's pattern."""
        repo = instance.engine_repo()
        reason = reason[:300]  # Truncate to match trust_ramp limit
        reason_line = f"Reason: {reason}" if reason else ""
        comment = f"This PR was reverted after auto-merge.\n\n{reason_line}"
        try:
            self._gh(["issue", "comment", f"{repo}#{ticket_number}", "--body", comment])
            self._gh(["issue", "edit", f"{repo}#{ticket_number}", "--add-label", LABEL_REVERTED])
        except Exception:  # noqa: BLE001 -- best effort
            pass

    def notify(self, title, message, url=None):
        """Send a notification."""
        import notify
        notify.notify(title, message, url)

    def now(self):
        import time
        return time.time()


def dependents(files: list[dict], later_merges: list[dict]) -> list[int]:
    """Find PR numbers from later_merges that touch any of the same files.

    files: list of {"path": ...} dicts (from a PR's files).
    later_merges: list of {"number": ..., "files": [...]} (from merges after this one).
    Returns: list of PR numbers that have file overlap.
    """
    if not files or not later_merges:
        return []
    reverted_paths = {f.get("path") for f in files if f.get("path")}
    overlaps = []
    for m in later_merges:
        if not isinstance(m, dict):
            continue
        merge_paths = {f.get("path") for f in m.get("files") or [] if f.get("path")}
        if reverted_paths & merge_paths:
            overlaps.append(m.get("number"))
    return overlaps


def already_reverted(url: str, path: Path | None = None) -> bool:
    """Check if a PR has already been reverted."""
    if path is None:
        path = ex.STATE_PATH
    return ex.is_reverted(url, path)


def revert(io, pr_url: str, reason: str = "") -> dict:
    """Revert an auto-merged PR. Returns {"success": bool, "message": str, "url": str|None}."""
    if not isinstance(pr_url, str) or not pr_url.startswith("https://github.com/"):
        return {"success": False, "message": "Invalid PR URL"}

    # Check primary (fail closed).
    if not io.is_primary():
        return {"success": False, "message": "Not the primary Mac; revert is not allowed"}

    # Look up in merges list.
    try:
        st = ex.read_state(io.executor_state_path)
    except ex.StateUnreadable as e:
        return {"success": False, "message": str(e)}

    merge = None
    for m in st["merges"]:
        if m["url"] == pr_url:
            merge = m
            break

    if not merge:
        return {"success": False, "message": "PR not found in auto-merge history"}

    # Check already reverted.
    if already_reverted(pr_url, io.executor_state_path):
        return {"success": False, "message": "Already reverted"}

    # Get the ticket number from the PR body/title.
    repo = "/".join(pr_url.split("/")[3:5])
    pr = io.pr(pr_url)
    if not pr:
        return {"success": False, "message": "PR not found"}

    ticket_number = None
    for line in (pr.get("body") or "").split("\n"):
        if line.startswith("Closes #") or line.startswith("Fixes #"):
            try:
                ticket_number = int(line.split("#")[1].split()[0])
                break
            except (IndexError, ValueError):
                pass

    # Open the revert PR.
    try:
        red_tickets = io.open_red_tickets(repo)
        revert_url = io.open_revert(merge, red_tickets)
    except Exception as e:
        # Even if revert fails, don't do side effects (ramp, comment).
        return {"success": False, "message": f"Revert failed: {str(e)[:200]}"}

    # Queue the revert PR.
    try:
        io.approve(revert_url)
    except Exception as e:
        # Revert PR is open; this is best-effort.
        pass

    # Mark as reverted (at click time — timing decision A).
    ex.mark_reverted(pr_url, by="owner", reason=reason, path=io.executor_state_path, now=io.now())

    # Reset the ramp.
    try:
        trust_ramp.record(repo, merge["number"], "revert", reason=reason)
    except Exception:  # noqa: BLE001 -- best effort
        pass

    # Send ticket comment.
    if ticket_number:
        try:
            io.send_ticket_comment(ticket_number, reason)
        except Exception:  # noqa: BLE001 -- best effort
            pass

    # Notify.
    try:
        io.notify(
            "PR reverted",
            f"#{merge['number']} has been reverted. Auto-merge ramp reset. ({revert_url})",
            revert_url
        )
    except Exception:  # noqa: BLE001 -- best effort
        pass

    return {"success": True, "message": f"Reverted, ramp reset, ticket updated", "url": revert_url}


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 0

    if argv[0] == "revert" and len(argv) >= 2:
        pr_url = argv[1]
        reason = ""
        if len(argv) > 2 and argv[2] == "--reason" and len(argv) > 3:
            reason = " ".join(argv[3:])
        io = RealIO()
        result = revert(io, pr_url, reason)
        print(json.dumps(result))
        return 0 if result["success"] else 1

    elif argv[0] == "impact" and len(argv) >= 2:
        pr_url = argv[1]
        io = RealIO()
        try:
            st = ex.read_state(io.executor_state_path)
        except ex.StateUnreadable:
            print(json.dumps({"dependents": [], "error": "state unreadable"}))
            return 1

        pr_idx = None
        for i, m in enumerate(st["merges"]):
            if m["url"] == pr_url:
                pr_idx = i
                break

        if pr_idx is None:
            print(json.dumps({"dependents": [], "error": "PR not found"}))
            return 1

        # Find later merges and check for file overlap.
        later = st["merges"][pr_idx + 1:]
        overlaps = dependents(st["merges"][pr_idx].get("files") or [], later)
        print(json.dumps({"dependents": overlaps}))
        return 0

    else:
        print(__doc__)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
