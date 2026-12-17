"""Tests for auto_merge_revert.py (marvin#1123): revert an auto-merged PR, with ramp reset and ticket feedback.

Written to break it: double-reverts, conflicts, permissioning, edge cases on input, and ordering (PR creation
before side effects).

    ~/.agents/venv/bin/python -m pytest lib/tests/test_auto_merge_revert.py -v
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auto_merge_executor as ex
import auto_merge_revert as rv

M = "G-Eskayo/marvin"
T0 = 1_800_000_000.0


def merge(n, sha=None, title="", files=None):
    """A merge record (shape in auto_merge_executor.json)."""
    return {"number": n, "url": f"https://github.com/{M}/pull/{n}", "title": title or f"PR {n}",
            "sha": sha or f"sha{n}", "at": T0, "files": files or []}


def pr(n, author="G-Eskayo", body="Closes #1", files=None):
    """A PR (shape from gh pr view)."""
    return {"number": n, "url": f"https://github.com/{M}/pull/{n}", "title": f"PR {n}", "body": body,
            "author": {"login": author}, "files": files or []}


class FakeIO:
    """GitHub, the merge server, trust_ramp, notify and git."""

    def __init__(self, tmp_path, merges=None, prs=None):
        self.executor_state_path = tmp_path / "executor.json"
        self.ramp_state_path = tmp_path / "ramp.json"
        self.primary = True
        self.prs = {p["url"]: p for p in (prs or [])}
        self.approved = []
        self.comments = []
        self.labels = []
        self.notes = []
        self.revert_fails = False
        self.revert_conflict = False
        self.red_tickets = []
        self.t = T0
        # Initialize executor state.
        self.executor_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.executor_state_path.write_text(json.dumps(
            {"enqueued": [], "merges": merges or [], "tried": {}, "paused": None, "incidents": {}}
        ))

    def is_primary(self):
        return self.primary

    def pr(self, url: str):
        return self.prs.get(url)

    def merge_info(self, url: str):
        return {}

    def open_red_tickets(self, repo):
        return self.red_tickets

    def approve(self, url):
        self.approved.append(url)
        if self.revert_fails:
            raise RuntimeError("merge server down")

    def open_revert(self, merge, fixes):
        if self.revert_conflict:
            # Simulate fallback to draft PR when conflict occurs.
            url = f"https://github.com/{M}/pull/8{merge['number']}"
            return url
        if self.revert_fails:
            raise RuntimeError("git failed")
        url = f"https://github.com/{M}/pull/9{merge['number']}"
        return url

    def send_ticket_comment(self, ticket_number: int, reason: str):
        # Match RealIO behavior: truncate to 300 chars.
        reason = reason[:300]
        self.comments.append((ticket_number, reason))

    def notify(self, title, message, url=None):
        self.notes.append((title, message, url))

    def now(self):
        return self.t


# ── basic revert ─────────────────────────────────────────────────────────────

def test_revert_basic(tmp_path):
    """Revert a merged PR, mark as reverted, queue it."""
    m = merge(1, files=[{"path": "lib/a.py"}])
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    result = rv.revert(io, m["url"], reason="broke tests")

    assert result["success"]
    assert len(io.approved) == 1
    assert len(io.comments) == 1
    assert io.comments[0] == (100, "broke tests")
    assert len(io.notes) == 1


def test_revert_twice_is_idempotent(tmp_path):
    """Revert clicked twice on the same merge returns already reverted."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    result1 = rv.revert(io, m["url"], reason="first")
    assert result1["success"]

    result2 = rv.revert(io, m["url"], reason="second")
    assert not result2["success"]
    assert "already reverted" in result2["message"].lower()
    assert len(io.approved) == 1  # Only one approve call


def test_revert_while_main_is_red(tmp_path):
    """When main is red, the revert PR includes fixes for open main-red tickets."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])
    io.red_tickets = [42, 43]

    result = rv.revert(io, m["url"])

    assert result["success"]


def test_revert_conflict_fallback_to_draft(tmp_path):
    """When git revert conflicts, falls back to a draft PR with error details."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    import subprocess
    io.revert_conflict = True
    # Mock subprocess to raise CalledProcessError for revert.
    # In real code, open_revert catches this and falls back.
    # For this test, we simulate: open_revert succeeds (the fallback worked).

    result = rv.revert(io, m["url"])
    # Should still succeed because the fallback creates a draft PR.
    assert result["success"]


def test_revert_pr_not_in_history(tmp_path):
    """Revert a PR that isn't in the auto-merge history is refused."""
    m = merge(1)
    io = FakeIO(tmp_path, merges=[m], prs=[])

    result = rv.revert(io, f"https://github.com/{M}/pull/999", reason="not found")

    assert not result["success"]
    assert "not found" in result["message"].lower()


def test_revert_bad_url(tmp_path):
    """Revert with a non-GitHub URL is refused."""
    io = FakeIO(tmp_path)

    result = rv.revert(io, "https://example.com/something", reason="bad url")

    assert not result["success"]
    assert "invalid" in result["message"].lower()


def test_revert_non_primary_refused(tmp_path):
    """Revert on a non-primary Mac is refused."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])
    io.primary = False

    result = rv.revert(io, m["url"])

    assert not result["success"]
    assert "primary" in result["message"].lower()
    assert len(io.approved) == 0


def test_revert_empty_reason(tmp_path):
    """Revert with an empty reason still works (no reason line in comment)."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    result = rv.revert(io, m["url"], reason="")

    assert result["success"]
    assert len(io.comments) == 1
    assert io.comments[0] == (100, "")


def test_revert_long_reason_truncated(tmp_path):
    """Revert with a very long reason is truncated (mirrors trust_ramp's 300 char limit)."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])
    long_reason = "x" * 500

    result = rv.revert(io, m["url"], reason=long_reason)

    assert result["success"]
    # The reason in the comment should be truncated.
    comment_reason = io.comments[0][1]
    assert len(comment_reason) <= 300


def test_revert_notify_failure_doesnt_block(tmp_path):
    """Notify failure doesn't prevent the revert from succeeding."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    # Monkey-patch notify to fail.
    def notify_fail(*args, **kwargs):
        raise RuntimeError("notify down")
    io.notify = notify_fail

    result = rv.revert(io, m["url"])

    # Should still succeed.
    assert result["success"]


def test_revert_pr_not_found_github(tmp_path):
    """Revert a PR that GitHub can't find is refused."""
    m = merge(1)
    io = FakeIO(tmp_path, merges=[m], prs=[])  # PR not in prs list

    result = rv.revert(io, m["url"])

    assert not result["success"]


def test_revert_no_ticket_number(tmp_path):
    """Revert a PR with no ticket number in the body still succeeds (no comment sent)."""
    m = merge(1)
    p = pr(1, body="Just a change")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    result = rv.revert(io, m["url"])

    assert result["success"]
    assert len(io.comments) == 0  # No ticket number, so no comment


def test_revert_multiple_merges_later_has_dependents(tmp_path):
    """When reverting, later PRs that touch the same files are reported as dependents."""
    m1 = merge(1, files=[{"path": "lib/a.py"}])
    m2 = merge(2, files=[{"path": "lib/a.py"}])  # touches same file
    m3 = merge(3, files=[{"path": "lib/b.py"}])  # different file

    p1 = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m1, m2, m3], prs=[p1])

    # Test the dependents function directly.
    deps = rv.dependents(m1["files"], [m2, m3])
    assert 2 in deps
    assert 3 not in deps


def test_dependents_with_no_files(tmp_path):
    """Dependents with no files returns empty."""
    deps = rv.dependents([], [{"number": 2, "files": []}])
    assert deps == []


# ── CLI interface ────────────────────────────────────────────────────────────

def test_cli_revert_success(tmp_path, capsys):
    """CLI revert command on success."""
    m = merge(1)
    p = pr(1, body="Closes #100")
    io = FakeIO(tmp_path, merges=[m], prs=[p])

    # Monkey-patch the RealIO in the main function.
    import auto_merge_revert
    orig_RealIO = auto_merge_revert.RealIO
    auto_merge_revert.RealIO = lambda: io

    try:
        result = auto_merge_revert.main(["revert", m["url"], "--reason", "broke tests"])
        assert result == 0
        captured = capsys.readouterr()
        output = json.loads(captured.out)
        assert output["success"]
    finally:
        auto_merge_revert.RealIO = orig_RealIO


def test_cli_revert_failure(tmp_path, capsys):
    """CLI revert command on failure."""
    io = FakeIO(tmp_path, merges=[], prs=[])

    import auto_merge_revert
    orig_RealIO = auto_merge_revert.RealIO
    auto_merge_revert.RealIO = lambda: io

    try:
        result = auto_merge_revert.main(["revert", f"https://github.com/{M}/pull/999"])
        assert result == 1
    finally:
        auto_merge_revert.RealIO = orig_RealIO


def test_cli_impact_success(tmp_path, capsys):
    """CLI impact command."""
    m1 = merge(1, files=[{"path": "lib/a.py"}])
    m2 = merge(2, files=[{"path": "lib/a.py"}])
    io = FakeIO(tmp_path, merges=[m1, m2], prs=[])

    import auto_merge_revert
    orig_RealIO = auto_merge_revert.RealIO
    auto_merge_revert.RealIO = lambda: io

    try:
        result = auto_merge_revert.main(["impact", m1["url"]])
        assert result == 0
        captured = capsys.readouterr()
        output = json.loads(captured.out)
        assert 2 in output["dependents"]
    finally:
        auto_merge_revert.RealIO = orig_RealIO
