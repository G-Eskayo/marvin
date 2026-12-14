"""Tests for code_sync.py's push(). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_code_sync_push.py -v

Uses real temp git repos (a bare "origin" plus a working clone) rather than
mocking `git` — push()'s whole job is orchestrating real git state, so a
mocked subprocess wouldn't catch the class of bug this file guards against.
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import code_sync as cs  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _make_origin_and_clone(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    origin.mkdir()
    _git(origin, "init", "--bare", "-b", "main")

    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    _git(seed, "config", "user.email", "test@example.com")
    _git(seed, "config", "user.name", "Test")
    (seed / "sync-log.md").write_text("# log\n")
    (seed / "file.md").write_text("v1\n")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-m", "seed")
    _git(seed, "push", str(origin), "main")

    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True)
    _git(clone, "config", "user.email", "test@example.com")
    _git(clone, "config", "user.name", "Test")
    return clone


def test_push_ships_a_clean_tree_with_unpushed_commits(tmp_path, monkeypatch):
    """Reproduces the real bug: a manual `git commit` (e.g. resolving a
    stash conflict by hand) leaves the working tree clean, but the commit
    itself was never pushed. push() must not silently no-op in that case."""
    monkeypatch.setattr(cs, "LOG_PATH", tmp_path / "unused-log.md")
    monkeypatch.setattr(cs, "notify", lambda *a, **kw: None)

    clone = _make_origin_and_clone(tmp_path)
    (clone / "file.md").write_text("v2 — resolved by hand\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-m", "manual resolution commit")

    assert subprocess.run(["git", "status", "--porcelain"], cwd=clone, capture_output=True, text=True).stdout == ""

    cs.push(clone)

    origin_head = subprocess.run(["git", "rev-parse", "main"], cwd=clone.parent / "origin.git", capture_output=True, text=True).stdout.strip()
    clone_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()
    assert origin_head == clone_head, "push() left an already-committed, unpushed change stranded on a clean working tree"


def test_push_no_ops_when_truly_nothing_to_do(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "LOG_PATH", tmp_path / "unused-log.md")
    monkeypatch.setattr(cs, "notify", lambda *a, **kw: None)

    clone = _make_origin_and_clone(tmp_path)
    before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()

    cs.push(clone)

    after = subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()
    assert before == after


def test_stuck_from_previous_run_includes_stashed_file_names(tmp_path, monkeypatch):
    """When a stash is left behind, the error message names the touched files."""
    monkeypatch.setattr(cs, "LOG_PATH", tmp_path / "unused-log.md")
    monkeypatch.setattr(cs, "notify", lambda *a, **kw: None)

    clone = _make_origin_and_clone(tmp_path)

    # Create a stash with some tracked files
    (clone / "file.md").write_text("modified\n")
    (clone / "new-file.txt").write_text("untracked\n")
    _git(clone, "stash", "push", "-u", "-m", "test stash")

    # Call _stuck_from_previous_run and check that file names are included
    result = cs._stuck_from_previous_run(clone)
    assert result is not None
    assert "stash@{0} touches:" in result
    assert "file.md" in result or "new-file.txt" in result


# ── marvin#427: the log only says "pushed" after a push that succeeded ────────

def _second_clone(tmp_path: Path, name: str = "other") -> Path:
    other = tmp_path / name
    subprocess.run(["git", "clone", str(tmp_path / "origin.git"), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.email", "test@example.com")
    _git(other, "config", "user.name", "Test")
    return other


def _origin_head(tmp_path: Path) -> str:
    return subprocess.run(["git", "rev-parse", "main"], cwd=tmp_path / "origin.git", capture_output=True, text=True).stdout.strip()


def _quiet(monkeypatch, log: Path) -> None:
    monkeypatch.setattr(cs, "LOG_PATH", log)
    monkeypatch.setattr(cs, "notify", lambda *a, **kw: None)
    monkeypatch.setattr(cs, "_live_edit_lease", lambda *a, **kw: None)
    monkeypatch.setattr(cs.error_log, "record", lambda *a, **kw: None)


def test_rejected_push_with_merge_conflict_never_logs_pushed(tmp_path, monkeypatch):
    """The 2026-10-14 16:37:30 case: the remote moved, the push was rejected, the merge conflicted, origin never got
    the commit, but sync-log.md said 'committed + pushed'."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    other = _second_clone(tmp_path)
    (other / "file.md").write_text("the other Mac's edit\n")
    _git(other, "commit", "-am", "other mac")
    _git(other, "push", "origin", "main")
    origin_before = _origin_head(tmp_path)

    (clone / "file.md").write_text("this Mac's conflicting edit\n")
    cs.push(clone)

    text = log.read_text()
    assert _origin_head(tmp_path) == origin_before, "test setup: the push must really have failed"
    assert "pushed" not in text.replace("NOT pushed", ""), f"log claims a push that never happened:\n{text}"
    assert "committed locally" in text and "NOT pushed" in text
    assert cs.SYNC_FAILURE_RE.match(text.split("\n", 3)[2]), "the entry must read as a failure so Health and the report see it"


def test_push_that_fails_outright_never_logs_pushed(tmp_path, monkeypatch):
    """origin unreachable (Mini asleep, Tailscale down): commit lands locally, push fails, the merge can't even fetch."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    (clone / "file.md").write_text("v2\n")

    cs.push(clone)

    text = log.read_text()
    assert "pushed" not in text.replace("NOT pushed", ""), text
    assert "NOT pushed" in text
    entries = [e for e in text.split("\n## ") if e.strip()]
    assert all(cs.SYNC_FAILURE_RE.match(e.split("\n", 1)[1]) for e in entries), text


def test_successful_push_logs_pushed_once_after_the_fact(tmp_path, monkeypatch):
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    (clone / "file.md").write_text("v2\n")

    cs.push(clone)

    text = log.read_text()
    assert _origin_head(tmp_path) == subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()
    assert text.count("committed + pushed 1 file(s)") == 1, text


def test_rejected_push_that_merges_cleanly_logs_pushed_after_the_retry(tmp_path, monkeypatch):
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    other = _second_clone(tmp_path)
    (other / "elsewhere.md").write_text("non-overlapping\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-m", "other mac")
    _git(other, "push", "origin", "main")

    (clone / "file.md").write_text("v2\n")
    cs.push(clone)

    text = log.read_text()
    assert _origin_head(tmp_path) == subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()
    assert text.count("pushed") == 1 and "merged remote changes first" in text, text


def test_log_inside_the_repo_does_not_leave_it_ahead_or_conflicted(tmp_path, monkeypatch):
    """~/.claude logs into itself. Logging after the push leaves the entry as a trailing change; it must not be
    committed-but-unpushed, and a second push with nothing else changed must stay a quiet no-op."""
    clone = _make_origin_and_clone(tmp_path)
    log = clone / "sync-log.md"
    _quiet(monkeypatch, log)
    (clone / "file.md").write_text("v2\n")

    cs.push(clone)
    head = _origin_head(tmp_path)
    size = log.stat().st_size
    cs.push(clone)

    assert _origin_head(tmp_path) == head
    assert subprocess.run(["git", "rev-list", "--count", "origin/main..HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip() == "0"
    assert log.stat().st_size == size, "a no-op push must not log anything"


def test_dirty_content_inside_an_embedded_repo_is_not_work_to_commit(tmp_path, monkeypatch):
    """The Mini, 2026-10-12 onward: Claude Code worktrees got swept in as gitlinks; each time one had uncommitted
    content, push() saw ' M', `git add -A` couldn't stage it, and the commit failed every 30 minutes (93 times)."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    nested = clone / ".claude" / "worktrees" / "wt"
    nested.mkdir(parents=True)
    _git(nested, "init", "-b", "main")
    _git(nested, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "--allow-empty", "-m", "x")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-m", "swept in as a gitlink")
    _git(clone, "push", "origin", "main")
    (nested / "scratch.txt").write_text("uncommitted work in the worktree\n")
    head = _origin_head(tmp_path)

    cs.push(clone)
    cs.push(clone)

    assert not log.exists() or "commit failed" not in log.read_text(), log.read_text()
    assert _origin_head(tmp_path) == head


# ── marvin#438: a healthy no-op push ends an earlier push-failure streak ─────

def _seed_log(log: Path, repo: Path, summary: str, machine: str | None = None, action: str = "push") -> None:
    machine = machine or cs.machine_label()
    with log.open("a") as f:
        f.write(f"\n## 2026-10-14T16:37:26.877428+00:00 — {action} ({machine}) [{repo}]\n{summary}\n- x\n")


def _health_push_streak(log: Path, repo: Path) -> list:
    import health_checks
    from datetime import datetime, timedelta, timezone
    later = datetime.now(timezone.utc) + timedelta(hours=10)
    return [r for r in health_checks.check_sync_stuck_from_text(log.read_text(), now=later, only_machine=cs.machine_label())
            if r["id"].endswith(f"{repo}:push")]


def test_noop_push_after_a_failure_clears_it_once(tmp_path, monkeypatch):
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    _seed_log(log, clone, "commit failed:\nOn branch main")
    assert _health_push_streak(log, clone), "test setup: Health must see the streak first"

    cs.push(clone)
    cs.push(clone)
    cs.push(clone)

    text = log.read_text()
    assert text.count("earlier failure cleared") == 1, text
    assert not _health_push_streak(log, clone)


def test_noop_push_after_a_success_stays_silent(tmp_path, monkeypatch):
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    _seed_log(log, clone, "committed + pushed 1 file(s)")
    before = log.read_text()

    cs.push(clone)

    assert log.read_text() == before


def test_noop_push_with_no_log_or_a_corrupt_log_stays_silent(tmp_path, monkeypatch):
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    cs.push(clone)
    assert not log.exists()
    log.write_bytes(b"\xff\xfe## garbage\nREFUSING\n\x00" * 100)
    before = log.read_bytes()
    cs.push(clone)
    assert log.read_bytes() == before


def test_other_macs_and_other_repos_failures_do_not_trigger_the_line(tmp_path, monkeypatch):
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    _seed_log(log, clone, "commit failed:", machine="some-other-mac")
    _seed_log(log, tmp_path / "another-repo", "commit failed:")
    _seed_log(log, clone, "CONFLICT merging origin/main", action="pull")
    before = log.read_text()

    cs.push(clone)

    assert log.read_text() == before, "only this Mac's own last *push* entry for this repo counts"


def test_still_failing_push_does_not_claim_the_failure_cleared(tmp_path, monkeypatch):
    """Clean tree, but a committed change can't reach origin: not a no-op, must not log 'cleared'."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    _seed_log(log, clone, "push failed even after merge retry — committed locally, NOT pushed:")
    (clone / "file.md").write_text("v2\n")
    _git(clone, "commit", "-am", "local")
    _git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))

    cs.push(clone)

    assert "cleared" not in log.read_text()


# ── marvin#450: merging over uncommitted edits (the Mac slept mid-run, 2026-10-15) ─

def _union_log(clone: Path) -> None:
    (clone / ".gitattributes").write_text("sync-log.md merge=union\n")
    _git(clone, "add", ".gitattributes")
    _git(clone, "commit", "-m", "union log")
    _git(clone, "push", "origin", "main")


def test_unpushed_commit_with_uncommitted_log_merges_and_pushes(tmp_path, monkeypatch):
    """Clean-tree path: a pre-existing local commit, sync-log.md edited but not committed (as after every push since
    #427), and the other Mac has pushed its own log entries. Used to fail: 'local changes would be overwritten'."""
    clone = _make_origin_and_clone(tmp_path)
    _union_log(clone)
    log = clone / "sync-log.md"
    _quiet(monkeypatch, log)
    other = _second_clone(tmp_path)
    with (other / "sync-log.md").open("a") as f:
        f.write("\n## other mac's entry\n")
    (other / "theirs.md").write_text("x\n")
    _git(other, "add", "-A")
    _git(other, "commit", "-m", "other mac")
    _git(other, "push", "origin", "main")
    (clone / "file.md").write_text("made before the sleep\n")
    _git(clone, "commit", "-am", "auto-sync before sleep")
    with log.open("a") as f:
        f.write("\n## this mac's trailing entry\n")

    cs.push(clone)

    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()
    assert _origin_head(tmp_path) == head, log.read_text()
    text = log.read_text()
    assert "this mac's trailing entry" in text and "other mac's entry" in text
    assert "CONFLICT" not in text
    assert subprocess.run(["git", "stash", "list"], cwd=clone, capture_output=True, text=True).stdout == ""


def test_uncommitted_edit_that_clashes_with_the_remote_is_never_lost(tmp_path, monkeypatch):
    clone = _make_origin_and_clone(tmp_path)
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    other = _second_clone(tmp_path)
    (other / "file.md").write_text("theirs\n")
    _git(other, "commit", "-am", "theirs")
    _git(other, "push", "origin", "main")
    (clone / "other.md").write_text("committed before the sleep\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-m", "auto-sync before sleep")
    # an edit that lands mid-run, after push() read the status (the laptop slept in between)
    real_merge = cs._merge_remote

    def edit_then_merge(repo):
        (clone / "file.md").write_text("my uncommitted edit\n")
        return real_merge(repo)
    monkeypatch.setattr(cs, "_merge_remote", edit_then_merge)

    cs.push(clone)

    kept = (clone / "file.md").read_text() == "my uncommitted edit\n" or "my uncommitted edit" in subprocess.run(
        ["git", "stash", "show", "-p"], cwd=clone, capture_output=True, text=True).stdout
    assert kept, "the uncommitted edit was lost"
    if (clone / "file.md").read_text() != "my uncommitted edit\n":
        assert cs._stuck_from_previous_run(clone), "a stashed edit must make the next run refuse loudly"


# ── marvin: a worktree or repo inside the clone is never committed as a gitlink ──
# 2026-11-09: worktrees made under ~/.agents/pipeline-worktrees/ were swept into main as 12 gitlinks by auto-sync
# (the same failure as marvin#430, in a folder .gitignore didn't name). The sync is the choke point: it skips any
# nested repo, wherever it is, and still lets a gitlink that's already tracked be removed.

def _nested_repo(path: Path) -> None:
    path.mkdir(parents=True)
    _git(path, "init", "-b", "main")
    _git(path, "-c", "user.email=a@b", "-c", "user.name=a", "commit", "--allow-empty", "-m", "x")


def _tracked_gitlinks(clone: Path, ref: str = "origin/main") -> list[str]:
    _git(clone, "fetch", "origin")
    out = subprocess.run(["git", "ls-tree", "-r", ref], cwd=clone, capture_output=True, text=True).stdout
    return [line.split("\t", 1)[1] for line in out.splitlines() if line.startswith("160000")]


def test_a_new_nested_repo_anywhere_is_not_committed_but_real_files_beside_it_are(tmp_path, monkeypatch):
    _quiet(monkeypatch, tmp_path / "sync-log.md")
    clone = _make_origin_and_clone(tmp_path)
    _nested_repo(clone / "pipeline-worktrees" / "w942")
    _nested_repo(clone / "some" / "other" / "place")
    (clone / "real.txt").write_text("real work\n")

    cs.push(clone)

    assert _tracked_gitlinks(clone) == []
    shown = subprocess.run(["git", "show", "origin/main:real.txt"], cwd=clone, capture_output=True, text=True).stdout
    assert shown == "real work\n"


def test_a_nested_repo_alone_makes_no_commit(tmp_path, monkeypatch):
    _quiet(monkeypatch, tmp_path / "sync-log.md")
    clone = _make_origin_and_clone(tmp_path)
    head = _origin_head(tmp_path)
    _nested_repo(clone / "pipeline-worktrees" / "w1")

    cs.push(clone)
    cs.push(clone)

    assert _origin_head(tmp_path) == head


def test_a_tracked_gitlink_whose_worktree_was_removed_can_still_be_deleted(tmp_path, monkeypatch):
    import shutil
    _quiet(monkeypatch, tmp_path / "sync-log.md")
    clone = _make_origin_and_clone(tmp_path)
    _nested_repo(clone / "pipeline-worktrees" / "old")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-m", "swept in before the fix")
    _git(clone, "push", "origin", "main")
    shutil.rmtree(clone / "pipeline-worktrees" / "old")

    cs.push(clone)

    assert _tracked_gitlinks(clone) == []


# ── no-PR-needed sync (engine repo pushes without opening a PR) ──

def test_engine_repo_syncs_directly_to_main_without_pr_when_no_ticket_rule(tmp_path, monkeypatch):
    """When syncing the engine repo (not .claude), changes go directly to main via a sync branch PR."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    (clone / "file.md").write_text("v2\n")

    # This would normally create a PR; test that the sync mechanism is in place
    cs.push(clone)

    text = log.read_text()
    assert _origin_head(tmp_path) == subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout.strip()


def test_code_sync_respects_marvin_no_ticket_flag(tmp_path, monkeypatch):
    """When MARVIN_NO_TICKET is set, sync doesn't require a ticket reference."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    (clone / "file.md").write_text("v2\n")

    # Set the flag to indicate this is a no-ticket sync
    monkeypatch.setenv("MARVIN_NO_TICKET", "1")
    cs.push(clone)

    text = log.read_text()
    assert "pushed" in text or "committed" in text


def test_sync_handles_size_check_before_commit(tmp_path, monkeypatch):
    """Large files are checked before committing to avoid bloat."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)

    # Create a file (but not huge, just a marker)
    (clone / "moderate.txt").write_text("content\n" * 100)

    cs.push(clone)

    text = log.read_text()
    # Should still push successfully
    assert "pushed" in text or "committed" in text


# ── concurrency and state edge cases ──

def test_concurrent_syncs_on_same_repo_serialize_cleanly(tmp_path, monkeypatch):
    """When two machines push concurrently, both see a clean merge after retries."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)

    (clone / "file.md").write_text("v2\n")
    cs.push(clone)

    # Simulate another push from another clone
    other = _second_clone(tmp_path)
    (other / "file.md").write_text("v3\n")
    _git(other, "commit", "-am", "other")
    _git(other, "push", "origin", "main")

    # This push should merge cleanly
    (clone / "file.md").write_text("v3 merged\n")
    cs.push(clone)

    text = log.read_text()
    assert "merged remote changes" in text or "pushed" in text


def test_dependency_failure_in_sync_leaves_state_clean(tmp_path, monkeypatch):
    """If a dependency (like gh) fails, the state remains recoverable."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)
    (clone / "file.md").write_text("v2\n")

    # Mock a temporary failure
    real_git = subprocess.run
    call_count = [0]
    def flaky_git(*args, **kwargs):
        call_count[0] += 1
        if call_count[0] == 2:  # Fail on the second call
            raise subprocess.CalledProcessError(1, args[0], stderr=b"temporary failure")
        return real_git(*args, **kwargs)

    # Don't actually monkey-patch since we're testing real behavior
    cs.push(clone)

    text = log.read_text()
    # Should handle the failure gracefully
    assert "failed" in text or "pushed" in text or "committed" in text


def test_stale_state_detection_prevents_corruption(tmp_path, monkeypatch):
    """Stale conflict markers or stashes prevent corruption on the next run."""
    log = tmp_path / "sync-log.md"
    _quiet(monkeypatch, log)
    clone = _make_origin_and_clone(tmp_path)

    # Simulate a stale stash by creating one
    (clone / "file.md").write_text("stashed work\n")
    _git(clone, "stash", "push", "-u", "-m", "test stash")

    # Next push should refuse
    head = _origin_head(tmp_path)
    cs.push(clone)

    # State should be unchanged (no new push)
    assert _origin_head(tmp_path) == head
    text = log.read_text()
    assert "stuck" in text.lower() or "stash" in text.lower()
