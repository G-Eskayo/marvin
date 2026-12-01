"""Health check pipeline:stalled (marvin#1421): two blocked ticket scans in a row turn it red, which the one alert path
tells the owner about once (then daily while it lasts) and clears on its own. Purpose metric: alert within 2 hours of
ready tickets and zero dispatches, never more than 6 hours silent. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_pipeline_stall_check.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import health_checks as hc  # noqa: E402

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
WHY = "197 ready, none started: disk 13.4 GB free on mac-mini-1, minimum 15; macbook-pro-1 not available"


def runs_file(tmp_path, statuses, gap_min=20, last_age_min=10):
    """Runs oldest first, each gap_min apart, the newest finishing last_age_min ago."""
    runs = []
    n = len(statuses)
    for i, st in enumerate(statuses):
        start = NOW - timedelta(minutes=last_age_min + 5 + (n - 1 - i) * gap_min)
        runs.append({"id": str(i), "status": st, "started_at": start.isoformat(),
                     "finished_at": None if st == "running" else (start + timedelta(minutes=5)).isoformat(),
                     "steps": [], "summary": "", "error": WHY if st == "blocked" else ""})
    p = tmp_path / "ticket-pipeline.json"
    p.write_text(json.dumps({"job": "ticket-pipeline", "runs": runs}))
    return p


def check(p):
    return hc.check_pipeline_stalled(p, now=NOW)


def test_two_blocked_scans_in_a_row_is_red_with_the_reason_and_how_long(tmp_path):
    r = check(runs_file(tmp_path, ["passed", "blocked", "blocked"]))
    assert r["severity"] == "red" and r["id"] == "pipeline:stalled"
    assert "disk 13.4 GB free" in r["detail"]
    assert "2 scans in a row" in r["detail"]


def test_one_blocked_scan_is_yellow_not_an_alert(tmp_path):
    assert check(runs_file(tmp_path, ["passed", "passed", "blocked"]))["severity"] == "yellow"


def test_a_scan_that_dispatched_clears_it(tmp_path):
    assert check(runs_file(tmp_path, ["blocked", "blocked", "blocked", "passed"]))["severity"] == "green"


def test_a_running_scan_on_top_does_not_hide_the_streak(tmp_path):
    assert check(runs_file(tmp_path, ["blocked", "blocked", "running"]))["severity"] == "red"


def test_a_failed_scan_neither_breaks_nor_extends_the_streak(tmp_path):
    # a crash is reported by its own error path; it doesn't mean tickets started
    r = check(runs_file(tmp_path, ["blocked", "failed", "blocked"]))
    assert r["severity"] == "red"


def test_the_detail_says_how_long_nothing_started(tmp_path):
    r = check(runs_file(tmp_path, ["passed"] + ["blocked"] * 18, gap_min=20))
    assert "for 5.9h" in r["detail"]   # oldest blocked scan started 10 + 5 + 17 x 20 = 355 min ago
    assert r["value"] == 18


def test_no_run_log_means_not_the_scanner_so_no_card(tmp_path):
    assert check(tmp_path / "missing.json") is None


def test_scans_that_stopped_long_ago_mean_not_the_scanner_here(tmp_path):
    # the standby Mac keeps an old log; the stall card belongs to the Mac that scans now
    assert check(runs_file(tmp_path, ["blocked", "blocked"], last_age_min=6 * 60)) is None


def test_an_unreadable_log_is_unknown_not_green(tmp_path):
    p = tmp_path / "ticket-pipeline.json"
    p.write_text("{oops")
    assert check(p)["severity"] == "unknown"


def test_the_health_sweep_runs_it():
    assert "pipeline:stalled" in [c[0] for c in hc.default_checks()]
