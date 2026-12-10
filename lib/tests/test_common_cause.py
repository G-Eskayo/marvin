"""common_cause.py: classify build failures by their root cause, fold identical roots, track active roots."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import common_cause as cc
import ticket_stages as ts


def tmp_home(tmp_path, monkeypatch):
    """Redirect home to a temp directory so health_path and stages_dir resolve correctly."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    return tmp_home(tmp_path, monkeypatch)


# ── classify ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_classify_main_red():
    assert cc.classify("MAIN_RED: main branch is in a failed state") == "MAIN_RED"
    assert cc.classify("some output\nMAIN_RED: main is broken") == "MAIN_RED"


def test_classify_memory_pressure():
    assert cc.classify("Cannot allocate memory") == "MEMORY_PRESSURE"
    assert cc.classify("unable to allocate memory during build") == "MEMORY_PRESSURE"


def test_classify_mac_unreachable():
    # ssh exit 255 = unreachable (with word boundary)
    assert cc.classify("exit 255: device is offline") == "MAC_UNREACHABLE"
    # Bare machine names
    assert cc.classify("ssh mac-mini-1 failed: device offline") == "MAC_UNREACHABLE"
    assert cc.classify("dispatch to macbook: unreachable") == "MAC_UNREACHABLE"
    # ~40 char bounded context
    assert cc.classify("dispatch machine offline (failed to connect)") == "MAC_UNREACHABLE"


def test_classify_mac_unreachable_requires_context():
    # Bare "offline" without machine context should not match
    assert cc.classify("system offline") is None
    assert cc.classify("offline") is None
    # exit 2550 should not match (word boundary on 255)
    assert cc.classify("exit 2550") is None
    # sandbox should not match (word boundary on box)
    assert cc.classify("sandbox") is None
    assert cc.classify("inbox") is None


@pytest.mark.parametrize("detail", [
    "ssh: connect to host github.com port 22: Network is unreachable",
    "ssh github.com: unreachable",                                  # short gap: inside the old 40-char window
    "git@github.com ssh: host unreachable",
    "ssh: connect to host ssh.github.com port 443: Network is unreachable",
])
def test_a_github_network_failure_is_transient_network_never_mac_unreachable(detail):
    assert cc.classify(detail) == "TRANSIENT_NETWORK"


@pytest.mark.parametrize("detail", ["sshd unreachable", "devices offline", "machinery unreachable", "boxes offline"])
def test_mac_words_need_word_boundaries(detail):
    assert cc.classify(detail) != "MAC_UNREACHABLE"


def test_a_real_mac_failure_is_still_mac_unreachable():
    assert cc.classify("ssh mac-mini-2012.local: host unreachable") == "MAC_UNREACHABLE"
    assert cc.classify("dispatch box offline") == "MAC_UNREACHABLE"


def test_classify_gh_auth_invalid():
    assert cc.classify("bad credentials") == "GH_AUTH_INVALID"
    assert cc.classify("http 401 authentication failed") == "GH_AUTH_INVALID"
    assert cc.classify("token is invalid") == "GH_AUTH_INVALID"


def test_classify_not_mergeable():
    assert cc.classify("not mergeable") == "NOT_MERGEABLE"
    assert cc.classify("merge conflict") == "NOT_MERGEABLE"


def test_classify_branch_protection():
    assert cc.classify("protected branch") == "BRANCH_PROTECTION"
    assert cc.classify("required status check") == "BRANCH_PROTECTION"


def test_classify_budget_hard_line():
    # Must match all patterns from marvin_launcher._USAGE_LIMIT
    assert cc.classify("hit your plan limit") == "BUDGET_HARD_LINE"
    assert cc.classify("session limit exceeded") == "BUDGET_HARD_LINE"
    assert cc.classify("Claude AI usage limit reached") == "BUDGET_HARD_LINE"
    assert cc.classify("weekly limit") == "BUDGET_HARD_LINE"
    assert cc.classify("limit reached today") == "BUDGET_HARD_LINE"
    assert cc.classify("rate-limit: Claude usage exhausted") == "BUDGET_HARD_LINE"
    assert cc.classify("HTTP 429 error") == "BUDGET_HARD_LINE"
    assert cc.classify("rate limit exceeded resets 2 hours") == "BUDGET_HARD_LINE"
    # Also test overloaded and quota (added to pattern)
    assert cc.classify("model is overloaded") == "BUDGET_HARD_LINE"
    assert cc.classify("quota exceeded") == "BUDGET_HARD_LINE"
    assert cc.classify("credit-exhausted") == "BUDGET_HARD_LINE"


def test_github_rate_limits_are_rate_limited_not_budget():
    # #1584 review: BUDGET_HARD_LINE sat before RATE_LIMITED and _USAGE_LIMIT has rate.?limit and 429, so every GitHub
    # rate limit read as "API budget exhausted". The design doc puts BUDGET_HARD_LINE last for exactly this.
    assert cc.classify("API rate limit exceeded for user ID 1") == "RATE_LIMITED"
    assert cc.classify("You have exceeded a secondary rate limit") == "RATE_LIMITED"
    assert cc.classify("GitHub abuse detection triggered") == "RATE_LIMITED"
    assert cc.classify("rate limit exceeded") == "RATE_LIMITED"


def test_claude_usage_limits_are_still_budget():
    assert cc.classify("Claude AI usage limit reached|1760590800") == "BUDGET_HARD_LINE"
    assert cc.classify("You've hit your 5-hour limit · resets 4pm") == "BUDGET_HARD_LINE"
    assert cc.classify("credit-exhausted") == "BUDGET_HARD_LINE"
    assert cc.classify("Claude rate-limit: usage exhausted") == "BUDGET_HARD_LINE"


def test_classify_github_outage():
    assert cc.classify("internal server error") == "GITHUB_OUTAGE"
    assert cc.classify("http 500") == "GITHUB_OUTAGE"
    assert cc.classify("returned error: 502") == "GITHUB_OUTAGE"


def test_classify_transient_network():
    assert cc.classify("econnreset") == "TRANSIENT_NETWORK"
    assert cc.classify("network is unreachable") == "TRANSIENT_NETWORK"
    assert cc.classify("timed out") == "TRANSIENT_NETWORK"
    assert cc.classify("bad gateway") == "TRANSIENT_NETWORK"


def test_classify_gate_infra():
    assert cc.classify("did not finish within 60 min") == "GATE_INFRA"
    assert cc.classify("no space left on device") == "GATE_INFRA"
    assert cc.classify("too many open files") == "GATE_INFRA"


def test_classify_unknown():
    assert cc.classify("some random error") is None
    assert cc.classify("") is None


def test_classify_non_string_detail():
    # Non-string details should return None, not crash
    assert cc.classify(None) is None
    assert cc.classify(123) is None
    assert cc.classify({"error": "dict"}) is None
    assert cc.classify(["error", "list"]) is None


def test_classify_gate_infra_before_transient_network():
    # GATE_INFRA should match "did not finish within 60 min" before TRANSIENT_NETWORK matches "timed out"
    assert cc.classify("did not finish within 60 min (timed out)") == "GATE_INFRA"
    # Bare "timed out" should still match TRANSIENT_NETWORK
    assert cc.classify("operation timed out") == "TRANSIENT_NETWORK"


# ── active_roots ────────────────────────────────────────────────────────────────────────────────────────────

def test_active_roots_no_file(tmp_path):
    """Missing health file returns unknown code."""
    home = tmp_path
    roots = cc.active_roots(home=home, health_path=home / ".claude" / "logs" / "health-status.json")
    assert isinstance(roots, list)
    assert len(roots) == 1
    assert roots[0]["code"] == "unknown"


def test_active_roots_malformed_json_list(tmp_path):
    """Health file containing a list instead of dict returns unknown code."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"
    status_file.write_text(json.dumps([1, 2, 3]))  # list, not dict

    roots = cc.active_roots(home=home, health_path=status_file)
    assert isinstance(roots, list)
    assert len(roots) == 1
    assert roots[0]["code"] == "unknown"


def test_active_roots_malformed_json_checks_not_list(tmp_path):
    """Health checks entry that isn't a list returns unknown code."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"
    status_file.write_text(json.dumps({"checks": "not a list"}))

    roots = cc.active_roots(home=home, health_path=status_file)
    assert isinstance(roots, list)
    assert len(roots) == 1
    assert roots[0]["code"] == "unknown"


def test_active_roots_check_entry_not_dict(tmp_path):
    """Check entry that isn't a dict is skipped gracefully."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": [
            "not a dict",
            {"id": "main:green", "severity": "red", "detail": "main is red"},
            123
        ]
    }))

    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    assert any(r["code"] == "MAIN_RED" for r in roots)


def test_active_roots_reads_main_green(tmp_path):
    """Reads main:green from health-status.json."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": [
            {"id": "main:green", "severity": "red", "detail": "main branch is red"}
        ]
    }))

    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    assert any(r["code"] == "MAIN_RED" for r in roots)


def test_active_roots_reads_machine_online(tmp_path):
    """Reads machine:* checks (unreachable machines)."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": [
            {"id": "machine:mac-mini", "severity": "red", "detail": "mac-mini is offline"},
            {"id": "machine:macbook", "severity": "green", "detail": "reachable"}
        ]
    }))

    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    unreachable = [r for r in roots if r["code"] == "MAC_UNREACHABLE"]
    assert len(unreachable) >= 1


def test_active_roots_reads_memory_pressure(tmp_path):
    """Reads memory:pressure check."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": [
            {"id": "memory:pressure", "severity": "red", "detail": "memory pressure high"}
        ]
    }))

    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    assert any(r["code"] == "MEMORY_PRESSURE" for r in roots)


def test_active_roots_plan_limited_true(tmp_path, monkeypatch):
    """When plan_limited returns True, budget root is added."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": []
    }))

    # Mock plan_limited to return True
    import dispatch_concurrency as dc_module
    monkeypatch.setattr(dc_module, "plan_limited", lambda home, now: True)

    # Must pass home explicitly (must-fix #1)
    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    assert isinstance(roots, list)
    assert any(r["code"] == "BUDGET_HARD_LINE" for r in roots), f"Expected BUDGET_HARD_LINE in {roots}"


def test_active_roots_plan_limited_false(tmp_path, monkeypatch):
    """When plan_limited returns False, no budget root is added."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": []
    }))

    # Mock plan_limited to return False
    import dispatch_concurrency as dc_module
    monkeypatch.setattr(dc_module, "plan_limited", lambda home, now: False)

    # Must pass home explicitly (must-fix #1)
    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    assert isinstance(roots, list)
    assert not any(r["code"] == "BUDGET_HARD_LINE" for r in roots)


def test_active_roots_plan_limited_raises(tmp_path, monkeypatch):
    """When plan_limited raises, an unknown root is added with error detail."""
    home = tmp_path
    health_path = home / ".claude" / "logs"
    health_path.mkdir(parents=True, exist_ok=True)
    status_file = health_path / "health-status.json"

    now = datetime.now(timezone.utc)
    status_file.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": []
    }))

    # Mock plan_limited to raise
    import dispatch_concurrency as dc_module
    monkeypatch.setattr(dc_module, "plan_limited", lambda home, now: (_ for _ in ()).throw(RuntimeError("test error")))

    # Must pass home explicitly (must-fix #1)
    roots = cc.active_roots(home=home, health_path=status_file, now=now)
    assert isinstance(roots, list)
    # When plan_limited fails, an unknown root should be added
    unknown_roots = [r for r in roots if r["code"] == "unknown" and "budget" in r.get("label", "").lower()]
    assert len(unknown_roots) > 0, f"Expected unknown budget root in {roots}"


# ── current_build_failures ──────────────────────────────────────────────────────────────────────────────

def test_current_build_failures_empty_dir(tmp_path):
    """Empty stages dir returns empty list and no problems."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)
    failures, problems = cc.current_build_failures(stages_dir=stages_dir)
    assert failures == []
    assert problems == []


def test_current_build_failures_takes_latest_event(tmp_path):
    """Takes the latest event from each ticket, regardless of its status."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    stage_file = stages_dir / "g-eskayo__marvin-7.json"
    events = [
        {
            "stage": "executing",
            "status": "failed",
            "detail": "tests failed",
            "timestamp": (now - timedelta(hours=1)).isoformat(),
            "machine": "mac-mini"
        },
        {
            "stage": "verifying",
            "status": "passed",
            "detail": "rebase passed",
            "timestamp": (now - timedelta(minutes=30)).isoformat(),
            "machine": "mac-mini"
        },
        {
            "stage": "merging",
            "status": "failed",
            "detail": "merge failed",
            "timestamp": now.isoformat(),
            "machine": "mac-mini"
        }
    ]
    stage_file.write_text(json.dumps(events))

    failures, problems = cc.current_build_failures(stages_dir=stages_dir)
    # Should take the latest event (merging failure)
    assert len(failures) == 1
    assert failures[0]["detail"] == "merge failed"
    assert failures[0]["stage"] == "merging"


def test_current_build_failures_skips_passed_latest_event(tmp_path):
    """Ticket with latest event passed is not reported as failing."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    stage_file = stages_dir / "g-eskayo__marvin-7.json"
    events = [
        {
            "stage": "executing",
            "status": "failed",
            "detail": "first run failed",
            "timestamp": (now - timedelta(hours=1)).isoformat(),
            "machine": "mac-mini"
        },
        {
            "stage": "executing",
            "status": "passed",
            "detail": "retry passed",
            "timestamp": now.isoformat(),
            "machine": "mac-mini"
        }
    ]
    stage_file.write_text(json.dumps(events))

    failures, problems = cc.current_build_failures(stages_dir=stages_dir)
    # Latest event is passed, so ticket should not be in failures
    assert len(failures) == 0


def test_current_build_failures_attaches_key(tmp_path):
    """Failure dicts include the key (repo, ticket) for drill-down."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    stage_file = stages_dir / "g-eskayo__marvin-7.json"
    events = [
        {
            "stage": "executing",
            "status": "failed",
            "detail": "build failed",
            "timestamp": now.isoformat(),
            "machine": "mac-mini"
        }
    ]
    stage_file.write_text(json.dumps(events))

    failures, problems = cc.current_build_failures(stages_dir=stages_dir)
    assert len(failures) == 1
    assert "key" in failures[0]
    # Key includes full repo path (owner/name format)
    assert failures[0]["key"]["repo"] == "G-Eskayo/marvin"
    assert failures[0]["key"]["ticket_number"] == 7


def test_current_build_failures_handles_corrupt_file(tmp_path):
    """Corrupt JSON files go to problems list, don't crash."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)

    corrupt_file = stages_dir / "g-eskayo__marvin-99.json"
    corrupt_file.write_text("{not valid json")

    good_file = stages_dir / "g-eskayo__marvin-7.json"
    now = datetime.now(timezone.utc)
    good_file.write_text(json.dumps([
        {
            "stage": "executing",
            "status": "failed",
            "detail": "build failed",
            "timestamp": now.isoformat(),
            "machine": "mac-mini"
        }
    ]))

    failures, problems = cc.current_build_failures(stages_dir=stages_dir)
    assert len(failures) == 1
    assert len(problems) == 1
    assert "g-eskayo__marvin-99" in str(problems[0])


# ── fold ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_fold_groups_by_cause(tmp_path):
    """fold() groups failures by classify() result."""
    failures = [
        {"stage": "executing", "detail": "MAIN_RED: main is red", "machine": "mac-mini", "timestamp": "2026-12-04T10:00:00Z", "key": {"repo": "g", "ticket_number": 1}},
        {"stage": "executing", "detail": "MAIN_RED: main is broken", "machine": "mac-mini", "timestamp": "2026-12-04T10:05:00Z", "key": {"repo": "g", "ticket_number": 2}},
        {"stage": "merging", "detail": "GitHub abuse detection", "machine": "mac-mini", "timestamp": "2026-12-04T10:10:00Z", "key": {"repo": "g", "ticket_number": 3}},
    ]

    rows = cc.fold(failures)
    assert len(rows) == 2
    # Should have MAIN_RED and RATE_LIMITED
    causes = {r["cause"] for r in rows}
    assert "MAIN_RED" in causes
    assert "RATE_LIMITED" in causes


def test_fold_sorts_by_count(tmp_path):
    """fold() sorts groups by count descending."""
    failures = [
        {"stage": "executing", "detail": "MAIN_RED: main is red", "machine": "m1", "timestamp": "2026-12-04T10:00:00Z", "key": {"repo": "g", "ticket_number": 1}},
        {"stage": "executing", "detail": "MAIN_RED: main is broken", "machine": "m2", "timestamp": "2026-12-04T10:05:00Z", "key": {"repo": "g", "ticket_number": 2}},
        {"stage": "executing", "detail": "MAIN_RED: main is down", "machine": "m3", "timestamp": "2026-12-04T10:10:00Z", "key": {"repo": "g", "ticket_number": 3}},
        {"stage": "merging", "detail": "rate limit", "machine": "m1", "timestamp": "2026-12-04T10:15:00Z", "key": {"repo": "g", "ticket_number": 4}},
    ]

    rows = cc.fold(failures)
    # MAIN_RED has 3, RATE_LIMITED has 1
    assert rows[0]["count"] >= rows[1]["count"]


def test_fold_unclassified_stays_singleton(tmp_path):
    """Failures that classify to None stay as individual rows."""
    failures = [
        {"stage": "executing", "detail": "unknown error xyz", "machine": "m1", "timestamp": "2026-12-04T10:00:00Z", "key": {"repo": "g", "ticket_number": 1}},
        {"stage": "executing", "detail": "another unknown error", "machine": "m2", "timestamp": "2026-12-04T10:05:00Z", "key": {"repo": "g", "ticket_number": 2}},
    ]

    rows = cc.fold(failures)
    # Each unclassified failure is its own row
    assert len(rows) == 2
    assert all(r["count"] == 1 for r in rows)


def test_fold_non_string_detail_handled():
    """Failures with non-string details don't crash fold() or classify()."""
    failures = [
        {"stage": "executing", "detail": 123, "machine": "m1", "timestamp": "2026-12-04T10:00:00Z", "key": {"repo": "g", "ticket_number": 1}},
        {"stage": "executing", "detail": {"error": "dict"}, "machine": "m2", "timestamp": "2026-12-04T10:05:00Z", "key": {"repo": "g", "ticket_number": 2}},
        {"stage": "executing", "detail": None, "machine": "m3", "timestamp": "2026-12-04T10:10:00Z", "key": {"repo": "g", "ticket_number": 3}},
    ]

    # Should not crash; non-string details become unclassified singletons
    rows = cc.fold(failures)
    assert isinstance(rows, list)
    assert len(rows) == 3  # Three unclassified failures
    assert all(r["count"] == 1 for r in rows)


# ── status ──────────────────────────────────────────────────────────────────────────────────────────────

def test_status_returns_dict_with_shape(tmp_path):
    """status() returns dict with generated_at, rows, active_roots, problems."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)
    health_path = tmp_path / ".claude" / "logs" / "health-status.json"
    health_path.parent.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    # Must pass home explicitly (must-fix #1)
    result = cc.status(stages_dir=stages_dir, health_path=health_path, home=tmp_path, now=now)

    assert isinstance(result, dict)
    assert "generated_at" in result
    assert "rows" in result
    assert "active_roots" in result
    assert "problems" in result
    assert result["generated_at"] == now.isoformat()
    assert isinstance(result["rows"], list)
    assert isinstance(result["active_roots"], list)
    assert isinstance(result["problems"], list)


def test_status_full_pipeline(tmp_path):
    """Full status() run: failures + active roots + folding."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)
    health_path = tmp_path / ".claude" / "logs" / "health-status.json"
    health_path.parent.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)

    # Create stage file with failure
    stage_file = stages_dir / "g-eskayo__marvin-7.json"
    stage_file.write_text(json.dumps([
        {
            "stage": "executing",
            "status": "failed",
            "detail": "MAIN_RED: main branch is in a failed state",
            "timestamp": now.isoformat(),
            "machine": "mac-mini"
        }
    ]))

    # Create health status with matching root
    health_path.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": [
            {"id": "main:green", "severity": "red", "detail": "main branch is red"}
        ]
    }))

    # Must pass home explicitly (must-fix #1)
    result = cc.status(stages_dir=stages_dir, health_path=health_path, home=tmp_path, now=now)

    assert len(result["rows"]) >= 1
    assert result["rows"][0]["cause"] == "MAIN_RED"
    assert any(r["code"] == "MAIN_RED" for r in result["active_roots"])


# ── CLI ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_status_cli(tmp_path, capsys, monkeypatch):
    """CLI: common_cause.py status prints JSON."""
    stages_dir = tmp_path / "stages"
    stages_dir.mkdir(parents=True, exist_ok=True)
    health_path = tmp_path / ".claude" / "logs" / "health-status.json"
    health_path.parent.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    health_path.write_text(json.dumps({
        "generated_at": now.isoformat(),
        "checks": []
    }))

    # HOME is already set by the isolated fixture, which defers Path.home() resolution to function call time
    # Exit code should work correctly
    exit_code = cc.main(["status"])
    assert exit_code == 0

    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert "generated_at" in output
    assert "rows" in output
    assert "active_roots" in output
    assert "problems" in output
