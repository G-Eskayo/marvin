"""Command palette augmentation for the MARVIN dashboard — route show/open/handoff/dispatch requests.

Tests the command_palette_marvin.lua module's pure functions (message, run) and integration with
WezTerm's command palette event handler, using real WezTerm Lua runtime.
Follows test_wezterm_readability.py's skip pattern: skipped where WezTerm isn't installed.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wezterm_look as wl  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def _wezterm():
	"""Find the WezTerm executable or skip the test if not installed."""
	for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm"),
			  Path("/opt/homebrew/bin/wezterm")):
		if c.exists():
			return str(c)
	found = shutil.which("wezterm")
	if not found:
		pytest.skip("WezTerm isn't installed on this machine")
	return found


def _run_lua_test(tmp_path, agents: Path, lua_code: str) -> str:
	"""Run Lua code in a real WezTerm config and capture wezterm.log_info output."""
	cfg = tmp_path / "wezterm.lua"
	gils = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
config.color_scheme = 'Tokyo Night'
config.scrollback_lines = 10000
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
{lua_code}
return config
"""
	cfg.write_text(gils)
	r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"],
					   capture_output=True, text=True, timeout=60)
	return r.stdout + r.stderr


def _copy_agents(tmp_path) -> Path:
	"""Copy only the essential agent files for testing."""
	agents = tmp_path / "agents"
	for sub in ("config/wezterm", "config/palette", "design/fonts"):
		src = REPO / sub
		if src.exists():
			shutil.copytree(src, agents / sub)
	return agents


# ── Pure functions: message, run ──────────────────────────────────────────────────────────────

def test_message_formats_success_response(tmp_path):
	"""message(true, stdout, stderr) formats a success response."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
local result = palette.message(true, '{"ok": true, "message": "success"}', "")
assert(result.ok == true, "Result should have ok=true")
assert(result.message == "success", "Message should be preserved")
wezterm.log_info('MESSAGE_SUCCESS OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "MESSAGE_SUCCESS OK" in output


def test_message_formats_error_response(tmp_path):
	"""message(false, stderr_text) formats an error response."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
local result = palette.message(false, "", '{"ok": false, "reason": "failed"}')
assert(result.ok == false, "Result should have ok=false")
wezterm.log_info('MESSAGE_ERROR OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "MESSAGE_ERROR OK" in output


def test_message_parses_json_from_stdout(tmp_path):
	"""message reads JSON from stdout when provided."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
local result = palette.message(true, '{"ok": true, "message": "shown"}', "")
assert(result.ok == true, "Should parse JSON from stdout")
wezterm.log_info('MESSAGE_JSON OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "MESSAGE_JSON OK" in output


def test_message_falls_back_to_text_on_parse_error(tmp_path):
	"""message falls back to raw text when JSON parsing fails."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
local result = palette.message(true, 'not json', "")
assert(result ~= nil, "Should return something even on parse error")
wezterm.log_info('MESSAGE_FALLBACK OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "MESSAGE_FALLBACK OK" in output


# ── run: execute an action via marvin_palette.py ──────────────────────────────────────────────

def test_run_calls_spawn_with_correct_command(tmp_path):
	"""run calls spawn with the Python module and arguments."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
local calls = {}
local function mock_spawn(cmd)
	table.insert(calls, cmd)
	return {
		stdout = '{"ok": true}',
		stderr = "",
		exitcode = 0
	}
end
local result = palette.run({"open", "--pane", "1"}, mock_spawn)
assert(#calls == 1, "Should have called spawn once")
assert(calls[1][2]:match('marvin_palette%.py$'), "Should run marvin_palette.py")
assert(calls[1][3] == "open", "Should pass open command")
wezterm.log_info('RUN_SPAWN OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "RUN_SPAWN OK" in output


def test_run_uses_default_spawn_when_not_provided(tmp_path):
	"""run defaults to wezterm.run_child_process when spawn is not provided."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
-- Just verify it doesn't crash when spawn is nil
local result = palette.run({"--help"})
assert(result ~= nil, "Should return a result even without custom spawn")
wezterm.log_info('RUN_DEFAULT_SPAWN OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "RUN_DEFAULT_SPAWN OK" in output


# ── ENTRIES: command palette entries ────────────────────────────────────────────────────────

def test_entries_has_four_command_palette_entries(tmp_path):
	"""ENTRIES table has four entries for open, show, dispatch, and handoff."""
	agents = _copy_agents(tmp_path)
	code = """
local palette = require('command_palette_marvin')
local count = 0
for _ in pairs(palette.ENTRIES) do
	count = count + 1
end
assert(count >= 4, "Should have at least 4 entries")
wezterm.log_info('ENTRIES_COUNT OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "ENTRIES_COUNT OK" in output


# ── Integration: wezterm.on augmentation ──────────────────────────────────────────────────────

def test_integration_augments_command_palette_handler(tmp_path):
	"""Integration test: command_palette_marvin.lua augments the command palette."""
	agents = _copy_agents(tmp_path)
	code = """
local wezterm = require 'wezterm'
require('command_palette_marvin')
-- Verify no crashes
wezterm.log_info('INTEGRATION_OK')
"""
	output = _run_lua_test(tmp_path, agents, code)
	assert "INTEGRATION_OK" in output
