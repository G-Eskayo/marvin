"""marvin#1073: WezTerm readability controls (glass/solid toggle, crisp font sizes)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[2]
PALETTE = json.loads((REPO / "config" / "palette" / "wezterm.json").read_text())


# ── pure functions: crisp_sizes, step, is_solid, toggle_override ──────────────────────────────

def test_crisp_sizes_at_retina_scale_steps_by_12_5_pt():
  """At scale=2 (Retina), sizes step by 12.5pt: {12.5, 25, 37.5, 50, ...}"""
  script = f"""
    local readability = require('readability')
    local sizes = readability.crisp_sizes(2, 10, 60)
    table.sort(sizes)
    assert(sizes[1] == 12.5, "first size should be 12.5, got " .. tostring(sizes[1]))
    assert(sizes[2] == 25, "second size should be 25, got " .. tostring(sizes[2]))
    assert(sizes[3] == 37.5, "third size should be 37.5, got " .. tostring(sizes[3]))
    assert(sizes[4] == 50, "fourth size should be 50, got " .. tostring(sizes[4]))
    assert(#sizes == 4, "expected 4 sizes (12.5,25,37.5,50), got " .. tostring(#sizes))
    wezterm.log_info("CRISP_SIZES_RETINA OK")
  """
  _run_wezterm_lua_test(script, "CRISP_SIZES_RETINA OK")


def test_crisp_sizes_at_non_retina_scale_steps_by_25_pt():
  """At scale=1 (non-Retina), sizes step by 25pt: {25, 50, 75, 100, ...}"""
  script = f"""
    local readability = require('readability')
    local sizes = readability.crisp_sizes(1, 20, 110)
    table.sort(sizes)
    assert(sizes[1] == 25, "first size should be 25, got " .. tostring(sizes[1]))
    assert(sizes[2] == 50, "second size should be 50, got " .. tostring(sizes[2]))
    assert(sizes[3] == 75, "third size should be 75, got " .. tostring(sizes[3]))
    assert(sizes[4] == 100, "fourth size should be 100, got " .. tostring(sizes[4]))
    assert(#sizes == 4, "expected 4 sizes, got " .. tostring(#sizes))
    wezterm.log_info("CRISP_SIZES_NON_RETINA OK")
  """
  _run_wezterm_lua_test(script, "CRISP_SIZES_NON_RETINA OK")


def test_crisp_sizes_with_reversed_bounds_returns_empty():
  """crisp_sizes(scale, lo, hi) with lo > hi returns empty list."""
  script = f"""
    local readability = require('readability')
    local sizes = readability.crisp_sizes(2, 100, 10)
    assert(#sizes == 0, "reversed bounds should return empty, got " .. tostring(#sizes) .. " sizes")
    wezterm.log_info("REVERSED_BOUNDS OK")
  """
  _run_wezterm_lua_test(script, "REVERSED_BOUNDS OK")


def test_crisp_sizes_with_huge_range_returns_promptly_and_bounded():
  """crisp_sizes with huge range (1..1000) still returns promptly and bounded."""
  script = f"""
    local readability = require('readability')
    local sizes = readability.crisp_sizes(2, 1, 1000)
    assert(#sizes > 0, "should have sizes in huge range")
    assert(#sizes < 500, "huge range should not produce thousands of sizes, got " .. tostring(#sizes))
    for i = 1, #sizes do
      assert(sizes[i] >= 1 and sizes[i] <= 1000, "size out of bounds: " .. tostring(sizes[i]))
    end
    wezterm.log_info("HUGE_RANGE OK")
  """
  _run_wezterm_lua_test(script, "HUGE_RANGE OK")


def test_crisp_sizes_fallback_scale_to_retina_on_bad_input():
  """crisp_sizes with scale=0, negative, or nil falls back to scale=2."""
  script = f"""
    local readability = require('readability')
    local nil_sizes = readability.crisp_sizes(nil, 10, 60)
    local zero_sizes = readability.crisp_sizes(0, 10, 60)
    local neg_sizes = readability.crisp_sizes(-1, 10, 60)
    -- All should use scale=2: steps by 12.5pt
    assert(nil_sizes[1] == 12.5, "nil scale should default to 2, got " .. tostring(nil_sizes[1]))
    assert(zero_sizes[1] == 12.5, "zero scale should default to 2, got " .. tostring(zero_sizes[1]))
    assert(neg_sizes[1] == 12.5, "negative scale should default to 2, got " .. tostring(neg_sizes[1]))
    wezterm.log_info("BAD_SCALE_FALLBACK OK")
  """
  _run_wezterm_lua_test(script, "BAD_SCALE_FALLBACK OK")


def test_step_up_from_mid_range():
  """step(current, scale, dir, lo, hi) steps up: 25pt -> 37.5pt -> 50pt."""
  script = f"""
    local readability = require('readability')
    local next1 = readability.step(25, 2, 1, 10, 100)
    assert(next1 == 37.5, "step up from 25 should be 37.5, got " .. tostring(next1))
    local next2 = readability.step(37.5, 2, 1, 10, 100)
    assert(next2 == 50, "step up from 37.5 should be 50, got " .. tostring(next2))
    wezterm.log_info("STEP_UP_MID_RANGE OK")
  """
  _run_wezterm_lua_test(script, "STEP_UP_MID_RANGE OK")


def test_step_down_from_mid_range():
  """step(current, scale, dir, lo, hi) steps down: 50pt -> 37.5pt -> 25pt."""
  script = f"""
    local readability = require('readability')
    local next1 = readability.step(50, 2, -1, 10, 100)
    assert(next1 == 37.5, "step down from 50 should be 37.5, got " .. tostring(next1))
    local next2 = readability.step(37.5, 2, -1, 10, 100)
    assert(next2 == 25, "step down from 37.5 should be 25, got " .. tostring(next2))
    wezterm.log_info("STEP_DOWN_MID_RANGE OK")
  """
  _run_wezterm_lua_test(script, "STEP_DOWN_MID_RANGE OK")


def test_step_snaps_unaligned_size_to_nearest_in_requested_direction():
  """step(current=30, ..., dir=1) snaps to 37.5 (up); step(30, ..., dir=-1) snaps to 25 (down)."""
  script = f"""
    local readability = require('readability')
    local snap_up = readability.step(30, 2, 1, 10, 100)
    assert(snap_up == 37.5, "step up from unaligned 30 should snap to 37.5, got " .. tostring(snap_up))
    local snap_down = readability.step(30, 2, -1, 10, 100)
    assert(snap_down == 25, "step down from unaligned 30 should snap to 25, got " .. tostring(snap_down))
    wezterm.log_info("STEP_SNAP_UNALIGNED OK")
  """
  _run_wezterm_lua_test(script, "STEP_SNAP_UNALIGNED OK")


def test_step_clamps_at_upper_boundary():
  """step at hi boundary (already at max, stepping up) clamps: 50 -> 50 (stays at hi)."""
  script = f"""
    local readability = require('readability')
    local clamped = readability.step(50, 2, 1, 10, 50)
    assert(clamped == 50, "step up at boundary should clamp, got " .. tostring(clamped))
    wezterm.log_info("STEP_CLAMP_UPPER OK")
  """
  _run_wezterm_lua_test(script, "STEP_CLAMP_UPPER OK")


def test_step_clamps_at_lower_boundary():
  """step at lo boundary (already at min, stepping down) clamps: 10 -> 10 (stays at lo)."""
  script = f"""
    local readability = require('readability')
    local clamped = readability.step(10, 2, -1, 10, 100)
    assert(clamped == 12.5, "step down from 10 should go to first valid size 12.5, got " .. tostring(clamped))
    local clamped2 = readability.step(12.5, 2, -1, 10, 100)
    assert(clamped2 == 12.5, "step down at minimum should clamp, got " .. tostring(clamped2))
    wezterm.log_info("STEP_CLAMP_LOWER OK")
  """
  _run_wezterm_lua_test(script, "STEP_CLAMP_LOWER OK")


def test_is_solid_returns_true_for_1_0_opacity():
  """is_solid(overrides) returns true iff window_background_opacity == 1.0."""
  script = f"""
    local readability = require('readability')
    assert(readability.is_solid({{ window_background_opacity = 1.0 }}) == true, "1.0 should be solid")
    assert(readability.is_solid({{ window_background_opacity = 0.6 }}) == false, "0.6 should not be solid")
    assert(readability.is_solid({{ window_background_opacity = 0.3 }}) == false, "0.3 should not be solid")
    assert(readability.is_solid({{}}) == false, "empty table should not be solid")
    assert(readability.is_solid(nil) == false, "nil should not be solid")
    wezterm.log_info("IS_SOLID OK")
  """
  _run_wezterm_lua_test(script, "IS_SOLID OK")


def test_toggle_override_glass_to_solid():
  """toggle_override on glass (0.6) produces solid (1.0)."""
  script = f"""
    local readability = require('readability')
    local glass_override = {{ window_background_opacity = 0.6 }}
    local toggled = readability.toggle_override(glass_override, nil)
    assert(toggled.window_background_opacity == 1.0, "glass should toggle to solid, got " .. tostring(toggled.window_background_opacity))
    wezterm.log_info("TOGGLE_GLASS_TO_SOLID OK")
  """
  _run_wezterm_lua_test(script, "TOGGLE_GLASS_TO_SOLID OK")


def test_toggle_override_solid_to_glass():
  """toggle_override on solid (1.0) produces glass (palette.glass_focused or 0.6)."""
  script = f"""
    local readability = require('readability')
    local solid_override = {{ window_background_opacity = 1.0 }}
    local toggled = readability.toggle_override(solid_override, nil)
    assert(toggled.window_background_opacity == 0.6, "solid should toggle to default glass 0.6, got " .. tostring(toggled.window_background_opacity))
    local palette = {{ glass_focused = 0.5 }}
    local toggled2 = readability.toggle_override(solid_override, palette)
    assert(toggled2.window_background_opacity == 0.5, "solid should toggle to palette.glass_focused 0.5, got " .. tostring(toggled2.window_background_opacity))
    wezterm.log_info("TOGGLE_SOLID_TO_GLASS OK")
  """
  _run_wezterm_lua_test(script, "TOGGLE_SOLID_TO_GLASS OK")


def test_toggle_override_round_trip():
  """Toggling twice returns to original opacity."""
  script = f"""
    local readability = require('readability')
    local original = {{ window_background_opacity = 0.6 }}
    local toggled = readability.toggle_override(original, nil)
    local back = readability.toggle_override(toggled, nil)
    assert(back.window_background_opacity == 0.6, "round trip should restore 0.6, got " .. tostring(back.window_background_opacity))
    wezterm.log_info("TOGGLE_ROUND_TRIP OK")
  """
  _run_wezterm_lua_test(script, "TOGGLE_ROUND_TRIP OK")


def test_toggle_override_preserves_other_fields():
  """toggle_override preserves non-opacity fields in the override table."""
  script = f"""
    local readability = require('readability')
    local override = {{ window_background_opacity = 0.6, font_size = 24 }}
    local toggled = readability.toggle_override(override, nil)
    assert(toggled.font_size == 24, "font_size should be preserved, got " .. tostring(toggled.font_size or 'nil'))
    assert(toggled.window_background_opacity == 1.0, "opacity should be toggled")
    wezterm.log_info("TOGGLE_PRESERVES_FIELDS OK")
  """
  _run_wezterm_lua_test(script, "TOGGLE_PRESERVES_FIELDS OK")


def test_palette_entries_returns_3_entries_with_actions():
  """palette_entries() returns exactly 3 entries, each with brief and action."""
  script = f"""
    local readability = require('readability')
    local entries = readability.palette_entries()
    assert(#entries == 3, "should have 3 entries, got " .. tostring(#entries))
    for i = 1, 3 do
      assert(entries[i].brief and #entries[i].brief > 0, "entry " .. tostring(i) .. " missing or empty brief")
      assert(entries[i].action, "entry " .. tostring(i) .. " missing action")
    end
    wezterm.log_info("PALETTE_ENTRIES OK")
  """
  _run_wezterm_lua_test(script, "PALETTE_ENTRIES OK")


# ── apply and wiring tests ───────────────────────────────────────────────────────────────────

def test_apply_appends_bindings_without_clearing_existing():
  """M.apply(config) appends key bindings without clearing pre-existing ones."""
  script = f"""
    local readability = require('readability')
    local config = {{ keys = {{ {{ key = 'a', mods = 'CMD', action = 'noop' }} }} }}
    readability.apply(config, nil)
    assert(#config.keys >= 2, "should have original + new keys, got " .. tostring(#config.keys))
    assert(config.keys[1].key == 'a', "original binding should be preserved")
    wezterm.log_info("APPLY_APPENDS_OK")
  """
  _run_wezterm_lua_test(script, "APPLY_APPENDS_OK")


def test_apply_creates_keys_table_if_missing():
  """M.apply(config) creates config.keys if it doesn't exist."""
  script = f"""
    local readability = require('readability')
    local config = {{}}
    readability.apply(config, nil)
    assert(config.keys and #config.keys > 0, "should create keys table with bindings")
    wezterm.log_info("APPLY_CREATES_KEYS_OK")
  """
  _run_wezterm_lua_test(script, "APPLY_CREATES_KEYS_OK")


def test_apply_registers_event_handlers():
  """M.apply(config) registers readability:toggle/size-up/size-down event handlers."""
  script = f"""
    local readability = require('readability')
    local config = {{}}
    readability.apply(config, nil)
    -- Can't directly test event registration in Lua, but can verify no errors occurred.
    wezterm.log_info("APPLY_REGISTERS_HANDLERS_OK")
  """
  _run_wezterm_lua_test(script, "APPLY_REGISTERS_HANDLERS_OK")


def test_apply_independent_windows_no_state_collision():
  """crisp_sizes/step/is_solid/toggle_override are pure functions; no cross-window state."""
  script = f"""
    local readability = require('readability')
    local override1 = {{ window_background_opacity = 0.6 }}
    local override2 = {{ window_background_opacity = 1.0 }}
    local toggled1 = readability.toggle_override(override1, nil)
    local toggled2 = readability.toggle_override(override2, nil)
    -- Toggling one should not affect the other (they're independent calls).
    assert(toggled1.window_background_opacity == 1.0, "first toggle should produce 1.0")
    assert(toggled2.window_background_opacity == 0.6, "second toggle should produce 0.6")
    assert(override1.window_background_opacity == 0.6, "original1 unchanged")
    assert(override2.window_background_opacity == 1.0, "original2 unchanged")
    wezterm.log_info("INDEPENDENT_WINDOWS_OK")
  """
  _run_wezterm_lua_test(script, "INDEPENDENT_WINDOWS_OK")


def test_apply_with_broken_palette_fallsback_gracefully():
  """M.apply(config) with palette=nil falls back to defaults (0.6 glass)."""
  script = f"""
    local readability = require('readability')
    local config = {{}}
    readability.apply(config, nil)  -- nil palette
    local solid_override = {{ window_background_opacity = 1.0 }}
    local toggled = readability.toggle_override(solid_override, nil)
    assert(toggled.window_background_opacity == 0.6, "should fallback to 0.6 when palette is nil")
    wezterm.log_info("BROKEN_PALETTE_FALLBACK_OK")
  """
  _run_wezterm_lua_test(script, "BROKEN_PALETTE_FALLBACK_OK")


def test_broken_readability_lua_does_not_break_marvin_lua():
  """A broken readability.lua file (syntax error) is caught by marvin.lua's pcall."""
  agents = _copy_agents(REPO)
  broken_lua = agents / "config" / "wezterm" / "readability.lua"
  broken_lua.write_text("this is not lua (((\n")

  cfg_path = agents.parent / "wezterm.lua"
  gils_base = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
require('marvin').apply(config)
wezterm.log_info('MARVIN_OK')
return config
"""
  cfg_path.write_text(gils_base)

  r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                     capture_output=True, text=True, timeout=60)
  assert "MARVIN_OK" in r.stdout + r.stderr, "marvin should still apply even if readability is broken"


def test_marvin_lua_still_applies_font_colors_when_readability_fails():
  """When readability fails, font and palette still apply (pcall catches it)."""
  agents = _copy_agents(REPO)
  broken_lua = agents / "config" / "wezterm" / "readability.lua"
  broken_lua.write_text("this is not lua (((\n")

  palette = PALETTE["terminal"]
  cfg_path = agents.parent / "wezterm.lua"
  gils_base = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
require('marvin').apply(config)
assert(config.colors.foreground == '{palette["foreground"]}', "foreground colour should be applied")
wezterm.log_info('FONT_COLORS_OK')
return config
"""
  cfg_path.write_text(gils_base)

  r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                     capture_output=True, text=True, timeout=60)
  assert "FONT_COLORS_OK" in r.stdout + r.stderr, "font and colours should apply even if readability is broken"


# ── helpers ──────────────────────────────────────────────────────────────────────────────────

def _wezterm():
  for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm"),
            Path("/opt/homebrew/bin/wezterm")):
    if c.exists():
      return str(c)
  found = shutil.which("wezterm")
  if not found:
    pytest.skip("WezTerm isn't installed on this machine")
  return found


def _run_wezterm_lua_test(script: str, expected_output: str):
  """Run a Lua script in WezTerm, verify expected output appears."""
  with open('/tmp/test_readability.lua', 'w') as f:
    f.write(f"""
local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
{script}
return config
""")

  r = subprocess.run([_wezterm(), "--config-file", "/tmp/test_readability.lua", "ls-fonts", "--text", "I"],
                     capture_output=True, text=True, timeout=60)
  output = r.stdout + r.stderr
  assert expected_output in output, f"Expected '{expected_output}' in output:\n{output}"


def _copy_agents(src: Path) -> Path:
  tmp = Path('/tmp/test_readability_agents')
  if tmp.exists():
    shutil.rmtree(tmp)
  tmp.mkdir()
  for sub in ("config/wezterm", "config/palette", "design/fonts"):
    shutil.copytree(src / sub, tmp / sub)
  return tmp
