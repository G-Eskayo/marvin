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


# ── glass fade (#1070): M.fade_steps, M.glass_settings and M.focus_handler, driven in WezTerm's own Lua ──────────
# The handler is built from its parts (palette, settings, call_after), so these tests hand it a fake window and a fake
# call_after that queues steps, then run the queue: what reaches set_config_overrides is what a real window would get.

LUA_FAKES = r"""
local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';%(repo)s/config/wezterm/?.lua'
local M = require('marvin')
local T = { glass_focused = 0.6, glass_unfocused = 0.3, foreground = '#ffffff', tab_inactive_fg = '#888888',
            tab_active_bg = '#222222', tab_active_fg = '#ffffff', background = '#000000', cursor = '#ffffff',
            selection_bg = '#333333', selection_fg = '#ffffff', ansi = {}, brights = {} }
local function fake_window(id, focused, overrides)
  local w = { id = id, focused = focused, overrides = overrides, sets = {} }
  function w:window_id() return self.id end
  function w:is_focused() return self.focused end
  function w:get_config_overrides() return self.overrides end
  function w:set_config_overrides(o)
    if self.explode then error('boom') end
    self.overrides = o
    table.insert(self.sets, o.window_background_opacity)
  end
  return w
end
local queue = {}
local function call_after(delay, fn) table.insert(queue, { delay = delay, fn = fn }) end
local function run_queue()
  table.sort(queue, function(a, b) return a.delay < b.delay end)
  local q = queue
  queue = {}
  for _, item in ipairs(q) do item.fn() end
end
local function near(a, b) return math.abs(a - b) < 0.001 end
"""


def _lua(tmp_path, body: str) -> str:
    """Run `body` inside WezTerm's Lua with the fakes above; returns WezTerm's output (log lines and errors)."""
    cfg = tmp_path / "glass_test.lua"
    cfg.write_text(LUA_FAKES % {"repo": REPO} + body + "\nwezterm.log_info('LUA DONE')\nreturn config\n")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"], capture_output=True,
                       text=True, timeout=60)
    return r.stdout + r.stderr


def test_fade_steps_run_from_start_to_target_and_only_rise(tmp_path):
    out = _lua(tmp_path, """
local s = M.fade_steps(0.3, 0.6, 6)
assert(#s == 6 and near(s[1], 0.3) and near(s[6], 0.6))
for i = 2, 6 do assert(s[i] > s[i - 1], 'not rising at ' .. i) end
local one, zero = M.fade_steps(0.3, 0.6, 1), M.fade_steps(0.3, 0.6, 0)
assert(#one == 1 and near(one[1], 0.6) and #zero == 1 and near(zero[1], 0.6))
""")
    assert "LUA DONE" in out, out


@pytest.mark.parametrize("raw,steps", [("1", 1), ("0", 1), ("-4", 1), ("6.9", 6), ("999", 60), ("'x'", 1), ("nil", 1),
                                       ("0/0", 1)])
def test_malformed_fade_steps_are_clamped_by_the_real_settings_code(tmp_path, raw, steps):
    out = _lua(tmp_path, f"""
local t = {{ glass_fade_steps = {raw}, glass_fade_seconds = -1 }}
local s = M.glass_settings(t)
assert(s.steps == {steps}, 'steps ' .. tostring(s.steps))
assert(s.seconds == 0.18, 'a negative duration falls back to the default')
assert(near(s.focused, 0.6) and near(s.unfocused, 0.3))
""")
    assert "LUA DONE" in out, out


def test_one_step_sets_the_target_at_once_and_schedules_nothing(tmp_path):
    out = _lua(tmp_path, """
local h = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 1, seconds = 0.18 }, call_after)
local w = fake_window(1, false, nil)
h(w)
assert(#queue == 0, 'call_after was used')
assert(#w.sets == 1 and near(w.sets[1], 0.3), 'not set synchronously to the unfocused glass')
assert(w.overrides.colors.tab_bar.background:find('0.300'), 'tab bar not at the same glass')
assert(w.overrides.window_frame.active_titlebar_bg:find('0.300'), 'frame not at the same glass')
""")
    assert "LUA DONE" in out, out


def test_first_focus_event_without_overrides_fades_from_the_focused_glass(tmp_path):
    out = _lua(tmp_path, """
local h = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 4, seconds = 0.3 }, call_after)
local w = fake_window(1, false, nil)   -- get_config_overrides() returns nil
h(w)
assert(#queue == 4, 'expected 4 scheduled steps, got ' .. #queue)
run_queue()
assert(near(w.sets[1], 0.6) and near(w.sets[#w.sets], 0.3), 'did not fade 0.6 -> 0.3')
""")
    assert "LUA DONE" in out, out


def test_a_newer_focus_change_cancels_the_older_fades_steps(tmp_path):
    out = _lua(tmp_path, """
local h = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 5, seconds = 0.2 }, call_after)
local w = fake_window(7, false, nil)
h(w)                       -- start fading out (steps queued, none run yet)
w.focused = true
w.overrides = { window_background_opacity = 0.45 }
h(w)                       -- focus back before the first fade ran
run_queue()
assert(near(w.sets[#w.sets], 0.6), 'stale steps won: ended at ' .. tostring(w.sets[#w.sets]))
assert(#w.sets == 5, 'old fade steps still ran: ' .. #w.sets .. ' sets')
""")
    assert "LUA DONE" in out, out


def test_two_windows_fade_independently(tmp_path):
    out = _lua(tmp_path, """
local h = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 3, seconds = 0.2 }, call_after)
local a, b = fake_window(1, false, nil), fake_window(2, true, { window_background_opacity = 0.3 })
h(a); h(b)
run_queue()
assert(near(a.sets[#a.sets], 0.3) and near(b.sets[#b.sets], 0.6), 'one window cancelled the other')
""")
    assert "LUA DONE" in out, out


def test_a_step_that_throws_is_contained_and_the_rest_still_run(tmp_path):
    out = _lua(tmp_path, """
local h = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 3, seconds = 0.2 }, call_after)
local w = fake_window(1, false, nil)
h(w)
w.explode = true
local ok = pcall(run_queue)
assert(ok, 'an error escaped a fade step')
w.explode = false
w.focused = true
w.overrides = { window_background_opacity = 0.3 }
h(w); run_queue()
assert(near(w.sets[#w.sets], 0.6), 'the handler stopped working after a failed step')
local h1 = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 1, seconds = 0 }, call_after)
local x = fake_window(9, false, nil); x.explode = true
assert(pcall(h1, x), 'an instant change let an error escape')
""")
    assert "LUA DONE" in out, out


def test_a_window_already_at_its_target_is_left_alone(tmp_path):
    out = _lua(tmp_path, """
local h = M.focus_handler(T, { focused = 0.6, unfocused = 0.3, steps = 5, seconds = 0.2 }, call_after)
local w = fake_window(1, true, nil)    -- focused, no override: already at 0.6
h(w)
local w2 = fake_window(2, false, { window_background_opacity = 0.3 })
h(w2)
assert(#queue == 0 and #w.sets == 0 and #w2.sets == 0, 'did work for a window already at its target')
""")
    assert "LUA DONE" in out, out


def test_the_real_config_has_no_title_bar_and_a_glass_frame_not_grey(tmp_path):
    out = _lua(tmp_path, f"""
M.apply(config)
assert(config.window_decorations == 'INTEGRATED_BUTTONS|RESIZE')
local g = 'rgba(5,4,10,{PALETTE["terminal"]["glass_focused"]:.3f})'
local f = config.window_frame
for _, k in ipairs({{'active_titlebar_bg', 'inactive_titlebar_bg', 'button_bg'}}) do
  assert(f[k] == g, k .. ' is ' .. tostring(f[k]))
end
assert(config.colors.tab_bar.background == g, 'tab bar is not the window glass')
""")
    assert "LUA DONE" in out, out


def test_broken_palette_still_drops_the_title_bar(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "config" / "palette" / "wezterm.json").write_text("{not json")
    cfg = tmp_path / "wezterm_broken.lua"
    cfg.write_text(f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
require('marvin').apply(config)
assert(config.window_decorations == 'INTEGRATED_BUTTONS|RESIZE')
assert(config.window_frame and config.window_frame.font_size == require('marvin').TAB_FONT_SIZE)
wezterm.log_info('BROKEN_PALETTE_DECORATIONS OK')
return config
""")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"],
                       capture_output=True, text=True, timeout=60)
    assert "BROKEN_PALETTE_DECORATIONS OK" in r.stdout + r.stderr


# ── tab titles scroll when they don't fit (Gil, 2026-12-09) ────────────────────────────────────────────────────────
# M.marquee(title, width, now) is pure: the title as it should read at time `now` in `width` columns.

MARQUEE = r"""
package.path = package.path .. ';%(repo)s/config/wezterm/?.lua'
local Q = require('tab_marquee')
local cw = wezterm.column_width
"""


def _marquee(tmp_path, body: str) -> str:
    return _lua(tmp_path, MARQUEE % {"repo": REPO} + body)


def test_a_title_that_fits_never_moves(tmp_path):
    out = _marquee(tmp_path, """
for _, now in ipairs({0, 1.3, 7, 99.9}) do assert(Q.marquee('short', 10, now) == 'short') end
assert(Q.marquee('exactly10!', 10, 5) == 'exactly10!')
""")
    assert "LUA DONE" in out, out


def test_a_long_title_starts_at_its_beginning_and_holds_there_first(tmp_path):
    out = _marquee(tmp_path, """
local t = 'Ticket status, merge pipeline, WezTerm dashboard'
for _, now in ipairs({0, 0.5, Q.PAUSE - 0.01}) do
  local s = Q.marquee(t, 12, now)
  assert(s == 'Ticket statu', 'moved during the pause at ' .. now .. ': ' .. s)
end
""")
    assert "LUA DONE" in out, out


def test_a_long_title_scrolls_one_column_per_step_and_always_fills_the_width(tmp_path):
    out = _marquee(tmp_path, """
local t = 'Ticket status, merge pipeline'
local a = Q.marquee(t, 10, Q.PAUSE + 0.01)
local b = Q.marquee(t, 10, Q.PAUSE + Q.STEP + 0.01)
assert(a == 'icket stat', a)
assert(b == 'cket statu', b)
for i = 0, 400 do
  local s = Q.marquee(t, 10, i * 0.13)
  assert(cw(s) == 10, 'width ' .. cw(s) .. ' at step ' .. i .. ': [' .. s .. ']')
end
""")
    assert "LUA DONE" in out, out


def test_every_part_of_the_title_is_shown_during_one_loop(tmp_path):
    out = _marquee(tmp_path, """
local t = 'abcdefghijklmnopqrstuvwxyz'
local seen = {}
local period = Q.period(t)
local now = 0
while now < period do
  local s = Q.marquee(t, 5, now)
  for c in s:gmatch('%a') do seen[c] = true end
  now = now + Q.STEP / 2
end
for c in t:gmatch('.') do assert(seen[c], c .. ' never shown') end
assert(Q.marquee(t, 5, period + 0.01) == Q.marquee(t, 5, 0.01), 'does not loop back to the start')
""")
    assert "LUA DONE" in out, out


def test_multibyte_and_wide_characters_never_break_or_overflow(tmp_path):
    out = _marquee(tmp_path, """
local t = '◑ Pruning Café → 漢字 tickets ✓ done'
for i = 0, 300 do
  local s = Q.marquee(t, 9, i * 0.1)
  assert(utf8.len(s), 'cut a character in half at step ' .. i)
  assert(cw(s) <= 9 and cw(s) >= 8, 'width ' .. cw(s) .. ' at step ' .. i)
end
""")
    assert "LUA DONE" in out, out


def test_degenerate_widths_and_titles_are_safe(tmp_path):
    out = _marquee(tmp_path, """
assert(Q.marquee('anything', 0, 3) == '')
assert(Q.marquee('anything', -4, 3) == '')
assert(Q.marquee('', 5, 3) == '')
assert(Q.marquee(nil, 5, 3) == '')
assert(Q.marquee('abc', 1, 99) and cw(Q.marquee('abc', 1, 99)) == 1)
""")
    assert "LUA DONE" in out, out


def test_tab_titles_use_the_marquee_for_chat_and_helper_tabs(tmp_path):
    out = _lua(tmp_path, f"""
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local Q = require('tab_marquee')
local H = require('helper_tabs_marvin')
local long = '◑ Ticket status, merge pipeline, WezTerm dashboard'
local chat = {{ tab_title = '', is_active = true, active_pane = {{ title = long }} }}
local r = H.format(chat, 16, 0)
local text = r[#r].Text
assert(text == ' ' .. Q.marquee(long, 14, 0) .. ' ', 'chat tab: [' .. text .. ']')
local helper = {{ tab_title = '● MARVIN · a very long helper title here', is_active = false, active_pane = {{ title = 'x' }} }}
local h = H.format(helper, 16, Q.PAUSE + 1)
local coloured = false
for _, item in ipairs(h) do if item.Foreground then coloured = true end end
assert(coloured, 'helper tab lost its group colour')
assert(h[#h].Text == ' ' .. Q.marquee('● MARVIN · a very long helper title here', 14, Q.PAUSE + 1) .. ' ')
local short = {{ tab_title = '', is_active = false, active_pane = {{ title = 'zsh' }} }}
local z = H.format(short, 16, 3)
assert(z[#z].Text == ' zsh ')
for _, r in ipairs({{H.format(chat, 16, 0), h, z}}) do
  local bold = false
  for _, item in ipairs(r) do
    if item.Attribute and item.Attribute.Intensity == 'Bold' then bold = true end
  end
  assert(bold, 'tab text is not bold (Gil, 2026-12-09: it strains the eyes)')
end
""")
    assert "LUA DONE" in out, out


def test_the_look_redraws_the_tab_bar_often_enough_to_scroll(tmp_path):
    out = _lua(tmp_path, """
M.apply(config)
assert(config.status_update_interval and config.status_update_interval <= 250, 'tab bar redraws too rarely to scroll')
assert(config.tab_max_width and config.tab_max_width >= 24, 'tabs cut titles too short before scrolling')
assert(config.use_fancy_tab_bar == false, 'tabs must use the terminal grid and font (retro bar), not the fancy bar')
""")
    assert "LUA DONE" in out, out


# ── orchestrator and module loading (#1069) ────────────────────────────────────────────────────────────────────────

def test_modules_apply_in_order(tmp_path):
    out = _lua(tmp_path, f"""
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')
assert(#M.MODULES == 2, 'expected 2 modules, got ' .. #M.MODULES)
assert(M.MODULES[1].NAME == 'look', 'first module is not look')
assert(M.MODULES[2].NAME == 'tab_bar', 'second module is not tab_bar')
""")
    assert "LUA DONE" in out, out


def test_broken_module_logs_and_continues(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "config" / "wezterm" / "marvin_look.lua").write_text("""
local M = { NAME = 'broken_look' }
function M.apply(config) error('simulated failure') end
return M
""")
    cfg = tmp_path / "broken_module_test.lua"
    cfg.write_text(f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
require('marvin').apply(config)
-- If we get here without crashing, the error was contained
assert(config.use_fancy_tab_bar == false, 'tab_bar module did not apply after look failed')
wezterm.log_info('BROKEN_CONTAINED OK')
return config
""")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"],
                       capture_output=True, text=True, timeout=60)
    assert "BROKEN_CONTAINED OK" in r.stdout + r.stderr
    assert "broken_look" in r.stdout + r.stderr, "error was not logged"


def test_malformed_module_file_logs_and_continues(tmp_path):
    agents = _copy_agents(tmp_path)
    (agents / "config" / "wezterm" / "marvin_tab_bar.lua").write_text("this is not valid lua {{{\n")
    cfg = tmp_path / "malformed_module_test.lua"
    cfg.write_text(f"""local wezterm = require 'wezterm'
local config = wezterm.config_builder()
package.path = package.path .. ';{agents}/config/wezterm/?.lua'
require('marvin').apply(config)
-- Look module should have applied before tab_bar failed
assert(config.font_size == 25.0, 'look module did not apply')
wezterm.log_info('MALFORMED_CONTAINED OK')
return config
""")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"],
                       capture_output=True, text=True, timeout=60)
    assert "MALFORMED_CONTAINED OK" in r.stdout + r.stderr
    assert "marvin_tab_bar" in r.stdout + r.stderr, "error was not logged"


def test_independent_modules_both_apply_to_config(tmp_path):
    out = _lua(tmp_path, f"""
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')
M.apply(config)
-- From look module
assert(config.font_size == 25.0, 'look did not set font_size')
assert(config.window_decorations:find('INTEGRATED_BUTTONS'), 'look did not set decorations')
-- From tab_bar module
assert(config.use_fancy_tab_bar == false, 'tab_bar did not set use_fancy_tab_bar')
assert(config.tab_max_width == 32, 'tab_bar did not set tab_max_width')
assert(config.status_update_interval == 250, 'tab_bar did not set status_update_interval')
""")
    assert "LUA DONE" in out, out


def test_empty_modules_list_does_nothing(tmp_path):
    out = _lua(tmp_path, f"""
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')
-- Verify modules were loaded initially
assert(#M.MODULES == 2, 'modules not loaded initially')
-- Now empty the list and apply
M.MODULES = {{}}
local ok, err = pcall(function() M.apply(config) end)
assert(ok, 'apply with empty modules failed: ' .. tostring(err))
-- apply with empty list shouldn't have broken anything
assert(type(config) == 'table', 'config was destroyed')
wezterm.log_info('EMPTY_OK')
""")
    assert "EMPTY_OK" in out, out


# ── review round (2026-12-14): one copy of each module, and main's additions carried through the split ──────────────

def test_each_module_has_one_copy_under_a_marvin_name():
    """look.lua and tab_bar.lua were byte-for-byte copies nothing loaded: two places to drift, and generic names on a
    package.path other configs share. Only the marvin_-prefixed modules may exist."""
    here = REPO / "config" / "wezterm"
    assert not (here / "look.lua").exists() and not (here / "tab_bar.lua").exists()
    bodies = {}
    for f in here.glob("*.lua"):
        bodies.setdefault(f.read_text(), []).append(f.name)
    assert not [names for names in bodies.values() if len(names) > 1]
    loads = set(__import__("re").findall(r"safe_require\('([^']+)'\)", (here / "marvin.lua").read_text()))
    assert loads == {"marvin_look", "marvin_tab_bar"}


def test_the_split_keeps_mains_keys_and_readability_with_the_palette(tmp_path):
    out = _lua(tmp_path, f"""
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local M = require('marvin')
M.apply(config)
local function has(key, mods)
  for _, k in ipairs(config.keys or {{}}) do if k.key == key and k.mods == mods then return true end end
  return false
end
assert(has('d', 'CMD'), 'split-right key missing')
assert(has('t', 'CMD|SHIFT'), 'tests-in-a-split key missing')
assert(has('=', 'CMD|SHIFT') and has('-', 'CMD|SHIFT'), 'crisp size keys missing')
assert(has('g', 'CMD|SHIFT'), 'glass/solid toggle missing')
local t = require('marvin_look').read_palette()
assert(t and t.glass_focused, 'the palette the toggle restores glass from did not load')
""")
    assert "LUA DONE" in out, out


def test_the_look_modules_focus_handler_keeps_a_solid_window_solid(tmp_path):
    out = _lua(tmp_path, f"""
package.path = package.path .. ';{REPO}/config/wezterm/?.lua'
local look = require('marvin_look')
local t = look.read_palette()
local o = {{ window_background_opacity = 1.0 }}
local w = {{ window_id = function() return 7 end, is_focused = function() return false end,
            get_config_overrides = function() return o end, set_config_overrides = function(_, x) o = x end }}
look.focus_handler(t, look.glass_settings(t), function(_, f) f() end)(w)
assert(o.window_background_opacity == 1.0, 'focus fade turned a solid window to glass')
o = {{ window_background_opacity = 0.6 }}
look.focus_handler(t, look.glass_settings(t), function(_, f) f() end)(w)
assert(o.window_background_opacity < 0.6, 'glass did not fade on focus loss')
""")
    assert "LUA DONE" in out, out
