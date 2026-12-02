"""Tests for lib/gh_budget.py (GitHub API per-caller budget tracking).

Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_gh_budget.py -v
"""
from __future__ import annotations
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gh_budget as gb  # noqa: E402

NOW = 1_800_000_000.0


# ── config ──────────────────────────────────────────────────────────────────

def test_defaults_have_sensible_shares():
    assert gb.DEFAULTS["shares_per_minute"]["ticket-pipeline"] == 10
    assert gb.DEFAULTS["default_share_per_minute"] == 2


def test_missing_or_broken_config_falls_back_to_defaults(tmp_path):
    assert gb.load(tmp_path / "nope.json") == gb.DEFAULTS
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert gb.load(bad) == gb.DEFAULTS


def test_invalid_values_fall_back_field_by_field(tmp_path):
    p = tmp_path / "b.json"
    p.write_text(json.dumps({
        "shares_per_minute": {
            "ticket-pipeline": 10,
            "bad_caller": -5,
            "other_caller": "not_a_number"
        },
        "default_share_per_minute": -3,
    }))
    c = gb.load(p)
    assert c["shares_per_minute"]["ticket-pipeline"] == 10
    assert "bad_caller" not in c["shares_per_minute"]
    assert "other_caller" not in c["shares_per_minute"]
    assert c["default_share_per_minute"] == gb.DEFAULTS["default_share_per_minute"]


def test_validate_names_problems_and_load_still_falls_back(tmp_path):
    raw = {"shares_per_minute": "not_dict", "default_share_per_minute": -1}
    cfg, problems = gb.validate(raw)
    assert len(problems) >= 2
    assert cfg == gb.DEFAULTS


# ── share_for ──────────────────────────────────────────────────────────────

def test_share_for_exact_match():
    assert gb.share_for("ticket-pipeline", gb.DEFAULTS) == 10


def test_share_for_normalizes_via_display_name():
    assert gb.share_for("com.marvin.dashboard-webhook", gb.DEFAULTS) == 6


def test_share_for_unknown_caller_uses_default():
    assert gb.share_for("some-random-script.sh", gb.DEFAULTS) == gb.DEFAULTS["default_share_per_minute"]


def test_share_for_none_caller_uses_default():
    assert gb.share_for(None, gb.DEFAULTS) == gb.DEFAULTS["default_share_per_minute"]


# ── record ──────────────────────────────────────────────────────────────────

def test_caller_under_share_no_warning():
    state = {}
    new_state, warning = gb.record(state, "ticket-pipeline", NOW, gb.DEFAULTS)
    assert warning is None
    assert new_state["caller_budget"] is not None


def test_caller_over_share_warns_once():
    state = {}
    # First call over the 2-call share
    for i in range(1, 4):
        new_state, warning = gb.record(state, "unknown-caller.py", NOW + i * 0.1, gb.DEFAULTS)
        state = new_state
        if i <= 2:
            assert warning is None, f"call {i} should not warn (share is 2)"
        else:
            assert warning is not None, f"call {i} should warn (over share)"
            break

    # Same caller, same minute, another call — no second warning
    new_state, warning = gb.record(state, "unknown-caller.py", NOW + 3.1, gb.DEFAULTS)
    assert warning is None, "second over-share call in same minute should not warn"


def test_minute_rolls_over_caller_resets():
    state = {}
    # Three calls to unknown caller in minute 0 (share is 2, so 3rd call warns)
    for i in range(3):
        new_state, warning = gb.record(state, "test-caller", NOW + i * 0.1, gb.DEFAULTS)
        state = new_state
    # At this point, should have warned on 3rd call

    # Move to next minute (60 seconds later)
    new_state, warning = gb.record(state, "test-caller", NOW + 60.5, gb.DEFAULTS)
    state = new_state
    # First call in new minute: count=1, share=2, no warning

    # Second call in minute 1
    new_state, warning = gb.record(state, "test-caller", NOW + 60.6, gb.DEFAULTS)
    state = new_state
    # At count=2, still at share

    # Third call in minute 1: should warn because count=3 > share=2
    new_state, warning = gb.record(state, "test-caller", NOW + 60.7, gb.DEFAULTS)
    assert warning is not None, "over-share in new minute should warn (counter reset)"


def test_unknown_caller_uses_default_share(tmp_path):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps({"default_share_per_minute": 3}))
    cfg = gb.load(p)
    state = {}
    # Four calls to unknown caller
    for i in range(1, 5):
        new_state, warning = gb.record(state, "mystery-caller", NOW + i * 0.1, cfg)
        state = new_state
        if i == 4:
            assert warning is not None, "fourth call should warn (share is 3)"


def test_config_missing_uses_defaults():
    state = {}
    new_state, warning = gb.record(state, "test", NOW, None)
    assert new_state["caller_budget"] is not None


def test_malformed_config_doesnt_crash():
    state = {}
    bad_cfg = {"shares_per_minute": "not_dict"}
    cfg, _ = gb.validate(bad_cfg)
    new_state, warning = gb.record(state, "test", NOW, cfg)
    assert new_state["caller_budget"] is not None


def test_concurrent_callers_no_lost_updates(tmp_path):
    """Threads driving record() through real state flock should produce consistent totals."""
    import fcntl

    cfg = gb.DEFAULTS
    state_path = tmp_path / "state.json"
    state_lock_path = tmp_path / "state.lock"

    def call_n_times(caller_id, n, minute_offset):
        """Make n calls for a given caller, with per-call tiny variation."""
        for i in range(n):
            lock = open(state_lock_path, "a+")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    state = json.loads(state_path.read_text())
                except (OSError, ValueError):
                    state = {}
                new_state, _ = gb.record(state, f"caller-{caller_id}", NOW + minute_offset * 60 + i * 0.1, cfg)
                state_path.write_text(json.dumps(new_state))
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
                lock.close()

    threads = []
    for i in range(3):
        t = threading.Thread(target=call_n_times, args=(i, 5, 0))
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    final_state = json.loads(state_path.read_text())
    minute_key = f"minute_{int(NOW // 60)}"
    minute_data = final_state.get("caller_budget", {}).get(minute_key, {})
    total_calls = sum(minute_data.get("callers", {}).values())
    assert total_calls == 15, f"expected 15 total calls, got {total_calls}"


def test_timing_load_and_record_under_5ms():
    """Pure-function timing: load() and record() should be fast."""
    cfg = gb.load()

    iterations = 100
    t0 = time.time()
    for i in range(iterations):
        state = {}
        for j in range(5):
            state, _ = gb.record(state, f"test-{i % 3}", NOW + j * 0.1, cfg)
    elapsed_ms = (time.time() - t0) * 1000 / iterations
    assert elapsed_ms < 5, f"average iteration took {elapsed_ms:.2f}ms, should be < 5ms"
