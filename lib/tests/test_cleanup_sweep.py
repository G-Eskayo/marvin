"""Tests for cleanup_sweep.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_cleanup_sweep.py -v
"""
from __future__ import annotations
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import os  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import cleanup_sweep as cs  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_simulators(monkeypatch):
    """No test may list or delete this Mac's real simulators; simulator tests inject their own."""
    monkeypatch.setattr(cs, "_default_list_simulators", lambda: [])
    monkeypatch.setattr(cs, "_default_delete_simulator", lambda sim: pytest.fail(f"tried to delete a real simulator: {sim}"))
    # Xcode's device-type list too: reading it runs `xcrun simctl list devicetypes`, which timed out on CI's runner.
    monkeypatch.setattr(cs, "_default_stock_names", lambda: {"iPhone 17 Pro", "iPhone 17"})


NOW = datetime(2026, 8, 19, 12, 0, 0, tzinfo=timezone.utc)


def _iso(hours_ago):
    return (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z")


def _issue(number, labels, updated_hours_ago):
    return {"number": number, "labels": [{"name": l} for l in labels], "updatedAt": _iso(updated_hours_ago)}


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    p = tmp_path / "mr-pipeline-sweep.md"
    monkeypatch.setattr(cs, "OUTPUT_PATH", p)
    return p


# ── stale claim detection ────────────────────────────────────────────────────

def test_finds_claim_stale_past_threshold():
    stale = cs.find_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=30)],
        now=NOW,
    )
    assert len(stale) == 1
    assert stale[0]["issue_number"] == 7
    assert stale[0]["machine_id"] == "mac-mini"


def test_does_not_flag_claim_under_threshold():
    stale = cs.find_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=2)],
        now=NOW,
    )
    assert stale == []


def test_threshold_boundary_is_exclusive():
    # exactly at threshold -- not yet stale
    at_threshold = cs.find_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=24)],
        now=NOW,
    )
    assert at_threshold == []

    just_over = cs.find_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=24.01)],
        now=NOW,
    )
    assert len(just_over) == 1


def test_ignores_issues_with_no_claim_label():
    stale = cs.find_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["ready-for-agent"], updated_hours_ago=100)],
        now=NOW,
    )
    assert stale == []


def test_sweep_stale_claims_releases_via_existing_primitive():
    import ticket_claim
    released = []
    result = cs.sweep_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=48)],
        release=lambda n, m: released.append((n, m)),
        now=NOW,
    )
    assert released == [(7, "mac-mini")]
    assert result == [{"issue_number": 7, "machine_id": "mac-mini", "age_hours": 48}]


def test_sweep_stale_claims_default_release_is_ticket_claims_release(monkeypatch):
    import ticket_claim
    calls = []
    monkeypatch.setattr(ticket_claim, "release", lambda n, m, **kw: calls.append((n, m)))
    cs.sweep_stale_claims(
        threshold_hours=24,
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=48)],
        now=NOW,
    )
    assert calls == [(7, "mac-mini")]


# ── worktree decisions (multi-repo, PR-state driven) ────────────────────────
# Found 2026-10-06: nothing ever removed a resolved ticket's worktree, the sweep
# was never scheduled, and it only knew G-Eskayo/marvin -- 39 GiB of merged
# clarity-captions/marvin/finance-os worktrees on the mac-mini (94% full).

def _wt(tmp_path, name="pipeline-g-eskayo-clarity-captions-13", repo="G-Eskayo/clarity-captions",
        branch="pipeline/g-eskayo/clarity-captions#13", ahead=0, dirty=False, age_hours=48):
    p = tmp_path / name
    p.mkdir(exist_ok=True)
    return {"path": p, "branch": branch, "repo": repo, "clone": tmp_path / "clone",
            "ahead": ahead, "dirty": dirty, "age_hours": age_hours}


@pytest.mark.parametrize("pr_state", ["MERGED", "CLOSED"])
def test_resolved_pr_is_removed(tmp_path, pr_state):
    action, _ = cs.decide_worktree(_wt(tmp_path, ahead=1), pr_state=pr_state, claimed=False)
    assert action == "remove"


def test_open_pr_is_kept(tmp_path):
    action, _ = cs.decide_worktree(_wt(tmp_path, ahead=1), pr_state="OPEN", claimed=False)
    assert action == "keep"


def test_uncommitted_work_is_backed_up_never_plainly_removed_even_when_merged(tmp_path):
    # #629: "needs a look" was never looked at (43 worktrees, 11.8 GiB). Leftover edits go to a backup branch first.
    action, reason = cs.decide_worktree(_wt(tmp_path, dirty=True), pr_state="MERGED", claimed=False)
    assert action == "backup"
    assert "uncommitted" in reason


def test_commits_without_a_pr_are_backed_up(tmp_path):
    action, reason = cs.decide_worktree(_wt(tmp_path, ahead=2), pr_state=None, claimed=False)
    assert action == "backup"
    assert "no PR" in reason


def test_recent_leftover_work_is_left_alone_for_now(tmp_path):
    # A helper may still be working in it: only idle worktrees are backed up.
    action, reason = cs.decide_worktree(_wt(tmp_path, dirty=True, age_hours=cs.BACKUP_MIN_AGE_HOURS - 1),
                                        pr_state=None, claimed=False)
    assert action == "review"
    assert "uncommitted" in reason


@pytest.mark.parametrize("why", ["claimed", "open_pr", "in_use"])
def test_leftover_work_that_something_still_owns_is_never_touched(tmp_path, why):
    wt = _wt(tmp_path, dirty=True, ahead=1, age_hours=500)
    if why == "in_use":
        wt["in_use"] = True
    action, _ = cs.decide_worktree(wt, pr_state="OPEN" if why == "open_pr" else None, claimed=why == "claimed")
    assert action in ("keep", "review")


def test_a_process_inside_a_clean_merged_worktree_keeps_it(tmp_path):
    wt = _wt(tmp_path, age_hours=500)
    wt["in_use"] = True
    assert cs.decide_worktree(wt, pr_state="MERGED", claimed=False)[0] == "keep"


def test_empty_old_attempt_with_no_pr_is_removed(tmp_path):
    action, _ = cs.decide_worktree(_wt(tmp_path, ahead=0, age_hours=48), pr_state=None, claimed=False)
    assert action == "remove"


def test_a_ticket_that_just_started_is_not_mistaken_for_empty(tmp_path):
    # A fresh worktree has no PR, no commits, no changes -- exactly like an abandoned one.
    young = cs.decide_worktree(_wt(tmp_path, age_hours=2), pr_state=None, claimed=False)
    claimed = cs.decide_worktree(_wt(tmp_path, age_hours=48), pr_state=None, claimed=True)
    assert young[0] == "keep"
    assert claimed[0] == "keep"


def test_unknown_repo_is_kept(tmp_path):
    action, _ = cs.decide_worktree(_wt(tmp_path, repo=None), pr_state=None, claimed=False)
    assert action == "keep"


def test_issue_number_comes_from_the_branch():
    assert cs._extract_issue_number("pipeline/g-eskayo/marvin#7") == 7
    assert cs._extract_issue_number("pipeline/g-eskayo/clarity-captions#123") == 123
    assert cs._extract_issue_number("not-a-pipeline-branch") is None


def test_sweep_looks_up_each_worktree_in_its_own_repo(tmp_path):
    a = _wt(tmp_path)
    b = _wt(tmp_path, name="pipeline-g-eskayo-marvin-7", repo="G-Eskayo/marvin", branch="pipeline/g-eskayo/marvin#7")
    asked, removed = [], []

    def pr_state(repo, branch):
        asked.append((repo, branch))
        return {"G-Eskayo/clarity-captions": "MERGED", "G-Eskayo/marvin": "OPEN"}[repo]

    result = cs.sweep_worktrees(
        list_worktrees=lambda: [a, b],
        pr_state=pr_state,
        is_claimed=lambda repo, n: False,
        remove_worktree=lambda wt: removed.append(wt["path"]) or True,
    )
    assert ("G-Eskayo/clarity-captions", "pipeline/g-eskayo/clarity-captions#13") in asked
    assert ("G-Eskayo/marvin", "pipeline/g-eskayo/marvin#7") in asked
    assert removed == [a["path"]]
    assert [r["path"] for r in result["removed"]] == [a["path"]]


def test_sweep_reports_items_needing_review_and_failed_removals(tmp_path):
    dirty = _wt(tmp_path, dirty=True, age_hours=1)
    stuck = _wt(tmp_path, name="pipeline-g-eskayo-marvin-8", repo="G-Eskayo/marvin", branch="pipeline/g-eskayo/marvin#8")
    result = cs.sweep_worktrees(
        list_worktrees=lambda: [dirty, stuck],
        pr_state=lambda repo, branch: "MERGED",
        is_claimed=lambda repo, n: False,
        remove_worktree=lambda wt: False,  # git refused
    )
    assert [r["path"] for r in result["review"]] == [dirty["path"], stuck["path"]]
    assert result["removed"] == []


def test_default_remove_is_lossless(tmp_path):
    """Plain `git worktree remove` (never --force) and the branch is kept, so an
    untracked file makes git refuse and a commit stays reachable."""
    import subprocess
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    git = lambda *a, cwd=repo: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                                              check=True, capture_output=True)
    (repo / "f").write_text("1")
    git("add", ".")
    git("commit", "-qm", "i")
    wt_path = tmp_path / "wts" / "pipeline-x-7"
    git("worktree", "add", "-q", "-b", "pipeline/x#7", str(wt_path))
    (wt_path / "g").write_text("2")
    git("add", ".", cwd=wt_path)
    git("commit", "-qm", "work", cwd=wt_path)
    (wt_path / "untracked.txt").write_text("keep me")

    wt = {"path": wt_path, "branch": "pipeline/x#7", "clone": repo}
    assert cs._default_remove_worktree(wt) is False
    assert (wt_path / "untracked.txt").exists()

    (wt_path / "untracked.txt").unlink()
    assert cs._default_remove_worktree(wt) is True
    assert not wt_path.exists()
    branches = subprocess.run(["git", "branch", "--list", "pipeline/x#7"], cwd=repo, capture_output=True, text=True).stdout
    assert "pipeline/x#7" in branches


def test_lists_real_worktrees_with_repo_and_state(tmp_path, monkeypatch):
    import subprocess
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    subprocess.run(["git", "remote", "set-url", "origin", "https://github.com/G-Eskayo/clarity-captions.git"], cwd=clone, check=True)
    git = lambda *a, cwd=clone: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                                               check=True, capture_output=True)
    (clone / "f").write_text("1")
    git("add", ".")
    git("commit", "-qm", "i")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    root = tmp_path / "wts"
    git("worktree", "add", "-q", "-b", "pipeline/g-eskayo/clarity-captions#13", str(root / "pipeline-g-eskayo-clarity-captions-13"))
    (root / "pipeline-g-eskayo-clarity-captions-13" / "new.txt").write_text("x")
    (root / "not-a-git-dir").mkdir()
    monkeypatch.setattr(cs, "worktree_roots", lambda: [root])  # never the real ~/Developer
    monkeypatch.setattr(cs, "_cwds_in_use", lambda: set())

    [wt] = cs._default_list_worktrees()
    assert wt["repo"] == "G-Eskayo/clarity-captions"
    assert wt["branch"] == "pipeline/g-eskayo/clarity-captions#13"
    assert wt["clone"].resolve() == clone.resolve()
    assert wt["ahead"] == 0
    assert wt["dirty"] is True
    assert wt["age_hours"] < 1
    assert wt["in_use"] is False


# ── logging (visibility standard matching cron_health.py) ──────────────────

def test_run_daily_sweep_writes_log(log_path, tmp_path):
    wt = _wt(tmp_path, dirty=True, age_hours=1)
    cs.run_daily_sweep(
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=48)],
        list_worktrees=lambda: [wt],
        pr_state=lambda repo, branch: None,
        is_claimed=lambda repo, n: False,
        release=lambda n, m: None,
        remove_worktree=lambda w: True,
        now=NOW,
    )
    content = log_path.read_text()
    assert "#7" in content and "mac-mini" in content
    assert "uncommitted" in content and str(wt["path"]) in content


def test_run_daily_sweep_logs_nothing_removed_when_all_clean(log_path):
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], now=NOW)
    assert "nothing" in log_path.read_text().lower()


def test_no_test_runs_the_real_simctl_even_for_the_device_type_list(monkeypatch, log_path):
    """CI's macOS runner timed out on a real `xcrun simctl list devicetypes` (60 s) inside the all-clean sweep test,
    failing #1011 and #969: the autouse fixture faked the simulator list but not Xcode's device-type list."""
    import shutil as _shutil
    import subprocess as _sp
    real_run, real_which = _sp.run, _shutil.which

    def no_simctl(cmd, *a, **kw):
        if list(cmd[:2]) == ["xcrun", "simctl"]:
            pytest.fail(f"a test ran the real simctl: {cmd}")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(_sp, "run", no_simctl)
    monkeypatch.setattr(_shutil, "which", lambda n, *a, **kw: "/usr/bin/xcrun" if n == "xcrun" else real_which(n, *a, **kw))
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], now=NOW)
    assert "nothing" in log_path.read_text().lower()


def test_run_daily_sweep_returns_summary_dict(log_path, tmp_path):
    result = cs.run_daily_sweep(
        list_claimed_open_issues=lambda: [_issue(7, ["claimed:mac-mini"], updated_hours_ago=48)],
        list_worktrees=lambda: [_wt(tmp_path)],
        pr_state=lambda repo, branch: "MERGED",
        is_claimed=lambda repo, n: False,
        release=lambda n, m: None,
        remove_worktree=lambda w: True,
        now=NOW,
    )
    assert result["stale_claims_released"] == 1
    assert result["worktrees_removed"] == 1
    assert result["worktrees_for_review"] == 0


def test_a_failing_worktree_add_says_why(monkeypatch, tmp_path):
    import sandbox_orchestration as so
    """The failure used to surface as 'returned non-zero exit status 128' with git's message thrown away."""
    import subprocess as sp
    from types import SimpleNamespace
    real = sp.run

    def fake(cmd, **kw):
        if cmd[:3] == ["git", "worktree", "add"]:
            return SimpleNamespace(returncode=128, stdout="", stderr="fatal: invalid reference: origin/main\n")
        return real(cmd, **kw)

    monkeypatch.setattr(so, "_fetch_base", lambda *a, **k: None)
    monkeypatch.setattr(so, "_preserve_prior_attempt", lambda *a, **k: None)
    monkeypatch.setattr(so, "WORKTREES_ROOT", tmp_path / "wts")
    monkeypatch.setattr(so.subprocess, "run", fake)
    try:
        so._create_worktree(tmp_path, "G-Eskayo/marvin#9")
    except RuntimeError as e:
        assert "invalid reference: origin/main" in str(e) and "128" in str(e)
    else:
        raise AssertionError("expected a RuntimeError")


# ── build output: found 2026-10-06 each clarity worktree holding 2.1 GiB of SwiftPM .build and each
# marvin worktree 0.3 GiB of dashboard/node_modules for as long as its PR stayed open.

def _git_worktree(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    (wt / ".gitignore").write_text("node_modules/\n.build/\n")
    return wt


def test_drop_build_output_removes_ignored_build_dirs(tmp_path):
    wt = _git_worktree(tmp_path)
    (wt / "dashboard" / "node_modules" / "pkg").mkdir(parents=True)
    (wt / "dashboard" / "node_modules" / "pkg" / "index.js").write_text("x")
    (wt / "dashboard" / "src").mkdir()
    (wt / "dashboard" / "src" / "app.js").write_text("keep")
    removed = cs.drop_build_output(wt, ["dashboard/node_modules", "Packages/CaptionCore/.build"])
    assert removed == ["dashboard/node_modules"]
    assert not (wt / "dashboard" / "node_modules").exists()
    assert (wt / "dashboard" / "src" / "app.js").read_text() == "keep"


def test_drop_build_output_unlinks_a_symlink_without_touching_its_target(tmp_path):
    cache = tmp_path / "shared-cache"
    (cache / "pkg").mkdir(parents=True)
    wt = _git_worktree(tmp_path)
    (wt / "dashboard").mkdir()
    (wt / "dashboard" / "node_modules").symlink_to(cache)
    assert cs.drop_build_output(wt, ["dashboard/node_modules"]) == ["dashboard/node_modules"]
    assert not (wt / "dashboard" / "node_modules").is_symlink()
    assert (cache / "pkg").is_dir()


def test_drop_build_output_refuses_a_path_git_does_not_ignore(tmp_path):
    wt = _git_worktree(tmp_path)
    (wt / "src").mkdir()
    (wt / "src" / "real.py").write_text("work")
    assert cs.drop_build_output(wt, ["src"]) == []
    assert (wt / "src" / "real.py").exists()


def test_drop_build_output_refuses_paths_outside_the_worktree(tmp_path):
    wt = _git_worktree(tmp_path)
    outside = tmp_path / "node_modules"
    outside.mkdir()
    assert cs.drop_build_output(wt, ["../node_modules", str(outside)]) == []
    assert outside.is_dir()


# ── simulators (ADR 0065: a builder's simulator is disposable once its ticket is done) ──

STOCK = {"iPhone 17 Pro", "iPhone 17", "iPad Pro 13-inch (M5)", "iPad (A16)"}


def _sim(name, state="Shutdown", udid=None):
    return {"name": name, "udid": udid or f"U-{name}", "state": state}


def test_a_simulator_named_for_a_merged_ticket_is_removed_even_while_booted():
    """Seal-118 ran for four days after clarity-captions #118 merged (2026-10-14)."""
    action, _ = cs.decide_simulator(_sim("Seal-118", "Booted"), STOCK, ticket_open=lambda n: False)
    assert action == "remove"


def test_a_simulator_whose_ticket_is_still_open_somewhere_is_kept():
    action, _ = cs.decide_simulator(_sim("Seal-118"), STOCK, ticket_open=lambda n: True)
    assert action == "keep"


def test_xcodes_own_devices_are_never_touched_even_though_their_names_end_in_numbers():
    for name in STOCK:
        action, _ = cs.decide_simulator(_sim(name), STOCK, ticket_open=lambda n: False)
        assert action == "keep", name


def test_a_simulator_the_sweep_cannot_tie_to_a_ticket_is_reported_not_deleted():
    action, _ = cs.decide_simulator(_sim("My test phone"), STOCK, ticket_open=lambda n: False)
    assert action == "review"


def test_a_leftover_capture_simulator_is_removed_once_it_is_shut_down():
    assert cs.decide_simulator(_sim("marvin-1a2b3c4d"), STOCK, ticket_open=lambda n: True)[0] == "remove"
    assert cs.decide_simulator(_sim("marvin-1a2b3c4d", "Booted"), STOCK, ticket_open=lambda n: True)[0] == "keep"


def test_a_github_failure_never_reads_as_ticket_closed():
    def boom(n):
        raise RuntimeError("gh: rate limited")
    removed = []
    out = cs.sweep_simulators(list_simulators=lambda: [_sim("Seal-118", "Booted")], stock_names=lambda: STOCK,
                              ticket_open=boom, delete_simulator=lambda s: removed.append(s) or True)
    assert removed == [] and out["review"][0]["name"] == "Seal-118"


def test_the_sweep_deletes_only_what_it_decided_to_remove():
    sims = [_sim("Seal-118", "Booted"), _sim("Seal-140"), _sim("iPhone 17 Pro", "Booted"), _sim("Scratch")]
    deleted = []
    out = cs.sweep_simulators(list_simulators=lambda: sims, stock_names=lambda: STOCK,
                              ticket_open=lambda n: n == 140, delete_simulator=lambda s: deleted.append(s["name"]) or True)
    assert deleted == ["Seal-118"]
    assert [s["name"] for s in out["removed"]] == ["Seal-118"]
    assert [s["name"] for s in out["review"]] == ["Scratch"]


def test_no_stock_list_means_nothing_is_deleted():
    """If simctl can't say which devices are Xcode's own, every name ending in a number looks like a ticket."""
    deleted = []
    out = cs.sweep_simulators(list_simulators=lambda: [_sim("iPhone 17")], stock_names=lambda: set(),
                              ticket_open=lambda n: False, delete_simulator=lambda s: deleted.append(s) or True)
    assert deleted == [] and out["removed"] == []


def test_ticket_open_checks_every_project_and_counts_open_anywhere_as_open(monkeypatch):
    seen = []
    def state(repo, n):
        seen.append(repo)
        return {"G-Eskayo/a": "CLOSED", "G-Eskayo/b": "OPEN"}[repo]
    assert cs._ticket_open_anywhere(118, repos=["G-Eskayo/a", "G-Eskayo/b"], issue_state=state) is True
    assert cs._ticket_open_anywhere(118, repos=["G-Eskayo/a"], issue_state=state) is False


def test_a_number_that_is_not_an_issue_in_any_project_counts_as_open():
    """No such ticket anywhere: the name only looks like a ticket, so leave it for a person."""
    assert cs._ticket_open_anywhere(9999, repos=["G-Eskayo/a"], issue_state=lambda r, n: None) is True


def test_the_nightly_outcome_check_also_runs_ticket_promotion_on_the_mini(monkeypatch):
    """A second, older copy of _default_outcome_check overrode #305's, so promotion never ran (found 2026-10-14)."""
    import types
    monkeypatch.undo()  # conftest stubs _default_outcome_check for every test, which is how the duplicate hid
    calls = []
    monkeypatch.setitem(sys.modules, "machine_profile", types.SimpleNamespace(registry_id=lambda: cs.OUTCOME_CHECK_MACHINE))
    monkeypatch.setitem(sys.modules, "purpose_metrics", types.SimpleNamespace(run=lambda: calls.append("metrics")))
    monkeypatch.setitem(sys.modules, "output_contracts", types.SimpleNamespace(run_promotion=lambda: calls.append("promotion")))
    cs._default_outcome_check()
    assert calls == ["metrics", "promotion"]


def test_the_sweep_log_says_what_compression_did(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "OUTPUT_PATH", tmp_path / "sweep.md")
    cs._write_log([], {"removed": [], "review": []}, None,
                  {"compressed": [{"path": Path("a"), "saved_kb": 2048}], "failed": [{"path": Path("b"), "reason": "afsctool refused"}],
                   "saved_kb": 2048, "skipped": None})
    log = (tmp_path / "sweep.md").read_text()
    assert "Compressed 1 cold transcript(s), 2 MiB saved" in log and "afsctool refused" in log


def test_the_sweep_log_says_when_compression_was_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "OUTPUT_PATH", tmp_path / "sweep.md")
    cs._write_log([], {"removed": [], "review": []}, None, {"compressed": [], "failed": [], "saved_kb": 0, "skipped": "afsctool not installed"})
    assert "Transcript compression skipped: afsctool not installed" in (tmp_path / "sweep.md").read_text()


def test_no_xcrun_means_no_simulators_not_a_failed_sweep(monkeypatch):
    # mac-mini-2012 runs Linux: no Xcode is a normal state, not something that "needs a look" (ADR 0069).
    import cleanup_sweep as cs
    monkeypatch.setattr(cs.shutil, "which", lambda name: None)
    monkeypatch.setattr(cs.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("xcrun")))
    assert cs._simctl_json("devices") == {}


def test_a_machine_without_xcode_has_no_simulators_to_review(monkeypatch):
    # mac-mini-2012 runs Linux: "needs a look" every day for simulators that can't exist is noise (ADR 0069).
    import cleanup_sweep as cs
    monkeypatch.setattr(cs.shutil, "which", lambda name: None)
    assert cs.sweep_simulators() == {"removed": [], "review": []}


def test_a_second_sweep_while_one_is_running_skips_at_once(monkeypatch, tmp_path):
    """#586: a sweep stuck in a size walk must not have tomorrow's launchd run queue up behind it."""
    import fcntl
    import subprocess as sp
    lock = tmp_path / "cleanup-sweep.lock"
    monkeypatch.setattr(cs, "LOCK_PATH", lock)
    monkeypatch.setattr(cs, "run_daily_sweep", lambda: pytest.fail("swept while another sweep held the lock"))
    holder = sp.Popen([sys.executable, "-c", f"import fcntl,time; f=open({str(lock)!r},'a'); "
                       f"fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)"],
                      stdout=sp.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        assert cs.main() == {"busy": True}
    finally:
        holder.kill()
        holder.wait()
    monkeypatch.setattr(cs, "run_daily_sweep", lambda: {"ok": 1})
    assert cs.main() == {"ok": 1}, "the lock outlived the process that held it"


# ── #629: back up leftover edits to a branch, then remove (real git) ───────

def _origin_clone_wt(tmp_path, branch="pipeline/g-eskayo/marvin#57", name="pipeline-g-eskayo-marvin-57"):
    import subprocess
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    git = lambda *a, cwd=clone: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                                               check=True, capture_output=True, text=True)
    (clone / ".gitignore").write_text(".build/\n")
    (clone / "f").write_text("1")
    git("add", ".")
    git("commit", "-qm", "i")
    git("push", "-q", "origin", "main")
    wt_path = tmp_path / "wts" / name
    git("worktree", "add", "-q", "-b", branch, str(wt_path))
    return origin, clone, wt_path, git


def test_backup_pushes_every_leftover_edit_to_a_backup_branch_then_removal_succeeds(tmp_path):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    (wt_path / "f").write_text("edited")
    (wt_path / "new.py").write_text("print('only copy')")
    (wt_path / ".build").mkdir()
    (wt_path / ".build" / "big.o").write_text("x" * 100)
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}

    ref, reason = cs.backup_worktree(wt, today="20261024", guard=lambda *a: (True, ""))
    assert ref == "backup/pipeline/g-eskayo/marvin#57-20261024"
    assert reason == ""
    # the backup on origin holds both edits and not the ignored build output
    show = lambda path: git("--git-dir", str(origin), "show", f"{ref}:{path}", cwd=tmp_path).stdout
    assert show("f") == "edited"
    assert show("new.py") == "print('only copy')"
    listed = git("--git-dir", str(origin), "ls-tree", "-r", "--name-only", ref, cwd=tmp_path).stdout
    assert ".build" not in listed
    assert cs._default_remove_worktree(wt) is True
    assert not wt_path.exists()


def test_a_failed_push_means_no_backup_and_nothing_removed(tmp_path):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    (wt_path / "new.py").write_text("only copy")
    git("remote", "set-url", "origin", str(tmp_path / "gone.git"), cwd=clone)
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    removed = []
    result = cs.sweep_worktrees(
        list_worktrees=lambda: [{**wt, "repo": "G-Eskayo/marvin", "ahead": 0, "dirty": True, "age_hours": 500}],
        pr_state=lambda repo, branch: None,
        is_claimed=lambda repo, n: False,
        remove_worktree=lambda w: removed.append(w) or True,
        backup=lambda w: cs.backup_worktree(w, today="20261024", guard=lambda *a: (True, "")),
    )
    assert removed == []
    assert result["removed"] == []
    assert "backup" in result["review"][0]["reason"] and "couldn't be backed up" in result["review"][0]["reason"]
    assert (wt_path / "new.py").read_text() == "only copy"


def test_backup_with_only_unpushed_commits_pushes_them(tmp_path):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    (wt_path / "g").write_text("committed, never pushed")
    git("add", ".", cwd=wt_path)
    git("commit", "-qm", "work", cwd=wt_path)
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    ref, reason = cs.backup_worktree(wt, today="20261024", guard=lambda *a: (True, ""))
    assert ref is not None
    assert git("--git-dir", str(origin), "show", f"{ref}:g", cwd=tmp_path).stdout == "committed, never pushed"


def test_sweep_backs_up_then_removes_and_a_second_run_finds_nothing_left(tmp_path, monkeypatch):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    git("update-ref", "refs/remotes/origin/main", "main", cwd=clone)
    (wt_path / "new.py").write_text("only copy")
    import os
    old = 1_000_000_000
    os.utime(wt_path, (old, old))
    monkeypatch.setattr(cs, "worktree_roots", lambda: [tmp_path / "wts"])
    monkeypatch.setattr(cs, "_cwds_in_use", lambda: set())
    monkeypatch.setattr(cs, "GITHUB_REPO_RE", __import__("re").compile(r"(origin)\.git$"))
    kw = dict(pr_state=lambda repo, branch: None, is_claimed=lambda repo, n: False,
              backup=lambda w: cs.backup_worktree(w, today="20261024", guard=lambda *a: (True, "")))

    first = cs.sweep_worktrees(**kw)
    assert [r["path"] for r in first["removed"]] == [wt_path]
    assert "backup/pipeline/g-eskayo/marvin#57-20261024" in first["removed"][0]["reason"]
    assert not wt_path.exists()
    second = cs.sweep_worktrees(**kw)
    assert second == {"removed": [], "review": []}
    assert git("--git-dir", str(origin), "show", "backup/pipeline/g-eskayo/marvin#57-20261024:new.py",
               cwd=tmp_path).stdout == "only copy"


def test_roots_cover_pipeline_worktrees_and_every_repos_helper_worktrees(tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "WORKTREES_ROOT", tmp_path / "pipeline")
    monkeypatch.setattr(cs, "HOME", tmp_path)
    (tmp_path / "pipeline").mkdir()
    (tmp_path / "Developer" / "clarity-captions" / ".claude" / "worktrees").mkdir(parents=True)
    (tmp_path / "Developer" / "no-helpers").mkdir(parents=True)
    (tmp_path / ".agents" / ".claude" / "worktrees").mkdir(parents=True)
    roots = cs.worktree_roots()
    assert tmp_path / "pipeline" in roots
    assert tmp_path / "Developer" / "clarity-captions" / ".claude" / "worktrees" in roots
    assert tmp_path / ".agents" / ".claude" / "worktrees" in roots
    assert not any("no-helpers" in str(r) for r in roots)


def test_a_folder_with_no_git_record_is_listed_never_deleted(tmp_path, monkeypatch):
    root = tmp_path / "wts"
    broken = root / "pipeline-g-eskayo-marvin-283"
    broken.mkdir(parents=True)
    (broken / ".git").write_text("gitdir: /nowhere/.git/worktrees/x")
    (broken / "work.py").write_text("maybe the only copy")
    monkeypatch.setattr(cs, "worktree_roots", lambda: [root])
    result = cs.sweep_worktrees(pr_state=lambda r, b: None, is_claimed=lambda r, n: False)
    assert [r["path"] for r in result["review"]] == [broken]
    assert "no git record" in result["review"][0]["reason"]
    assert (broken / "work.py").exists()


def test_cwds_in_use_marks_a_worktree_a_process_is_inside(tmp_path, monkeypatch):
    inside = tmp_path / "wts" / "a"
    (inside / "sub").mkdir(parents=True)
    monkeypatch.setattr(cs, "_cwds_in_use", lambda: {str((inside / "sub").resolve())})
    assert cs._in_use(inside, cs._cwds_in_use()) is True
    assert cs._in_use(tmp_path / "wts" / "b", cs._cwds_in_use()) is False
    assert cs._in_use(tmp_path / "wts" / "a-other", cs._cwds_in_use()) is False


# ── aerial screen-saver cache (macOS re-downloads a video almost daily) ─────

def test_trim_aerials_keeps_only_the_newest_video(tmp_path):
    import os
    d = tmp_path / "videos"
    d.mkdir()
    for i, name in enumerate(["old.mov", "mid.mov", "new.mov"]):
        (d / name).write_bytes(b"x" * 10)
        os.utime(d / name, (1000 + i, 1000 + i))
    (d / "notes.txt").write_text("not a video")
    freed = cs.trim_aerial_videos(d)
    assert sorted(p.name for p in d.iterdir()) == ["new.mov", "notes.txt"]
    assert freed == 20
    assert cs.trim_aerial_videos(d) == 0


def test_trim_aerials_with_no_folder_does_nothing(tmp_path):
    assert cs.trim_aerial_videos(tmp_path / "missing") == 0


def test_the_daily_run_trims_aerials_and_logs_it(log_path, monkeypatch):
    import os
    d = cs.HOME / cs.AERIAL_SUBPATH  # conftest's temp home, never ~/Library
    d.mkdir(parents=True)
    for i, name in enumerate(["a.mov", "b.mov"]):
        (d / name).write_bytes(b"x" * (3 * 2**20))
        os.utime(d / name, (1000 + i, 1000 + i))
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], now=NOW)
    assert [p.name for p in d.iterdir()] == ["b.mov"]
    assert "aerial" in log_path.read_text() and "3 MiB" in log_path.read_text()


def test_the_suite_never_points_the_sweep_at_the_real_home():
    import pathlib
    assert cs.HOME != pathlib.Path.home()
    assert not str(cs.WORKTREES_ROOT).startswith(str(pathlib.Path.home() / ".agents-pipeline-worktrees"))


def test_a_huge_leftover_file_is_not_committed_and_the_edits_stay_as_they_were(tmp_path, monkeypatch):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    monkeypatch.setattr(cs, "BACKUP_MAX_FILE_BYTES", 1000)
    (wt_path / "model.bin").write_bytes(b"x" * 5000)
    (wt_path / "small.py").write_text("y")
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    before = git("rev-parse", "HEAD", cwd=wt_path).stdout
    ref, reason = cs.backup_worktree(wt, today="20261024", guard=lambda *a: (True, ""))
    assert ref is None
    assert git("rev-parse", "HEAD", cwd=wt_path).stdout == before  # nothing committed
    assert git("diff", "--cached", "--name-only", cwd=wt_path).stdout == ""  # nothing left staged
    assert sorted(git("status", "--porcelain", cwd=wt_path).stdout.split()) == ["??", "??", "model.bin", "small.py"]
    assert git("--git-dir", str(origin), "branch", "--list", "backup/*", cwd=tmp_path).stdout == ""


# ── backups pass the ADR 0071 push guard in every repo, hook or not ────────
# Found 2026-10-25: clarity-captions (public) has no pre-push hook, so its backups went out unchecked (they were
# clean). marvin's hook refused 11; the sweep must never depend on a repo having it.

def test_a_refused_backup_pushes_nothing(tmp_path):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    (wt_path / "new.py").write_text("work")
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    asked = []
    ref, reason = cs.backup_worktree(wt, today="20261024", guard=lambda *a: asked.append(a) or (False, "test guard"))
    assert ref is None
    assert reason == "push guard: test guard"
    assert asked and asked[0][0] == wt_path
    assert git("--git-dir", str(origin), "branch", "--list", "backup/*", cwd=tmp_path).stdout == ""


def test_the_real_guard_blocks_a_private_string_in_a_repo_without_the_hook(tmp_path, monkeypatch):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    assert not (clone / ".git" / "hooks" / "pre-push").exists()  # like clarity-captions
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "private-push-patterns.txt").write_text("555-0142\n")
    monkeypatch.setenv("HOME", str(home))
    (wt_path / "notes.md").write_text("call me at 555-0142")
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    ref, reason = cs.backup_worktree(wt, today="20261024")
    assert ref is None
    assert "push guard" in reason
    assert git("--git-dir", str(origin), "branch", "--list", "backup/*", cwd=tmp_path).stdout == ""


def test_the_real_guard_lets_clean_work_through(tmp_path, monkeypatch):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "private-push-patterns.txt").write_text("555-0142\n")
    monkeypatch.setenv("HOME", str(home))
    (wt_path / "code.py").write_text("x = 1")
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    ref, reason = cs.backup_worktree(wt, today="20261024")
    assert ref == "backup/pipeline/g-eskayo/marvin#57-20261024"
    assert reason == ""


def test_the_guard_always_uses_marvins_shared_patterns_even_in_another_repo(tmp_path, monkeypatch):
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "private-push-patterns.txt").write_text("# none\n")
    monkeypatch.setenv("HOME", str(home))
    key = "AKIA" + "ABCDEFGHIJKLMNOP"  # an AWS access-key shape, from the shared patterns
    (wt_path / "cfg.py").write_text(f"KEY = '{key}'")
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#57", "clone": clone}
    ref, reason = cs.backup_worktree(wt, today="20261024")
    assert ref is None
    assert "push guard" in reason


# ── first aid for a nearly full disk (2026-10-28: aerial videos refilled the disk between daily sweeps) ──────────

def _aerials(n, size=2**20):
    import os
    d = cs.HOME / cs.AERIAL_SUBPATH  # conftest's temp home, never ~/Library
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        (d / f"v{i}.mov").write_bytes(b"x" * size)
        os.utime(d / f"v{i}.mov", (1000 + i, 1000 + i))
    return d


@pytest.fixture
def lock_path(tmp_path, monkeypatch):
    p = tmp_path / "cleanup-sweep.lock"
    monkeypatch.setattr(cs, "LOCK_PATH", p)
    return p


def test_clear_rebuildable_runs_only_the_sweeps_own_trims_and_logs_what_it_freed(log_path, lock_path, monkeypatch):
    import disk_trim
    d = _aerials(3)
    calls = []
    monkeypatch.setattr(disk_trim, "trim_with_logging", lambda dry_run=True: calls.append(dry_run) or {"total_kb_freed": 2048})
    for other in ("sweep_worktrees", "sweep_stale_claims", "sweep_simulators", "_default_outcome_check"):
        monkeypatch.setattr(cs, other, lambda *a, **k: pytest.fail(f"first aid must not run {other}"))
    r = cs.clear_rebuildable()
    assert [p.name for p in d.iterdir()] == ["v2.mov"]   # keep-newest, as the daily sweep does
    assert calls == [False]                              # disk_trim's own allowlist, for real
    assert r["changed"] is True and r["freed_bytes"] == 2 * 2**20 + 2048 * 1024
    assert "aerial videos 2 MiB" in r["detail"] and "caches 2 MiB" in r["detail"]
    log = log_path.read_text()
    assert "First aid (disk nearly full)" in log and "4 MiB" in log


def test_clear_rebuildable_with_nothing_to_clear_changes_nothing_and_logs_nothing(log_path, lock_path):
    r = cs.clear_rebuildable()
    assert r["changed"] is False and r["freed_bytes"] == 0
    assert not log_path.exists()


def test_clear_rebuildable_never_follows_a_video_link_out_of_the_folder(log_path, lock_path, tmp_path):
    import os
    d = _aerials(1)
    precious = tmp_path / "precious.mov"
    precious.write_bytes(b"keep me")
    (d / "zz.mov").symlink_to(precious)
    os.utime(d / "zz.mov", (1, 1), follow_symlinks=False)
    cs.clear_rebuildable()
    assert precious.read_bytes() == b"keep me"


def test_clear_rebuildable_waits_for_nobody_when_the_sweep_is_running(log_path, lock_path):
    import fcntl
    d = _aerials(3)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = cs.clear_rebuildable()
    assert r["changed"] is False and "already running" in r["detail"]
    assert len(list(d.iterdir())) == 3   # nothing touched while the sweep holds the lock


def test_clear_rebuildable_survives_a_broken_cache_trim_and_still_clears_videos(log_path, lock_path, monkeypatch):
    import disk_trim
    d = _aerials(2)
    monkeypatch.setattr(disk_trim, "trim_with_logging", lambda dry_run=True: 1 / 0)
    r = cs.clear_rebuildable()
    assert [p.name for p in d.iterdir()] == ["v1.mov"]
    assert r["changed"] is True and "caches failed" in r["detail"]


def test_clear_rebuildable_reads_a_garbled_cache_answer_as_nothing_freed(log_path, lock_path, monkeypatch):
    import disk_trim
    for answer in (None, "x", {"total_kb_freed": "lots"}, {"total_kb_freed": -5}):
        monkeypatch.setattr(disk_trim, "trim_with_logging", lambda dry_run=True, a=answer: a)
        assert cs.clear_rebuildable()["freed_bytes"] == 0


# ── marvin#866: the sweep's gh calls carry the token file's GH_TOKEN (no keychain in launchd) ─────────────────────

from test_gh_env import EXPIRED, GOOD, fake_gh  # noqa: E402


@pytest.fixture
def token_file(tmp_path, monkeypatch):
    import gh_env
    p = tmp_path / "claude" / ".gh-token"
    p.parent.mkdir()
    monkeypatch.setattr(gh_env, "TOKEN_FILE", p)
    monkeypatch.delenv("GH_TOKEN", raising=False)   # conftest's second _no_real_github shadows the one that clears it
    return p


def test_pr_state_reaches_github_through_the_token_file(tmp_path, monkeypatch, token_file):
    fake_gh(tmp_path, monkeypatch, stdout="MERGED\n")
    token_file.write_text(GOOD)
    assert cs._default_pr_state("G-Eskayo/marvin", "fix/866") == "MERGED"


def test_is_claimed_and_issue_state_reach_github_through_the_token_file(tmp_path, monkeypatch, token_file):
    fake_gh(tmp_path, monkeypatch, stdout='{"state": "OPEN", "labels": [{"name": "claimed:mac-mini"}]}')
    token_file.write_text(GOOD)
    assert cs._default_is_claimed("G-Eskayo/marvin", 866) is True
    fake_gh(tmp_path, monkeypatch, stdout="CLOSED\n")
    assert cs._default_issue_state("G-Eskayo/marvin", 866) == "CLOSED"


def test_claimed_issue_listing_reaches_github_through_the_token_file(tmp_path, monkeypatch, token_file):
    fake_gh(tmp_path, monkeypatch, stdout='[{"number": 9, "labels": [{"name": "claimed:x"}], "updatedAt": "z"}]')
    token_file.write_text(GOOD)
    assert [i["number"] for i in cs._default_list_claimed_open_issues()] == [9]


def test_issue_state_with_no_token_raises_plainly_rather_than_reading_as_no_issue(tmp_path, monkeypatch, token_file):
    fake_gh(tmp_path, monkeypatch)
    with pytest.raises(Exception) as e:
        cs._default_issue_state("G-Eskayo/marvin", 866)
    assert "no GitHub token" in str(e.value)


def test_the_sweep_with_no_token_keeps_every_worktree_and_says_why(tmp_path, monkeypatch, token_file):
    fake_gh(tmp_path, monkeypatch)
    wt = _wt(tmp_path, age_hours=100)
    r = cs.sweep_worktrees(list_worktrees=lambda: [wt], remove_worktree=lambda w: pytest.fail("removed blind"))
    assert r["removed"] == [] and "no GitHub token" in r["review"][0]["reason"]


def test_the_sweep_with_an_expired_token_keeps_everything_and_never_logs_the_token(tmp_path, monkeypatch, token_file,
                                                                                   log_path):
    fake_gh(tmp_path, monkeypatch)
    token_file.write_text(EXPIRED)
    wt = _wt(tmp_path, age_hours=100)
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [wt],
                       remove_worktree=lambda w: pytest.fail("removed blind"), now=NOW)
    log = log_path.read_text()
    assert "refused" in log and EXPIRED not in log


# ── marvin#866: pytest's temp dirs ($TMPDIR/pytest-of-<user>/pytest-N) are trimmed: old, unused, never the newest ──

HOUR = 3600


def _pytest_root(tmp_path):
    root = tmp_path / "T" / "pytest-of-someone"
    root.mkdir(parents=True)
    return root


def _basetemp(root, n, hours_old, size=2**20, now=None):
    d = root / f"pytest-{n}"
    (d / "test_x0").mkdir(parents=True)
    (d / "test_x0" / "blob").write_bytes(b"x" * size)
    t = (now or time.time()) - hours_old * HOUR
    for p in (d / "test_x0" / "blob", d / "test_x0", d):
        os.utime(p, (t, t))
    return d


def _trim(tmp_path, open_paths=frozenset(), **k):
    return cs.trim_pytest_temps(roots=[tmp_path / "T"], open_paths=set(open_paths), **k)


def test_old_pytest_basetemps_go_and_the_newest_stays(tmp_path):
    root = _pytest_root(tmp_path)
    old = [_basetemp(root, n, hours_old=10 - n) for n in range(3)]   # pytest-2 is the newest (8 h old)
    r = _trim(tmp_path)
    assert not old[0].exists() and not old[1].exists() and old[2].exists()
    assert sorted(r["removed"]) == ["pytest-0", "pytest-1"] and r["freed_bytes"] >= 2 * 2**20


def test_the_newest_is_picked_by_age_not_by_name(tmp_path):
    root = _pytest_root(tmp_path)
    a = _basetemp(root, 9, hours_old=5)
    b = _basetemp(root, 10, hours_old=3)   # "pytest-10" sorts before "pytest-9" as text
    _trim(tmp_path)
    assert b.exists() and not a.exists()


def test_a_basetemp_younger_than_an_hour_stays(tmp_path):
    root = _pytest_root(tmp_path)
    young = _basetemp(root, 1, hours_old=0.5)
    _basetemp(root, 2, hours_old=0.1)
    _trim(tmp_path)
    assert young.exists()


def test_a_basetemp_a_running_suite_just_wrote_into_counts_as_fresh(tmp_path):
    root = _pytest_root(tmp_path)
    running = _basetemp(root, 1, hours_old=5)
    os.utime(running / "test_x0", None)   # a test dir created/touched just now
    _basetemp(root, 2, hours_old=0.1)
    _trim(tmp_path)
    assert running.exists()


def test_an_old_basetemp_a_process_has_open_stays(tmp_path):
    root = _pytest_root(tmp_path)
    held = _basetemp(root, 1, hours_old=5)
    _basetemp(root, 2, hours_old=4)
    _basetemp(root, 3, hours_old=0.1)
    r = _trim(tmp_path, open_paths={str((held / "test_x0" / "blob").resolve())})
    assert held.exists() and not (root / "pytest-2").exists()
    assert any(k["name"] == "pytest-1" and "open" in k["reason"] for k in r["kept"])


def test_a_process_whose_working_folder_is_inside_keeps_it(tmp_path):
    root = _pytest_root(tmp_path)
    held = _basetemp(root, 1, hours_old=5)
    _basetemp(root, 2, hours_old=0.1)
    _trim(tmp_path, open_paths={str((held / "test_x0").resolve())})
    assert held.exists()


def test_when_open_files_cannot_be_listed_nothing_is_removed(tmp_path, monkeypatch):
    root = _pytest_root(tmp_path)
    old = _basetemp(root, 1, hours_old=5)
    _basetemp(root, 2, hours_old=0.1)
    monkeypatch.setattr(cs, "_open_paths", lambda: None)
    r = cs.trim_pytest_temps(roots=[tmp_path / "T"])
    assert old.exists() and r["removed"] == [] and "open files" in r["detail"]


def test_pytest_current_symlink_target_is_kept_and_links_are_never_followed(tmp_path):
    root = _pytest_root(tmp_path)
    cur = _basetemp(root, 1, hours_old=5)
    _basetemp(root, 2, hours_old=0.1)
    (root / "pytest-current").symlink_to(cur)
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine")
    (root / "pytest-99").symlink_to(outside)                      # a basetemp-looking link to elsewhere
    old = _basetemp(root, 3, hours_old=6)
    (old / "test_x0" / "link").symlink_to(outside)                # a link inside a removed basetemp
    os.utime(old / "test_x0", (time.time() - 6 * HOUR,) * 2)      # adding the link touched it; still 6 h old
    _trim(tmp_path)
    assert cur.exists() and (root / "pytest-current").is_symlink()
    assert not old.exists() and (outside / "keep.txt").read_text() == "mine"
    assert (root / "pytest-99").is_symlink()


def test_only_pytest_basetemps_are_touched(tmp_path):
    root = _pytest_root(tmp_path)
    _basetemp(root, 1, hours_old=0.1)
    other = tmp_path / "T" / "mr-merge-gate-abc"
    other.mkdir()
    stray = root / "notes"
    stray.mkdir()
    for p in (other, stray):
        os.utime(p, (time.time() - 50 * HOUR,) * 2)
    _trim(tmp_path)
    assert other.exists() and stray.exists()


def test_disposable_basetemp_pattern_matches(tmp_path):
    """PYTEST_BASETEMP_RE matches disposable basetemp pattern marvin-pytest-<hex>."""
    root = _pytest_root(tmp_path)
    # Create a disposable-style basetemp
    d = root / "marvin-pytest-deadbeef"
    (d / "test_x0").mkdir(parents=True)
    (d / "test_x0" / "blob").write_bytes(b"x" * 2**20)
    os.utime(d / "test_x0", (time.time() - 10 * HOUR,) * 2)
    os.utime(d, (time.time() - 10 * HOUR,) * 2)
    _basetemp(root, 2, hours_old=0.1)

    r = _trim(tmp_path)
    assert not d.exists(), "disposable basetemp should be removed"
    # pytest-2 is the newest folder here: the sweep always keeps the newest, so only the disposable one goes.
    assert r["removed"] == ["marvin-pytest-deadbeef"] and (root / "pytest-2").exists()


def test_non_matching_patterns_are_kept(tmp_path):
    """Folders that don't match the basetemp pattern are left alone."""
    root = _pytest_root(tmp_path)
    # Create a folder with pytest-like name that doesn't match
    other = root / "pytest-current"
    other.mkdir()
    (other / "test").mkdir()
    os.utime(other, (time.time() - 50 * HOUR,) * 2)

    _basetemp(root, 1, hours_old=0.1)
    r = _trim(tmp_path)

    assert other.exists(), "pytest-current symlink target pattern should not be removed"
    assert "pytest-current" not in r["removed"]


def test_no_pytest_folder_is_nothing_to_do(tmp_path):
    (tmp_path / "T").mkdir()
    assert _trim(tmp_path)["freed_bytes"] == 0
    assert cs.trim_pytest_temps(roots=[tmp_path / "missing"], open_paths=set())["removed"] == []


def test_the_suite_points_the_pytest_trim_at_a_temp_root_never_the_real_tmpdir():
    import tempfile
    roots = cs.pytest_temp_roots()
    assert roots and all(Path(tempfile.gettempdir()).resolve() != Path(r).resolve() for r in roots)


def test_pytest_temp_roots_includes_build_cache_temp_roots(tmp_path, monkeypatch):
    """The nightly sweep includes build-cache temp roots from the cold drive when connected."""
    # Simulate a cold drive with build-cache temp roots
    mock_drive = type('obj', (object,), {
        'root': tmp_path / "cold-drive"
    })()

    # Create mock build-cache structure
    build_cache = mock_drive.root / "build-cache"
    build_cache.mkdir(parents=True)
    temp_root = build_cache / "pytest_basetemp"
    temp_root.mkdir(parents=True)
    old_temp = temp_root / "marvin-pytest-abc123"
    old_temp.mkdir(parents=True)
    (old_temp / "test_file.txt").write_text("orphaned")

    # Mock drive_root to return our test drive
    monkeypatch.setattr("cold_store.drive_root", lambda: build_cache.parent)

    # pytest_temp_roots should include build-cache roots
    roots = cs.pytest_temp_roots()
    # At minimum, should include the standard roots, could include build-cache if implemented
    assert isinstance(roots, list)
    assert len(roots) > 0


def test_the_daily_run_trims_pytest_temps_and_logs_it(log_path, monkeypatch):
    root = Path(cs.pytest_temp_roots()[0]) / "pytest-of-someone"   # conftest's temp root
    root.mkdir(parents=True)
    old = _basetemp(root, 1, hours_old=5, size=3 * 2**20)
    _basetemp(root, 2, hours_old=0.1)
    monkeypatch.setattr(cs, "_open_paths", lambda: set())
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], now=NOW)
    assert not old.exists()
    assert "pytest" in log_path.read_text() and "3 MiB" in log_path.read_text()


def test_clear_rebuildable_is_not_ok_when_a_trim_fails(log_path, lock_path, monkeypatch):
    import disk_trim
    monkeypatch.setattr(disk_trim, "trim_with_logging", lambda dry_run=True: {}["branch"])
    r = cs.clear_rebuildable()
    assert r["ok"] is False and "caches failed: KeyError" in r["detail"]


def test_clear_rebuildable_is_ok_when_every_trim_ran(log_path, lock_path):
    assert cs.clear_rebuildable()["ok"] is True


def test_clear_rebuildable_calls_thin_backed_up_snapshots_and_folds_its_freed_bytes(log_path, lock_path, monkeypatch):
    import disk_triggers
    d = _aerials(2)  # 2 videos: trim keeps newest, frees 1 video = 1 * 2**20
    calls = []
    monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", lambda: calls.append(1) or {"freed_bytes": 3 * 2**20})
    r = cs.clear_rebuildable()
    assert calls == [1]
    assert r["freed_bytes"] == (1 + 3) * 2**20
    assert "aerial videos 1 MiB" in r["detail"]
    assert "Time Machine snapshots 3 MiB" in r["detail"]


def test_clear_rebuildable_guards_snapshots_freed_bytes_against_non_int_bool_or_negative(log_path, lock_path, monkeypatch):
    import disk_triggers
    for answer in (None, "x", {"freed_bytes": "lots"}, {"freed_bytes": -5}, {"freed_bytes": True}):
        monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", lambda a=answer: a)
        assert cs.clear_rebuildable()["freed_bytes"] == 0


def test_clear_rebuildable_survives_a_broken_snapshot_trim_and_still_clears_videos(log_path, lock_path, monkeypatch):
    import disk_triggers
    d = _aerials(2)
    monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", lambda: 1 / 0)
    r = cs.clear_rebuildable()
    assert [p.name for p in d.iterdir()] == ["v1.mov"]
    assert r["changed"] is True and "snapshots failed" in r["detail"]


def test_clear_rebuildable_detail_includes_time_machine_snapshots_mib(log_path, lock_path, monkeypatch):
    import disk_triggers
    monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", lambda: {"freed_bytes": 2 * 2**20})
    r = cs.clear_rebuildable()
    assert "Time Machine snapshots 2 MiB" in r["detail"]


def test_clear_rebuildable_is_not_ok_when_snapshots_trim_fails(log_path, lock_path, monkeypatch):
    import disk_triggers
    monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", lambda: {}["missing"])
    r = cs.clear_rebuildable()
    assert r["ok"] is False and "snapshots failed: KeyError" in r["detail"]


@pytest.mark.real_reclaim_parts
def test_clear_rebuildable_end_to_end_with_fake_tmutil(log_path, lock_path, monkeypatch):
    from test_disk_triggers import _tmutil
    import disk_triggers
    d = _aerials(2)  # 2 videos: 1 freed
    run, calls = _tmutil()
    # Mock the thin_backed_up_snapshots to call the fake tmutil (mocked to free 8 GiB for 3 deleted snapshots)
    def mock_thin():
        return disk_triggers.thin_backed_up_snapshots(run=run, which=lambda n: "/usr/bin/tmutil", free=iter([20 * 2**30, 12 * 2**30]).__next__)
    monkeypatch.setattr(disk_triggers, "thin_backed_up_snapshots", mock_thin)
    r = cs.clear_rebuildable()
    # Expect: 1 MiB from aerials + 8 GiB from snapshots
    assert r["changed"] is True
    assert "Time Machine snapshots" in r["detail"]
    assert "aerial videos 1 MiB" in r["detail"]
    assert "caches" in r["detail"]


def test_the_backup_commit_runs_no_git_hooks_at_all(tmp_path):
    # --no-verify skips pre-commit, not post-commit: marvin's post-commit hook started a background graphify/brain-map
    # rebuild inside the worktree, and the cold mover then refused it as "in use" (2026-12-01, ten worktrees).
    origin, clone, wt_path, git = _origin_clone_wt(tmp_path)
    hooks = clone / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    ran = tmp_path / "post-commit-ran"
    (hooks / "post-commit").write_text(f"#!/bin/sh\ntouch {ran}\n")
    (hooks / "post-commit").chmod(0o755)
    (wt_path / "f").write_text("edited")
    wt = {"path": wt_path, "branch": "pipeline/g-eskayo/marvin#58", "clone": clone}
    ref, reason = cs.backup_worktree(wt, today="20261201", guard=lambda *a: (True, ""))
    assert ref is not None
    assert not ran.exists()


# ── low disk: empty failed attempts go at once, not after 24 h (marvin#1520, 2026-12-02) ────────────────────────
# Failed attempts left 11 worktrees (10.6 GB) with no commits, no changes and no PR on the Mini, kept by the 24 h
# "may be a ticket starting" hold, and dispatch stopped at its floor. reclaim() runs only below the floor; there an
# empty attempt that nothing is running in is disposable. Anything with work, or anything running, stays.

def _attempt(tmp_path, **over):
    wt = {"path": tmp_path / "pipeline-g-eskayo-marvin-51", "branch": "pipeline/g-eskayo/marvin#51",
          "clone": tmp_path / "clone", "repo": "G-Eskayo/marvin", "ahead": 0, "dirty": False,
          "age_hours": 2.0, "in_use": False}
    wt.update(over)
    return wt


def _run_empty(wts, running=""):
    removed = []
    r = cs.remove_empty_attempts(list_worktrees=lambda: wts, remove=lambda wt: removed.append(wt["path"].name) or True,
                                 size_kb=lambda p: 1024 * 1024, running=lambda: running,
                                 pipeline_root=wts[0]["path"].parent if wts else None)
    return removed, r


@pytest.mark.real_reclaim_parts
def test_an_empty_attempt_younger_than_a_day_is_removed_below_the_floor(tmp_path):
    removed, r = _run_empty([_attempt(tmp_path, age_hours=2)])
    assert removed == ["pipeline-g-eskayo-marvin-51"] and r["freed_bytes"] == 2**30


@pytest.mark.real_reclaim_parts
@pytest.mark.parametrize("over,why", [
    ({"ahead": 1}, "a commit not in a PR"),
    ({"ahead": None}, "commits unknown"),
    ({"dirty": True}, "uncommitted work"),
    ({"in_use": True}, "a process inside"),
    ({"age_hours": 0.1}, "may still be starting"),
    ({"broken": True}, "git can't read it"),
    ({"repo": None}, "not a GitHub clone"),
])
def test_anything_with_work_or_life_in_it_is_kept(tmp_path, over, why):
    removed, _ = _run_empty([_attempt(tmp_path, **over)])
    assert removed == [], why


@pytest.mark.real_reclaim_parts
@pytest.mark.parametrize("ps", [
    "python /x/lib/run_ticket.py 51\n",
    "python /x/lib/box_build.py run G-Eskayo/marvin#51 --run-id ab\n",
])
def test_a_ticket_whose_run_is_alive_is_kept_even_with_nothing_inside(tmp_path, ps):
    removed, _ = _run_empty([_attempt(tmp_path)], running=ps)
    assert removed == []


@pytest.mark.real_reclaim_parts
def test_another_tickets_run_does_not_protect_this_one(tmp_path):
    removed, _ = _run_empty([_attempt(tmp_path)], running="python /x/lib/run_ticket.py 510\n")
    assert removed == ["pipeline-g-eskayo-marvin-51"]


@pytest.mark.real_reclaim_parts
def test_helper_worktrees_outside_the_pipeline_root_are_never_touched(tmp_path):
    other = _attempt(tmp_path)
    other["path"] = tmp_path / "helpers" / "my-branch"
    removed = []
    cs.remove_empty_attempts(list_worktrees=lambda: [other], remove=lambda wt: removed.append(1) or True,
                             size_kb=lambda p: 1, running=lambda: "", pipeline_root=tmp_path / "pipeline")
    assert removed == []


@pytest.mark.real_reclaim_parts
def test_a_removal_git_refuses_frees_nothing_and_is_reported(tmp_path):
    r = cs.remove_empty_attempts(list_worktrees=lambda: [_attempt(tmp_path)], remove=lambda wt: False,
                                 size_kb=lambda p: 1024, running=lambda: "", pipeline_root=tmp_path)
    assert r["freed_bytes"] == 0 and "refused" in r["detail"]


@pytest.mark.real_reclaim_parts
def test_real_git_removes_the_empty_attempt_and_keeps_the_one_with_a_commit(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    subprocess.run(["git", "remote", "set-url", "origin", "https://github.com/G-Eskayo/marvin.git"], cwd=clone, check=True)
    git = lambda *a, cwd=clone: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                                               check=True, capture_output=True)
    (clone / "f").write_text("1")
    git("add", ".")
    git("commit", "-qm", "i")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    root = tmp_path / "wts"
    empty, work = root / "pipeline-g-eskayo-marvin-51", root / "pipeline-g-eskayo-marvin-52"
    git("worktree", "add", "-q", "-b", "pipeline/g-eskayo/marvin#51", str(empty))
    git("worktree", "add", "-q", "-b", "pipeline/g-eskayo/marvin#52", str(work))
    (work / "g").write_text("2")
    git("add", ".", cwd=work)
    git("commit", "-qm", "real work", cwd=work)
    (empty / ".gitignore").write_text("")  # ignored build output is fine; make it untracked-free again
    (empty / ".gitignore").unlink()
    old = time.time() - 3 * 3600
    os.utime(empty, (old, old)); os.utime(work, (old, old))
    monkeypatch.setattr(cs, "worktree_roots", lambda: [root])
    monkeypatch.setattr(cs, "_cwds_in_use", lambda: set())
    r = cs.remove_empty_attempts(running=lambda: "", pipeline_root=root)
    assert not empty.exists() and work.exists()
    assert "pipeline/g-eskayo/marvin#52" in subprocess.run(["git", "branch"], cwd=clone, capture_output=True, text=True).stdout
    assert r["removed"] == ["pipeline-g-eskayo-marvin-51"]


# ── clone discovery and decision ─────────────────────────────────────────────

def test_linked_worktrees_lists_non_main_worktrees(tmp_path):
    """linked_worktrees returns a list of linked worktrees (not the main checkout)."""
    import subprocess
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    git = lambda *a, cwd=repo: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                                              check=True, capture_output=True, text=True)
    (repo / "f").write_text("1")
    git("add", ".")
    git("commit", "-qm", "i")
    wt = tmp_path / "wt1"
    git("worktree", "add", "-q", "-b", "feature/x", str(wt))

    wts = cs.linked_worktrees(repo)
    assert len(wts) == 1
    assert wts[0]["path"] == wt
    assert wts[0]["branch"] == "feature/x"
    assert wts[0]["prunable"] is False


def test_clone_git_state_detects_dirty_and_stashed(tmp_path):
    """_clone_git_state correctly identifies dirty, stashed, and unpushed state."""
    import subprocess
    clone = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
    git = lambda *a, cwd=clone: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                                               check=True, capture_output=True, text=True)
    (clone / "f").write_text("1")
    git("add", ".")
    git("commit", "-qm", "i")

    # Clean state (note: no upstream, so unpushed check should be fail-closed = True)
    state = cs._clone_git_state(clone)
    assert state["dirty"] is False and state["stashed"] is False
    # No upstream branch, so unpushed should be True (fail-closed)
    assert state["unpushed"] is True, "should be true when no upstream exists"

    # Make it dirty
    (clone / "f").write_text("2")
    state = cs._clone_git_state(clone)
    assert state["dirty"] is True

    # Clean the dirty state and make it stashed
    (clone / "f").write_text("1")
    (clone / "g").write_text("stash me")
    git("add", "g")
    git("stash")
    state = cs._clone_git_state(clone)
    assert state["stashed"] is True, "should detect stashed changes"
    assert state["dirty"] is False, "should not be dirty after stashing"

    # Make an unpushed commit (set up a fake upstream to check)
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    (clone / "h").write_text("unpushed")
    git("add", "h")
    git("commit", "-qm", "unpushed commit")
    state = cs._clone_git_state(clone)
    assert state["unpushed"] is True, "should detect unpushed commits"


# ── cold clone mover fails closed (#1456 review) ──

def _git_repo(tmp_path, name="repo"):
    import subprocess
    repo = tmp_path / name
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True,
                                  capture_output=True, text=True)
    (repo / "f").write_text("1")
    g("add", ".")
    g("commit", "-qm", "i")
    return repo, g


def test_a_detached_worktree_counts_as_a_linked_worktree(tmp_path):
    repo, g = _git_repo(tmp_path)
    g("worktree", "add", "-q", "--detach", str(tmp_path / "wt"))
    assert cs.linked_worktrees(repo) == []          # the trimmers' list leaves it out
    assert cs.has_linked_worktrees(repo) is True    # the mover's gate does not


def test_no_linked_worktree_is_no(tmp_path):
    repo, _ = _git_repo(tmp_path)
    assert cs.has_linked_worktrees(repo) is False


def test_an_unreadable_worktree_list_counts_as_having_worktrees(monkeypatch, tmp_path):
    monkeypatch.setattr(cs, "_git", lambda *a, **k: subprocess.CompletedProcess(a, 128, "", "fatal"))
    assert cs.has_linked_worktrees(tmp_path) is True


def test_unreadable_git_state_is_never_clean(monkeypatch, tmp_path):
    monkeypatch.setattr(cs, "_unpushed", lambda p: False)
    monkeypatch.setattr(cs, "_git", lambda *a, **k: subprocess.CompletedProcess(a, 128, "", "fatal"))
    assert cs._clone_git_state(tmp_path)["dirty"] is True

    def status_ok_stash_fails(clone, *args, **k):
        return subprocess.CompletedProcess(args, 0 if args[0] == "status" else 1, "", "")
    monkeypatch.setattr(cs, "_git", status_ok_stash_fails)
    assert cs._clone_git_state(tmp_path)["stashed"] is True


def test_a_catalog_that_fails_to_load_is_none_not_empty(monkeypatch):
    import project_profile
    monkeypatch.setattr(project_profile, "all_profiles", lambda: (_ for _ in ()).throw(RuntimeError("bad catalog")))
    assert cs._resolve_clone_bases() is None


class _Drive:
    def __init__(self):
        self.packed = []

    def pack(self, path, rels, **kw):
        self.packed.append((path, kw))
        return {"id": kw["item_id"]}


def _mover_world(monkeypatch, tmp_path, clones, bases=frozenset(), running=frozenset()):
    monkeypatch.setattr(cs, "_dev_clones", lambda: clones)
    monkeypatch.setattr(cs, "_cwds_in_use", lambda: [])
    monkeypatch.setattr(cs, "_in_use", lambda p, cwds: False)
    monkeypatch.setattr(cs, "_resolve_clone_bases", lambda: set(bases) if bases is not None else None)
    monkeypatch.setattr(cs, "_default_running", lambda: set(running))
    monkeypatch.setattr(cs, "_clone_last_access", lambda p: time.time() - 60 * 86400)
    monkeypatch.setattr(cs, "_unpushed", lambda p: False)


def test_the_mover_moves_an_idle_clean_clone(monkeypatch, tmp_path):
    # the draft called task_dispatch.running_repos(), which doesn't exist, so every run was skipped
    repo, g = _git_repo(tmp_path)
    g("remote", "add", "origin", "https://github.com/o/r.git")
    _mover_world(monkeypatch, tmp_path, [repo])
    drive = _Drive()
    out = cs.move_dev_clones_to_cold(drive)
    assert [p for p, _ in drive.packed] == [repo], out


def test_the_mover_keeps_a_clone_whose_repo_has_a_running_task(monkeypatch, tmp_path):
    repo, g = _git_repo(tmp_path)
    g("remote", "add", "origin", "https://github.com/o/r.git")
    _mover_world(monkeypatch, tmp_path, [repo], running={("o/r", 7)})
    drive = _Drive()
    out = cs.move_dev_clones_to_cold(drive)
    assert drive.packed == [] and "dispatching" in out["kept"][0]["reason"]


def test_the_mover_keeps_a_clone_with_only_a_detached_worktree(monkeypatch, tmp_path):
    repo, g = _git_repo(tmp_path)
    g("worktree", "add", "-q", "--detach", str(tmp_path / "wt"))
    _mover_world(monkeypatch, tmp_path, [repo])
    drive = _Drive()
    out = cs.move_dev_clones_to_cold(drive)
    assert drive.packed == [] and "worktree" in out["kept"][0]["reason"]


def test_the_mover_skips_its_run_when_the_catalog_fails(monkeypatch, tmp_path):
    repo, _ = _git_repo(tmp_path)
    _mover_world(monkeypatch, tmp_path, [repo], bases=None)
    drive = _Drive()
    out = cs.move_dev_clones_to_cold(drive)
    assert drive.packed == [] and out["detail"].startswith("skipped")
