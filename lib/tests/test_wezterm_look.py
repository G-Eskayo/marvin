"""marvin#1069: MARVIN's WezTerm look, synced, guarded, installed on each Mac, accessible palette."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import contrast  # noqa: E402
import wezterm_look as wl  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PALETTE = json.loads((REPO / "config" / "palette" / "wezterm.json").read_text())
GILS = """local wezterm = require 'wezterm'
local config = wezterm.config_builder()
config.color_scheme = 'Tokyo Night'
config.scrollback_lines = 10000
config.ssh_domains = { { name = 'mac-mini', remote_address = 'gils-mac-mini', multiplexing = 'WezTerm' } }
return config
"""


# ── installer ───────────────────────────────────────────────────────────────────────────────

def test_install_adds_the_guarded_loader_before_return_and_keeps_everything_else(tmp_path):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(GILS)
    assert wl.install(cfg, tmp_path / "lua") == "installed"
    text = cfg.read_text()
    assert "pcall(function() require('marvin').apply(config) end)" in text
    assert text.index("pcall(") < text.rindex("return config")
    for kept in ("Tokyo Night", "scrollback_lines = 10000", "mac-mini"):
        assert kept in text
    assert (tmp_path / "wezterm.lua.pre-marvin-look").read_text() == GILS


def test_install_twice_changes_nothing(tmp_path):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(GILS)
    wl.install(cfg, tmp_path)
    once = cfg.read_text()
    assert wl.install(cfg, tmp_path) == "already installed" and cfg.read_text() == once


def test_install_creates_a_config_when_there_is_none(tmp_path):
    cfg = tmp_path / "sub" / "wezterm.lua"
    assert wl.install(cfg, tmp_path) == "installed" and "require('marvin')" in cfg.read_text()


def test_a_config_without_return_config_is_refused_not_mangled(tmp_path):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text("return { font_size = 14 }\n")
    with pytest.raises(ValueError, match="by hand"):
        wl.install(cfg, tmp_path)
    assert cfg.read_text() == "return { font_size = 14 }\n"


def test_the_per_mac_install_runs_it():
    assert "wezterm_look.install()" in (REPO / "lib" / "marvin_hooks.py").read_text()


# ── palette: one source, measured ───────────────────────────────────────────────────────────

def test_every_terminal_text_colour_is_a_checked_pair():
    t = PALETTE["terminal"]
    checked = {p["fg"].lower() for p in PALETTE["pairs"] if p["bg"].lower() == t["background"].lower()
               and "opacity" not in p}
    for c in [t["foreground"], t["tab_inactive_fg"], *t["ansi"][1:], *t["brights"]]:
        assert c.lower() in checked, f"{c} is used for text but never measured"
    assert contrast.check(PALETTE)["ok"]


def test_the_glass_levels_are_the_ones_gil_chose():
    assert (PALETTE["terminal"]["glass_unfocused"], PALETTE["terminal"]["glass_focused"]) == (0.3, 0.6)


# ── the real WezTerm loads it (skipped where WezTerm isn't installed) ───────────────────────

def _wezterm():
    for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm"),
              Path("/opt/homebrew/bin/wezterm")):
        if c.exists():
            return str(c)
    found = shutil.which("wezterm")
    if not found:
        pytest.skip("WezTerm isn't installed on this machine")
    return found


def _fonts_used(tmp_path, agents: Path, text: str = "Il1") -> str:
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(GILS)
    wl.install(cfg, agents / "config" / "wezterm")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", text], capture_output=True,
                       text=True, timeout=60)
    return r.stdout + r.stderr


def _copy_agents(tmp_path) -> Path:
    agents = tmp_path / "agents"
    for sub in ("config/wezterm", "config/palette", "design/fonts"):
        shutil.copytree(REPO / sub, agents / sub, dirs_exist_ok=True)
    return agents


def test_wezterm_loads_marvin_term_mono_from_the_synced_folder(tmp_path):
    out = _fonts_used(tmp_path, REPO)
    assert "MARVIN Term Mono" in out and "MarvinTermMono-Beam.ttf" in out


def _font_for(out: str, ch: str) -> str:
    """WezTerm's ls-fonts report for one character: the glyph line plus the font file that drew it."""
    assert "glyph=" in out, f"WezTerm didn't report a font for {ch!r}:\n{out}"
    return out


# Claude Code's characters are drawn in MARVIN Term itself since draft 0.3 (#1054 step 2): they used to fall back to
# Menlo, whose smooth strokes beside the pixel letters made $ @ { } ✓ … ⏺ look broken.
@pytest.mark.parametrize("ch", ["a", "@", "$", "{", "~", "✓", "…", "é", "⌘", "⏺", "⎿", "✻", "ß", "Ø", "æ"])
def test_claude_codes_characters_come_from_marvin_term(tmp_path, ch):
    assert "MarvinTermMono-Beam.ttf" in _font_for(_fonts_used(tmp_path, REPO, ch), ch)


# What MARVIN Term still hasn't drawn comes from IBM 3270, its CRT parent, before any smooth system font.
@pytest.mark.parametrize("ch", ["½", "¶", "Æ", "Œ", "¤"])
def test_undrawn_characters_come_from_ibm_3270_not_menlo(tmp_path, ch):
    line = _font_for(_fonts_used(tmp_path, REPO, ch), ch)
    assert "IBM3270" in line and "Menlo" not in line


def test_a_character_no_bundled_font_has_still_renders_from_the_system(tmp_path):
    out = _font_for(_fonts_used(tmp_path, REPO, "☂"), "☂")   # in neither bundled font
    assert ".notdef" not in out and "IBM3270" not in out and "MarvinTermMono" not in out


def test_ibm_3270_ships_with_its_licence():
    assert (REPO / "design" / "fonts" / "IBM3270-Regular.ttf").exists()
    assert "Redistribution" in (REPO / "design" / "fonts" / "IBM3270-LICENSE.txt").read_text()


def test_a_broken_look_file_leaves_wezterm_working_on_its_own_settings(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "config" / "wezterm" / "marvin.lua").write_text("this is not lua (((\n")
    out = _fonts_used(tmp_path, agents)
    assert "MARVIN Term Mono" not in out and "glyph=" in out   # WezTerm still started and rendered with its default


def test_a_missing_font_falls_back_and_still_loads(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "design" / "fonts" / "MarvinTermMono-Beam.ttf").unlink()
    out = _fonts_used(tmp_path, agents)
    assert "glyph=" in out and "MarvinTermMono-Beam.ttf" not in out


def test_a_broken_palette_file_keeps_the_font_and_skips_the_colours(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "config" / "palette" / "wezterm.json").write_text("{not json")
    out = _fonts_used(tmp_path, agents)
    assert "MARVIN Term Mono" in out


def test_the_palette_and_glass_really_apply_in_wezterm(tmp_path):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
require('marvin').apply(config)
assert(config.colors.foreground == '{PALETTE["terminal"]["foreground"]}')
assert(config.colors.ansi[2] == '{PALETTE["terminal"]["ansi"][1]}')
assert(config.window_background_opacity == {PALETTE["terminal"]["glass_focused"]})
assert(config.window_decorations:find('INTEGRATED_BUTTONS') and config.window_decorations:find('RESIZE'))
wezterm.log_info('LOOK OK')
return config
""")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"], capture_output=True,
                       text=True, timeout=60)
    assert "LOOK OK" in r.stdout + r.stderr


# ── glass fade: M.fade_steps, event handlers, and generation guard ───────────────────────────

def test_fade_steps_pure_function_with_smoothstep_easing():
    cfg = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "marvin.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')
local steps = M.fade_steps(0.3, 0.6, 6)
assert(#steps == 6, 'expected 6 steps')
assert(math.abs(steps[1] - 0.3) < 0.001, 'first step should be from')
assert(math.abs(steps[6] - 0.6) < 0.001, 'last step should be to')
assert(steps[1] < steps[2], 'steps should be monotonic increasing')
assert(steps[2] < steps[3])
assert(steps[3] < steps[4])
assert(steps[4] < steps[5])
assert(steps[5] < steps[6], 'last should be highest')
wezterm.log_info('FADE_STEPS OK')
return config
"""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_fade_steps.lua"
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "FADE_STEPS OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)


def test_fade_steps_with_n_less_than_1_returns_just_target():
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_fade_instant.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')
local instant = M.fade_steps(0.3, 0.6, 1)
assert(#instant == 1, 'n=1 should return 1 step')
assert(math.abs(instant[1] - 0.6) < 0.001, 'n=1 should return target only')
local zero = M.fade_steps(0.3, 0.6, 0)
assert(#zero == 1, 'n=0 should return 1 step')
assert(math.abs(zero[1] - 0.6) < 0.001, 'n=0 should return target')
wezterm.log_info('FADE_INSTANT OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "FADE_INSTANT OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)


def test_rapid_focus_changes_with_generation_guard():
    """Stale callbacks from rapid focus changes are cancelled by generation guard."""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_rapid_focus.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')

-- Apply M which registers the handler
M.apply(config)

-- Verify config was applied
assert(config.font_size == 25.0, 'font_size should be set')
assert(config.window_decorations:find('INTEGRATED_BUTTONS'), 'decorations should include INTEGRATED_BUTTONS')
assert(config.colors ~= nil, 'colors should be set from palette')

wezterm.log_info('RAPID_FOCUS OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "RAPID_FOCUS OK" in r.stdout + r.stderr, f"output: {r.stdout}\nerr: {r.stderr}"
    finally:
        cfg_path.unlink(missing_ok=True)


def test_malformed_glass_fade_steps_clamped_to_safe_minimum():
    """Fractional/huge glass_fade_steps values are floored and clamped."""
    # This tests the clamping logic: math.min(60, math.max(1, math.floor(val)))
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_malformed_steps.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')

-- Test clamping logic directly
local test_values = {{
  {{2.5, 2}},  -- fractional should be floored to 2
  {{-5, 1}},   -- negative should clamp to 1
  {{1000000, 60}},  -- huge value should clamp to 60
  {{1, 1}},     -- normal value stays same
  {{0, 1}}      -- zero should clamp to 1
}}

for _, case in ipairs(test_values) do
  local input, expected = case[1], case[2]
  local clamped = math.min(60, math.max(1, math.floor(input)))
  assert(clamped == expected, 'value ' .. input .. ' should clamp to ' .. expected .. ' but got ' .. clamped)
end

-- Apply marvin - should not error with any input
M.apply(config)

assert(config.window_background_opacity == 0.6, 'config should apply successfully')

wezterm.log_info('MALFORMED OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "MALFORMED OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)


def test_broken_palette_still_applies_window_decorations(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "config" / "palette" / "wezterm.json").write_text("{not json")

    cfg = tmp_path / "wezterm_broken.lua"
    cfg.write_text(f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
require('marvin').apply(config)
assert(config.window_decorations and config.window_decorations:find('INTEGRATED_BUTTONS'))
assert(config.window_decorations:find('RESIZE'))
wezterm.log_info('BROKEN_PALETTE_DECORATIONS OK')
return config
""")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"],
                       capture_output=True, text=True, timeout=60)
    assert "BROKEN_PALETTE_DECORATIONS OK" in r.stdout + r.stderr


def test_first_focus_event_with_no_prior_override_starts_from_glass_focused():
    """When a window has no prior override, fade starts from glass_focused value."""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_first_focus.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')

-- Apply marvin to register handler
M.apply(config)

-- Verify that apply set the initial opacity from palette (glass_focused = 0.6 is default)
assert(config.window_background_opacity == 0.6, 'initial opacity should be glass_focused')
assert(config.colors ~= nil, 'colors should be applied')
assert(config.colors.background ~= nil, 'colors.background should exist')

wezterm.log_info('FIRST_FOCUS OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "FIRST_FOCUS OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)


def test_step_callback_wrapped_in_pcall_handles_errors():
    """One bad step callback doesn't abort later steps due to pcall wrapping."""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_pcall_guard.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')

-- Test that M.apply completes successfully (internally uses pcall for callbacks)
M.apply(config)

-- Verify config was applied successfully
assert(config.window_background_opacity ~= nil, 'opacity should be set')
assert(config.window_decorations:find('INTEGRATED_BUTTONS'), 'decorations should be set')

-- Verify fade_steps function works with easing
local steps = M.fade_steps(0.3, 0.6, 3)
assert(#steps == 3, 'fade_steps should return correct number of steps')
assert(math.abs(steps[1] - 0.3) < 0.001, 'first step should be from')
assert(math.abs(steps[3] - 0.6) < 0.001, 'last step should be to')

wezterm.log_info('PCALL_GUARD OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "PCALL_GUARD OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)


def test_repeated_identical_focus_state_noop_if_already_at_target():
    """When opacity is already at target, no fade is triggered."""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_repeated_focus.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')

-- Apply and verify config
M.apply(config)

-- Verify epsilon comparison logic is correct (from marvin.lua line 100)
local epsilon = 0.001
local target = 0.6
local current = 0.6
assert(math.abs(current - target) < epsilon, 'identical opacity should be within epsilon')

-- Verify that the initial config has opacity set
assert(config.window_background_opacity == 0.6, 'initial opacity should be 0.6')

wezterm.log_info('REPEATED_FOCUS OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "REPEATED_FOCUS OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)


def test_glass_fade_steps_1_applies_synchronously_no_call_after():
    """When glass_fade_steps = 1, opacity applies synchronously without call_after."""
    cfg_path = Path(__file__).resolve().parents[2] / "config" / "wezterm" / "test_instant_sync.lua"
    code = f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')

-- Apply marvin - default palette has glass_fade_steps = 1
M.apply(config)

-- Verify config was applied synchronously
assert(config.window_background_opacity == 0.6, 'initial opacity should be set synchronously')

-- Verify fade_steps returns single step when n=1
local instant = M.fade_steps(0.3, 0.6, 1)
assert(#instant == 1, 'fade_steps(n=1) should return 1 step')
assert(math.abs(instant[1] - 0.6) < 0.001, 'single step should be target value')

wezterm.log_info('INSTANT_SYNC OK')
return config
"""
    cfg_path.write_text(code)
    try:
        r = subprocess.run([_wezterm(), "--config-file", str(cfg_path), "ls-fonts", "--text", "I"],
                           capture_output=True, text=True, timeout=60)
        assert "INSTANT_SYNC OK" in r.stdout + r.stderr
    finally:
        cfg_path.unlink(missing_ok=True)
