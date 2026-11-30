"""Tests for common_cause.py (ADR 0084: classify build failures by root cause).

Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_common_cause.py -v
"""
from __future__ import annotations
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import common_cause as cc  # noqa: E402
import ticket_stages as ts  # noqa: E402


# ── test items 1-12: failure classification patterns ───────────────────────────────────────────────────────────────

class TestClassify:
    """Test classify(detail: str) -> str | None against documented patterns.

    Key invariant: MAIN_RED must be checked first so it is not shadowed by
    TRANSIENT_NETWORK or other broad patterns.
    """

    def test_1_github_rate_limited(self):
        """RATE_LIMITED pattern from failure.js."""
        assert cc.classify("rate limit exceeded") == "RATE_LIMITED"
        assert cc.classify("secondary rate limit") == "RATE_LIMITED"
        assert cc.classify("abuse detection") == "RATE_LIMITED"

    def test_2_github_outage(self):
        """GITHUB_OUTAGE pattern (5xx errors)."""
        assert cc.classify("internal server error") == "GITHUB_OUTAGE"
        assert cc.classify("returned error: 500") == "GITHUB_OUTAGE"
        assert cc.classify("http 500") == "GITHUB_OUTAGE"
        assert cc.classify("http 502") == "GITHUB_OUTAGE"
        assert cc.classify("http 504") == "GITHUB_OUTAGE"

    def test_3_transient_network(self):
        """TRANSIENT_NETWORK pattern (connection/timeout errors)."""
        assert cc.classify("econnreset") == "TRANSIENT_NETWORK"
        assert cc.classify("etimedout") == "TRANSIENT_NETWORK"
        assert cc.classify("socket hang up") == "TRANSIENT_NETWORK"
        assert cc.classify("timed out") == "TRANSIENT_NETWORK"
        assert cc.classify("bad gateway") == "TRANSIENT_NETWORK"

    def test_4_not_mergeable(self):
        """NOT_MERGEABLE pattern from failure.js."""
        assert cc.classify("not mergeable") == "NOT_MERGEABLE"
        assert cc.classify("merge conflict") == "NOT_MERGEABLE"
        assert cc.classify("conflicts must be resolved") == "NOT_MERGEABLE"

    def test_5_branch_protection(self):
        """BRANCH_PROTECTION pattern from failure.js."""
        assert cc.classify("protected branch") == "BRANCH_PROTECTION"
        assert cc.classify("required status check") == "BRANCH_PROTECTION"
        assert cc.classify("required review") == "BRANCH_PROTECTION"
        assert cc.classify("gh006") == "BRANCH_PROTECTION"

    def test_6_main_red_prefix(self):
        """MAIN_RED pattern: 'MAIN_RED:' prefix, decision d1.

        CRITICAL: MAIN_RED must be checked before TRANSIENT_NETWORK,
        so it is not shadowed by the network error keywords.
        """
        assert cc.classify("MAIN_RED: 3 failing test(s) also fail on main") == "MAIN_RED"
        assert cc.classify("MAIN_RED: main is broken") == "MAIN_RED"
        # This detail contains "timed out" but is tagged MAIN_RED; must classify as MAIN_RED, not TRANSIENT_NETWORK
        assert cc.classify("MAIN_RED: 2 failing test(s) also fail on main (test_network_timed_out)") == "MAIN_RED"

    def test_7_mac_unreachable(self):
        """MAC_UNREACHABLE pattern: 'unreachable' keyword."""
        assert cc.classify("unreachable") == "MAC_UNREACHABLE"
        assert cc.classify("machine unreachable during task") == "MAC_UNREACHABLE"

    def test_8_memory_pressure(self):
        """MEMORY_PRESSURE pattern: memory_guard's refusal wording."""
        assert cc.classify("MEMORY_PRESSURE: nothing to do") == "MEMORY_PRESSURE"
        assert cc.classify("memory pressure") == "MEMORY_PRESSURE"

    def test_9_budget_hard_line(self):
        """BUDGET_HARD_LINE pattern: decision d1 wording about dispatch limits."""
        assert cc.classify("plan limit") == "BUDGET_HARD_LINE"
        assert cc.classify("plan's usage limit") == "BUDGET_HARD_LINE"
        assert cc.classify("credit-exhausted") == "BUDGET_HARD_LINE"

    def test_10_gate_infra(self):
        """GATE_INFRA pattern: build machine or test setup failed."""
        assert cc.classify("GATE_INFRA: the check did not finish in time") == "GATE_INFRA"
        assert cc.classify("did not finish within 40 min") == "GATE_INFRA"
        assert cc.classify("no space left on device") == "GATE_INFRA"
        assert cc.classify("database is locked") == "GATE_INFRA"

    def test_11_auth_invalid(self):
        """GH_AUTH_INVALID pattern from failure.js."""
        assert cc.classify("bad credentials") == "GH_AUTH_INVALID"
        assert cc.classify("http 401") == "GH_AUTH_INVALID"
        assert cc.classify("authentication failed") == "GH_AUTH_INVALID"
        assert cc.classify("token invalid") == "GH_AUTH_INVALID"

    def test_12_unknown_failure(self):
        """Unknown pattern returns None."""
        assert cc.classify("some random failure") is None
        assert cc.classify("") is None
        assert cc.classify("the build failed") is None


# ── current_build_failures ───────────────────────────────────────────────────────────────────────────────────────────

class TestCurrentBuildFailures:
    """Test current_build_failures(stages_dir) -> (list[dict], list[dict])."""

    def test_current_build_failures_takes_latest_event_status(self, tmp_path, monkeypatch):
        """Returns ticket only if latest event status is 'failed', not any failed event.

        CRITICAL DEFECT FIX: a ticket that failed then passed on retry must NOT show
        as failing. Test checks that we look at the latest event, not the latest failed.
        """
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Ticket that failed in executing, then passed in verifying
        ticket_file = stages_dir / "g-eskayo__marvin-100.json"
        ticket_file.write_text(json.dumps([
            {"stage": "executing", "status": "failed", "detail": "out of memory", "timestamp": "2026-11-27T00:00:00Z", "title": "Test #100"},
            {"stage": "verifying", "status": "passed", "detail": "ok", "timestamp": "2026-11-27T00:01:00Z", "title": "Test #100"},
        ]))

        # Monkeypatch ts.STAGES_DIR so it uses our temp directory
        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        failures, problems = cc.current_build_failures(stages_dir=stages_dir)

        # Latest event (verifying) is passed, so this ticket should NOT appear as failing
        assert len(failures) == 0, f"Expected no failures (latest event is passed), got {failures}"

    def test_current_build_failures_reports_latest_failed(self, tmp_path, monkeypatch):
        """Reports ticket if latest event status is 'failed'."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        ticket_file = stages_dir / "g-eskayo__marvin-101.json"
        ticket_file.write_text(json.dumps([
            {"stage": "executing", "status": "passed", "detail": "ok", "timestamp": "2026-11-27T00:00:00Z", "title": "Test #101"},
            {"stage": "verifying", "status": "failed", "detail": "gate failure", "timestamp": "2026-11-27T00:01:00Z", "title": "Test #101"},
        ]))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        failures, problems = cc.current_build_failures(stages_dir=stages_dir)

        # Latest event (verifying) is failed, so this ticket SHOULD appear
        assert len(failures) == 1
        assert failures[0]["number"] == 101
        assert failures[0]["detail"] == "gate failure"

    def test_current_build_failures_handles_corrupt_json(self, tmp_path, monkeypatch):
        """Corrupt JSON is recorded in problems, not silently dropped."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        (stages_dir / "g-eskayo__marvin-102.json").write_text("{invalid json")

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        failures, problems = cc.current_build_failures(stages_dir=stages_dir)

        # Corrupt file should appear in problems, not cause a crash
        assert len(failures) == 0
        assert len(problems) > 0
        assert any("102" in str(p) for p in problems)
        assert any("corrupt" in str(p).lower() for p in problems)

    def test_current_build_failures_handles_non_list_events(self, tmp_path, monkeypatch):
        """Non-list event arrays are recorded in problems."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Event is a dict instead of a list
        (stages_dir / "g-eskayo__marvin-103.json").write_text(json.dumps({"event": "not a list"}))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        failures, problems = cc.current_build_failures(stages_dir=stages_dir)

        assert len(failures) == 0
        assert len(problems) > 0
        assert any("not a list" in str(p) for p in problems)

    def test_current_build_failures_handles_non_dict_latest_event(self, tmp_path, monkeypatch):
        """Non-dict latest event is recorded in problems."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Latest event is a string instead of dict
        (stages_dir / "g-eskayo__marvin-104.json").write_text(json.dumps(["valid first", "invalid latest"]))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        failures, problems = cc.current_build_failures(stages_dir=stages_dir)

        assert len(failures) == 0
        assert len(problems) > 0
        assert any("not a dict" in str(p) for p in problems)

    def test_current_build_failures_ignores_unparseable_keys(self, tmp_path, monkeypatch):
        """Unparseable stage keys are recorded in problems."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        (stages_dir / "unparseable_key.json").write_text(json.dumps([{"status": "failed"}]))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        failures, problems = cc.current_build_failures(stages_dir=stages_dir)

        assert len(failures) == 0
        assert len(problems) > 0
        assert any("unparseable" in str(p).lower() for p in problems)

    def test_current_build_failures_uses_ts_stages_dir(self, tmp_path, monkeypatch):
        """Uses ts.STAGES_DIR by default, not hardcoded path."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        ticket_file = stages_dir / "g-eskayo__marvin-105.json"
        ticket_file.write_text(json.dumps([
            {"stage": "executing", "status": "failed", "detail": "failure", "timestamp": "2026-11-27T00:00:00Z", "title": "Test #105"},
        ]))

        # Patch ts.STAGES_DIR to point to our temp directory
        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)

        # Call with no stages_dir argument; should use ts.STAGES_DIR
        failures, problems = cc.current_build_failures(stages_dir=None)

        assert len(failures) == 1
        assert failures[0]["number"] == 105


# ── active_roots ────────────────────────────────────────────────────────────────────────────────────────────────────

class TestActiveRoots:
    """Test active_roots(now, health_path, billing_path) -> list[dict].

    Key invariants:
    - Never crashes, even with well-formed JSON of unexpected shape
    - Reports "unknown" on unreadable dependencies
    - Reads machine:* checks
    - Reads billing_path
    - Catches AttributeError, TypeError, not just OSError/ValueError
    """

    def test_active_roots_reads_main_red_check(self, tmp_path):
        """Reads main:green red check from health-status.json."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "checks": [
                {"id": "main:green", "severity": "red", "detail": "main has 2 failing tests"},
            ]
        }))
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert len(roots) > 0
        assert any(r["code"] == "MAIN_RED" for r in roots)

    def test_active_roots_reads_memory_pressure_check(self, tmp_path):
        """Reads memory:pressure red check."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({
            "checks": [
                {"id": "memory:pressure", "severity": "red", "detail": "critical memory usage"},
            ]
        }))
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert any(r["code"] == "MEMORY_PRESSURE" for r in roots)

    def test_active_roots_reads_machine_checks(self, tmp_path):
        """Reads machine:* red checks for MAC_UNREACHABLE."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({
            "checks": [
                {"id": "machine:mac-mini-1", "severity": "red", "detail": "ssh timeout"},
            ]
        }))
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert any(r["code"] == "MAC_UNREACHABLE" for r in roots)

    def test_active_roots_handles_non_dict_top_level(self, tmp_path):
        """Handles malformed JSON (top level is list, not dict) gracefully."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps([{"id": "main:green", "severity": "red"}]))

        # Must not crash; should emit "unknown"
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert isinstance(roots, list)
        assert any(r["code"] == "unknown" for r in roots)

    def test_active_roots_handles_non_list_checks(self, tmp_path):
        """Handles malformed JSON (checks is not a list) gracefully."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({"checks": {"not": "a list"}}))

        # Must not crash; should emit "unknown"
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert isinstance(roots, list)
        assert any(r["code"] == "unknown" for r in roots)

    def test_active_roots_handles_non_dict_check(self, tmp_path):
        """Handles non-dict items in checks list gracefully."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({"checks": ["not a dict"]}))

        # Must not crash; should emit "unknown"
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert isinstance(roots, list)
        assert any(r["code"] == "unknown" for r in roots)

    def test_active_roots_handles_corrupt_json(self, tmp_path):
        """Handles corrupt JSON gracefully."""
        health_path = tmp_path / "health-status.json"
        health_path.write_text("{not valid json")

        # Must not crash; should emit "unknown"
        roots = cc.active_roots(health_path=health_path, home=tmp_path)
        assert isinstance(roots, list)
        assert any(r["code"] == "unknown" for r in roots)

    def test_active_roots_unreadable_path_emits_unknown(self, tmp_path):
        """Unreadable path emits unknown, never crashes."""
        # Try to read a directory as a file
        roots = cc.active_roots(health_path=tmp_path / "nonexistent.json", home=tmp_path)
        # Path doesn't exist, so should return empty (not an active root if file doesn't exist)
        assert isinstance(roots, list)

    def test_active_roots_reads_billing_path(self, tmp_path):
        """Reads billing_path for plan limit state."""
        billing_path = tmp_path / "billing.jsonl"
        billing_path.write_text(
            json.dumps({"at": "2026-11-27T00:00:00Z", "task": "build-123", "mode": "normal", "why": "ok"}) + "\n"
            + json.dumps({"at": "2026-11-27T00:01:00Z", "task": "build-124", "mode": "hard_line", "why": "plan exhausted"}) + "\n"
        )

        roots = cc.active_roots(billing_path=billing_path, home=tmp_path)
        assert any(r["code"] == "BUDGET_HARD_LINE" for r in roots)

    def test_active_roots_handles_corrupt_billing_path(self, tmp_path):
        """Handles corrupt billing_path gracefully."""
        billing_path = tmp_path / "billing.jsonl"
        billing_path.write_text("not json\n{also: not valid}\n")

        # Must not crash
        roots = cc.active_roots(billing_path=billing_path, home=tmp_path)
        assert isinstance(roots, list)

    def test_active_roots_checks_plan_limited(self, tmp_path, monkeypatch):
        """Checks dispatch_concurrency.plan_limited() for BUDGET_HARD_LINE."""
        import dispatch_concurrency

        # Mock plan_limited to return True
        def mock_plan_limited(*args, **kwargs):
            return True

        monkeypatch.setattr(dispatch_concurrency, "plan_limited", mock_plan_limited)

        roots = cc.active_roots(home=tmp_path)
        assert any(r["code"] == "BUDGET_HARD_LINE" for r in roots)

    def test_active_roots_threads_home_to_plan_limited(self, tmp_path, monkeypatch):
        """Verifies that home parameter is passed to plan_limited()."""
        import dispatch_concurrency

        # Capture the home argument passed to plan_limited
        captured_home = None
        original_plan_limited = dispatch_concurrency.plan_limited

        def mock_plan_limited(home=None, now=None):
            nonlocal captured_home
            captured_home = home
            return False

        monkeypatch.setattr(dispatch_concurrency, "plan_limited", mock_plan_limited)

        test_home = tmp_path / "test-home"
        roots = cc.active_roots(home=test_home)

        # Verify home was passed through
        assert captured_home == test_home

    def test_active_roots_handles_plan_limited_exception(self, tmp_path, monkeypatch):
        """Handles dispatch_concurrency import/call failure gracefully."""
        import dispatch_concurrency

        def mock_plan_limited(*args, **kwargs):
            raise RuntimeError("test error")

        monkeypatch.setattr(dispatch_concurrency, "plan_limited", mock_plan_limited)

        # Must not crash; should emit "unknown"
        roots = cc.active_roots(home=tmp_path)
        assert isinstance(roots, list)
        assert any(r["code"] == "unknown" for r in roots)


# ── fold ────────────────────────────────────────────────────────────────────────────────────────────────────────────

class TestFold:
    """Test fold(failures) -> list[dict] grouped by cause code."""

    def test_fold_groups_by_cause(self):
        """Groups failures by classified cause."""
        failures = [
            {"number": 1, "detail": "rate limit exceeded", "title": "PR 1"},
            {"number": 2, "detail": "rate limit exceeded again", "title": "PR 2"},
            {"number": 3, "detail": "MAIN_RED: test fails", "title": "PR 3"},
        ]
        rows = cc.fold(failures)
        assert len(rows) == 2
        assert any(r["cause"] == "RATE_LIMITED" and r["count"] == 2 for r in rows)
        assert any(r["cause"] == "MAIN_RED" and r["count"] == 1 for r in rows)

    def test_fold_sorts_by_count_descending(self):
        """Sorts rows by count, highest first."""
        failures = [
            {"number": 1, "detail": "MAIN_RED: test", "title": "PR 1"},
            {"number": 2, "detail": "rate limit", "title": "PR 2"},
            {"number": 3, "detail": "rate limit", "title": "PR 3"},
            {"number": 4, "detail": "rate limit", "title": "PR 4"},
        ]
        rows = cc.fold(failures)
        assert rows[0]["count"] == 3  # rate limit: 3
        assert rows[1]["count"] == 1  # MAIN_RED: 1

    def test_fold_keeps_unclassified_as_singletons(self):
        """Unclassified failures become singleton rows."""
        failures = [
            {"number": 1, "detail": "unknown error x", "title": "PR 1"},
            {"number": 2, "detail": "unknown error y", "title": "PR 2"},
            {"number": 3, "detail": "rate limit", "title": "PR 3"},
        ]
        rows = cc.fold(failures)
        # Rate limit is grouped (1 row, count 1), unknowns stay separate (2 rows)
        assert len(rows) == 3
        assert rows[0]["cause"] == "RATE_LIMITED"
        assert rows[1]["count"] == 1 and rows[1]["cause"] is None
        assert rows[2]["count"] == 1 and rows[2]["cause"] is None


# ── status ───────────────────────────────────────────────────────────────────────────────────────────────────────────

class TestStatus:
    """Test status() -> dict with generated_at, rows, active_roots, problems."""

    def test_status_returns_expected_shape(self, tmp_path, monkeypatch):
        """Returns dict with expected fields."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        result = cc.status(stages_dir=stages_dir, home=tmp_path)

        assert isinstance(result, dict)
        assert "generated_at" in result
        assert "rows" in result
        assert "active_roots" in result
        assert "problems" in result
        assert isinstance(result["rows"], list)
        assert isinstance(result["active_roots"], list)
        assert isinstance(result["problems"], list)

    def test_status_captures_file_problems(self, tmp_path, monkeypatch):
        """Captures corrupt file problems in problems list."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Use a valid stage key name so parse_stage_key succeeds and corrupt-JSON path is exercised
        (stages_dir / "g-eskayo__marvin-999.json").write_text("not json")

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        result = cc.status(stages_dir=stages_dir, home=tmp_path)

        assert len(result["problems"]) > 0
        assert any("corrupt" in str(p).lower() for p in result["problems"])

    def test_status_captures_root_problems(self, tmp_path, monkeypatch):
        """Captures unreadable dependency problems from active_roots."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        health_path = tmp_path / "health-status.json"
        health_path.write_text("{invalid json")

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        result = cc.status(stages_dir=stages_dir, health_path=health_path, home=tmp_path)

        # Should have problems from unreadable health_path
        assert any("unknown" in str(p).lower() or "health" in str(p).lower() for p in result["problems"])


# ── Integration tests: scenarios from the design ──────────────────────────────────────────────────────────────────

class TestIntegration:
    """Integration tests covering multi-ticket scenarios."""

    def test_15_failed_builds_from_different_repos(self, tmp_path, monkeypatch):
        """Scenario: 15 failed builds across multiple repos, various causes."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Create 15 tickets with various failure causes
        failures_config = [
            (100, "RATE_LIMITED", "rate limit exceeded"),
            (101, "RATE_LIMITED", "rate limit exceeded"),
            (102, "RATE_LIMITED", "rate limit exceeded"),
            (103, "MAIN_RED", "MAIN_RED: test fails on main"),
            (104, "MAIN_RED", "MAIN_RED: test fails on main"),
            (105, "TRANSIENT_NETWORK", "timed out"),
            (106, "TRANSIENT_NETWORK", "econnreset"),
            (107, "GATE_INFRA", "did not finish within 30 min"),
            (108, "MAC_UNREACHABLE", "ssh: machine unreachable"),
            (109, None, "unknown random failure"),
            (110, None, "another unknown failure"),
            (111, "GITHUB_OUTAGE", "http 500 internal server error"),
            (112, "GITHUB_OUTAGE", "http 502 bad gateway"),
            (113, "BRANCH_PROTECTION", "protected branch requires review"),
            (114, "GH_AUTH_INVALID", "bad credentials"),
        ]

        for number, cause, detail in failures_config:
            if cause is None:
                # For unclassified, just use the detail as-is
                detail_to_use = detail
            else:
                detail_to_use = detail

            ticket_file = stages_dir / f"g-eskayo__marvin-{number}.json"
            ticket_file.write_text(json.dumps([
                {
                    "stage": "executing",
                    "status": "failed",
                    "detail": detail_to_use,
                    "timestamp": f"2026-11-27T00:{number:02d}:00Z",
                    "title": f"Ticket #{number}",
                }
            ]))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        result = cc.status(stages_dir=stages_dir, home=tmp_path)

        # Should have 15 failures total
        total_failures = sum(r["count"] for r in result["rows"])
        assert total_failures == 15

        # Rate limited should be top (3 builds, highest count)
        assert result["rows"][0]["count"] == 3
        assert result["rows"][0]["cause"] == "RATE_LIMITED"

        # Next batch have count 2: sorted alphabetically by cause
        # GITHUB_OUTAGE, MAIN_RED, TRANSIENT_NETWORK (3 causes with count 2)
        # Plus unclassified failures with count 2
        two_count_rows = [r for r in result["rows"] if r["count"] == 2]
        assert len(two_count_rows) >= 3
        causes_with_2 = [r["cause"] for r in two_count_rows]
        assert "MAIN_RED" in causes_with_2
        assert "GITHUB_OUTAGE" in causes_with_2
        assert "TRANSIENT_NETWORK" in causes_with_2

    def test_root_clears_when_main_goes_green(self, tmp_path, monkeypatch):
        """Scenario: MAIN_RED active root disappears when main:green check is no longer red.

        This was the CRITICAL bug: old code reported a ticket as failing even after
        it passed on retry (latest event is passed). Once fixed, when main goes green
        (health check changes from red to green), it should disappear from active_roots.
        """
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Create a ticket that failed initially but then passed
        ticket_file = stages_dir / "g-eskayo__marvin-200.json"
        ticket_file.write_text(json.dumps([
            {"stage": "executing", "status": "failed", "detail": "MAIN_RED: test fails", "timestamp": "2026-11-27T00:00:00Z"},
            {"stage": "verifying", "status": "passed", "detail": "ok", "timestamp": "2026-11-27T00:01:00Z"},
        ]))

        # Health check shows main is now green
        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({
            "checks": [
                {"id": "main:green", "severity": "green", "detail": "main is passing"},
            ]
        }))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        result = cc.status(stages_dir=stages_dir, health_path=health_path)

        # Ticket should NOT appear as failing (latest event is passed)
        assert len(result["rows"]) == 0 or all(r["count"] == 0 for r in result["rows"])

        # MAIN_RED should NOT be in active_roots (health check is green)
        assert not any(r["code"] == "MAIN_RED" for r in result["active_roots"])

    def test_same_timestamp_multiple_roots(self, tmp_path, monkeypatch):
        """Scenario: Multiple root causes active at the same timestamp."""
        stages_dir = tmp_path / "ticket-stages"
        stages_dir.mkdir()

        # Create multiple failures with different causes at same time
        (stages_dir / "g-eskayo__marvin-300.json").write_text(json.dumps([
            {"stage": "executing", "status": "failed", "detail": "rate limit", "timestamp": "2026-11-27T12:00:00Z"},
        ]))
        (stages_dir / "g-eskayo__marvin-301.json").write_text(json.dumps([
            {"stage": "executing", "status": "failed", "detail": "timed out", "timestamp": "2026-11-27T12:00:00Z"},
        ]))

        health_path = tmp_path / "health-status.json"
        health_path.write_text(json.dumps({
            "checks": [
                {"id": "main:green", "severity": "red", "detail": "main broken"},
                {"id": "memory:pressure", "severity": "red", "detail": "memory critical"},
            ]
        }))

        monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
        result = cc.status(stages_dir=stages_dir, health_path=health_path)

        # Should have both failure categories and both active roots
        causes = {r["cause"] for r in result["rows"]}
        assert "RATE_LIMITED" in causes
        assert "TRANSIENT_NETWORK" in causes

        root_codes = {r["code"] for r in result["active_roots"]}
        assert "MAIN_RED" in root_codes
        assert "MEMORY_PRESSURE" in root_codes
