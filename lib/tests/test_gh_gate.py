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


# ── per-caller tracking and over_budget annotation ────────────────────────

def test_per_caller_tracking_marks_callers_over_budget(tmp_path):
    """Calls are tracked per caller in a rolling window, and over_budget is annotated. Different callers tracked separately."""
    real = _fake_gh(tmp_path)
    # Make many calls from one caller
    for i in range(25):
        p = _run(tmp_path, real, "issue", "list", env_extra={"MARVIN_JOB": "test-caller"})
        assert p.returncode == 0
    # Make a few calls from a different caller
    for i in range(5):
        p = _run(tmp_path, real, "issue", "list", env_extra={"MARVIN_JOB": "other-caller"})
        assert p.returncode == 0

    log = [json.loads(l) for l in (tmp_path / ".claude" / "logs" / "gh-calls.jsonl").read_text().splitlines()]

    # Verify per-caller tracking: first caller exceeds budget
    test_caller_logs = [entry for entry in log if entry["caller"] == "test-caller"]
    assert len(test_caller_logs) == 25
    assert test_caller_logs[gg.CALLER_CALL_LIMIT - 1].get("over_budget") is None or test_caller_logs[gg.CALLER_CALL_LIMIT - 1].get("over_budget") is False
    assert test_caller_logs[gg.CALLER_CALL_LIMIT].get("over_budget") is True

    # Other caller should not be marked over_budget (only 5 calls, well under limit)
    other_caller_logs = [entry for entry in log if entry["caller"] == "other-caller"]
    assert len(other_caller_logs) == 5
    for entry in other_caller_logs:
        assert entry.get("over_budget") is None or entry.get("over_budget") is False


def test_per_caller_tracking_uses_rolling_window(tmp_path):
    """Old calls outside the rolling window are pruned; different callers tracked separately."""
    orig_logs = gg._logs
    try:
        gg._logs = lambda: tmp_path / ".claude" / "logs"
        (tmp_path / ".claude" / "logs").mkdir(parents=True, exist_ok=True)

        now = 1_000_000.0
        # Caller A: old call outside window + new call
        # First, write old state with a caller whose timestamps are old
        old_time = now - gg.CALLER_WINDOW_DURATION - 100  # Outside the window
        state = {"callers": {"caller-a": [old_time]}}  # Very old timestamp
        (tmp_path / ".claude" / "logs" / "gh-gate.json").write_text(json.dumps(state))

        # Track a new call for caller-a: old timestamp should be pruned
        is_over = gg._track_caller_calls("caller-a", now)
        assert is_over is False  # Only the new call in window, well under limit

        # Caller B: different caller should not interfere with caller A's budget
        for i in range(gg.CALLER_CALL_LIMIT + 5):
            gg._track_caller_calls("caller-b", now + i * 0.1)

        # Read state: caller-b should be over, caller-a should still be low
        with gg._State() as st:
            caller_b_times = st.get("callers", {}).get("caller-b", [])
            caller_a_times = st.get("callers", {}).get("caller-a", [])
        assert len(caller_b_times) > gg.CALLER_CALL_LIMIT  # caller-b over budget
        assert len(caller_a_times) == 1  # caller-a unaffected (old pruned, only new one left)
    finally:
        gg._logs = orig_logs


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
