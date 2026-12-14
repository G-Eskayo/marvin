"""lib/wezterm_status.py: WezTerm right-status line showing Mac label, health, plan usage, waiting chats, and session time.

Runs via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_wezterm_status.py -v
"""
from __future__ import annotations
import pytest
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch, call

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import wezterm_status as ws  # noqa: E402

NOW = 1_800_000_000.0
CURRENT_TIME = time.time()


def health_ok(now_s):
    # the shape health-status.json really has: overall red/yellow/green and a checks list
    return {"overall": "yellow", "checks": [{"id": "a", "severity": "yellow"}, {"id": "b", "severity": "yellow"}], "last_check": now_s}


def health_critical(now_s):
    return {"overall": "red", "checks": [{"id": c, "severity": "red"} for c in "abc"], "last_check": now_s}


def plan_ok():
    return {
        "status": "ok",
        "week": {"used_percentage": 45.0, "pace": 0.9, "left_at_reset_percentage": 55.0},
        "binding_limit": "none",
    }


def plan_binding_five_hour():
    return {
        "status": "ok",
        "week": {"used_percentage": 45.0, "pace": 1.1, "left_at_reset_percentage": 44.0},
        "binding_limit": "five_hour",
    }


# ---- build_bundle: assembles all status info ----

def test_build_bundle_combines_all_fields(tmp_path, monkeypatch):
    health_path = tmp_path / "health.json"
    plan_log_path = tmp_path / "plan-usage.jsonl"

    # Write health with stamp
    ws.stamped.write(health_path, health_ok(NOW), tolerance_s=1200)
    # Create plan log file (can be empty; tail_rows will be mocked)
    plan_log_path.write_text("")

    # Mock plan_usage functions to return a summary
    def mock_tail_rows(path):
        return [{"ts": "2026-01-01T00:00:00Z", "five_hour": {"used_percentage": 50}}]

    def mock_summarize(rows, now=None):
        return {
            "status": "ok",
            "binding_limit": "five_hour",
            "week": {"reading_age_min": 1},  # fresh: 1 minute old
        }

    monkeypatch.setattr(ws.plan_usage, "tail_rows", mock_tail_rows)
    monkeypatch.setattr(ws.plan_usage, "summarize", mock_summarize)

    def mock_list_chats():
        return [
            {"id": "chat1", "pane": 1, "ticket": 123, "started_at": NOW - 60},
            {"id": "chat2", "pane": 2, "state": "waiting", "ticket": 456, "started_at": NOW - 120},
        ]

    def mock_remote_macs():
        return {"mac-mini": {"tailscale_hostname": "mini.local"}}

    def mock_fetch(host):
        if host == "mini.local":
            return {"waiting": 1, "wezterm": True}
        return None

    bundle = ws.build_bundle(
        now=NOW,
        list_chats=mock_list_chats,
        fetch=mock_fetch,
        remote_macs=mock_remote_macs,
        label="MacBook",
        health_path=health_path,
        plan_log_path=plan_log_path,
    )

    assert bundle["label"] == "MacBook"
    assert bundle["health"] == {"overall": "yellow", "red": 0, "yellow": 2}
    assert bundle["plan"]["status"] == "ok"
    assert bundle["plan"]["binding_limit"] == "five_hour"
    assert len(bundle["chats"]) == 2
    assert "1" in bundle["chats"]
    assert "2" in bundle["chats"]
    assert bundle["waiting"]["here"] == 1  # one waiting chat locally
    assert bundle["waiting"]["remote"]["mac-mini"]["waiting"] == 1


def test_build_bundle_health_missing_or_stale():
    bundle = ws.build_bundle(
        now=NOW,
        health_path=Path("/missing/health.json"),
    )
    assert bundle["health"] is None


def test_build_bundle_plan_staleness_check(tmp_path, monkeypatch):
    """Plan is read from plan-usage.jsonl with staleness check."""
    plan_log_path = tmp_path / "plan-usage.jsonl"
    plan_log_path.write_text("")  # Create the file so exists() returns True

    # Stale reading should be rejected (reading_age_min * 60 > PLAN_TOLERANCE_S)
    def mock_tail_rows_stale(path):
        return [{"ts": "2024-01-01T00:00:00Z", "five_hour": {"used_percentage": 50}}]

    def mock_summarize_stale(rows, now=None):
        # Simulate a stale summary (reading was 25 hours old = 1500 minutes)
        # PLAN_TOLERANCE_S = 1200 seconds = 20 minutes, so 1500 min >> 20 min
        return {
            "status": "ok",
            "binding_limit": "five_hour",
            "week": {"reading_age_min": 1500},
        }

    monkeypatch.setattr(ws.plan_usage, "tail_rows", mock_tail_rows_stale)
    monkeypatch.setattr(ws.plan_usage, "summarize", mock_summarize_stale)

    bundle = ws.build_bundle(now=NOW, plan_log_path=plan_log_path)
    assert bundle["plan"] is None  # stale plan should be rejected

    # Fresh reading should be accepted
    def mock_summarize_fresh(rows, now=None):
        return {
            "status": "ok",
            "binding_limit": "five_hour",
            "week": {"reading_age_min": 5},  # 5 minutes = 300 seconds, well under PLAN_TOLERANCE_S
        }

    monkeypatch.setattr(ws.plan_usage, "summarize", mock_summarize_fresh)
    bundle = ws.build_bundle(now=NOW, plan_log_path=plan_log_path)
    assert bundle["plan"] is not None
    assert bundle["plan"]["binding_limit"] == "five_hour"


def test_build_bundle_waiting_counts_state_waiting_chats():
    def mock_list_chats():
        return [
            {"id": "c1", "pane": 1, "state": "working", "started_at": NOW},
            {"id": "c2", "pane": 2, "state": "waiting", "started_at": NOW},
            {"id": "c3", "pane": 3, "state": "waiting", "started_at": NOW},
            {"id": "c4", "pane": 4, "state": "done", "started_at": NOW},
        ]

    bundle = ws.build_bundle(now=NOW, list_chats=mock_list_chats)
    assert bundle["waiting"]["here"] == 2


def test_build_bundle_chats_keyed_by_pane_not_id():
    """Chats should be keyed by pane id (as string) for Lua lookup."""
    def mock_list_chats():
        return [
            {"id": "chat-abc123", "pane": 1, "ticket": 100, "started_at": NOW - 60},
            {"id": "chat-def456", "pane": 2, "ticket": 200, "started_at": NOW - 120},
        ]

    bundle = ws.build_bundle(now=NOW, list_chats=mock_list_chats)
    # Chats should be keyed by pane id as string
    assert "1" in bundle["chats"]
    assert "2" in bundle["chats"]
    assert bundle["chats"]["1"]["ticket"] == 100
    assert bundle["chats"]["2"]["ticket"] == 200
    # Old id-based keying should not be present
    assert "chat-abc123" not in bundle["chats"]


def test_build_bundle_excludes_unknown_chats():
    """Unknown chats (unknown=True) should be excluded from both waiting count and chats map."""
    def mock_list_chats():
        return [
            {"id": "c1", "pane": 1, "state": "waiting", "ticket": 111, "started_at": NOW, "unknown": False},
            {"id": "c2", "pane": 2, "state": "waiting", "ticket": 222, "started_at": NOW, "unknown": True},  # unknown
            {"id": "c3", "pane": 3, "state": "working", "ticket": 333, "started_at": NOW, "unknown": True},  # unknown
        ]

    bundle = ws.build_bundle(now=NOW, list_chats=mock_list_chats)
    # Only the non-unknown waiting chat should be counted
    assert bundle["waiting"]["here"] == 1
    # Only non-unknown chats should be in the map
    assert "1" in bundle["chats"]  # known chat
    assert "2" not in bundle["chats"]  # unknown chat excluded
    assert "3" not in bundle["chats"]  # unknown chat excluded


def test_build_bundle_remote_fetch_independent_try_except():
    """Each remote Mac fetch is wrapped independently; one failure doesn't block others."""
    def mock_remote_macs():
        return {
            "mac-mini": {"tailscale_hostname": "mini.local"},
            "box": {"tailscale_hostname": "box.local"},
        }

    def mock_fetch(host):
        if host == "mini.local":
            raise Exception("offline")
        return {"waiting": 2, "wezterm": True}

    bundle = ws.build_bundle(now=NOW, remote_macs=mock_remote_macs, fetch=mock_fetch)
    # mac-mini should not be in remote (failed), box should have the data
    assert "mac-mini" not in bundle["waiting"]["remote"]
    assert bundle["waiting"]["remote"]["box"]["waiting"] == 2


# ---- format_status: pure formatter with tier logic ----

def test_refresh_throttles_by_cache_age(tmp_path):
    """Refresh should skip rebuilding while cache is fresher than tolerance_s."""
    cache = tmp_path / "logs" / "status.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    built = []

    def mock_build(*args, **kwargs):
        built.append(1)
        return {"label": "MB", "health": None, "plan": None, "waiting": {"here": 0, "remote": {}}, "chats": {}}

    # First call builds (no cache yet)
    ws.refresh(cache_path=cache, tolerance_s=60, build=mock_build)
    assert len(built) == 1
    assert cache.exists()

    # Second call within tolerance reads cache, doesn't rebuild (60s is long enough for quick test)
    ws.refresh(cache_path=cache, tolerance_s=60, build=mock_build)
    assert len(built) == 1  # still 1, not rebuilt (stamped file is fresh)


def test_refresh_writes_stamped_bundle(tmp_path):
    """refresh should write the bundle with a written_at timestamp."""
    cache = tmp_path / "logs" / "status.json"
    cache.parent.mkdir(parents=True, exist_ok=True)

    def mock_build(*args, **kwargs):
        return {"label": "MB", "health": None, "plan": None, "waiting": {"here": 0, "remote": {}}, "chats": {}}

    ws.refresh(cache_path=cache, build=mock_build)

    content = json.loads(cache.read_text())
    assert "written_at" in content
    assert isinstance(content["written_at"], (int, float))
    assert content["label"] == "MB"


def test_refresh_swallows_exceptions_exit_zero():
    """Any exception in refresh should be swallowed; exit 0."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        cache = Path(tmp) / "status.json"

        def mock_build(*args, **kwargs):
            raise ValueError("oops")

        # Should not raise, return 0
        result = ws.refresh(cache_path=cache, build=mock_build)
        assert result == 0


def test_refresh_throttles_correctly(tmp_path, monkeypatch):
    """Throttle threshold (5s) is much smaller than timer interval (15s), so rebuilds land every 15-20s.
    When cache is fresher than 5s, skip; when older than 5s, rebuild."""
    cache = tmp_path / "status.json"
    built = []
    call_count = [0]

    def mock_build(*args, **kwargs):
        built.append(1)
        return {"label": "MB", "health": None, "plan": None, "waiting": {"here": 0, "remote": {}}, "chats": {}}

    # Mock stamped.read to simulate cache ages
    def mock_stamped_read(path, **kwargs):
        call_count[0] += 1
        if call_count[0] == 1:
            # First read: file doesn't exist, raise exception so first build happens
            raise FileNotFoundError("no cache")
        elif call_count[0] == 2:
            # Second read: return fresh cache (age_s = 2 < 5)
            result = MagicMock()
            result.value = {"label": "MB"}
            result.age_s = 2
            result.stale = False
            return result
        elif call_count[0] == 3:
            # Third read: return stale cache (age_s = 10 > 5)
            result = MagicMock()
            result.value = {"label": "MB"}
            result.age_s = 10
            result.stale = False
            return result
        else:
            raise FileNotFoundError("no cache")

    monkeypatch.setattr(ws.stamped, 'read', mock_stamped_read)

    # First call builds (no cache, reads raise FileNotFoundError)
    ws.refresh(cache_path=cache, tolerance_s=5, build=mock_build)
    assert len(built) == 1

    # Second call should skip (cache < 5s old)
    ws.refresh(cache_path=cache, tolerance_s=5, build=mock_build)
    assert len(built) == 1  # still 1, skipped

    # Third call with stale cache (10s > 5s) should rebuild
    ws.refresh(cache_path=cache, tolerance_s=5, build=mock_build)
    assert len(built) == 2  # now rebuilt


# ---- CLI ----

def test_cli_refresh_command(tmp_path):
    """Test the main CLI entry point parses --write correctly."""
    cache = tmp_path / "logs" / "s.json"
    cache.parent.mkdir(parents=True, exist_ok=True)

    # Test: `wezterm_status.py refresh --write <path>` calls refresh with the path
    with patch.object(ws, 'refresh', return_value=0) as mock_refresh:
        result = ws.main(['refresh', '--write', str(cache)])
        assert result == 0
        mock_refresh.assert_called_once_with(cache_path=str(cache))


def test_cli_refresh_without_write(tmp_path):
    """Test: `wezterm_status.py refresh` calls refresh with default path."""
    with patch.object(ws, 'refresh', return_value=0) as mock_refresh:
        result = ws.main(['refresh'])
        assert result == 0
        # Should call with default path (STATUS_PATH)
        mock_refresh.assert_called_once_with(cache_path=None)


def test_cli_help(capsys):
    """Test: `wezterm_status.py -h` prints help and exits 0."""
    result = ws.main(['-h'])
    assert result == 0
    captured = capsys.readouterr()
    assert "wezterm_status.py refresh" in captured.out


def test_cli_unknown_command():
    """Test: unknown command returns 2."""
    result = ws.main(['unknown'])
    assert result == 2


# ── health uses the words health-status.json really writes: red / yellow / green (review finding) ──

def test_health_is_read_in_the_files_own_vocabulary_with_counts(tmp_path):
    p = tmp_path / "health.json"
    checks = [{"id": "a", "severity": "red"}, {"id": "b", "severity": "yellow"}, {"id": "c", "severity": "yellow"},
              {"id": "d", "severity": "green"}, {"id": "e", "severity": "unknown"}, "junk"]
    ws.stamped.write(p, {"overall": "red", "checks": checks}, tolerance_s=1200)
    assert ws.build_bundle(now=NOW, health_path=p)["health"] == {"overall": "red", "red": 1, "yellow": 2}


@pytest.mark.parametrize("overall", ["green", "yellow"])
def test_green_and_yellow_are_real_severities(tmp_path, overall):
    p = tmp_path / "health.json"
    ws.stamped.write(p, {"overall": overall, "checks": []}, tolerance_s=1200)
    assert ws.build_bundle(now=NOW, health_path=p)["health"]["overall"] == overall


@pytest.mark.parametrize("overall", ["critical", "ok", "unknown", None, 3])
def test_any_other_overall_means_no_health(tmp_path, overall):
    p = tmp_path / "health.json"
    ws.stamped.write(p, {"overall": overall, "checks": []}, tolerance_s=1200)
    assert ws.build_bundle(now=NOW, health_path=p)["health"] is None


def test_python_ships_no_second_formatter():
    assert not hasattr(ws, "format_status"), "Lua renders the status; a Python copy would drift (review finding)"


# ── the Lua renderer itself, run in real WezTerm Lua (skipped where WezTerm isn't installed) ──

def _wezterm():
    import shutil
    for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm")):
        if c.exists():
            return str(c)
    found = shutil.which("wezterm")
    if not found:
        pytest.skip("WezTerm isn't installed on this machine")
    return found


def _lua(tmp_path, code):
    import subprocess
    repo = Path(__file__).resolve().parents[2]
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(f"local wezterm = require 'wezterm'\nlocal config = wezterm.config_builder()\n"
                   f"package.path = package.path .. ';{repo}/config/wezterm/?.lua'\n{code}\nreturn config\n")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"], capture_output=True, text=True, timeout=60)
    return r.stdout + r.stderr


LUA_BUNDLE = """local b = { label = 'Mini', health = { overall = 'red', red = 1, yellow = 2 },
  plan = { binding_limit = 'five_hour' }, waiting = { here = 2, remote = { ['mac-laptop'] = { waiting = 1 } } },
  chats = { ['7'] = { started_at = 1000 } } }
"""


def test_lua_render_tiers_by_columns_and_uses_the_real_health_words(tmp_path):
    out = _lua(tmp_path, LUA_BUNDLE + """
local s = require('status_line')
local full = s.render(b, 120, '7', 1000 + 125 * 60)
assert(full:find('Mini', 1, true) and full:find('2w', 1, true) and full:find('2h5m', 1, true), full)
assert(full:find('5h', 1, true), 'plan shown: ' .. full)
local compact = s.render(b, 60, '7', 1000)
assert(compact:find('Mini', 1, true) and not compact:find('5h', 1, true), compact)
assert(s.render(b, 30, '7', 1000):find('2', 1, true), 'minimal shows waiting')
assert(s.render({ health = { overall = 'green' } }, 120, '1', 0) ~= s.render({ health = { overall = 'red', red = 1 } }, 120, '1', 0))
assert(s.render(nil, 120, '1', 0) == '')
assert(s.render({}, nil, '1', 0) == '', 'no width: nothing, never an error')
wezterm.log_info('LUA_RENDER OK')
""")
    assert "LUA_RENDER OK" in out


def test_lua_status_never_raises_on_a_window_without_cols(tmp_path):
    out = _lua(tmp_path, LUA_BUNDLE + """
local s = require('status_line')
local pane = { pane_id = function() return 7 end, get_dimensions = function() return { cols = 100 } end }
local window = { get_dimensions = function() return { pixel_width = 800, dpi = 144 } end }
local ok, text = pcall(s.text, window, pane, function() return b end)
assert(ok and type(text) == 'string' and text:find('Mini', 1, true), tostring(text))
local bad = { pane_id = function() error('gone') end }
local ok2, text2 = pcall(s.text, window, bad, function() return b end)
assert(ok2 and text2 == '', 'a broken pane gives an empty status, never an error')
wezterm.log_info('LUA_SAFE OK')
""")
    assert "LUA_SAFE OK" in out


def test_only_one_handler_writes_the_right_status():
    """main's tab marquee needs every update to be a change; a second writer would fight it (merge of main, 12-10)."""
    lua = Path(__file__).resolve().parents[2] / "config" / "wezterm"
    # The tab bar module owns it since the look split (marvin#1686); a leftover copy of that module would be a second.
    writers = [f.name for f in lua.glob("*.lua") if "set_right_status" in f.read_text()]
    assert writers == ["marvin_tab_bar.lua"], writers
    assert "update-right-status" not in (lua / "status_line.lua").read_text()
    assert "status_line.text(window, pane)" in (lua / "marvin_tab_bar.lua").read_text()
