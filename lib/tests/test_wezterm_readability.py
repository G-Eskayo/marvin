"""marvin#1073: WezTerm readability controls — glass/solid toggle and crisp font sizes.

Tests the readability.lua module's pure functions (crisp_sizes, step, is_solid, toggle, size_step)
and integration with marvin.lua's colors system, using real WezTerm Lua runtime.
Follows test_wezterm_look.py's skip pattern: skipped where WezTerm isn't installed.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wezterm_look as wl  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PALETTE = json.loads((REPO / "config" / "palette" / "wezterm.json").read_text())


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
        shutil.copytree(REPO / sub, agents / sub)
    return agents


# ── Pure functions: crisp_sizes, step ───────────────────────────────────────────────────────

def test_crisp_sizes_retina_generates_125pt_steps(tmp_path):
    """At scale=2 (Retina), crisp sizes are 12.5pt apart."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local sizes = readability.crisp_sizes(2, 10, 50)
-- Expect 12.5, 25, 37.5 (steps of P/UPM * 25.0 * (2/2) = 1.0pt... wait)
-- P=40, UPM=1000, so P/UPM = 0.04
-- step = 0.04 * 25.0 * (2/2) = 1.0 ... no that's wrong
-- Actually: step_pt = (P / UPM) * 25.0 * (2 / scale)
-- step_pt = (40/1000) * 25.0 * (2/2) = 0.04 * 25.0 = 1.0pt
-- So sizes should be: 10, 11, 12, ..., 50? That's not crisp.
-- Wait, let me recalculate. The pixel grid means:
-- font_size_pt * scale * (P/UPM) must be an integer
-- 25pt * 2 * 0.04 = 2 (yes, that works)
-- So the step between crisp sizes at scale 2 is P/UPM * 25 = 0.04 * 25 = 1.0pt? No.
-- Actually the step should be such that (step * scale * P/UPM) is 1.
-- So step = UPM / (P * scale) = 1000 / (40 * 2) = 1000/80 = 12.5pt ✓
local ok = (#sizes > 0)
for _, sz in ipairs(sizes) do
  if math.abs((sz - sizes[1]) % 12.5) > 0.01 then ok = false end
end
assert(ok, 'Retina steps should be 12.5pt')
wezterm.log_info('CRISP_SIZES_RETINA OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "CRISP_SIZES_RETINA OK" in output


def test_crisp_sizes_non_retina_generates_25pt_steps(tmp_path):
    """At scale=1 (non-Retina), crisp sizes are 25pt apart."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local sizes = readability.crisp_sizes(1, 20, 80)
-- step = UPM / (P * scale) = 1000 / (40 * 1) = 25pt
local ok = (#sizes > 0)
for _, sz in ipairs(sizes) do
  if math.abs((sz - sizes[1]) % 25.0) > 0.01 then ok = false end
end
assert(ok, 'Non-Retina steps should be 25pt')
assert(math.abs(sizes[1] - 25.0) < 0.01, 'First size should be 25pt')
wezterm.log_info('CRISP_SIZES_NON_RETINA OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "CRISP_SIZES_NON_RETINA OK" in output


def test_crisp_sizes_25_appears_in_both_scales(tmp_path):
    """25pt must be crisp on both Retina and non-Retina."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local retina = readability.crisp_sizes(2, 10, 50)
local non_retina = readability.crisp_sizes(1, 10, 50)
local has_25_retina = false
local has_25_non_retina = false
for _, sz in ipairs(retina) do
  if math.abs(sz - 25.0) < 0.01 then has_25_retina = true end
end
for _, sz in ipairs(non_retina) do
  if math.abs(sz - 25.0) < 0.01 then has_25_non_retina = true end
end
assert(has_25_retina and has_25_non_retina, '25pt should be crisp on both scales')
wezterm.log_info('CRISP_25_BOTH_SCALES OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "CRISP_25_BOTH_SCALES OK" in output


def test_crisp_sizes_with_lo_greater_than_hi_returns_empty(tmp_path):
    """If lo > hi, return empty list instead of error."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local sizes = readability.crisp_sizes(2, 50, 10)
assert(#sizes == 0, 'lo > hi should return empty list')
wezterm.log_info('CRISP_SIZES_EMPTY OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "CRISP_SIZES_EMPTY OK" in output


def test_crisp_sizes_with_huge_range_is_bounded(tmp_path):
    """crisp_sizes(1..1000) completes promptly and doesn't runaway."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local sizes = readability.crisp_sizes(2, 1, 1000)
assert(#sizes <= 1000, 'Should not exceed safety bound')
assert(#sizes > 0, 'Should have at least one size')
wezterm.log_info('CRISP_SIZES_BOUNDED OK: ' .. tostring(#sizes) .. ' sizes')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "CRISP_SIZES_BOUNDED OK" in output


def test_crisp_sizes_with_bad_scale_defaults_to_retina(tmp_path):
    """scale=0, negative, or nil fall back to scale=2 (Retina)."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local nil_scale = readability.crisp_sizes(nil, 10, 50)
local zero_scale = readability.crisp_sizes(0, 10, 50)
local neg_scale = readability.crisp_sizes(-1, 10, 50)
local retina = readability.crisp_sizes(2, 10, 50)
-- All should match Retina (12.5pt steps)
assert(#nil_scale > 0 and #zero_scale > 0 and #neg_scale > 0, 'All should produce sizes')
assert(math.abs(nil_scale[1] - retina[1]) < 0.01, 'nil scale should match Retina')
wezterm.log_info('CRISP_SIZES_BAD_SCALE OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "CRISP_SIZES_BAD_SCALE OK" in output


def test_step_on_grid_moves_to_next_size(tmp_path):
    """step(25, 2, 1) from on-grid size goes to next size."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
-- At scale 2, sizes are ..., 12.5, 25, 37.5, ...
local next_size = readability.step(25.0, 2, 1, 10, 50)
assert(math.abs(next_size - 37.5) < 0.01, 'Should step to 37.5')
local prev_size = readability.step(25.0, 2, -1, 10, 50)
assert(math.abs(prev_size - 12.5) < 0.01, 'Should step back to 12.5')
wezterm.log_info('STEP_ON_GRID OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "STEP_ON_GRID OK" in output


def test_step_off_grid_snaps_in_direction(tmp_path):
    """step(30, 2, 1) off-grid snaps down to 25, then steps to 37.5."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
-- 30 is between 25 and 37.5; stepping up should snap to nearest-down then step
local next_size = readability.step(30.0, 2, 1, 10, 50)
assert(math.abs(next_size - 37.5) < 0.01, 'Off-grid up should snap then step to 37.5')
local prev_size = readability.step(30.0, 2, -1, 10, 50)
assert(math.abs(prev_size - 25.0) < 0.01, 'Off-grid down should snap to 25')
wezterm.log_info('STEP_OFF_GRID OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "STEP_OFF_GRID OK" in output


def test_step_at_boundary_clamps_and_is_idempotent(tmp_path):
    """step at hi/lo boundary doesn't overshoot and repeated calls are idempotent."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
-- At scale 2, crisp sizes are 12.5, 25, 37.5, 50, ... in range [10, 50]
local at_max = readability.step(50.0, 2, 1, 10, 50)
assert(math.abs(at_max - 50.0) < 0.01, 'At max stepping up should stay at max')
at_max = readability.step(at_max, 2, 1, 10, 50)
assert(math.abs(at_max - 50.0) < 0.01, 'Repeated steps at max should be idempotent')

-- For min: use 12.5 which is the first crisp size in [10, 50]
local at_min = readability.step(12.5, 2, -1, 10, 50)
assert(math.abs(at_min - 12.5) < 0.01, 'At min crisp size stepping down should stay at min')
at_min = readability.step(at_min, 2, -1, 10, 50)
assert(math.abs(at_min - 12.5) < 0.01, 'Repeated steps at min should be idempotent')
wezterm.log_info('STEP_BOUNDARY_CLAMPS OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "STEP_BOUNDARY_CLAMPS OK" in output


def test_step_off_grid_above_max_stays_at_max(tmp_path):
    """Stepping up from above all crisp sizes clamps to max, doesn't return min."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
-- At scale 2, crisp sizes in [10, 50] are 12.5, 25, 37.5, 50
-- Step up from 120 (above all) should clamp to 50, not shrink to 12.5
local result = readability.step(120.0, 2, 1, 10, 50)
assert(math.abs(result - 50.0) < 0.01, 'Off-grid above max should clamp to max, got ' .. tostring(result))
wezterm.log_info('STEP_OFF_GRID_ABOVE_MAX OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "STEP_OFF_GRID_ABOVE_MAX OK" in output


def test_step_off_grid_below_min_clamps_correctly(tmp_path):
    """Stepping down from below all crisp sizes clamps to min."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
-- At scale 2, crisp sizes in [10, 50] are 12.5, 25, 37.5, 50
-- Step down from 5 (below all) should clamp to min (12.5)
local result = readability.step(5.0, 2, -1, 10, 50)
assert(math.abs(result - 12.5) < 0.01, 'Off-grid below min should clamp to min, got ' .. tostring(result))
wezterm.log_info('STEP_OFF_GRID_BELOW_MIN OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "STEP_OFF_GRID_BELOW_MIN OK" in output


# ── Window dimensions and DPI ──────────────────────────────────────────────────────────────

def test_size_step_derives_scale_from_dpi(tmp_path):
    """size_step correctly derives scale from window DPI: scale = dpi / 72."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local wezterm = require 'wezterm'

-- Mock window with Retina DPI (144 = 72*2)
local retina_window = {
  get_dimensions = function(self) return { dpi = 144 } end,
  get_config_overrides = function(self) return { font_size = 25.0 } end,
}

-- Step up from 25.0 on Retina should go to 37.5 (crisp size on scale 2)
local overrides = { font_size = 25.0 }
readability.size_step(overrides, retina_window, 1, 10, 50)
assert(math.abs(overrides.font_size - 37.5) < 0.01, 'Retina DPI 144 (scale 2) should step to 37.5')

-- Mock window with non-Retina DPI (72 = 72*1)
local non_retina_window = {
  get_dimensions = function(self) return { dpi = 72 } end,
  get_config_overrides = function(self) return { font_size = 25.0 } end,
}

-- Step up from 25.0 on non-Retina should go to 50.0 (crisp size on scale 1 is 25pt steps)
overrides = { font_size = 25.0 }
readability.size_step(overrides, non_retina_window, 1, 10, 100)
assert(math.abs(overrides.font_size - 50.0) < 0.01, 'Non-Retina DPI 72 (scale 1) should step to 50.0')

wezterm.log_info('SIZE_STEP_DPI_SCALE OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "SIZE_STEP_DPI_SCALE OK" in output


# ── State functions: is_solid, toggle ───────────────────────────────────────────────────────

def test_is_solid_checks_exactly_1_0(tmp_path):
    """is_solid is true only for opacity == 1.0, not 0.9999 or 1.0001."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
assert(readability.is_solid({window_background_opacity = 1.0}), 'Should be solid at 1.0')
assert(not readability.is_solid({window_background_opacity = 0.9999}), 'Should not be solid at 0.9999')
assert(not readability.is_solid({window_background_opacity = 0.6}), 'Should not be solid at 0.6')
assert(not readability.is_solid({window_background_opacity = 0.3}), 'Should not be solid at 0.3')
assert(not readability.is_solid({}), 'Should not be solid with no opacity set')
wezterm.log_info('IS_SOLID_EXACT OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "IS_SOLID_EXACT OK" in output


def test_toggle_glass_to_solid(tmp_path):
    """Toggle from glass state (0.6) to solid (1.0)."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local t = { glass_focused = 0.6, background = '#000', foreground = '#fff', ansi = {}, brights = {} }
local overrides = { window_background_opacity = 0.6 }
readability.toggle(overrides, t, marvin.colors)
assert(math.abs(overrides.window_background_opacity - 1.0) < 0.001, 'Should toggle to solid (1.0)')
wezterm.log_info('TOGGLE_GLASS_TO_SOLID OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "TOGGLE_GLASS_TO_SOLID OK" in output


def test_toggle_solid_to_glass(tmp_path):
    """Toggle from solid state (1.0) back to glass (0.6)."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local t = { glass_focused = 0.6, background = '#000', foreground = '#fff', ansi = {}, brights = {} }
local overrides = { window_background_opacity = 1.0 }
readability.toggle(overrides, t, marvin.colors)
assert(math.abs(overrides.window_background_opacity - 0.6) < 0.001, 'Should toggle to glass (0.6)')
wezterm.log_info('TOGGLE_SOLID_TO_GLASS OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "TOGGLE_SOLID_TO_GLASS OK" in output


def test_toggle_during_fade_uses_mid_value(tmp_path):
    """Toggle from a mid-fade value (0.45) to solid (1.0), then back to glass (0.6)."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local t = { glass_focused = 0.6, background = '#000', foreground = '#fff', ansi = {}, brights = {} }
local overrides = { window_background_opacity = 0.45 }  -- mid-fade value
readability.toggle(overrides, t, marvin.colors)
assert(math.abs(overrides.window_background_opacity - 1.0) < 0.001, 'Mid-fade toggle to solid')
readability.toggle(overrides, t, marvin.colors)
assert(math.abs(overrides.window_background_opacity - 0.6) < 0.001, 'Solid toggle back to glass (0.6)')
wezterm.log_info('TOGGLE_DURING_FADE OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "TOGGLE_DURING_FADE OK" in output


# ── Integration: no interference between actions ─────────────────────────────────────────────

def test_no_clobber_toggle_then_resize(tmp_path):
    """Toggle to solid, then resize, and opacity stays solid (via real callbacks)."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local wezterm = require 'wezterm'
local t = { glass_focused = 0.6, background = '#000', foreground = '#fff', cursor = '#fff',
           selection_bg = '#fff', selection_fg = '#000', tab_active_bg = '#fff', tab_active_fg = '#000',
           tab_inactive_fg = '#888', ansi = {}, brights = {} }

-- Mock window that holds overrides and simulates get_config_overrides/set_config_overrides
local mock_window = {
  _overrides = { window_background_opacity = 0.6, font_size = 25.0 },
  get_config_overrides = function(self) local c = {} for k, v in pairs(self._overrides) do c[k] = v end return c end,
  set_config_overrides = function(self, o) self._overrides = o end,
  get_dimensions = function(self) return { dpi = 144 } end  -- Retina: 144 dpi = 144/72 = scale 2
}

-- The shipped callbacks, the same closures readability.apply binds to keys and the palette
local cb = readability.callbacks(t, { lo = 10, hi = 50 })
local do_toggle, do_size_up = cb.toggle, cb.size_up

-- Toggle from glass (0.6) to solid (1.0)
do_toggle(mock_window, nil)
assert(math.abs(mock_window._overrides.window_background_opacity - 1.0) < 0.001, 'Toggle to solid')

-- Now resize via size-up callback (simulating size-up key press)
do_size_up(mock_window, nil)
-- Check opacity is still 1.0 (not clobbered by resize)
assert(math.abs(mock_window._overrides.window_background_opacity - 1.0) < 0.001, 'Opacity should still be solid after resize')
assert(math.abs(mock_window._overrides.font_size - 37.5) < 0.01, 'Font size should be resized')
wezterm.log_info('NO_CLOBBER_TOGGLE_RESIZE OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "NO_CLOBBER_TOGGLE_RESIZE OK" in output


def test_no_clobber_resize_then_toggle(tmp_path):
    """Resize, then toggle, and font size stays changed (via real callbacks)."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local wezterm = require 'wezterm'
local t = { glass_focused = 0.6, background = '#000', foreground = '#fff', cursor = '#fff',
           selection_bg = '#fff', selection_fg = '#000', tab_active_bg = '#fff', tab_active_fg = '#000',
           tab_inactive_fg = '#888', ansi = {}, brights = {} }

-- Mock window that holds overrides and simulates get_config_overrides/set_config_overrides
local mock_window = {
  _overrides = { window_background_opacity = 0.6, font_size = 25.0 },
  get_config_overrides = function(self) local c = {} for k, v in pairs(self._overrides) do c[k] = v end return c end,
  set_config_overrides = function(self, o) self._overrides = o end,
  get_dimensions = function(self) return { dpi = 144 } end  -- Retina: 144 dpi = scale 2
}

-- The shipped callbacks, the same closures readability.apply binds to keys and the palette
local cb = readability.callbacks(t, { lo = 10, hi = 50 })
local do_toggle, do_size_up = cb.toggle, cb.size_up

-- Resize first (simulate size-up key press)
do_size_up(mock_window, nil)
assert(math.abs(mock_window._overrides.font_size - 37.5) < 0.01, 'Resize step works')

-- Then toggle from glass to solid
do_toggle(mock_window, nil)
-- Check font size is still 37.5 (not clobbered by toggle)
assert(math.abs(mock_window._overrides.font_size - 37.5) < 0.01, 'Font size should still be resized after toggle')
assert(math.abs(mock_window._overrides.window_background_opacity - 1.0) < 0.001, 'Opacity should toggle to solid')
wezterm.log_info('NO_CLOBBER_RESIZE_TOGGLE OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "NO_CLOBBER_RESIZE_TOGGLE OK" in output


# ── Multiple windows (pure functions, no state) ──────────────────────────────────────────────

def test_independent_window_overrides(tmp_path):
    """Two windows with different overrides don't interfere."""
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local overrides_a = { window_background_opacity = 0.6, font_size = 25.0 }
local overrides_b = { window_background_opacity = 1.0, font_size = 25.0 }

assert(not readability.is_solid(overrides_a), 'Window A should be glass')
assert(readability.is_solid(overrides_b), 'Window B should be solid')

-- Steps are independent
local step_a = readability.step(25.0, 2, 1, 10, 50)
local step_b = readability.step(25.0, 2, 1, 10, 50)
assert(math.abs(step_a - step_b) < 0.01 and math.abs(step_a - 37.5) < 0.01, 'Steps should match')
wezterm.log_info('INDEPENDENT_WINDOWS OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "INDEPENDENT_WINDOWS OK" in output


# ── Robustness: broken palette, missing functions ──────────────────────────────────────────

def test_broken_palette_still_works(tmp_path):
    """With a corrupt palette file, marvin.apply still registers keys and toggles work."""
    agents = _copy_agents(tmp_path)
    # Corrupt the palette
    (agents / "config" / "palette" / "wezterm.json").write_text("{not json")

    code = """
local wezterm = require 'wezterm'
local marvin = require('marvin')
local config = wezterm.config_builder()

-- Apply marvin with corrupt palette; should not crash and should still register keys
marvin.apply(config)

-- Verify keys were added despite corrupt palette
assert(#config.keys > 0, 'Keys should be registered even with corrupt palette')

-- Verify font is still set
assert(config.font_size == 25.0, 'Font size should still be 25pt with corrupt palette')
assert(config.font ~= nil, 'Font should still be set with corrupt palette')

-- Verify that read_palette returns nil gracefully
local t = {}  -- simulate read_palette returning nil by passing empty table
local readability = require('readability')
-- Toggle should still work with empty palette
local overrides = { window_background_opacity = 0.6 }
readability.toggle(overrides, t, marvin.colors)
assert(math.abs(overrides.window_background_opacity - 1.0) < 0.001, 'Should toggle to solid with empty palette')

wezterm.log_info('BROKEN_PALETTE_OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "BROKEN_PALETTE_OK" in output


def test_readability_broken_doesnt_break_marvin(tmp_path):
    """If readability.lua is broken, marvin.lua's font/color still apply."""
    agents = _copy_agents(tmp_path)
    # Break readability.lua
    (agents / "config" / "wezterm" / "readability.lua").write_text("this is not lua (((\n")

    code = """
local wezterm = require 'wezterm'
local marvin = require('marvin')
local config = wezterm.config_builder()
-- This should not error even though readability is broken
marvin.apply(config)
assert(config.font_size == 25.0, 'Font size should still be 25pt')
assert(config.font ~= nil, 'Font should still be set')
wezterm.log_info('BROKEN_READABILITY_OK')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "BROKEN_READABILITY_OK" in output


# ── Existing config preservation ────────────────────────────────────────────────────────────

def test_existing_keys_preserved(tmp_path):
    """An existing config.keys setting is preserved when readability adds new keys."""
    agents = _copy_agents(tmp_path)
    code = """
local wezterm = require 'wezterm'
local marvin = require('marvin')
local config = wezterm.config_builder()
config.keys = { { key = 'x', mods = 'CMD', action = wezterm.action.SendString('existing') } }
local original_len = #config.keys
marvin.apply(config)
-- Should have added 3+ keys (toggle + size-up + size-down)
assert(#config.keys > original_len, 'Should add keys without replacing existing')
wezterm.log_info('EXISTING_KEYS_OK: ' .. tostring(#config.keys) .. ' total')
"""
    output = _run_lua_test(tmp_path, agents, code)
    assert "EXISTING_KEYS_OK" in output


# ── Main's glass fade (#1070) and the solid toggle live together (merge of main, 2026-12-10) ──

_T = """local t = { glass_focused = 0.6, glass_unfocused = 0.3, background = '#000', foreground = '#fff', cursor = '#fff',
           selection_bg = '#fff', selection_fg = '#000', tab_active_bg = '#fff', tab_active_fg = '#000',
           tab_inactive_fg = '#888', ansi = {}, brights = {} }
local function win(o, focused)
  return { _overrides = o, _focused = focused,
    window_id = function(self) return 1 end,
    is_focused = function(self) return self._focused end,
    get_config_overrides = function(self) local c = {} for k, v in pairs(self._overrides) do c[k] = v end return c end,
    set_config_overrides = function(self, n) self._overrides = n end,
    get_dimensions = function(self) return { dpi = 144 } end }
end
"""


def test_a_focus_change_never_turns_a_solid_window_back_to_glass(tmp_path):
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local wezterm = require 'wezterm'
""" + _T + """
local w = win({ window_background_opacity = 0.6 }, true)
readability.callbacks(t).toggle(w)
assert(w._overrides.window_background_opacity == 1.0, 'solid')
local handler = marvin.focus_handler(t, marvin.glass_settings(t), function(_, f) f() end)
w._focused = false; handler(w)
assert(w._overrides.window_background_opacity == 1.0, 'still solid after losing focus')
w._focused = true; handler(w)
assert(w._overrides.window_background_opacity == 1.0, 'still solid after regaining focus')
readability.callbacks(t).toggle(w)
w._focused = false; handler(w)
assert(math.abs(w._overrides.window_background_opacity - 0.3) < 0.001, 'glass again: the fade works')
wezterm.log_info('SOLID_SURVIVES_FOCUS OK')
"""
    assert "SOLID_SURVIVES_FOCUS OK" in _run_lua_test(tmp_path, agents, code)


def test_the_toggle_moves_the_tab_bar_frame_with_the_window(tmp_path):
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local wezterm = require 'wezterm'
""" + _T + """
local w = win({ window_background_opacity = 0.6 }, true)
readability.callbacks(t).toggle(w)
assert(w._overrides.window_frame ~= nil, 'frame set on toggle')
local want = marvin.frame(t, 1.0)
assert(w._overrides.window_frame.active_titlebar_bg == want.active_titlebar_bg, 'solid frame')
wezterm.log_info('FRAME_FOLLOWS_TOGGLE OK')
"""
    assert "FRAME_FOLLOWS_TOGGLE OK" in _run_lua_test(tmp_path, agents, code)


def test_a_toggle_to_solid_during_a_fade_is_not_overwritten_by_the_fade(tmp_path):
    agents = _copy_agents(tmp_path)
    code = """
local readability = require('readability')
local marvin = require('marvin')
local wezterm = require 'wezterm'
""" + _T + """
t.glass_fade_steps = 4
local queued = {}
local w = win({ window_background_opacity = 0.6 }, false)
local handler = marvin.focus_handler(t, marvin.glass_settings(t), function(_, f) table.insert(queued, f) end)
handler(w)                                  -- fade 0.6 -> 0.3 is queued
queued[1]()                                 -- first step runs
readability.callbacks(t).toggle(w)          -- now solid, mid-fade
for i = 2, #queued do queued[i]() end       -- the rest of the fade fires
assert(w._overrides.window_background_opacity == 1.0, 'solid survives the rest of the fade')
wezterm.log_info('SOLID_SURVIVES_FADE OK')
"""
    assert "SOLID_SURVIVES_FADE OK" in _run_lua_test(tmp_path, agents, code)
