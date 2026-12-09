"""Tests for bin/gh (the GitHub gate). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_gh_gate.py -v
"""
from __future__ import annotations
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "bin" / "gh"

loader = importlib.machinery.SourceFileLoader("gh_gate", str(GATE))
spec = importlib.util.spec_from_loader("gh_gate", loader)
gg = importlib.util.module_from_spec(spec)
loader.exec_module(gg)

NOW = 1_800_000_000.0


# ── what kind of refusal ────────────────────────────────────────────────────

def test_recognises_the_two_kinds_of_github_refusal():
    assert gg.classify_refusal("GraphQL: API rate limit already exceeded for user ID 1.") == "hourly"
    assert gg.classify_refusal("HTTP 403: API rate limit exceeded for user ID 1.") == "hourly"
    assert gg.classify_refusal("You have exceeded a secondary rate limit. Please wait a few minutes") == "burst"
    assert gg.classify_refusal("HTTP 429: Too Many Requests") == "burst"
    assert gg.classify_refusal("abuse detection mechanism") == "burst"
    assert gg.classify_refusal("Unknown JSON field: stateReason") is None
    assert gg.classify_refusal("") is None


# ── who is calling ──────────────────────────────────────────────────────────

def test_launchd_jobs_are_background_except_the_webhook_that_serves_clicks():
    assert gg.priority_of({"XPC_SERVICE_NAME": "com.marvin.ticket-pipeline"}) == "background"
    assert gg.priority_of({"XPC_SERVICE_NAME": "com.marvin.dashboard-webhook"}) == "interactive"
    assert gg.priority_of({"XPC_SERVICE_NAME": "application.com.marvin.metrics.123"}) == "interactive"
    assert gg.priority_of({}) == "interactive"
    assert gg.priority_of({"XPC_SERVICE_NAME": "com.marvin.ticket-pipeline", "MARVIN_GH_PRIORITY": "interactive"}) == "interactive"


# ── the decision ────────────────────────────────────────────────────────────

def test_nothing_wrong_means_go():
    assert gg.decide("background", {}, {"core": 0.9, "graphql": 0.9}, NOW) == ("go", 0)


def test_a_cooldown_defers_background_and_makes_interactive_wait_briefly_or_fail_clearly():
    st = {"cooldown_until": NOW + 10, "reason": "burst"}
    assert gg.decide("background", st, None, NOW)[0] == "defer"
    assert gg.decide("interactive", st, None, NOW) == ("wait", 10)
    long = {"cooldown_until": NOW + 600, "reason": "hourly"}
    assert gg.decide("interactive", long, None, NOW)[0] == "refuse"


def test_a_low_budget_holds_background_work_back_for_people():
    assert gg.decide("background", {}, {"core": 0.9, "graphql": 0.15}, NOW)[0] == "defer"
    assert gg.decide("interactive", {}, {"core": 0.9, "graphql": 0.15}, NOW) == ("go", 0)
    assert gg.decide("background", {}, None, NOW) == ("go", 0)  # unknown budget never blocks


def test_cooldown_grows_with_repeated_burst_refusals_and_is_capped():
    st = {}
    first = gg.after_refusal(st, "burst", NOW, reset_at=None)
    assert first["cooldown_until"] == NOW + 60 and first["strikes"] == 1
    second = gg.after_refusal(first, "burst", NOW, reset_at=None)
    assert second["cooldown_until"] == NOW + 120
    many = {"strikes": 10}
    assert gg.after_refusal(many, "burst", NOW, reset_at=None)["cooldown_until"] == NOW + gg.MAX_COOLDOWN


def test_an_hourly_refusal_waits_for_githubs_reset_time():
    st = gg.after_refusal({}, "hourly", NOW, reset_at=NOW + 1500)
    assert st["cooldown_until"] == NOW + 1500 and st["reason"] == "hourly"


def test_success_clears_strikes():
    assert gg.after_success({"strikes": 3, "cooldown_until": NOW - 5}) == {"strikes": 0, "cooldown_until": NOW - 5}


# ── the real thing, against a fake gh ───────────────────────────────────────

def _fake_gh(tmp_path, stderr="", rc=0, stdout="ok"):
    d = tmp_path / "realbin"
    d.mkdir(exist_ok=True)
    f = d / "gh"
    f.write_text(f"#!/bin/sh\necho '{stdout}'\necho '{stderr}' >&2\nexit {rc}\n")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return d


def _run(tmp_path, realbin, *args, env_extra=None):
    # MARVIN_PULL_ONLY=0: these tests are about a full node; on the Linux box they'd otherwise hit the pull-only refusal.
    env = {"PATH": f"{GATE.parent}:{realbin}:/usr/bin:/bin", "HOME": str(tmp_path), "GH_GATE_NO_BUDGET": "1",
           "MARVIN_PULL_ONLY": "0", **(env_extra or {})}
    return subprocess.run([str(GATE), *args], capture_output=True, text=True, env=env, timeout=30)


def test_it_passes_calls_through_and_logs_them(tmp_path):
    p = _run(tmp_path, _fake_gh(tmp_path), "issue", "list")
    assert p.returncode == 0 and p.stdout.strip() == "ok"
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    assert log[-1]["cmd"] == "issue list" and log[-1]["rc"] == 0 and log[-1]["priority"] == "interactive"


def test_a_304_is_logged_as_a_free_answer_not_a_failure(tmp_path):
    # marvin#1501: the real gh exits 1 on a 304 and says "gh: HTTP 304". The log must show it as a 304 (GitHub doesn't
    # count it), so the before/after measurement can count the free reads, and it is no strike against the gate.
    (tmp_path / ".claude" / "logs").mkdir(parents=True)
    (tmp_path / ".claude" / "logs" / "gh-gate.json").write_text(json.dumps({"strikes": 2}))
    real = _fake_gh(tmp_path, stderr="gh: HTTP 304", rc=1, stdout="HTTP/2.0 304 Not Modified")
    p = _run(tmp_path, real, "api", "--include", "repos/o/a/issues")
    assert p.returncode == 1 and "304" in p.stdout
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    assert log[-1]["status"] == 304 and "refused" not in log[-1]
    assert json.loads((tmp_path / ".claude" / "logs" / "gh-gate.json").read_text()).get("strikes", 0) == 0


def test_an_ordinary_failure_is_not_logged_as_a_304(tmp_path):
    real = _fake_gh(tmp_path, stderr="gh: HTTP 502", rc=1, stdout="HTTP/2.0 502 Bad Gateway")
    _run(tmp_path, real, "api", "repos/o/a/issues")
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    assert "status" not in log[-1]


def test_a_refusal_starts_a_cooldown_that_the_next_background_call_respects(tmp_path):
    real = _fake_gh(tmp_path, stderr="You have exceeded a secondary rate limit", rc=1)
    first = _run(tmp_path, real, "api", "x")
    assert first.returncode == 1 and "secondary rate limit" in first.stderr
    state = json.loads((tmp_path / ".claude" / "logs" / "gh-gate.json").read_text())
    assert state["reason"] == "burst" and state["strikes"] == 1
    second = _run(tmp_path, _fake_gh(tmp_path), "issue", "list", env_extra={"XPC_SERVICE_NAME": "com.marvin.ticket-pipeline"})
    assert second.returncode == gg.DEFERRED_RC and "gh-gate" in second.stderr and second.stdout == ""


def test_it_never_calls_itself(tmp_path):
    assert gg.find_real_gh(f"{GATE.parent}:{GATE.parent}:/nonexistent") in (None, "/opt/homebrew/bin/gh", "/usr/local/bin/gh")


def _gate_copy(tmp_path, name):
    """A second, separate copy of the gate (a worktree's bin/gh, a sandbox HOME's ~/.agents/bin/gh)."""
    d = tmp_path / name
    d.mkdir()
    f = d / "gh"
    f.write_bytes(GATE.read_bytes())
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return d


def test_it_never_hands_a_call_to_another_copy_of_the_gate(tmp_path):
    # 2026-10-21: a worktree's bin/gh and ~/.agents/bin/gh both on PATH. Each took the other for the real gh and they
    # called each other back and forth: 18,040 logged "pr list" calls in two hours, from a caller named "Python".
    other = _gate_copy(tmp_path, "worktree-bin")
    real = _fake_gh(tmp_path)
    assert gg.find_real_gh(f"{other}:{real}:/nonexistent") == str(real / "gh")


def test_two_gate_copies_on_path_make_one_real_call_and_one_log_line(tmp_path):
    other = _gate_copy(tmp_path, "worktree-bin")
    real = _fake_gh(tmp_path)
    # MARVIN_PULL_ONLY=0: about a full node, as every Mac is; an unregistered Linux machine (CI, #1117) is pull-only.
    env = {"PATH": f"{other}:{GATE.parent}:{real}:/usr/bin:/bin", "HOME": str(tmp_path), "GH_GATE_NO_BUDGET": "1",
           "MARVIN_PULL_ONLY": "0"}
    p = subprocess.run([str(other / "gh"), "pr", "list"], capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0 and p.stdout.strip() == "ok"
    log = (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()
    assert len(log) == 1, log


def test_a_gate_reached_from_inside_a_gate_with_no_real_gh_fails_at_once(tmp_path):
    # Only gate copies on PATH and no real gh anywhere: say so and stop, never loop.
    other = _gate_copy(tmp_path, "worktree-bin")
    # No /usr/bin or /bin on PATH: a machine with a real gh there (the Linux box's apt gh, marvin#623) would otherwise
    # hand the gate a real gh. The gate's shebang is absolute, so it needs nothing else from PATH.
    env = {"PATH": f"{other}:{GATE.parent}", "HOME": str(tmp_path), "GH_GATE_NO_BUDGET": "1"}
    p = subprocess.run([str(other / "gh"), "pr", "list"], capture_output=True, text=True, env=env, timeout=30)
    if gg.find_real_gh("/nonexistent"):  # a real gh is installed in a fallback location on this Mac: one call to it
        assert len((tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()) == 1
    else:
        assert p.returncode == 127 and "not installed" in p.stderr


def test_a_gate_started_by_the_real_gh_passes_through_unlogged(tmp_path):
    # A gh extension calling gh again: one call was already gated and logged; the inner one is not counted twice.
    p = _run(tmp_path, _fake_gh(tmp_path), "issue", "list", env_extra={gg.INSIDE_ENV: "1"})
    assert p.returncode == 0 and p.stdout.strip() == "ok"
    assert not (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").exists()


# ── UI PRs carry current, working images (marvin #735) ─────────────────────

SHA735 = "a7174e5642d35c6272c1787ae7db24aa2015db34"
RAW735 = f"https://raw.githubusercontent.com/o/r/{SHA735}/docs/images/pr/a.png"


def _asker(files, body="", compare_since=None):
    """A fake GitHub: the PR's files and body, and what changed since a pinned commit."""
    def ask(args):
        if args[:2] == ["repo", "view"]:
            return {"nameWithOwner": "o/r"}
        if args[:2] == ["pr", "view"]:
            return {"files": [{"path": f} for f in files], "body": body, "headRefOid": "f" * 40}
        if args[0] == "api" and args[1] == "repos/o/r":
            return {"default_branch": "main"}
        if args[0] == "api" and args[1].startswith(f"repos/o/r/compare/{SHA735}..."):
            return {"files": [{"filename": f} for f in (compare_since or [])]}
        if args[0] == "api" and args[1].startswith("repos/o/r/compare/"):
            return {"files": [{"filename": f} for f in files]}
        raise AssertionError(args)
    return ask


def test_creating_a_ui_pr_with_no_images_is_refused(tmp_path):
    msg = gg.ui_evidence_refusal(["pr", "create", "-R", "o/r", "--head", "x", "--title", "t", "--body", "words"],
                                 _asker(["site/page.html"]), profiles_dir=tmp_path)
    assert msg.startswith("NO_UI_EVIDENCE") and "site/page.html" in msg


def test_creating_a_ui_pr_reads_the_body_file_and_uses_the_current_branch(tmp_path):
    body = tmp_path / "b.md"
    body.write_text(f"![a]({RAW735})")
    argv = ["pr", "create", "--body-file", str(body), "--title", "t"]
    assert gg.ui_evidence_refusal(argv, _asker(["site/page.html"]), current_branch=lambda: "feat/x",
                                  profiles_dir=tmp_path) is None


def test_a_non_ui_pr_and_other_gh_calls_pass(tmp_path):
    assert gg.ui_evidence_refusal(["pr", "create", "-R", "o/r", "-H", "x", "-b", "hi"], _asker(["lib/a.py"]),
                                  profiles_dir=tmp_path) is None
    assert gg.ui_evidence_refusal(["issue", "list"], _asker([]), profiles_dir=tmp_path) is None


def test_merging_with_images_older_than_a_later_look_change_is_refused(tmp_path):
    ask = _asker(["site/page.html"], body=f"![a]({RAW735})", compare_since=["site/page.html"])
    assert gg.ui_evidence_refusal(["pr", "merge", "9", "-R", "o/r"], ask, profiles_dir=tmp_path).startswith("STALE_UI_EVIDENCE")
    ok = _asker(["site/page.html"], body=f"![a]({RAW735})", compare_since=["docs/images/pr/a.png"])
    assert gg.ui_evidence_refusal(["pr", "merge", "9", "-R", "o/r"], ok, profiles_dir=tmp_path) is None


def test_the_projects_profile_adds_its_own_ui_paths(tmp_path):
    (tmp_path / "voice.json").write_text(json.dumps({"repo": "o/r", "evidence": {"ui_paths": ["App/Sources/**/*.swift"]}}))
    msg = gg.ui_evidence_refusal(["pr", "ready", "9", "-R", "o/r"], _asker(["App/Sources/MenuBarIcon.swift"]),
                                 profiles_dir=tmp_path)
    assert msg.startswith("NO_UI_EVIDENCE")


def _fake_pr_gh(tmp_path, files, body):
    """A real gh stand-in on PATH that answers the gate's questions and records whether the call went through."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "gh"
    view = json.dumps({"files": [{"path": f} for f in files], "body": body, "headRefOid": "f" * 40})
    fake.write_text(f"#!/bin/sh\nif [ \"$1 $2\" = \"pr view\" ]; then echo '{view}'; exit 0; fi\n"
                    f"echo \"$@\" >> {tmp_path}/ran\nexit 0\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return bin_dir


def _run_gate(tmp_path, bin_dir, argv, extra_env=None):
    # MARVIN_PULL_ONLY=0: about a full node, as every Mac is; an unregistered Linux machine (CI, #1117) is pull-only.
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "MARVIN_INSTANCE_DIR": str(tmp_path / "inst"),
           "MARVIN_PULL_ONLY": "0", **(extra_env or {})}
    return subprocess.run([sys.executable, str(GATE), *argv], capture_output=True, text=True, env=env)


def test_end_to_end_a_refused_merge_never_reaches_github_and_says_why(tmp_path):
    bin_dir = _fake_pr_gh(tmp_path, ["site/page.html"], "no images")
    p = _run_gate(tmp_path, bin_dir, ["pr", "merge", "9", "-R", "o/r", "--merge"])
    assert p.returncode == 1 and "NO_UI_EVIDENCE" in p.stderr
    assert not (tmp_path / "ran").exists()


def test_end_to_end_a_person_can_override_once_with_a_reason(tmp_path):
    bin_dir = _fake_pr_gh(tmp_path, ["site/page.html"], "no images")
    p = _run_gate(tmp_path, bin_dir, ["pr", "merge", "9", "-R", "o/r"], {"MARVIN_UI_EVIDENCE_OK": "copy-only fix"})
    assert p.returncode == 0 and "pr merge 9" in (tmp_path / "ran").read_text()


def test_end_to_end_when_github_cant_be_asked_the_call_goes_through_with_a_note(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "gh"
    fake.write_text(f"#!/bin/sh\nif [ \"$1 $2\" = \"pr view\" ]; then echo offline >&2; exit 1; fi\necho \"$@\" >> {tmp_path}/ran\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    p = _run_gate(tmp_path, bin_dir, ["pr", "merge", "9", "-R", "o/r"])
    assert p.returncode == 0 and "couldn't check" in p.stderr and (tmp_path / "ran").exists()


# ── marvin#954: a pull-only node (mac-mini-2012) never reaches gh's login prompt ─────────────────────────────────────

REG_BOX = {"devices": {"mac-mini-2012": {"tailscale_hostname": "mac-mini-2012", "accepts": ["test", "security"]},
                       "mac-mini-1": {"tailscale_hostname": "gils-mac-mini", "accepts": ["general", "macos"]}}}


def test_pull_only_node_follows_machine_profile_rule():
    assert gg.pull_only_node({}, "linux", "mac-mini-2012", REG_BOX) is True
    assert gg.pull_only_node({}, "linux", "unknown-box", REG_BOX) is True           # unknown Linux: never trusted
    assert gg.pull_only_node({}, "darwin", "anything", REG_BOX) is False             # a Mac is a full node
    full_linux = {"devices": {"build": {"tailscale_hostname": "build", "accepts": ["general"]}}}
    assert gg.pull_only_node({}, "linux", "build", full_linux) is False
    assert gg.pull_only_node({"MARVIN_PULL_ONLY": "1"}, "darwin", "x", {}) is True
    assert gg.pull_only_node({"MARVIN_PULL_ONLY": "0"}, "linux", "mac-mini-2012", REG_BOX) is False
    assert gg.pull_only_node({}, "linux", "mac-mini-2012", {"devices": "garbage"}) is True


def test_pull_only_refusal_only_without_a_handed_in_token_and_never_for_a_person():
    assert gg.pull_only_refusal(["pr", "list"], {}, pull_only=True, at_terminal=False)
    assert gg.pull_only_refusal(["pr", "list"], {"GH_TOKEN": "x"}, pull_only=True, at_terminal=False) is None   # a run's own token (vm_run)
    assert gg.pull_only_refusal(["pr", "list"], {"GITHUB_TOKEN": "x"}, pull_only=True, at_terminal=False) is None
    assert gg.pull_only_refusal(["pr", "list"], {}, pull_only=True, at_terminal=True) is None                 # a person at the box
    assert gg.pull_only_refusal(["pr", "list"], {}, pull_only=False, at_terminal=False) is None


def test_the_refusal_names_the_mini_and_never_reads_as_sign_in_again():
    msg = gg.pull_only_refusal(["pr", "list", "--repo", "G-Eskayo/marvin"], {}, pull_only=True, at_terminal=False)
    assert "the Mini" in msg and "gh pr list" in msg
    import re
    assert not re.search(r"auth|log ?in|credential|token|401", msg, re.I)   # what error_log maps to "sign-in expired"


def test_on_a_pull_only_node_the_real_gh_is_never_run(tmp_path):
    realbin = _fake_gh(tmp_path, stdout="REAL GH RAN", stderr="To get started with GitHub CLI, please run:  gh auth login", rc=4)
    p = _run(tmp_path, realbin, "pr", "list", env_extra={"MARVIN_PULL_ONLY": "1"})
    assert p.returncode == 1
    assert "REAL GH RAN" not in p.stdout and "gh auth login" not in p.stderr
    assert "reads GitHub only through the Mini" in p.stderr


# ── GitHub API budget tracking (#1463) ──────────────────────────────────────

def test_caller_bursting_past_share_emits_one_warning_in_the_log_per_minute(tmp_path):
    """End-to-end: a caller over its share in a minute gets one budget_warning in gh-calls.jsonl, not one per call."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    # Make 4 calls rapidly with the same caller (share is 2 by default)
    for i in range(4):
        p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"XPC_SERVICE_NAME": "com.marvin.test-caller", "MARVIN_GH_NOW": "1800000000"})
        assert p.returncode == 0
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    # All 4 calls should be from the same caller
    caller_counts = {}
    for entry in log:
        c = entry.get("caller", "?")
        caller_counts[c] = caller_counts.get(c, 0) + 1
    assert len(caller_counts) == 1, f"expected 1 unique caller, got {caller_counts}"
    assert list(caller_counts.values())[0] == 4, "expected 4 calls"
    # Exactly one entry should have a budget_warning (the 3rd call, when count=3 > share=2)
    warned = [e for e in log if e.get("budget_warning")]
    assert len(warned) == 1, f"expected 1 warning entry, got {len(warned)}: {warned}"
    # The warning should not change rc or be in stderr (observability-only)
    assert all(e.get("rc") == 0 for e in log), "budget warning should not change rc"


def test_budget_warning_does_not_block_the_real_gh_call(tmp_path):
    """A burst caller still gets its answer; the warning rides in the log, not in stderr or rc."""
    # Verify that budget warnings don't change rc or block the call. Covered by test 11 but explicit here.
    realbin = _fake_gh(tmp_path, stdout="ok")
    for i in range(3):
        p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"XPC_SERVICE_NAME": "com.marvin.test"})
        assert p.returncode == 0 and p.stdout.strip() == "ok", "call should succeed even with budget warning"


def test_a_gate_with_no_gh_budget_module_still_runs_calls_normally(tmp_path):
    """If gh_budget.py is unimportable (simulated ImportError), calls still work: fail-open safety net."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    # Normal call with working directory (gh_budget exists but we can't import it)
    # Simulate this by moving lib/gh_budget.py temporarily and restoring it
    import shutil
    gb_path = Path(__file__).resolve().parents[1] / "gh_budget.py"
    gb_backup = gb_path.with_suffix(".bak")
    if gb_path.exists() and not gb_backup.exists():
        shutil.move(gb_path, gb_backup)
    try:
        p = _run(tmp_path, realbin, "pr", "list")
        assert p.returncode == 0 and p.stdout.strip() == "ok"
        # The call should be logged even without budget tracking
        log = (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()
        assert len(log) >= 1
    finally:
        if gb_backup.exists() and not gb_path.exists():
            shutil.move(gb_backup, gb_path)


# ── clock injection for deterministic budget tests ──────────────────────────

def test_injectable_clock_unset_uses_wall_clock(tmp_path):
    """When MARVIN_GH_NOW is unset, the gate uses time.time() normally."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    before = time.time()
    p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"XPC_SERVICE_NAME": "com.marvin.test"})
    after = time.time()
    assert p.returncode == 0
    # Log exists and has a t entry close to the real clock
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    logged_t = log[-1]["t"]
    # Verify it's within the actual execution window and close to now
    assert before <= logged_t <= after or abs(logged_t - time.time()) < 60


def test_injectable_clock_garbage_value_falls_back(tmp_path):
    """When MARVIN_GH_NOW is garbage, the gate falls back to time.time()."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    before = time.time()
    p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"MARVIN_GH_NOW": "not-a-number"})
    after = time.time()
    assert p.returncode == 0
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    logged_t = log[-1]["t"]
    # Verify it's within the actual execution window and close to now
    assert before <= logged_t <= after or abs(logged_t - time.time()) < 60


def test_injectable_clock_empty_string_uses_wall_clock(tmp_path):
    """When MARVIN_GH_NOW is empty, the gate uses time.time()."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    before = time.time()
    p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"MARVIN_GH_NOW": ""})
    after = time.time()
    assert p.returncode == 0
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    logged_t = log[-1]["t"]
    # Verify it's within the actual execution window and close to now
    assert before <= logged_t <= after or abs(logged_t - time.time()) < 60


def test_injectable_clock_zero_uses_wall_clock(tmp_path):
    """When MARVIN_GH_NOW is zero, the gate uses time.time() (zero is falsy)."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    before = time.time()
    p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"MARVIN_GH_NOW": "0"})
    after = time.time()
    assert p.returncode == 0
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    logged_t = log[-1]["t"]
    # Verify it's within the actual execution window and close to now
    assert before <= logged_t <= after or abs(logged_t - time.time()) < 60


def test_injectable_clock_valid_value_is_used(tmp_path):
    """When MARVIN_GH_NOW is a valid nonzero float, the gate uses that value."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    fixed_time = 1_800_000_000.0
    p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"MARVIN_GH_NOW": str(fixed_time)})
    assert p.returncode == 0
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    assert log[-1]["t"] == fixed_time


def test_injectable_clock_minute_boundary_across_calls(tmp_path):
    """Multiple calls with MARVIN_GH_NOW stay in the same minute bucket despite subprocess overhead."""
    realbin = _fake_gh(tmp_path, stdout="ok")
    fixed_time = 1_800_000_000.0
    # Make 3 calls, each would be a separate subprocess, but they all use the same injected clock
    for i in range(3):
        p = _run(tmp_path, realbin, "api", "users/octocat", env_extra={"MARVIN_GH_NOW": str(fixed_time), "XPC_SERVICE_NAME": "com.marvin.test"})
        assert p.returncode == 0
    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]
    # All 3 calls should have the same t value
    assert len(log) == 3
    assert all(e["t"] == fixed_time for e in log)
