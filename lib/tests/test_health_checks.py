"""Tests for health_checks.py (ADR 0033). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_health_checks.py -v
"""
from __future__ import annotations
import json
import subprocess
import pytest
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import cron_health as ch  # noqa: E402
import health_checks as hc  # noqa: E402
import model_registry as mr  # noqa: E402


# ── token files ──────────────────────────────────────────────────────────

def test_check_token_files_flags_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "HOME", tmp_path)
    results = hc.check_token_files()
    assert all(r["severity"] == "red" for r in results)
    assert all("does not exist" in r["detail"] for r in results)


def test_check_token_files_flags_embedded_whitespace(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "HOME", tmp_path)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".oauth-token").write_text("sk-ant-oat01-abc\ndef")
    (tmp_path / ".claude" / ".gh-token").write_text("gho_validtoken")
    results = {r["id"]: r for r in hc.check_token_files()}
    assert results["token:oauth-token"]["severity"] == "red"
    assert "whitespace" in results["token:oauth-token"]["detail"]
    assert results["token:gh-token"]["severity"] == "green"


def test_check_token_files_green_when_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "HOME", tmp_path)
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / ".oauth-token").write_text("sk-ant-oat01-cleantoken\n")
    (tmp_path / ".claude" / ".gh-token").write_text("gho_cleantoken\n")
    results = hc.check_token_files()
    assert all(r["severity"] == "green" for r in results)


# ── dispatch lock ────────────────────────────────────────────────────────

def test_check_dispatch_lock_green_when_no_file(tmp_path):
    result = hc.check_dispatch_lock(state_path=tmp_path / "nope.json")
    assert result["severity"] == "green"


def test_check_dispatch_lock_green_when_idle(tmp_path):
    p = tmp_path / "dispatch-state.json"
    p.write_text(json.dumps({"busy": False}))
    assert hc.check_dispatch_lock(state_path=p)["severity"] == "green"


def test_check_dispatch_lock_red_after_15_days():
    # The exact incident: a lock left busy since before the mac-mini's
    # 2026-09-15 crash, still busy 2026-09-30 when found live.
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "dispatch-state.json"
        stale = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()
        p.write_text(json.dumps({"busy": True, "task": "ticket #30", "started_at": stale}))
        result = hc.check_dispatch_lock(state_path=p)
    assert result["severity"] == "red"
    assert "ticket #30" in result["detail"]


def test_check_dispatch_lock_yellow_in_warning_window():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "dispatch-state.json"
        aged = (datetime.now(timezone.utc) - timedelta(minutes=60)).isoformat()
        p.write_text(json.dumps({"busy": True, "task": "t", "started_at": aged}))
        result = hc.check_dispatch_lock(state_path=p)
    assert result["severity"] == "yellow"


def test_check_dispatch_lock_green_shortly_after_start():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "dispatch-state.json"
        fresh = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        p.write_text(json.dumps({"busy": True, "task": "t", "started_at": fresh}))
        result = hc.check_dispatch_lock(state_path=p)
    assert result["severity"] == "green"


# ── coverage / auto-discovery ────────────────────────────────────────────

def test_coverage_flags_jobs_with_no_registered_check(monkeypatch):
    monkeypatch.setattr(hc, "discover_launchd_jobs",
                        lambda: ["daily-digest", "ticket-pipeline", "auto-fix"])
    results = [{"id": "cron:daily-digest", "severity": "green"}]
    cov = hc.coverage(results)
    assert cov["total"] == 3
    assert cov["covered"] == 1
    assert set(cov["unmonitored_jobs"]) == {"ticket-pipeline", "auto-fix"}
    assert cov["fraction"] == round(1 / 3, 2)


def test_coverage_full_when_everything_discovered_has_a_check(monkeypatch):
    monkeypatch.setattr(hc, "discover_launchd_jobs", lambda: ["daily-digest"])
    cov = hc.coverage([{"id": "cron:daily-digest", "severity": "green"}])
    assert cov["fraction"] == 1.0
    assert cov["unmonitored_jobs"] == []


def test_plist_label_to_job_name_strips_known_prefixes():
    assert hc._plist_label_to_job_name("com.marvin.ticket-pipeline") == "ticket-pipeline"
    assert hc._plist_label_to_job_name("com.giles.tidy-agent") == "tidy-agent"
    assert hc._plist_label_to_job_name("com.apple.something") == "com.apple.something"


# ── cron job log scan (wraps cron_health.check_job -- its own offset-
# tracking behavior is already covered by exercising it through here) ───

def test_check_cron_job_log_establishes_baseline_on_first_run(tmp_path, monkeypatch):
    # cron_health.check_job()'s own documented behavior: first-ever run for
    # a log establishes a baseline offset and does NOT report pre-existing
    # history as new -- exercised here since my earlier naive
    # reimplementation regressed exactly this.
    monkeypatch.setattr(ch, "HOME", tmp_path)
    log_dir = tmp_path / ".claude" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "daily-digest.log").write_text("old stuff")
    (log_dir / "daily-digest-error.log").write_text("Traceback: old pre-existing failure\n")
    state = {}
    now = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    result = hc.check_cron_job_log("daily-digest", state, now)
    assert result["severity"] == "green"


def test_check_cron_job_log_flags_genuinely_new_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "HOME", tmp_path)
    log_dir = tmp_path / ".claude" / "logs"
    log_dir.mkdir(parents=True)
    err = log_dir / "daily-digest-error.log"
    (log_dir / "daily-digest.log").write_text("")
    err.write_text("")
    state = {}
    now = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    hc.check_cron_job_log("daily-digest", state, now)  # baseline run
    err.write_text("Traceback: a real new failure\n")
    result = hc.check_cron_job_log("daily-digest", state, now)
    assert result["severity"] == "red"


def test_check_cron_job_log_returns_none_for_unmapped_job():
    assert hc.check_cron_job_log("some-job-with-no-known-logs", {}, datetime.now(timezone.utc)) is None


# ── machine reachability: a closed laptop is asleep, not broken ─────────────
# The Health tab marked the MacBook red whenever it was unreachable, i.e. every
# time the lid was closed. Red is supposed to mean "needs your immediate
# attention", so a normal lid-close taught the dashboard to cry wolf.
# Classification: kind=laptop + Tailscale reports it OFFLINE recently => "asleep"
# (neutral); online-but-unreachable or an always-on desktop down => red.

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
H = 3600


def _peer(online, hours_ago=None):
    return {"online": online,
            "last_seen": None if hours_ago is None else NOW - timedelta(hours=hours_ago)}


def test_laptop_offline_recently_is_asleep_not_red():
    sev, detail = hc.classify_unreachable("laptop", _peer(False, hours_ago=3), NOW)
    assert sev == "asleep"
    assert "3" in detail


def test_laptop_offline_with_unknown_last_seen_is_still_asleep():
    sev, _ = hc.classify_unreachable("laptop", _peer(False, hours_ago=None), NOW)
    assert sev == "asleep"


def test_laptop_offline_for_days_escalates_to_yellow_not_silently_asleep_forever():
    sev, detail = hc.classify_unreachable("laptop", _peer(False, hours_ago=24 * 5), NOW)
    assert sev == "yellow"
    assert "5" in detail


def test_laptop_online_on_tailscale_but_ssh_failing_is_red():
    # Awake and on the network yet unreachable is a genuine fault, not a lid.
    sev, _ = hc.classify_unreachable("laptop", _peer(True), NOW)
    assert sev == "red"


def test_always_on_desktop_offline_is_red():
    sev, _ = hc.classify_unreachable("desktop", _peer(False, hours_ago=3), NOW)
    assert sev == "red"


def test_laptop_with_no_tailscale_state_is_yellow_not_red_and_not_asleep():
    sev, detail = hc.classify_unreachable("laptop", None, NOW)
    assert sev == "yellow"
    assert "cannot tell" in detail.lower() or "can't tell" in detail.lower()


def test_desktop_with_no_tailscale_state_stays_red():
    sev, _ = hc.classify_unreachable("desktop", None, NOW)
    assert sev == "red"


def test_always_on_device_within_grace_period_is_yellow():
    sev, detail = hc.classify_unreachable("desktop", _peer(False, hours_ago=1), NOW, grace_hours=2)
    assert sev == "yellow"
    assert "grace" in detail.lower()


def test_always_on_device_past_grace_period_is_red():
    sev, detail = hc.classify_unreachable("desktop", _peer(False, hours_ago=3), NOW, grace_hours=2)
    assert sev == "red"
    assert "always-on" in detail.lower()


def test_grace_period_clamps_negative_time_to_zero():
    # Clock skew: now is before last_seen, which shouldn't happen
    future_peer = {"online": False, "last_seen": NOW + timedelta(hours=1)}
    sev, detail = hc.classify_unreachable("desktop", future_peer, NOW, grace_hours=2)
    assert sev == "yellow"  # Within grace (0 hours)


def test_check_machine_reachability_reports_asleep_for_a_closed_laptop(monkeypatch):
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {
        "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "lap"}})

    class Fail:
        returncode = 255
        stderr = "ssh: connect to host lap port 22: Operation timed out"

    monkeypatch.setattr(hc.subprocess, "run", lambda *a, **k: Fail())
    monkeypatch.setattr(hc, "_tailscale_peer", lambda host: _peer(False, hours_ago=2))
    monkeypatch.setattr(hc, "_now", lambda: NOW)

    [r] = hc.check_machine_reachability()
    assert r["severity"] == "asleep"
    assert r["id"] == "machine:macbook-pro-1"


def test_asleep_does_not_make_the_overall_status_red_or_yellow():
    assert hc.overall_severity(["green", "asleep", "green"]) == "green"
    assert hc.overall_severity(["green", "asleep", "red"]) == "red"
    assert hc.overall_severity(["yellow", "asleep"]) == "yellow"


def test_tailscale_peer_parses_online_state_and_last_seen(monkeypatch):
    payload = json.dumps({"Peer": {
        "k1": {"HostName": "Lap", "DNSName": "lap.tail1.ts.net.", "Online": False,
               "LastSeen": "2026-10-02T09:00:00Z"},
        "k2": {"HostName": "other", "DNSName": "other.tail1.ts.net.", "Online": True,
               "LastSeen": "0001-01-01T00:00:00Z"}}})

    class R:
        returncode = 0
        stdout = payload

    monkeypatch.setattr(hc.subprocess, "run", lambda *a, **k: R())
    peer = hc._tailscale_peer("lap")
    assert peer["online"] is False
    assert peer["last_seen"] == datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
    assert hc._tailscale_peer("nope") is None


# ── sync / parity health: measured on BOTH machines, in time not commits ────
# repo integrity only inspected the local machine, so the laptop's 7 leftover
# stashes (which make code_sync REFUSE to run) never showed on the dashboard
# while ~/.agents quietly drifted. One state reader runs locally or over ssh and
# one pure evaluator judges it.

def _state(**kw):
    base = {"head": "abc1234", "stashes": 0, "stash_files": [], "conflicts": 0, "fetch_ok": True,
            "behind": 0, "behind_oldest_ts": None, "ahead": 0, "ahead_oldest_ts": None}
    base.update(kw)
    return base


def _ago(hours):
    return int((NOW - timedelta(hours=hours)).timestamp())


def test_parse_repo_state_reads_key_value_output():
    text = "head=abc1234\nstashes=7\nstash_files=file1.txt|file2.txt|\nconflicts=0\nfetch_ok=1\nbehind=2\nbehind_oldest_ts=1759000000\nahead=0\nahead_oldest_ts=\n"
    st = hc.parse_repo_state(text)
    assert st["head"] == "abc1234" and st["stashes"] == 7 and st["fetch_ok"] is True
    assert st["behind"] == 2 and st["behind_oldest_ts"] == 1759000000
    assert st["ahead_oldest_ts"] is None
    assert st["stash_files"] == ["file1.txt", "file2.txt"]


def test_evaluate_repo_sync_green_when_converged_and_clean():
    sev, detail, _ = hc.evaluate_repo_sync(_state(), NOW)
    assert sev == "green"


def test_evaluate_repo_sync_stashes_block_sync_and_are_flagged():
    sev, detail, value = hc.evaluate_repo_sync(_state(stashes=7, stash_files=["file1.txt", "file2.txt"]), NOW)
    assert sev == "red"
    assert "7" in detail and "block" in detail.lower()
    assert "file1.txt" in detail and "file2.txt" in detail
    assert value == 7


def test_evaluate_repo_sync_conflict_is_red():
    sev, _, _ = hc.evaluate_repo_sync(_state(conflicts=1), NOW)
    assert sev == "red"


def test_evaluate_repo_sync_behind_is_judged_by_age_of_oldest_missing_commit():
    assert hc.evaluate_repo_sync(_state(behind=1, behind_oldest_ts=_ago(0.5)), NOW)[0] == "green"
    assert hc.evaluate_repo_sync(_state(behind=3, behind_oldest_ts=_ago(5)), NOW)[0] == "yellow"
    sev, detail, _ = hc.evaluate_repo_sync(_state(behind=9, behind_oldest_ts=_ago(30)), NOW)
    assert sev == "red" and "30" in detail


def test_evaluate_repo_sync_unpushed_commits_age_the_same_way():
    assert hc.evaluate_repo_sync(_state(ahead=2, ahead_oldest_ts=_ago(5)), NOW)[0] == "yellow"
    assert hc.evaluate_repo_sync(_state(ahead=2, ahead_oldest_ts=_ago(30)), NOW)[0] == "red"


def test_evaluate_repo_sync_fetch_failure_is_yellow_not_silently_green():
    sev, detail, _ = hc.evaluate_repo_sync(_state(fetch_ok=False), NOW)
    assert sev == "yellow" and "fetch" in detail.lower()


def test_evaluate_repo_sync_reports_the_worst_condition():
    sev, detail, _ = hc.evaluate_repo_sync(_state(stashes=2, stash_files=["a.txt"], behind=9, behind_oldest_ts=_ago(40)), NOW)
    assert sev == "red"
    # Both stash and behind contribute to the red verdict
    assert "stash" in detail.lower() and "behind" in detail.lower()


def test_repo_state_script_against_real_git_repos(tmp_path):
    import subprocess as sp, shlex

    def g(cwd, *a):
        sp.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *a],
               check=True, capture_output=True)

    bare = tmp_path / "origin.git"
    sp.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    a, b = tmp_path / "a", tmp_path / "home" / "repo"
    sp.run(["git", "clone", "-q", str(bare), str(a)], check=True, capture_output=True)
    (a / "f").write_text("1"); g(a, "add", "."); g(a, "commit", "-qm", "one"); g(a, "push", "-q", "origin", "HEAD:main")
    (tmp_path / "home").mkdir()
    sp.run(["git", "clone", "-q", str(bare), str(b)], check=True, capture_output=True)
    (a / "f").write_text("2"); g(a, "add", "."); g(a, "commit", "-qm", "two"); g(a, "push", "-q", "origin", "HEAD:main")
    (b / "g").write_text("x"); g(b, "add", "."); g(b, "commit", "-qm", "local-only")
    (b / "h").write_text("y"); g(b, "stash", "push", "-u", "-q", "-m", "left over")

    out = sp.run(["bash", "-s"], input=hc.repo_state_script("repo"), capture_output=True, text=True,
                 env={"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin:/opt/homebrew/bin"})
    st = hc.parse_repo_state(out.stdout)
    assert st["fetch_ok"] is True
    assert st["behind"] == 1 and st["behind_oldest_ts"] is not None
    assert st["ahead"] == 1 and st["ahead_oldest_ts"] is not None
    assert st["stashes"] == 1


def test_check_repo_sync_everywhere_covers_local_and_reachable_remote(monkeypatch):
    monkeypatch.setattr(hc, "SYNCED_REPOS", {"~/.agents": ".agents"})
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {
        "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "lap"}})
    monkeypatch.setattr(hc, "_now", lambda: NOW)
    calls = []

    def runner(target, rel):
        calls.append((target, rel))
        return "head=abc\nstashes=7\nconflicts=0\nfetch_ok=1\nbehind=0\nbehind_oldest_ts=\nahead=0\nahead_oldest_ts=\n" \
            if target == "lap" else "head=abc\nstashes=0\nconflicts=0\nfetch_ok=1\nbehind=0\nbehind_oldest_ts=\nahead=0\nahead_oldest_ts=\n"

    reach = {"machine:macbook-pro-1": "green"}
    results = hc.check_repo_sync_everywhere(reach, runner=runner)

    by_id = {r["id"]: r for r in results}
    assert by_id["repo:sync:~/.agents@mac-mini-1"]["severity"] == "green"
    assert by_id["repo:sync:~/.agents@macbook-pro-1"]["severity"] == "yellow"
    assert ("lap", ".agents") in calls


def test_check_repo_sync_everywhere_marks_an_asleep_laptop_asleep_not_failed(monkeypatch):
    monkeypatch.setattr(hc, "SYNCED_REPOS", {"~/.agents": ".agents"})
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {
        "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "lap"}})
    monkeypatch.setattr(hc, "_now", lambda: NOW)
    local = "head=abc\nstashes=0\nconflicts=0\nfetch_ok=1\nbehind=0\nbehind_oldest_ts=\nahead=0\nahead_oldest_ts=\n"
    runner = lambda target, rel: local

    results = hc.check_repo_sync_everywhere({"machine:macbook-pro-1": "asleep"}, runner=runner)

    remote = [r for r in results if r["id"].endswith("@macbook-pro-1")][0]
    assert remote["severity"] == "asleep"


# ── pipeline circuit breaker is visible on the dashboard ────────────────────

def test_pipeline_breaker_check_is_green_when_not_tripped(monkeypatch):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None: [])
    r = hc.check_pipeline_breaker()
    assert r["id"] == "pipeline:breaker" and r["severity"] == "green"


def test_pipeline_breaker_check_is_red_and_names_the_signature_and_tickets_when_tripped(monkeypatch):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None: [
        {"signature": "measure:vitest-no-summary", "tickets": [32, 35, 37],
         "first_seen": "2026-10-02T01:00:00+00:00", "last_seen": "2026-10-02T01:02:00+00:00", "example": "e"}])
    r = hc.check_pipeline_breaker()
    assert r["severity"] == "red"
    assert "measure:vitest-no-summary" in r["detail"]
    assert "32" in r["detail"] and "paused" in r["detail"].lower()


# ── missing execution profiles for projects with ready tickets ─────────────────
# A project with ready-for-agent tickets but no profile will never dispatch.

def test_missing_profiles_empty_when_no_repos(monkeypatch):
    import ticket_agents
    monkeypatch.setattr(ticket_agents, "board_repos", lambda: [])
    results = hc.check_missing_profiles()
    assert results == []


def test_missing_profiles_red_when_ready_tickets_but_no_profile(tmp_path, monkeypatch):
    import ticket_agents
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    monkeypatch.setattr(ticket_agents, "ready_elsewhere", lambda snapshot, executable=None: {"owner/project1": 1})
    monkeypatch.setattr(ticket_agents, "collect", lambda repos, gh=None: {})
    monkeypatch.setattr(ticket_agents, "board_repos", lambda: ["owner/project1"])
    monkeypatch.setattr(ticket_agents, "_gh", None)

    results = hc.check_missing_profiles(profiles_dir=profiles_dir)
    assert len(results) == 1
    r = results[0]
    assert r["severity"] == "red"
    assert r["id"] == "profile:missing:owner/project1"
    assert r["label"] == "owner/project1"
    assert r["value"] == 1
    assert "ready-for-agent" in r["detail"].lower() or "ready" in r["detail"].lower()
    assert "no execution profile" in r["detail"].lower()


def test_missing_profiles_clears_when_profile_exists(tmp_path, monkeypatch):
    import ticket_agents
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    profile_file = profiles_dir / "project1.json"
    profile_file.write_text('{"repo": "owner/project1", "verify": [{"id": "test", "command": "echo ok"}]}')

    monkeypatch.setattr(ticket_agents, "ready_elsewhere", lambda snapshot, executable=None: {"owner/project1": 2})
    monkeypatch.setattr(ticket_agents, "collect", lambda repos, gh=None: {})
    monkeypatch.setattr(ticket_agents, "board_repos", lambda: ["owner/project1"])
    monkeypatch.setattr(ticket_agents, "_gh", None)

    results = hc.check_missing_profiles(profiles_dir=profiles_dir)
    assert not results


def test_missing_profiles_multiple_projects_sorted(tmp_path, monkeypatch):
    import ticket_agents
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    monkeypatch.setattr(ticket_agents, "ready_elsewhere", lambda snapshot, executable=None: {"zebra/p": 1, "apple/p": 2})
    monkeypatch.setattr(ticket_agents, "collect", lambda repos, gh=None: {})
    monkeypatch.setattr(ticket_agents, "board_repos", lambda: ["zebra/p", "apple/p"])
    monkeypatch.setattr(ticket_agents, "_gh", None)

    results = hc.check_missing_profiles(profiles_dir=profiles_dir)
    assert len(results) == 2
    assert results[0]["label"] == "apple/p"
    assert results[1]["label"] == "zebra/p"


def test_missing_profiles_counts_tickets_per_repo(tmp_path, monkeypatch):
    import ticket_agents
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    monkeypatch.setattr(ticket_agents, "ready_elsewhere", lambda snapshot, executable=None: {"owner/project": 3})
    monkeypatch.setattr(ticket_agents, "collect", lambda repos, gh=None: {})
    monkeypatch.setattr(ticket_agents, "board_repos", lambda: ["owner/project"])
    monkeypatch.setattr(ticket_agents, "_gh", None)

    results = hc.check_missing_profiles(profiles_dir=profiles_dir)
    assert len(results) == 1
    assert results[0]["value"] == 3


def test_missing_profiles_snapshot_passed_directly(tmp_path, monkeypatch):
    import ticket_agents
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()

    monkeypatch.setattr(ticket_agents, "ready_elsewhere", lambda snapshot, executable=None: {"owner/project": 5})
    board_repos_called = []
    collect_called = []
    monkeypatch.setattr(ticket_agents, "board_repos", lambda: (board_repos_called.append(True), [])[1])
    monkeypatch.setattr(ticket_agents, "collect", lambda repos, gh=None: (collect_called.append(True), {})[1])

    results = hc.check_missing_profiles(snapshot={}, profiles_dir=profiles_dir)

    assert not board_repos_called
    assert not collect_called
    assert len(results) == 1
    assert results[0]["value"] == 5


# ── per-machine state that silently rots: dashboard build + GitHub credential ──
# 2026-10-02: Approve "didn't merge" on the laptop for TWO reasons nothing watched:
# its installed dashboard app was a month behind the code (it only rebuilds where a
# merge happened), and its GitHub credential had expired. The existing token check
# only verified the file EXISTS, not that the token works.

def _mstate(**kw):
    base = {"app_built_ts": int((NOW - timedelta(hours=1)).timestamp()),
            "dashboard_commit_ts": int((NOW - timedelta(hours=3)).timestamp()),
            "webhook_server_start_ts": int((NOW - timedelta(hours=1)).timestamp()),
            "webhook_commit_ts": int((NOW - timedelta(hours=3)).timestamp()),
            "gh_token": "ok"}
    base.update(kw)
    return base


def test_parse_machine_state_reads_key_value_output():
    st = hc.parse_machine_state("app_built_ts=1759000000\ndashboard_commit_ts=1759100000\ngh_token=invalid\n")
    assert st["app_built_ts"] == 1759000000 and st["dashboard_commit_ts"] == 1759100000 and st["gh_token"] == "invalid"
    assert "docs_access" not in st and "brain_data_ts" not in st  # both checks dropped (Health P0)


def test_parse_machine_state_missing_app_is_none():
    st = hc.parse_machine_state("app_built_ts=\ndashboard_commit_ts=5\ngh_token=ok\n")
    assert st["app_built_ts"] is None


def test_build_is_green_when_the_app_is_at_least_as_new_as_the_latest_dashboard_commit():
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_mstate(), NOW))
    assert res["dashboard:build"][0] == "green"


def test_build_is_yellow_when_a_few_hours_behind_and_red_when_a_day_or_more_behind():
    two = hc.evaluate_machine_state(_mstate(app_built_ts=int((NOW - timedelta(hours=9)).timestamp()),
                                            dashboard_commit_ts=int((NOW - timedelta(hours=3)).timestamp())), NOW)
    assert dict((k, s) for k, s, _ in two)["dashboard:build"] == "yellow"
    old = hc.evaluate_machine_state(_mstate(app_built_ts=int((NOW - timedelta(days=32)).timestamp()),
                                            dashboard_commit_ts=int((NOW - timedelta(hours=1)).timestamp())), NOW)
    sev, detail = [(s, d) for k, s, d in old if k == "dashboard:build"][0]
    assert sev == "red" and "31" in detail or "32" in detail


def test_missing_app_is_yellow_not_silently_green():
    res = dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(app_built_ts=None), NOW))
    assert res["dashboard:build"] == "yellow"


def test_invalid_github_token_is_red_and_says_what_breaks():
    sev, detail = [(s, d) for k, s, d in hc.evaluate_machine_state(_mstate(gh_token="invalid"), NOW) if k == "auth:gh"][0]
    assert sev == "red"
    assert "merge" in detail.lower()


def test_missing_github_token_file_is_yellow_and_valid_is_green():
    assert dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(gh_token="missing"), NOW))["auth:gh"] == "yellow"
    assert dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(gh_token="ok"), NOW))["auth:gh"] == "green"


def test_webhook_build_is_green_when_the_server_is_at_least_as_new_as_the_latest_webhook_commit():
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_mstate(), NOW))
    assert res.get("webhook:build", ("green", ""))[0] == "green"


def test_webhook_build_is_yellow_when_a_few_hours_behind_and_red_when_a_day_or_more_behind():
    two = hc.evaluate_machine_state(_mstate(webhook_server_start_ts=int((NOW - timedelta(hours=9)).timestamp()),
                                            webhook_commit_ts=int((NOW - timedelta(hours=3)).timestamp())), NOW)
    res = dict((k, s) for k, s, _ in two)
    assert res.get("webhook:build") == "yellow"
    old = hc.evaluate_machine_state(_mstate(webhook_server_start_ts=int((NOW - timedelta(days=32)).timestamp()),
                                            webhook_commit_ts=int((NOW - timedelta(hours=1)).timestamp())), NOW)
    sev, detail = [(s, d) for k, s, d in old if k == "webhook:build"][0]
    assert sev == "red" and ("31" in detail or "32" in detail)


def test_webhook_build_is_yellow_when_server_is_not_running():
    res = dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(webhook_server_start_ts=None), NOW))
    assert res.get("webhook:build") == "yellow"


def test_webhook_build_skips_when_there_is_no_webhook_commit_to_compare_against():
    res = dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(webhook_commit_ts=None), NOW))
    assert "webhook:build" not in res


def test_check_machine_state_everywhere_covers_every_device_and_marks_asleep(monkeypatch):
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {
        "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "lap"}})
    monkeypatch.setattr(hc, "_now", lambda: NOW)
    good = f"app_built_ts={int((NOW - timedelta(hours=1)).timestamp())}\ndashboard_commit_ts={int((NOW - timedelta(hours=2)).timestamp())}\ngh_token=ok\n"
    bad = f"app_built_ts={int((NOW - timedelta(days=30)).timestamp())}\ndashboard_commit_ts={int((NOW - timedelta(hours=2)).timestamp())}\ngh_token=invalid\n"

    results = hc.check_machine_state_everywhere({"machine:macbook-pro-1": "green"},
                                                runner=lambda target, script: good if target is None else bad)
    by_id = {r["id"]: r["severity"] for r in results}
    assert by_id["dashboard:build@mac-mini-1"] == "green"
    assert by_id["dashboard:build@macbook-pro-1"] == "red"
    assert by_id["auth:gh@macbook-pro-1"] == "red"

    asleep = hc.check_machine_state_everywhere({"machine:macbook-pro-1": "asleep"}, runner=lambda t, s: good)
    assert {r["severity"] for r in asleep if r["id"].endswith("@macbook-pro-1")} == {"asleep"}


# ── dashboard trigger coverage guard ────────────────────────────────────────

def _miss(at, topic="activity", key="o/r"):
    return json.dumps({"topic": topic, "key": key, "at": at.isoformat(), "note": "poll found a change no trigger announced"})


def test_trigger_check_is_green_with_no_log_or_no_recent_misses(tmp_path):
    now = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
    assert hc.check_trigger_coverage(tmp_path / "nope.jsonl", now=now)["severity"] == "green"
    log = tmp_path / "m.jsonl"
    log.write_text(_miss(now - timedelta(days=3)) + "\n")
    assert hc.check_trigger_coverage(log, now=now)["severity"] == "green"


def test_trigger_check_is_yellow_and_names_what_was_missed(tmp_path):
    now = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
    log = tmp_path / "m.jsonl"
    log.write_text("\n".join([_miss(now - timedelta(hours=1)), _miss(now - timedelta(hours=2), key="o/other"), "garbage"]) + "\n")
    r = hc.check_trigger_coverage(log, now=now)
    assert r["id"] == "triggers:missed" and r["severity"] == "yellow"
    assert r["value"] == 2 and "o/r" in r["detail"] and "o/other" in r["detail"]


# ── project catalog freshness ────────────────────────────────────────────────

def test_catalog_check_is_green_when_fresh_amber_when_stale_red_when_missing_or_ancient(tmp_path):
    now = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)
    f = tmp_path / "projects.dev.json"

    def write(age_h):
        f.write_text(json.dumps({"generated_at": (now - timedelta(hours=age_h)).isoformat(), "projects": [{}] * 30}))

    write(1)
    assert hc.check_catalog_fresh(f, now=now)["severity"] == "green"
    write(6)
    assert hc.check_catalog_fresh(f, now=now)["severity"] == "yellow"
    write(40)
    assert hc.check_catalog_fresh(f, now=now)["severity"] == "red"
    assert hc.check_catalog_fresh(tmp_path / "none.json", now=now)["severity"] == "yellow"
    r = hc.check_catalog_fresh(f, now=now)
    assert r["id"] == "catalog:fresh" and "30" in r["detail"]


def test_machine_state_parity_checks_the_desktop_background():
    st = hc.parse_machine_state("desktoplive=stopped\n")
    res = {k: s for k, s, _ in hc.evaluate_machine_state(_mstate(desktoplive=st["desktoplive"]), NOW)}
    assert res["desktoplive:running"] == "yellow"
    ok = {k: s for k, s, _ in hc.evaluate_machine_state(_mstate(desktoplive="running"), NOW)}
    assert ok["desktoplive:running"] == "green"


def test_job_placement_flags_missing_stray_and_unplaced_jobs():
    laptop_jobs = [j for j, w in hc.JOB_PLACEMENT.items() if w in ("both", "laptop")]
    assert hc.evaluate_job_placement(laptop_jobs, "laptop")[0] == "green"
    sev, detail = hc.evaluate_job_placement(laptop_jobs + ["architecture-review", "brand-new"], "laptop")
    assert sev == "yellow" and "architecture-review" in detail and "brand-new" in detail
    sev, detail = hc.evaluate_job_placement([j for j in laptop_jobs if j != "code-sync-push"], "laptop")
    assert sev == "yellow" and "missing: code-sync-push" in detail


# ── GitHub request budget (the pipeline, merge gate and dashboard all draw on one hourly allowance) ──

def _budget(remaining, limit=5000, reset="2026-10-06T05:00:00Z"):
    return lambda: {"limit": limit, "remaining": remaining, "resetAt": reset}


def test_github_budget_is_green_with_plenty_left():
    r = hc.check_github_budget(query=_budget(4200))
    assert r["id"] == "github:budget" and r["severity"] == "green"
    assert "4,200 of 5,000" in r["detail"] and "resets 05:00 UTC" in r["detail"]


def test_github_budget_warns_when_low_and_goes_red_near_empty():
    assert hc.check_github_budget(query=_budget(900))["severity"] == "yellow"
    assert hc.check_github_budget(query=_budget(150))["severity"] == "red"
    r = hc.check_github_budget(query=_budget(0))
    assert r["severity"] == "red" and "resets" in r["detail"]


def test_github_budget_says_so_when_exhausted_makes_the_query_itself_fail():
    def boom():
        raise RuntimeError("GraphQL: API rate limit already exceeded for user ID 1")
    r = hc.check_github_budget(query=boom)
    assert r["severity"] == "red" and "exhausted" in r["detail"].lower()


def test_github_budget_is_yellow_not_red_when_it_simply_cannot_be_read():
    def offline():
        raise RuntimeError("could not resolve host")
    r = hc.check_github_budget(query=offline)
    assert r["severity"] == "yellow"


# ── disk space: found 2026-10-06 the mac-mini at 94% full (13 GiB free) with nothing
# watching -- leaked pipeline worktrees, and iCloud then evicting the files jobs read.

def test_parse_machine_state_reads_disk_and_worktrees():
    st = hc.parse_machine_state("disk_free_kb=13631488\ndisk_total_kb=239075328\nworktrees_kb=41104384\nworktrees_n=33\n")
    assert st["disk_free_kb"] == 13631488 and st["disk_total_kb"] == 239075328
    assert st["worktrees_kb"] == 41104384 and st["worktrees_n"] == 33


@pytest.mark.parametrize("free_pct,expected", [(30, "green"), (15, "yellow"), (6, "red")])
def test_disk_space_severity_by_free_share(free_pct, expected):
    total = 100 * 1024 * 1024
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(
        _mstate(disk_free_kb=total * free_pct // 100, disk_total_kb=total, worktrees_kb=2 * 1024 * 1024, worktrees_n=4), NOW))
    sev, detail = res["disk:space"]
    assert sev == expected
    assert "GiB free" in detail and "4 pipeline worktrees" in detail


def test_no_disk_reading_means_no_disk_check():
    assert "disk:space" not in dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(), NOW))


# ── memory pressure (marvin#845): the Mini hung 2026-10-30 with five helpers and their builds at once. Each Mac's
# card says the kernel's pressure level, what the memory guard holds back, and what it refused and resumed today.

def _mg(**kw):
    base = {"level": "normal", "swap_used": 0, "waiting": [], "refused_24h": [], "resumed_24h": 0}
    base.update(kw)
    return "memory_guard=" + json.dumps(base) + "\n"


def test_parse_machine_state_reads_the_memory_guard_status():
    st = hc.parse_machine_state(_mg(level="warn", waiting=["seal: #170"]))
    assert st["memory_guard"]["level"] == "warn" and st["memory_guard"]["waiting"] == ["seal: #170"]


def test_unreadable_memory_guard_status_is_no_card_not_a_crash():
    assert hc.parse_machine_state("memory_guard={not json\n")["memory_guard"] is None
    assert hc.parse_machine_state("")["memory_guard"] is None
    assert "memory:pressure" not in dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(), NOW))


@pytest.mark.parametrize("level,waiting,expected", [
    ("normal", [], "green"), ("warn", [], "yellow"), ("critical", ["seal: #170"], "red"),
    # Normal with work still queued: the notification should have started it, so it is worth a look.
    ("normal", ["seal: #170"], "yellow")])
def test_memory_pressure_severity(level, waiting, expected):
    st = hc.parse_machine_state(_mg(level=level, waiting=waiting, swap_used=3 * 2**30))
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_mstate(memory_guard=st["memory_guard"]), NOW))
    sev, detail = res["memory:pressure"]
    assert sev == expected
    assert f"pressure {level}" in detail.lower()
    for w in waiting:
        assert w in detail


def test_memory_pressure_detail_says_what_waits_and_that_nothing_was_stopped():
    st = hc.parse_machine_state(_mg(level="warn", swap_used=3 * 2**30, waiting=["seal: #170", "PR #851"],
                                    refused_24h=["seal: #170", "PR #851"], resumed_24h=1))
    detail = dict((k, d) for k, _, d in hc.evaluate_machine_state(_mstate(memory_guard=st["memory_guard"]), NOW))["memory:pressure"]
    assert "3.0 GB of swap" in detail
    assert "2 waiting: seal: #170, PR #851" in detail
    assert "2 refused and 1 resumed in 24 h" in detail
    assert "nothing was stopped" in detail.lower()


def test_memory_pressure_card_is_labelled_on_every_mac():
    assert "memory:pressure" in hc.MACHINE_STATE_LABELS


# ── job exit codes: found 2026-10-06 the laptop tidy-agent failing nightly since 2026-07-13
# (PermissionError, no Full Disk Access) with nothing watching -- health-check runs on the
# mini and only scanned the mini's own logs. launchd's last exit code is read on every machine.

def test_parse_machine_state_reads_job_exits():
    st = hc.parse_machine_state("job_exits=com.giles.tidy-agent:-:1,com.marvin.desktoplive:1163:0,\n")
    assert st["job_exits"] == [("com.giles.tidy-agent", None, 1), ("com.marvin.desktoplive", 1163, 0)]


def test_job_that_last_exited_nonzero_and_is_not_running_is_red():
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(
        _mstate(job_exits=[("com.giles.tidy-agent", None, 1), ("com.marvin.daily-digest", None, 0)]), NOW))
    sev, detail = res["jobs:exit"]
    assert sev == "red"
    assert "com.giles.tidy-agent" in detail and "exit 1" in detail and "daily-digest" not in detail


def test_running_job_with_old_nonzero_status_is_green():
    # a KeepAlive job restarted by SIGTERM reports -15 while its new instance runs
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(
        _mstate(job_exits=[("com.marvin.dashboard-webhook", 10952, -15), ("com.giles.tidy-agent", None, 0)]), NOW))
    assert res["jobs:exit"][0] == "green"


def test_no_job_exit_reading_means_no_exit_check():
    assert "jobs:exit" not in dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(), NOW))


def test_machine_state_script_reports_giles_and_marvin_job_exits():
    assert "job_exits=" in hc._MACHINE_STATE_SCRIPT and "giles" in hc._MACHINE_STATE_SCRIPT


# ── main branch health ──

def test_main_is_green_when_its_last_check_passed(tmp_path):
    import json
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"sha": "abc1234", "ok": True, "failed": [], "summary": "1137 passed", "checked_at": hc._now().isoformat()}))
    r = hc.check_main_health(path=p)
    assert r["id"] == "main:green" and r["severity"] == "green" and "abc1234" in r["detail"]


def test_main_is_red_and_names_the_failing_tests(tmp_path):
    import json
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"sha": "def5678", "ok": False, "failed": ["tests/test_a.py::test_x"], "summary": "1 failed", "checked_at": hc._now().isoformat()}))
    r = hc.check_main_health(path=p)
    assert r["severity"] == "yellow"
    assert "fails only on" in r["detail"] and "tests/test_a.py::test_x" in r["detail"]


def test_main_health_is_yellow_when_never_checked_or_stale(tmp_path):
    import json
    assert hc.check_main_health(path=tmp_path / "missing.json")["severity"] == "yellow"
    p = tmp_path / "old.json"
    p.write_text(json.dumps({"sha": "a", "ok": True, "failed": [], "summary": "ok", "checked_at": (hc._now() - timedelta(days=2)).isoformat()}))
    assert hc.check_main_health(path=p)["severity"] == "yellow"


# ── parallel dispatch: keeping up with the queue ──────────────────────────────

def test_parallel_dispatch_green_when_off():
    settings = {"parallel": False, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": []}
    inflight = {"G-Eskayo/marvin": 0}
    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, lambda *a, **k: None)
    assert sev == "green" and "off" in detail.lower()


def test_parallel_dispatch_green_when_all_slots_busy():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1, "machine_slots": {"mac-mini-1": 2}}
    pools = {"G-Eskayo/marvin": [{"number": 1}]}
    inflight = {"G-Eskayo/marvin": 2}
    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, lambda *a, **k: None)
    assert sev == "green" and "2 of 2" in detail


def test_parallel_dispatch_green_when_nothing_waiting():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": []}
    inflight = {"G-Eskayo/marvin": 0}
    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, lambda *a, **k: None)
    assert sev == "green" and "nothing waiting" in detail.lower()


def test_parallel_dispatch_yellow_project_at_limit():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": [{"number": 1}]}
    inflight = {"G-Eskayo/marvin": 1}
    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, lambda *a, **k: None)
    assert sev == "yellow" and "project at its limit" in detail.lower()


def test_parallel_dispatch_yellow_guard_refusal():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": [{"number": 1}]}
    inflight = {"G-Eskayo/marvin": 0}
    refusals = ["disk 9 GB free on mac-mini-1, minimum 15"]

    def stub_select(profile, s, taken=None, local_base=0, refusals=None):
        if refusals is not None:
            refusals.extend(["disk 9 GB free on mac-mini-1, minimum 15"])
        return None

    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, stub_select)
    assert sev == "yellow" and "guard refusal" in detail


def test_parallel_dispatch_yellow_no_suitable_machine():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": [{"number": 1}]}
    inflight = {"G-Eskayo/marvin": 0}

    def stub_select(profile, s, taken=None, local_base=0, refusals=None):
        if refusals is not None:
            refusals.append("mac-mini-1 is full: 2 of 2 slots in use")
        return None

    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, stub_select)
    assert sev == "yellow" and "no suitable machine" in detail


def test_parallel_dispatch_yellow_nothing_eligible_on_unrecognized_refusal():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": [{"number": 1}]}
    inflight = {"G-Eskayo/marvin": 0}

    def stub_select(profile, s, taken=None, local_base=0, refusals=None):
        if refusals is not None:
            refusals.append("some unrecognized refusal shape")
        return None

    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, stub_select)
    assert sev == "yellow" and "nothing eligible" in detail


def test_classify_stall_reason_guard_refusal():
    assert hc._classify_stall_reason(["disk 9 GB free, minimum 15"]) == "guard refusal"
    assert hc._classify_stall_reason(["GitHub request budget 5% left, minimum 20%"]) == "guard refusal"
    assert hc._classify_stall_reason(["circuit breaker tripped for foo"]) == "guard refusal"
    assert hc._classify_stall_reason(["lacks tools: python"]) == "guard refusal"


def test_classify_stall_reason_no_suitable_machine():
    assert hc._classify_stall_reason([]) == "no suitable machine"
    assert hc._classify_stall_reason(["mac-mini-1 is full: 2 of 2 slots in use"]) == "no suitable machine"


def test_classify_stall_reason_nothing_eligible():
    assert hc._classify_stall_reason(["unknown refusal type"]) == "nothing eligible"


def test_parallel_dispatch_green_when_idle_slot_and_selectable():
    settings = {"parallel": True, "max_total": 2, "max_per_project": 1}
    pools = {"G-Eskayo/marvin": [{"number": 1}]}
    inflight = {"G-Eskayo/marvin": 0}

    def stub_select(profile, s, taken=None, local_base=0, refusals=None):
        return ("mac-mini-1", {"is_self": True})

    sev, detail = hc.evaluate_parallel_dispatch(settings, pools, inflight, 0, stub_select)
    assert sev == "green" and "idle slot" in detail.lower()


def test_run_all_includes_parallel_dispatch_check(monkeypatch):
    import dispatch_concurrency
    monkeypatch.setattr(dispatch_concurrency, "load", lambda path=None: {"parallel": False})
    out = hc.run_all()
    check_ids = {r["id"] for r in out["checks"]}
    assert "dispatch:parallel" in check_ids


# ── pipeline circuit breaker (cross-machine) ───────────────────────────────

def test_check_pipeline_breaker_includes_local_trips(monkeypatch):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None, project=None: [
        {"project": "G-Eskayo/marvin", "signature": "vitest-no-summary", "tickets": [32, 35],
         "first_seen": "2026-10-02T01:00:00+00:00", "last_seen": "2026-10-02T01:02:00+00:00", "example": "e"}])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    r = hc.check_pipeline_breaker()
    assert r["severity"] == "red"
    assert "paused" in r["detail"].lower()
    assert "vitest-no-summary" in r["detail"]
    assert "2026-10-02T01:00:00" in r["detail"]


def test_pipeline_breaker_remote_query_handles_unreachable_machines(monkeypatch):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {
        "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "lap"}})

    def fail_ssh(*a, **k):
        class Fail:
            returncode = 255
            stdout = ""
        return Fail()

    monkeypatch.setattr(hc.subprocess, "run", fail_ssh)
    r = hc.check_pipeline_breaker()
    assert r["severity"] == "green"


# ── sync stuck detection ────────────────────────────────────────────────────

def test_parse_sync_log_entries_extracts_machine_repo_and_status():
    text = """## 2026-10-02T12:00:00Z — push-sync (mac-mini-1) [~/.agents]
REFUSING to push due to unresolved merge conflict
## 2026-10-02T11:00:00Z — pull-sync (mac-mini-1) [~/.agents]
pulled successfully
## 2026-10-02T10:00:00Z — push-sync (macbook-pro-1) [~/.claude]
CONFLICT detected in working tree
"""
    entries = hc._parse_sync_log_entries(text)
    assert len(entries) == 3
    assert entries[0] == ("mac-mini-1", "~/.agents", "REFUSING to push due to unresolved merge conflict",
                          datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc))
    assert entries[1][2] == "pulled successfully"
    assert entries[2][1] == "~/.claude"


def test_check_sync_stuck_green_when_no_stuck_entries(monkeypatch, tmp_path):
    monkeypatch.setattr(hc, "HOME", tmp_path)
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "sync-log.md").write_text("""## 2026-10-02T12:00:00Z — push-sync (mac-mini-1) [~/.agents]
pushed successfully
""")
    results = hc.check_sync_stuck()
    assert not results


def test_check_sync_stuck_yellow_when_stuck_between_30min_and_4hours(monkeypatch, tmp_path):
    now = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(hc, "HOME", tmp_path)
    monkeypatch.setattr(hc, "_now", lambda: now)
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    (tmp_path / ".claude").mkdir()
    # Stuck for 1 hour, which is between 30min (yellow threshold) and 4 hours (red threshold)
    (tmp_path / ".claude" / "sync-log.md").write_text(f"""## {(now - timedelta(hours=1)).isoformat()} — push-sync (mac-mini-1) [~/.agents]
REFUSING to push due to unresolved conflict
""")
    results = hc.check_sync_stuck()
    assert len(results) == 1
    assert results[0]["severity"] == "yellow"
    assert "~/.agents" in results[0]["detail"]


def test_check_sync_stuck_red_when_stuck_over_4_hours(monkeypatch, tmp_path):
    now = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(hc, "HOME", tmp_path)
    monkeypatch.setattr(hc, "_now", lambda: now)
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    (tmp_path / ".claude").mkdir()
    # Stuck for 6 hours, which exceeds 4 hour red threshold
    (tmp_path / ".claude" / "sync-log.md").write_text(f"""## {(now - timedelta(hours=6)).isoformat()} — push-sync (mac-mini-1) [~/.agents]
CONFLICT in working tree
""")
    results = hc.check_sync_stuck()
    assert len(results) == 1
    assert results[0]["severity"] == "red"


def test_check_parallel_dispatch_calls_the_real_selector_with_its_keywords(monkeypatch):
    """Regression: the wrapper in check_parallel_dispatch named its params (s, t, l, rf) while
    evaluate_parallel_dispatch calls it with taken=/local_base=/refusals=, so every run raised
    TypeError and health-status.json was never written. Exercise the real wiring end to end."""
    import dispatch_concurrency
    import failure_breaker
    import project_profile as pp
    import ticket_pipeline as tp

    calls = []

    def real_shaped_select(profile, settings=None, taken=None, local_base=0, refusals=None):
        calls.append({"taken": taken, "local_base": local_base})
        return "mac-mini-1"

    monkeypatch.setattr(dispatch_concurrency, "load", lambda: {"parallel": True, "max_total": 2, "max_per_project": 1})
    monkeypatch.setattr(pp, "dispatchable_repos", lambda: [])
    monkeypatch.setattr(pp, "runnable_repos", lambda: [])
    monkeypatch.setattr(failure_breaker, "tripped", lambda: [])
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    monkeypatch.setattr(tp, "_inflight_by_repo", lambda repos: {r: 0 for r in repos})
    monkeypatch.setattr(tp, "_local_slots_used", lambda: 0)
    monkeypatch.setattr(tp, "_select_for_profile", real_shaped_select)

    result = hc.check_parallel_dispatch()

    assert calls, "selector was never reached"
    assert result["severity"] in {"green", "yellow", "red"}


# ── project tags (ADR 0060, #298) ───────────────────────────────────────────

def _tags(tmp_path, unclear=(), pending=0, at="2026-10-08T12:00:00+00:00"):
    f = tmp_path / "project-tags.json"
    f.write_text(json.dumps({"generated_at": at, "pending": pending, "unclear": list(unclear)}))
    return f


def test_project_tags_green_when_every_ticket_is_where_it_belongs(tmp_path):
    now = datetime(2026, 10, 8, 13, tzinfo=timezone.utc)
    assert hc.check_project_tags(_tags(tmp_path), now=now)["severity"] == "green"


def test_project_tags_lists_unclear_tickets_by_number_and_title(tmp_path):
    now = datetime(2026, 10, 8, 13, tzinfo=timezone.utc)
    u = {"repo": "G-Eskayo/marvin", "number": 7, "title": "APNs on the MARVIN page", "candidates": ["marvin-mobile", "portfolio-website-updater"]}
    r = hc.check_project_tags(_tags(tmp_path, [u]), now=now)
    assert r["severity"] == "yellow" and r["value"] == 1
    assert "marvin#7 APNs on the MARVIN page" in r["detail"] and "marvin-mobile or portfolio-website-updater" in r["detail"]


def test_project_tags_red_when_drift_grows(tmp_path):
    now = datetime(2026, 10, 8, 13, tzinfo=timezone.utc)
    assert hc.check_project_tags(_tags(tmp_path, pending=hc.PROJECT_TAGS_RED_AT), now=now)["severity"] == "red"


def test_project_tags_yellow_when_missing_or_stale(tmp_path):
    now = datetime(2026, 10, 8, 23, tzinfo=timezone.utc)
    assert hc.check_project_tags(tmp_path / "none.json", now=now)["severity"] == "yellow"
    assert "hours" in hc.check_project_tags(_tags(tmp_path), now=now)["detail"]


# ── GitHub gate (bin/gh) ────────────────────────────────────────────────────

def _gate(tmp_path, rows, state=None):
    log = tmp_path / "gh-calls.jsonl"
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))
    st = tmp_path / "gh-gate.json"
    st.write_text(json.dumps(state or {}))
    return log, st


def test_gh_gate_green_shows_who_used_github_in_the_last_hour(tmp_path):
    now = datetime(2026, 10, 8, 13, tzinfo=timezone.utc)
    t = now.timestamp()
    rows = [{"t": t - 60, "caller": "com.marvin.ticket-pipeline", "rc": 0}] * 3 + [{"t": t - 30, "caller": "MARVIN Metrics", "rc": 0},
            {"t": t - 7200, "caller": "old", "rc": 0}]
    r = hc.check_gh_gate(*_gate(tmp_path, rows), now=now)
    assert r["severity"] == "green" and r["value"] == 4
    assert "ticket-pipeline 3" in r["detail"] and "old" not in r["detail"]


def test_gh_gate_red_during_a_cooldown_and_yellow_after_refusals(tmp_path):
    now = datetime(2026, 10, 8, 13, tzinfo=timezone.utc)
    t = now.timestamp()
    rows = [{"t": t - 60, "caller": "x", "rc": 1, "refused": "burst"}, {"t": t - 50, "caller": "y", "rc": 75, "deferred": "defer"}]
    red = hc.check_gh_gate(*_gate(tmp_path, rows, {"cooldown_until": t + 90, "reason": "burst"}), now=now)
    assert red["severity"] == "red" and "cooling down" in red["detail"]
    yellow = hc.check_gh_gate(*_gate(tmp_path, rows, {"cooldown_until": t - 10}), now=now)
    assert yellow["severity"] == "yellow" and "1 refused" in yellow["detail"] and "1 deferred" in yellow["detail"]


def test_gh_gate_yellow_when_not_installed(tmp_path):
    r = hc.check_gh_gate(tmp_path / "none.jsonl", tmp_path / "none.json", now=datetime(2026, 10, 8, tzinfo=timezone.utc))
    assert r["severity"] == "yellow"


def test_missed_purposes_are_red_and_an_unreadable_list_is_yellow():
    red = hc.check_missed_purposes(lambda: [{"number": 277, "title": "Allow read-only tools", "state": "closed"}])
    assert red[0]["severity"] == "red" and "#277 Allow read-only tools" in red[0]["detail"]
    assert hc.check_missed_purposes(lambda: [])[0]["severity"] == "green"
    assert hc.check_missed_purposes(lambda: (_ for _ in ()).throw(OSError("rate limited")))[0]["severity"] == "yellow"


def test_output_contracts_reach_health(monkeypatch):
    import output_contracts
    monkeypatch.setattr(output_contracts, "health_findings", lambda: [{"id": "contract:x", "severity": "red"}])
    assert hc.check_output_contracts() == [{"id": "contract:x", "severity": "red"}]


# ── Seal Speak beta ingest (marvin#407) ──────────────────────────────────

SEAL_NOW = datetime(2026, 10, 13, 18, 0, tzinfo=timezone.utc)


def _seal_status(tmp_path, **over):
    d = {"generated_at": (SEAL_NOW - timedelta(minutes=5)).isoformat(), "ok": True, "error": None, "files_found": 2,
         "new_conversations": 0, "total_conversations": 7, "invalid": [], "last_report_at": "2026-10-13T11:41:27-06:00",
         "store_bad_lines": 0, **over}
    p = tmp_path / "status.json"
    p.write_text(json.dumps(d))
    return p


def _seal(path, installed=True):
    return hc.check_seal_beta_ingest(status_path=path, installed=installed, now=SEAL_NOW)


def test_seal_ingest_not_monitored_where_the_job_is_not_installed(tmp_path):
    assert _seal(tmp_path / "missing.json", installed=False) is None


def test_seal_ingest_installed_but_never_ran_is_yellow(tmp_path):
    r = _seal(tmp_path / "missing.json")
    assert r["severity"] == "yellow" and "not run" in r["detail"]


def test_seal_ingest_green_names_conversations_and_last_report(tmp_path):
    r = _seal(_seal_status(tmp_path))
    assert r["severity"] == "green" and "7 conversations" in r["detail"] and "last report" in r["detail"]


def test_seal_ingest_permission_denied_is_red_and_says_how_to_fix(tmp_path):
    r = _seal(_seal_status(tmp_path, ok=False, error={"kind": "permission", "detail": "macOS refused ... Full Disk Access is off"}))
    assert r["severity"] == "red" and "Full Disk Access" in r["detail"]


def test_seal_ingest_messages_missing_is_red(tmp_path):
    r = _seal(_seal_status(tmp_path, ok=False, error={"kind": "missing", "detail": "Attachments does not exist"}))
    assert r["severity"] == "red"


def test_seal_ingest_stale_run_is_yellow(tmp_path):
    r = _seal(_seal_status(tmp_path, generated_at=(SEAL_NOW - timedelta(hours=2)).isoformat()))
    assert r["severity"] == "yellow" and "last ran" in r["detail"]


def test_seal_ingest_recent_invalid_file_is_yellow_old_one_is_not(tmp_path):
    recent = {"file": "seal-feedback-9-x.json", "reason": "not valid JSON", "mtime": (SEAL_NOW - timedelta(days=1)).isoformat()}
    old = {**recent, "mtime": (SEAL_NOW - timedelta(days=30)).isoformat()}
    r = _seal(_seal_status(tmp_path, invalid=[recent]))
    assert r["severity"] == "yellow" and "seal-feedback-9-x.json" in r["detail"]
    assert _seal(_seal_status(tmp_path, invalid=[old]))["severity"] == "green"


def test_seal_ingest_garbage_status_file_is_yellow_not_a_crash(tmp_path):
    p = tmp_path / "status.json"
    for junk in ("{nope", "[]", json.dumps({"ok": True})):
        p.write_text(junk)
        assert _seal(p)["severity"] == "yellow"


def test_seal_ingest_no_reports_yet_is_still_green(tmp_path):
    r = _seal(_seal_status(tmp_path, total_conversations=0, files_found=0, last_report_at=None))
    assert r["severity"] == "green" and "no reports yet" in r["detail"]


def test_seal_ingest_says_today_or_how_many_days_ago(tmp_path):
    today = _seal(_seal_status(tmp_path, last_report_at=(SEAL_NOW - timedelta(hours=3)).isoformat()))
    assert "last report today" in today["detail"]
    old = _seal(_seal_status(tmp_path, last_report_at=(SEAL_NOW - timedelta(days=3, hours=1)).isoformat()))
    assert "last report 3 day(s) ago" in old["detail"]


# ── Recent errors (marvin#422) ───────────────────────────────────────────

ERR_NOW = datetime(2026, 10, 14, 15, 0, tzinfo=timezone.utc)


def _group(machine, source, cause, count, mins_ago):
    t = (ERR_NOW - timedelta(minutes=mins_ago)).isoformat()
    return {"machine": machine, "source": source, "cause": cause, "known": True, "message": "m", "raw": "r", "count": count, "first_t": t, "last_t": t}


def _errs(monkeypatch, local, remote, reach):
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "macbook-pro")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {"mac-mini": {"tailscale_hostname": "gils-mac-mini"}})
    return hc.check_recent_errors(reach, local=lambda: local, remote=remote, now=ERR_NOW)


def test_recent_errors_red_when_one_keeps_repeating_on_either_mac(monkeypatch):
    lock = _group("mac-mini", "sync:pull", "git is locked by a crashed command", 52, 5)
    results, groups = _errs(monkeypatch, [], lambda host: [lock], {"machine:mac-mini": "green"})
    by = {r["id"]: r for r in results}
    assert by["errors@mac-mini"]["severity"] == "red"
    assert "git is locked by a crashed command" in by["errors@mac-mini"]["detail"] and "×52" in by["errors@mac-mini"]["detail"]
    assert by["errors@macbook-pro"]["severity"] == "green"
    assert groups[0]["machine"] == "mac-mini" and groups[0]["severity"] == "red"


def test_recent_errors_amber_for_a_one_off_today(monkeypatch):
    g = _group("macbook-pro", "dashboard:mr:list", "no network, or GitHub unreachable", 1, 300)
    results, _ = _errs(monkeypatch, [g], lambda host: [], {"machine:mac-mini": "green"})
    assert {r["id"]: r["severity"] for r in results}["errors@macbook-pro"] == "yellow"


def test_an_unreachable_mac_is_unknown_not_clean(monkeypatch):
    results, _ = _errs(monkeypatch, [], lambda host: [], {"machine:mac-mini": "yellow"})
    r = {x["id"]: x for x in results}["errors@mac-mini"]
    assert r["severity"] == "yellow" and "can't read" in r["detail"]


def test_an_asleep_mac_is_asleep(monkeypatch):
    results, _ = _errs(monkeypatch, [], lambda host: [], {"machine:mac-mini": "asleep"})
    assert {x["id"]: x for x in results}["errors@mac-mini"]["severity"] == "asleep"


def test_a_remote_read_that_fails_is_unknown_not_clean(monkeypatch):
    def boom(host):
        raise OSError("ssh died")
    results, _ = _errs(monkeypatch, [], boom, {"machine:mac-mini": "green"})
    r = {x["id"]: x for x in results}["errors@mac-mini"]
    assert r["severity"] == "yellow" and "can't read" in r["detail"]


def test_groups_from_both_macs_are_newest_first(monkeypatch):
    a = _group("macbook-pro", "x", "a", 1, 50)
    b = _group("mac-mini", "y", "b", 1, 5)
    _, groups = _errs(monkeypatch, [a], lambda host: [b], {"machine:mac-mini": "green"})
    assert [g["cause"] for g in groups] == ["b", "a"]


def test_sync_stuck_streak_is_per_action_so_pushes_do_not_reset_a_failing_pull():
    # 26h of pull failures interleaved with optimistic "committed + pushed" push entries (2026-10-13/14).
    t0 = datetime(2026, 10, 13, 13, 0, tzinfo=timezone.utc)
    text = ""
    for i in range(0, 26 * 2):
        ts = (t0 + timedelta(minutes=30 * i)).isoformat()
        text += f"\n## {ts} — pull (mac-mini) [/Users/g/.agents]\nCONFLICT merging origin/main — merge aborted, tree left clean:\nfatal: Unable to create '/Users/g/.agents/.git/index.lock': File exists.\n"
        text += f"\n## {ts} — push (mac-mini) [/Users/g/.agents]\ncommitted + pushed 1 file(s)\n"
    now = t0 + timedelta(hours=26)
    results = hc.check_sync_stuck_from_text(text, now=now)
    assert any(r["severity"] == "red" for r in results), results


def test_sync_stuck_trusts_each_macs_entries_only_from_its_own_copy():
    # A stale copy of the other Mac's entries (its ~/.claude sync was broken) must not turn red here.
    t = datetime(2026, 10, 14, 15, 0, tzinfo=timezone.utc)
    stale_other = "".join(f"\n## {(t - timedelta(days=5, minutes=30 * i)).isoformat()} — pull (macbook-pro) [/r]\nREFUSING to run — 2 stash(es)\n" for i in range(20))
    mine_ok = f"\n## {(t - timedelta(minutes=5)).isoformat()} — pull (mac-mini) [/r]\nmerged a..b\n"
    assert hc.check_sync_stuck_from_text(stale_other + mine_ok, now=t, dev="mac-mini-1", only_machine="mac-mini") == []
    both = hc.check_sync_stuck_from_text(stale_other + mine_ok, now=t)
    assert [r["id"] for r in both] == ["sync:stuck:macbook-pro:/r:pull"]


def test_remote_machine_label_strips_the_registry_number():
    assert hc._remote_machine_label("mac-mini-1") == "mac-mini"
    assert hc._remote_machine_label("macbook-pro-12") == "macbook-pro"
    assert hc._remote_machine_label("kali") == "kali"


def test_a_profile_that_can_never_run_is_one_yellow_line(tmp_path):
    import json as _j
    import instance
    src = instance.path("config", "projects", "marvin-mobile.json")  # the owner's real profile, private (ADR 0071)
    if not src.exists():
        pytest.skip("needs the owner's instance; runs on the owner's machines")
    real = _j.loads(src.read_text())
    def prof(repo, dispatch, machines):
        return _j.dumps({**real, "repo": repo, "dispatch": dispatch, "machines": machines})
    (tmp_path / "a.json").write_text(prof("G-Eskayo/marvin-mobile", "on", []))
    (tmp_path / "b.json").write_text(prof("G-Eskayo/clarity-captions", "on", ["mac-mini-1"]))
    (tmp_path / "c.json").write_text(prof("G-Eskayo/paper-dive", "off", []))
    out = hc.check_unrunnable_profiles(profiles_dir=tmp_path)
    assert [r["id"] for r in out] == ["profile:no-machines:G-Eskayo/marvin-mobile"]
    assert out[0]["severity"] == "yellow" and "marvin-mobile.json lists no machines" in out[0]["detail"]
    assert hc.check_unrunnable_profiles(profiles_dir=tmp_path / "empty") == []


# ---- webhook-server uptime (pipeline review 2026-10-21, F14: "not running" while it served, on both Macs) ----

@pytest.mark.parametrize("etime,secs", [("00:07", 7), ("05:07", 307), ("01:09:48", 4188), ("3-02:00:00", 3 * 86400 + 7200),
                                        ("  12:00  ", 720), ("10-00:00:01", 864001)])
def test_ps_etime_is_turned_into_seconds(etime, secs):
    out = subprocess.run(["/usr/bin/awk", hc._ETIME_AWK], input=etime + "\n", capture_output=True, text=True, timeout=10)
    assert out.stdout.strip() == str(secs)


def test_no_ps_output_gives_no_seconds_so_the_check_says_not_running():
    out = subprocess.run(["/usr/bin/awk", hc._ETIME_AWK], input="", capture_output=True, text=True, timeout=10)
    assert out.stdout == ""


def test_the_machine_script_reads_a_real_process_uptime_with_this_machines_ps():
    """The real ps, not a fake: macOS ps has no `etimes`, which is how the false alarm happened."""
    import time
    assert "etimes" not in hc._MACHINE_STATE_SCRIPT
    line = next(l for l in hc._MACHINE_STATE_SCRIPT.splitlines() if "ELAPSED=$(" in l)
    child = subprocess.Popen(["sleep", "30"])
    try:
        time.sleep(1.2)
        snippet = f'WEBHOOK_PID={child.pid}\n{line}\necho "$ELAPSED"'
        out = subprocess.run(["/bin/sh", "-c", snippet], capture_output=True, text=True, timeout=10)
        assert out.stderr == ""
        assert 1 <= int(out.stdout.strip()) <= 20
    finally:
        child.kill()


def test_graphify_freshness_is_a_registered_health_check():
    # marvin#691: the code graph's staleness shows on the Health tab, next to the catalog check
    ids = [spec[0] for spec in hc.default_checks()]
    assert "graphify:fresh" in ids
    assert ids.index("graphify:fresh") == ids.index("catalog:fresh") + 1


def test_graphify_check_reports_nothing_on_a_machine_without_the_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "GRAPHIFY_REPO", tmp_path / "no-repo")
    assert hc.check_graphify_fresh() is None


# ── stale pipeline code shows on the breaker card (marvin#458) ─────────────────

STALE = {"state": "stale", "detail": "3 behind", "behind": 3, "oldest_hours": 72.4}


def test_breaker_card_is_red_with_the_fix_text_while_this_macs_code_is_stale(monkeypatch):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(fb, "code_freshness", lambda *a, **k: STALE)
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    r = hc.check_pipeline_breaker()
    assert r["severity"] == "red"
    assert "this Mac's MARVIN code is 3 commits behind main (oldest 72h): code sync is stuck; resolve it (see repo:sync)" in r["detail"]


def test_breaker_card_clears_by_itself_once_the_checkout_catches_up(monkeypatch):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    monkeypatch.setattr(fb, "code_freshness", lambda *a, **k: STALE)
    assert hc.check_pipeline_breaker()["severity"] == "red"
    monkeypatch.setattr(fb, "code_freshness", lambda *a, **k: {"state": "current", "detail": "", "behind": 0, "oldest_hours": None})
    assert hc.check_pipeline_breaker()["severity"] == "green"


def test_breaker_card_keeps_each_macs_stale_code_trip_apart(monkeypatch):
    # Two Macs stale at once are two problems to fix, not one merged row.
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(fb, "code_freshness", lambda *a, **k: STALE)
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {"other-mac": {"tailscale_hostname": "other"}})
    remote_trip = {"project": "*", "signature": fb.CODE_STALE_SIGNATURE, "machine": "other-mac", "tickets": [],
                   "first_seen": "2026-10-25T00:00:00+00:00", "last_seen": "x",
                   "fix": "this Mac's MARVIN code sync is stuck (stash); resolve it by hand (see repo:sync)"}
    r = hc.check_pipeline_breaker(remote=lambda host: [remote_trip])
    assert r["severity"] == "red" and r["value"] == 2
    assert "other-mac" in r["detail"] and "stash" in r["detail"] and "3 commits behind" in r["detail"]


def test_breaker_card_says_couldnt_measure_when_this_macs_freshness_is_unknown(monkeypatch):
    # Dispatch fails open on unknown, so the card must not claim all-clear: it says what it couldn't read.
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    monkeypatch.setattr(fb, "code_freshness", lambda *a, **k: {"state": "unknown", "detail": "no origin/main ref", "behind": None, "oldest_hours": None})
    r = hc.check_pipeline_breaker()
    assert r["severity"] == hc.UNKNOWN and "origin/main" in r["detail"]


def test_repo_state_script_without_fetch_never_fetches():
    assert "git fetch" in hc.repo_state_script(".agents") and "FETCH=1" in hc.repo_state_script(".agents")
    assert "FETCH=0" in hc.repo_state_script(".agents", fetch=False)


def test_memory_lint_is_a_registered_health_check():
    # marvin#695: broken memory links, index drift and conflict markers show on the Health tab
    ids = [spec[0] for spec in hc.default_checks()]
    assert "memory:lint" in ids
    assert ids.index("memory:lint") == ids.index("main:green") + 1


# ---- brief builder check ----

def test_check_brief_builder_reports_the_machine(tmp_path, monkeypatch):
    """check_brief_builder() reports green with machine and role when sidecar exists."""
    import morning_brief

    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    monkeypatch.setattr(morning_brief, "BRIEFS", briefs_dir)
    monkeypatch.setattr(morning_brief, "builder_of", lambda day: "mac-mini: primary")

    result = hc.check_brief_builder()
    assert result["severity"] == "green"
    assert "mac-mini: primary" in result["detail"]


def test_check_brief_builder_yellow_when_nothing_built_yet(tmp_path, monkeypatch):
    """check_brief_builder() reports yellow when no brief for today."""
    import morning_brief

    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    monkeypatch.setattr(morning_brief, "BRIEFS", briefs_dir)
    monkeypatch.setattr(morning_brief, "builder_of", lambda day: None)

    result = hc.check_brief_builder()
    assert result["severity"] == "yellow"
    assert "No brief built yet" in result["detail"]


def test_job_placement_reflects_the_new_ownership(monkeypatch):
    """JOB_PLACEMENT has the new ownership: mini for primary jobs, laptop for fallbacks."""
    # Check that the new assignments exist
    assert hc.JOB_PLACEMENT.get("daily-digest") == "mini"
    assert hc.JOB_PLACEMENT.get("daily-digest-fallback") == "laptop"
    assert hc.JOB_PLACEMENT.get("research-colony") == "mini"
    assert hc.JOB_PLACEMENT.get("research-colony-fallback") == "laptop"
    assert hc.JOB_PLACEMENT.get("morning-brief") == "mini"
    assert hc.JOB_PLACEMENT.get("morning-brief-fallback") == "laptop"


# ── a low disk result kicks off the sweep's rebuildable trims (2026-10-28), trigger-based: no loop of its own ─────

def _disk(dev, sev, detail=None):
    return {"id": f"disk:space@{dev}", "label": f"Disk space -- {dev}", "severity": sev,
            "detail": detail or "2 GiB free of 228 (1%)"}


def test_a_low_disk_result_runs_first_aid_on_that_mac_only(tmp_path):
    ran = []
    now = datetime(2026, 10, 28, 12, tzinfo=timezone.utc)
    checks = [_disk("mini", "red"), _disk("laptop", "green", "200 GiB free of 460 (43%)"), _disk("air", "yellow", "60 GiB free of 460 (13%)")]
    out = hc.react_to_low_disk(checks, run=lambda dev: ran.append(dev) or [{"ok": True, "changed": True, "detail": "freed 1 MiB"}],
                               stamp_path=tmp_path / "s.json", now=now)
    assert sorted(ran) == ["air", "mini"]
    assert {o["device"] for o in out} == {"air", "mini"}


@pytest.mark.parametrize("detail", ["machine unreachable (red) -- unverifiable", "could not read machine state: boom",
                                    "cannot check while the machine is asleep", ""])
def test_an_unmeasured_disk_result_never_triggers_a_trim(tmp_path, detail):
    ran = []
    checks = [{"id": "disk:space@mini", "severity": "yellow", "detail": detail}, {"id": "disk:space@x", "severity": "asleep", "detail": detail}]
    hc.react_to_low_disk(checks, run=lambda dev: ran.append(dev), stamp_path=tmp_path / "s.json")
    assert ran == []


def test_it_runs_at_most_once_an_hour_per_mac_and_again_after(tmp_path):
    ran = []
    t0 = datetime(2026, 10, 28, 12, tzinfo=timezone.utc)
    stamp = tmp_path / "s.json"
    run = lambda dev: ran.append(dev) or []
    hc.react_to_low_disk([_disk("mini", "red")], run=run, stamp_path=stamp, now=t0)
    hc.react_to_low_disk([_disk("mini", "red")], run=run, stamp_path=stamp, now=t0 + timedelta(minutes=15))
    assert ran == ["mini"]
    hc.react_to_low_disk([_disk("mini", "red")], run=run, stamp_path=stamp, now=t0 + timedelta(minutes=61))
    assert ran == ["mini", "mini"]


def test_a_failing_first_aid_or_a_corrupt_stamp_never_breaks_the_health_check(tmp_path):
    stamp = tmp_path / "s.json"
    for garbage in ("{not json", "[1, 2]", '{"mini": "yesterday"}'):
        stamp.write_text(garbage)
        out = hc.react_to_low_disk([_disk("mini", "red")], run=lambda dev: 1 / 0, stamp_path=stamp,
                                   now=datetime(2026, 10, 28, 12, tzinfo=timezone.utc))
        assert out[0]["device"] == "mini" and out[0]["ok"] is False and "ZeroDivisionError" in out[0]["detail"]


def test_the_default_runs_the_registered_step_on_that_mac(monkeypatch, tmp_path):
    import purpose_metrics as pm
    seen = []
    monkeypatch.setattr(pm, "first_aid_everywhere", lambda name, only=None: seen.append((name, only)) or [{"ok": True, "changed": False, "detail": "x", "mac": "mini"}])
    hc.react_to_low_disk([_disk("mini", "red")], stamp_path=tmp_path / "s.json")
    assert seen == [("disk-clear-rebuildable", {"mini"})]


# ── disk:activity (marvin#765): per Mac, what used the space since the last check and what the triggers freed ──

def _trig(trigger, freed, minutes_ago, **extra):
    return json.dumps({"ts": (NOW - timedelta(minutes=minutes_ago)).isoformat(), "trigger": trigger,
                       "freed_bytes": freed, **extra})


GiB_KB = 1048576


def test_parse_machine_state_reads_trigger_lines_and_the_last_check():
    text = ("disk_triggers=" + "\x1f".join([_trig("preflight", 0, 5, ok=False, what="helper a|b"), _trig("after-merge", 1, 3)])
            + f"\ndisk_last_check={int((NOW - timedelta(hours=1)).timestamp())} {20 * GiB_KB}\n")
    st = hc.parse_machine_state(text)
    assert len(st["disk_triggers"]) == 2 and json.loads(st["disk_triggers"][0])["what"] == "helper a|b"
    assert st["disk_last_check"] == (int((NOW - timedelta(hours=1)).timestamp()), 20 * GiB_KB)


def test_the_machine_script_reports_triggers_and_remembers_this_check():
    s = hc._MACHINE_STATE_SCRIPT
    assert "disk-triggers.jsonl" in s and "disk_triggers=" in s and "disk_last_check=" in s


def test_disk_activity_says_what_work_wrote_and_what_triggers_freed_since_the_last_check():
    st = _mstate(disk_free_kb=18 * GiB_KB, disk_total_kb=228 * GiB_KB,
                 disk_last_check=(int((NOW - timedelta(minutes=60)).timestamp()), 20 * GiB_KB),
                 disk_triggers=[_trig("after-merge", 3 * 2**30, 30), _trig("download-cache", 2**30, 10),
                                _trig("preflight", 2 * 2**30, 120)])
    res = {k: (s, d) for k, s, d in hc.evaluate_machine_state(st, NOW)}
    sev, detail = res["disk:activity"]
    assert sev == "green"
    # free fell 2 GB while the triggers gave back 4 GB, so work wrote 6 GB
    assert "work wrote 6.0 GB" in detail and "triggers freed 4.0 GB" in detail
    assert "after merge 3.0 GB" in detail and "download cache 1.0 GB" in detail
    assert "last 24 h: triggers freed 6.0 GB" in detail


def test_disk_activity_turns_yellow_when_work_was_refused_for_space():
    st = _mstate(disk_free_kb=3 * GiB_KB, disk_total_kb=228 * GiB_KB,
                 disk_triggers=[_trig("preflight", 0, 30, ok=False, what="helper Seal Speak: #60")])
    sev, detail = {k: (s, d) for k, s, d in hc.evaluate_machine_state(st, NOW)}["disk:activity"]
    assert sev == "yellow" and "refused for space" in detail and "helper Seal Speak: #60" in detail


def test_disk_activity_without_a_previous_check_still_reports_the_triggers():
    st = _mstate(disk_free_kb=30 * GiB_KB, disk_total_kb=228 * GiB_KB, disk_triggers=[_trig("after-merge", 2**30, 30)])
    sev, detail = {k: (s, d) for k, s, d in hc.evaluate_machine_state(st, NOW)}["disk:activity"]
    assert sev == "green" and "first reading" in detail and "last 24 h: triggers freed 1.0 GB" in detail


def test_no_disk_reading_means_no_activity_card():
    assert "disk:activity" not in dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(), NOW))


# ── pull-only nodes: their own mirror row, not the Mac repo probe (marvin#910) ─────────────────────────────────────

def test_repo_sync_probe_leaves_pull_only_nodes_to_the_mirror_row(monkeypatch):
    # The fetch-based probe re-ran mac-mini-2012's broken fetch and hung into "unverifiable" for 4 days.
    monkeypatch.setattr(hc, "SYNCED_REPOS", {"~/.claude": ".claude"})
    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {
        "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "lap"},
        "mac-mini-2012": {"os": "linux", "kind": "desktop", "tailscale_hostname": "mac-mini-2012"}})
    monkeypatch.setattr(hc, "_now", lambda: NOW)
    calls = []
    clean = "head=abc\nstashes=0\nconflicts=0\nfetch_ok=1\nbehind=0\nbehind_oldest_ts=\nahead=0\nahead_oldest_ts=\n"

    def runner(target, rel):
        calls.append(target)
        return clean

    results = hc.check_repo_sync_everywhere({"machine:macbook-pro-1": "green", "machine:mac-mini-2012": "green"},
                                            runner=runner)
    assert not any(r["id"].endswith("@mac-mini-2012") for r in results)
    assert "mac-mini-2012" not in calls and "lap" in calls


def test_the_sweep_runs_the_mirror_row_with_the_reachability_it_measured(monkeypatch):
    import mirror_health
    seen = {}
    monkeypatch.setattr(mirror_health, "check_mirror_sync_everywhere", lambda reach: seen.setdefault("reach", reach) and [])
    specs = {s[0]: s for s in hc.default_checks({"machine:mac-mini-2012": "green"})}
    assert "mirror:sync" in specs
    assert specs["mirror:sync"][3] == hc.CROSS_MACHINE_BUDGET_S
    specs["mirror:sync"][2]()
    assert seen["reach"] == {"machine:mac-mini-2012": "green"}


# Found 2026-10-30 (#640 inventory): evaluate_machine_state emitted disk:activity (#765) with no label, so labels[key]
# raised KeyError and the whole machine-state block (GitHub credential, builds, disk) became one "unknown" row.
def test_every_machine_state_key_has_a_label_and_an_unlabelled_one_breaks_nothing(monkeypatch):
    import inspect, re
    src = inspect.getsource(hc.evaluate_machine_state)
    emitted = set(re.findall(r'out\.append\(\("([a-z]+:[a-z-]+)"', src))
    assert emitted, "the key scan found nothing: evaluate_machine_state changed shape"
    assert emitted <= set(hc.MACHINE_STATE_LABELS), f"no label for {emitted - set(hc.MACHINE_STATE_LABELS)}"

    monkeypatch.setattr(hc.machine_profile, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    monkeypatch.setattr(hc, "_now", lambda: NOW)
    monkeypatch.setattr(hc, "evaluate_machine_state", lambda state, now: [("auth:gh", "green", "ok"), ("brand:new", "yellow", "x")])
    rows = {r["id"]: r for r in hc.check_machine_state_everywhere({}, runner=lambda t, s: "gh_token=ok\n")}
    assert rows["auth:gh@mac-mini-1"]["severity"] == "green"
    assert rows["brand:new@mac-mini-1"]["label"] == "brand:new -- mac-mini-1"


# ---- profile parity (marvin#1038) ----

def test_profile_parity_is_a_registered_health_check():
    ids = [spec[0] for spec in hc.default_checks()]
    assert "profile:parity" in ids
    assert ids.index("profile:parity") == ids.index("memory:claims") + 1


def test_memory_claims_is_a_registered_health_check_next_to_the_lint():
    ids = [spec[0] for spec in hc.default_checks()]
    assert ids.index("memory:claims") == ids.index("memory:lint") + 1


def test_profile_parity_reports_nothing_without_a_facts_file(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVIN_INSTANCE_DIR", str(tmp_path))
    assert hc.check_profile_parity() is None


def test_profile_parity_drift_turns_the_row_amber_with_the_field(tmp_path, monkeypatch):
    import profile_parity
    monkeypatch.setenv("MARVIN_INSTANCE_DIR", str(tmp_path))
    monkeypatch.setattr(profile_parity, "CACHE_PATH", tmp_path / "cache.json")
    page = tmp_path / "about.html"
    page.write_text("<p>Eagle Scout: 31 merit badges, 3 Eagle Palms</p>")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "public-profile.json").write_text(json.dumps({
        "facts": {"palms": {"value": 2}},
        "rules": [{"id": "p", "field": "Eagle Palms", "kind": "count", "fact": "palms", "pattern": r"\b(\w+) Eagle Palms?\b"}],
        "surfaces": [{"id": "site", "label": "Live site", "kind": "url", "public": True, "urls": [page.as_uri()]}]}))
    rows = hc.guarded("profile:parity", "Public profile matches everywhere", hc.check_profile_parity)
    assert rows[0]["severity"] == "yellow"
    assert "Live site" in rows[0]["detail"] and "Eagle Palms" in rows[0]["detail"]


# ── marvin#974: accounts ride the health sweep's schedule ───────────────────────────────────────────────────────────

def test_react_to_accounts_summarises_and_never_raises():
    rows = [{"state": "works"}, {"state": "works"}, {"state": "expiring"}]
    assert hc.react_to_accounts(lambda: {"accounts": rows}) == "1 expiring, 2 works"
    assert hc.react_to_accounts(lambda: {}).startswith("skipped")
    assert hc.react_to_accounts(lambda: 1 / 0).startswith("could not check accounts: ZeroDivisionError")


def test_the_health_sweep_entry_point_runs_the_accounts_check():
    import inspect
    assert "react_to_accounts()" in inspect.getsource(hc._cli)


# ── model availability (ollama runtime) ────────────────────────────────────

def test_query_ollama_models_remote_returns_none_on_ssh_failure(monkeypatch):
    """When SSH fails, should return None."""
    monkeypatch.setattr("subprocess.run",
                       lambda *a, **k: subprocess.CompletedProcess(a[0], returncode=1, stdout="", stderr="SSH failed"))
    result = hc._query_ollama_models_remote("test-host")
    assert result is None


def test_check_model_availability_green_when_no_ollama_models(tmp_path, monkeypatch):
    """If the registry has no ollama models, should be green."""
    # Mock the ModelRegistry to return empty capabilities
    class MockRegistry:
        def all(self):
            return {"capabilities": {}, "models": {}}
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    result = hc.check_model_availability()
    assert result["severity"] == "green"
    assert "no ollama models" in result["detail"]


def test_check_model_availability_unknown_when_no_machines_queried(tmp_path, monkeypatch):
    """If no machines can be queried, should be unknown."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b"]},
                "models": {"qwen2.5:7b": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: None)
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "unknown"
    assert "couldn't reach any machine" in result["detail"]


def test_check_model_availability_green_when_models_present_locally(tmp_path, monkeypatch):
    """When required models are on the local machine, should be green."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b"]},
                "models": {"qwen2.5:7b": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: ["qwen2.5:7b"])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "green"
    assert "all 1 ollama models present" in result["detail"]


def test_check_model_availability_green_with_model_variant(tmp_path, monkeypatch):
    """Model variants (e.g. qwen2.5:7b-instruct-q4_K_M) should match."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b"]},
                "models": {"qwen2.5:7b": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: ["qwen2.5:7b-instruct-q4_K_M"])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "green"


def test_check_model_availability_yellow_when_all_machines_answered(tmp_path, monkeypatch):
    """When all queryable machines answered and models are missing, should be yellow."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b", "qwen2.5:14b"]},
                "models": {
                    "qwen2.5:7b": {"runtime": "ollama"},
                    "qwen2.5:14b": {"runtime": "ollama"}
                }
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: ["qwen2.5:7b"])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "yellow"
    assert "Missing on all queried machines" in result["detail"]
    assert "qwen2.5:14b" in result["detail"]


def test_check_model_availability_ignores_non_ollama_models(tmp_path, monkeypatch):
    """Models with non-ollama runtimes should be ignored."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b"]},
                "models": {
                    "qwen2.5:7b": {"runtime": "hf"},  # Not ollama
                }
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    # Even though local returns nothing, should be green because there are no ollama models
    monkeypatch.setattr(mr, "pulled_models", lambda: None)
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "green"


def test_check_model_availability_yellow_when_missing_on_some_machines(tmp_path, monkeypatch):
    """When models are missing on queried machines but other machines exist, should be yellow."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b"]},
                "models": {"qwen2.5:7b": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: [])  # local is empty
    monkeypatch.setattr(hc.machine_profile, "remote_devices",
                       lambda: {"mac-mini": {"tailscale_hostname": "mini.local"}})
    # Simulate remote also being empty but reachable
    monkeypatch.setattr(hc, "_query_ollama_models_remote", lambda h: [])
    result = hc.check_model_availability(reachability={"machine:mac-mini": "green"})
    assert result["severity"] == "yellow"
    assert "Missing on all queried machines" in result["detail"]


def test_check_model_availability_red_on_unregistered_model_in_capability(tmp_path, monkeypatch):
    """Config drift: capability references a model that doesn't exist in the registry."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["nonexistent-model"]},
                "models": {}  # nonexistent-model is not registered
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: [])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "red"
    assert "Config drift" in result["detail"]
    assert "unregistered model" in result["detail"]
    assert "nonexistent-model" in result["detail"]


def test_check_model_availability_red_on_empty_capability(tmp_path, monkeypatch):
    """Config drift: capability list is empty."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"empty-cap": []},  # empty list
                "models": {"qwen2.5:7b": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: ["qwen2.5:7b"])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "red"
    assert "Config drift" in result["detail"]
    assert "empty" in result["detail"]


def test_check_model_availability_unknown_when_remote_machine_unreachable(tmp_path, monkeypatch):
    """Incomplete evidence: remote machine's listing couldn't be read, models missing."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["qwen2.5:7b"]},
                "models": {"qwen2.5:7b": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    monkeypatch.setattr(mr, "pulled_models", lambda: [])  # local doesn't have it
    monkeypatch.setattr(hc.machine_profile, "remote_devices",
                       lambda: {"mac-mini": {"tailscale_hostname": "mini.local"}})
    # Simulate remote machine query failing (returns None)
    monkeypatch.setattr(hc, "_query_ollama_models_remote", lambda h: None)
    result = hc.check_model_availability(reachability={"machine:mac-mini": "green"})
    assert result["severity"] == "unknown"
    assert "couldn't verify" in result["detail"]


def test_check_model_availability_untagged_model_match(tmp_path, monkeypatch):
    """Untagged models in registry should match ollama's ':latest' reports."""
    class MockRegistry:
        def all(self):
            return {
                "capabilities": {"test-cap": ["nomic-embed-text"]},
                "models": {"nomic-embed-text": {"runtime": "ollama"}}
            }
    monkeypatch.setattr(mr, "ModelRegistry", lambda: MockRegistry())
    # Ollama reports untagged pulls as "name:latest"
    monkeypatch.setattr(mr, "pulled_models", lambda: ["nomic-embed-text:latest"])
    monkeypatch.setattr(hc.machine_profile, "remote_devices", lambda: {})
    result = hc.check_model_availability()
    assert result["severity"] == "green"
    assert "all 1 ollama models present" in result["detail"]


# ── label conflicts ────────────────────────────────────────────────────────

def test_check_label_conflicts_green_when_no_conflicts():
    """Held tickets without queue states should pass."""
    snapshot = {
        "G-Eskayo/marvin": {
            "issues": [
                {"number": 100, "labels": [{"name": "held"}]},
                {"number": 101, "labels": [{"name": "pinned"}]},
                {"number": 102, "labels": [{"name": "ready-for-agent"}]},
            ],
            "prs": []
        }
    }
    result = hc.check_label_conflicts(snapshot=snapshot)
    assert result["severity"] == "green"
    assert result["value"] == 0


def test_check_label_conflicts_red_when_held_has_ready_for_agent():
    """A held ticket with ready-for-agent is a conflict."""
    snapshot = {
        "G-Eskayo/marvin": {
            "issues": [
                {"number": 100, "labels": [{"name": "held"}, {"name": "ready-for-agent"}]},
            ],
            "prs": []
        }
    }
    result = hc.check_label_conflicts(snapshot=snapshot)
    assert result["severity"] == "red"
    assert "G-Eskayo/marvin#100" in result["detail"]
    assert result["value"] == 1


def test_check_label_conflicts_red_when_held_has_needs_reengagement():
    """A held ticket with needs-reengagement is a conflict."""
    snapshot = {
        "G-Eskayo/marvin": {
            "issues": [
                {"number": 100, "labels": [{"name": "pinned"}, {"name": "needs-reengagement"}]},
            ],
            "prs": []
        }
    }
    result = hc.check_label_conflicts(snapshot=snapshot)
    assert result["severity"] == "red"
    assert "G-Eskayo/marvin#100" in result["detail"]
    assert result["value"] == 1


def test_check_label_conflicts_counts_multiple_conflicts():
    """Multiple conflicting tickets are all counted."""
    snapshot = {
        "G-Eskayo/marvin": {
            "issues": [
                {"number": 100, "labels": [{"name": "held"}, {"name": "ready-for-agent"}]},
                {"number": 101, "labels": [{"name": "pinned"}, {"name": "needs-reengagement"}]},
                {"number": 102, "labels": [{"name": "hold"}, {"name": "ready-for-agent"}]},
            ],
            "prs": []
        }
    }
    result = hc.check_label_conflicts(snapshot=snapshot)
    assert result["severity"] == "red"
    assert result["value"] == 3
    for ticket_id in ["G-Eskayo/marvin#100", "G-Eskayo/marvin#101", "G-Eskayo/marvin#102"]:
        assert ticket_id in result["detail"]


def test_check_label_conflicts_handles_multiple_repos():
    """Check label conflicts across multiple repos."""
    snapshot = {
        "G-Eskayo/marvin": {
            "issues": [
                {"number": 100, "labels": [{"name": "held"}, {"name": "ready-for-agent"}]},
            ],
            "prs": []
        },
        "G-Eskayo/clarity-captions": {
            "issues": [
                {"number": 50, "labels": [{"name": "pinned"}, {"name": "needs-reengagement"}]},
            ],
            "prs": []
        }
    }
    result = hc.check_label_conflicts(snapshot=snapshot)
    assert result["severity"] == "red"
    assert result["value"] == 2
    assert "G-Eskayo/marvin#100" in result["detail"]
    assert "G-Eskayo/clarity-captions#50" in result["detail"]


def test_main_health_old_state_without_machine_names_this_mac(tmp_path):
    """marvin#1094 review: a state file written before the `machine` field existed must not raise (NameError) and
    names this Mac; a file that carries `machine` names that one. Local failures are yellow, never 'merges refused'."""
    from machine_profile import machine_label
    p = tmp_path / "m.json"
    p.write_text(json.dumps({"sha": "def5678", "ok": False, "failed": ["t::x"], "checked_at": hc._now().isoformat()}))
    r = hc.check_main_health(path=p)
    assert r["severity"] == "yellow" and f"fails only on {machine_label()}" in r["detail"]
    assert "refused" not in r["detail"].lower()
    p.write_text(json.dumps({"sha": "def5678", "ok": False, "failed": ["t::x"], "machine": "box-1", "checked_at": hc._now().isoformat()}))
    assert "fails only on box-1" in hc.check_main_health(path=p)["detail"]


# ── marvin#1556: below the dispatch floor (guards.min_disk_gb, default 15 GB) a Mac silently took no tickets for ~7.5 h
# on 2026-12-03. Health says so, in dispatch's own units (decimal GB, shutil free / 1e9).
def _floor_state(free_gb, total_gb=228):
    return _mstate(disk_free_kb=int(free_gb * 1e9 / 1024), disk_total_kb=int(total_gb * 1e9 / 1024))


def test_below_the_dispatch_floor_is_red_and_says_no_tickets():
    res = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_floor_state(4.1), NOW, min_disk_gb=15))
    sev, detail = res["disk:build-floor"]
    assert sev == "red"
    assert "4 GB free" in detail and "15 GB" in detail and "no tickets" in detail


def test_just_above_the_floor_is_yellow_one_build_from_stalling():
    sev, _ = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_floor_state(17), NOW, min_disk_gb=15))["disk:build-floor"]
    assert sev == "yellow"


def test_plenty_above_the_floor_is_green():
    sev, _ = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_floor_state(60), NOW, min_disk_gb=15))["disk:build-floor"]
    assert sev == "green"


def test_the_floor_defaults_to_dispatchs_own_setting():
    import dispatch_concurrency
    floor = dispatch_concurrency.load()["guards"]["min_disk_gb"]
    sev, detail = dict((k, (s, d)) for k, s, d in hc.evaluate_machine_state(_floor_state(floor - 1), NOW))["disk:build-floor"]
    assert sev == "red" and f"{floor:g} GB" in detail


def test_no_disk_reading_means_no_floor_check():
    assert "disk:build-floor" not in dict((k, s) for k, s, _ in hc.evaluate_machine_state(_mstate(), NOW, min_disk_gb=15))


# ── Tests for health check visibility (marvin#1276) ──


def test_box_lane_health_check_shows_idle_when_nothing_running(tmp_path, monkeypatch):
    """Fix: check_box_build_lane now shows visibility when the box is idle.
    When no builds are running and no lane-rest, the check says 'box idle; no eligible ticket'."""
    import box_build
    # Mock box_build.running to return empty (no builds in flight)
    monkeypatch.setattr(box_build, "running", lambda: [])
    # Mock box_build.lane_down to return None (no lane rest)
    monkeypatch.setattr(box_build, "lane_down", lambda now=None, path=None: None)
    # Mock box_build.LOG_PATH to point to temp log
    log_path = tmp_path / "box-builds.jsonl"
    monkeypatch.setattr(box_build, "LOG_PATH", log_path)

    result = hc.check_box_build_lane()
    assert result["severity"] == "green"
    assert "idle" in result["detail"].lower()
    assert "no eligible" in result["detail"].lower()


def test_box_lane_health_check_shows_pass_fail_stats(tmp_path, monkeypatch):
    """check_box_build_lane counts passed/sent-back/infra-excluded from recent builds."""
    import box_build
    # Mock to have one running build (so it doesn't return early with "idle")
    monkeypatch.setattr(box_build, "running", lambda: [{"pid": 1, "ticket": 1}])
    monkeypatch.setattr(box_build, "lane_down", lambda now=None, path=None: None)

    log_path = tmp_path / "box-builds.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # Write test log entries
    log_path.write_text(
        json.dumps({"ticket": "#123", "raised": True}) + "\n" +
        json.dumps({"ticket": "#124", "raised": False, "rest": None}) + "\n" +
        json.dumps({"ticket": "#125", "raised": False, "rest": "infra"}) + "\n"
    )
    monkeypatch.setattr(box_build, "LOG_PATH", log_path)

    result = hc.check_box_build_lane()
    assert "1 passed" in result["detail"]
    assert "1 sent back" in result["detail"]
    assert "1 infra-excluded" in result["detail"]


def test_box_lane_health_check_shows_red_while_lane_rests(tmp_path, monkeypatch):
    """check_box_build_lane shows red and the reason when the lane is resting."""
    import box_build
    # Mock lane_down to return a rest reason
    rest_reason = "disk: 2 GB free for VM disks, minimum 15"
    monkeypatch.setattr(box_build, "lane_down", lambda now=None, path=None: rest_reason)

    result = hc.check_box_build_lane()
    assert result["severity"] == "red"
    assert rest_reason in result["detail"]


# ── Regression test for model registry update (marvin#1793) ────────────────

def test_check_consistency_passes_after_qwen2p5_7b_refactor():
    """check_consistency should pass after moving qwen2.5:7b from Mini to box (marvin#1793).

    This regression test ensures the registry remains consistent after replacing
    the Mini's ollama qwen2.5:7b entry with a box-based llama-server entry.
    """
    result = mr.check_consistency()
    # No hard errors after the refactor
    assert len(result.get("hard_errors", [])) == 0, \
        f"Registry has hard errors: {result['hard_errors']}"


def test_capability_points_to_registered_model_after_refactor():
    """Each capability should point to registered models after the refactor."""
    registry = mr.ModelRegistry()
    data = registry.all()
    models = data.get("models", {})
    capabilities = data.get("capabilities", {})

    for cap_name, model_list in capabilities.items():
        for model_name in model_list:
            assert model_name in models, \
                f"Capability '{cap_name}' references unregistered model '{model_name}'"


# ── Seal GPU pool (clarity-captions #339) ──

def _gpu_status(tmp_path, jobs, generated_at, ok=True):
    p = tmp_path / "status.json"
    p.write_text(json.dumps({"generated_at": generated_at.isoformat(), "ok": ok, "error": None if ok else "401",
                             "sources": {"kaggle": {"gpu": {"used_h": 2.0, "remaining_h": 28.0, "total_h": 30.0,
                                                            "refresh_at": "2026-12-26T00:00:00+00:00"}}},
                             "jobs": jobs}))
    return p


def test_seal_gpu_pool_absent_is_not_shown(tmp_path):
    assert hc.check_seal_gpu_pool(tmp_path / "missing.json") is None


def test_seal_gpu_pool_cut_job_is_red_and_quota_shown(tmp_path):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    p = _gpu_status(tmp_path, [{"name": "vi", "source": "kaggle", "severity": "red", "finished": False,
                                "detail": "version 1 stopped (error) without finishing; resumed as version 2",
                                "last_checkpoint_step": 300, "last_checkpoint_age_min": 12.0}], now)
    rows = {r["id"]: r for r in hc.check_seal_gpu_pool(p, now=now)}
    assert rows["seal:gpu-job:vi"]["severity"] == "red"
    assert "step 300" in rows["seal:gpu-job:vi"]["detail"]
    assert rows["seal:gpu-quota"]["value"] == 28.0 and "28.0 h of 30.0 h" in rows["seal:gpu-quota"]["detail"]


def test_seal_gpu_pool_stale_sweep_never_stays_green(tmp_path):
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    p = _gpu_status(tmp_path, [{"name": "vi", "source": "kaggle", "severity": "green", "finished": False,
                                "detail": "version 2 running"},
                               {"name": "done", "source": "kaggle", "severity": "green", "finished": True,
                                "detail": "finished"}], now - timedelta(hours=3))
    rows = {r["id"]: r for r in hc.check_seal_gpu_pool(p, now=now)}
    assert rows["seal:gpu-job:vi"]["severity"] == "yellow" and "no sweep" in rows["seal:gpu-job:vi"]["detail"]
    assert rows["seal:gpu-job:done"]["severity"] == "green"


def test_seal_gpu_pool_garbage_is_yellow_not_green(tmp_path):
    p = tmp_path / "status.json"
    p.write_text("{nope")
    assert hc.check_seal_gpu_pool(p)[0]["severity"] == "yellow"
    from datetime import datetime, timezone
    now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    p = _gpu_status(tmp_path, [{"name": "x", "severity": "purple"}], now, ok=False)
    rows = {r["id"]: r for r in hc.check_seal_gpu_pool(p, now=now)}
    assert rows["seal:gpu-job:x"]["severity"] == "yellow" and rows["seal:gpu-quota"]["severity"] == "yellow"
