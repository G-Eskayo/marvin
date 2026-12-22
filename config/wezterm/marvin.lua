-- MARVIN's WezTerm look (marvin#1069, PRD #1058). Lives in ~/.agents, so every Mac gets the same look when it syncs.
-- Loaded from each Mac's wezterm.lua by a guarded line that `marvin_hooks.py install` adds:
--     package.path = package.path .. ';<~/.agents>/config/wezterm/?.lua'
--     pcall(function() require('marvin').apply(config) end)
-- so a broken file here leaves WezTerm on the person's own settings instead of breaking every terminal at once.
--
-- The colours come from config/palette/wezterm.json, the same file lib/contrast.py measures against the
-- accessibility rule (#1062): the terminal can't drift from what was checked. The font is MARVIN Term Mono (#1054),
-- with IBM 3270 (its CRT parent, BSD licence) behind it for the glyphs the draft hasn't drawn yet, and Menlo last.
local wezterm = require 'wezterm'

local M = {}

-- WezTerm's Lua has no debug library, so find this file the way require did (the loader put its folder on the path)
local HERE = ((package.searchpath('marvin', package.path) or ''):match('(.*/)')) or './'
local AGENTS = HERE .. '../../'

local function read_palette()
  local f = io.open(AGENTS .. 'config/palette/wezterm.json', 'r')
  if not f then return nil end
  local text = f:read('*a')
  f:close()
  local ok, palette = pcall(wezterm.json_parse, text)
  if ok and type(palette) == 'table' and type(palette.terminal) == 'table' then return palette.terminal end
  return nil
end

local function glass(alpha)
  return string.format('rgba(5,4,10,%.3f)', alpha)
end

local function smoothstep(t)
  if t <= 0 then return 0 end
  if t >= 1 then return 1 end
  return t * t * (3 - 2 * t)
end


function M.colors(t, alpha)
  local g = glass(alpha)
  return {
    background = t.background, foreground = t.foreground,
    cursor_bg = t.cursor, cursor_fg = t.background, cursor_border = t.cursor,
    selection_bg = t.selection_bg, selection_fg = t.selection_fg,
    ansi = t.ansi, brights = t.brights,
    tab_bar = {
      background = g,
      active_tab = { bg_color = t.tab_active_bg, fg_color = t.tab_active_fg },
      inactive_tab = { bg_color = g, fg_color = t.tab_inactive_fg },
      inactive_tab_hover = { bg_color = g, fg_color = t.foreground },
      new_tab = { bg_color = g, fg_color = t.tab_inactive_fg },
    },
  }
end

function M.fade_steps(from, to, n)
  if n <= 1 then return { to } end
  local steps = {}
  for i = 0, n - 1 do
    local t = i / (n - 1)
    local eased = smoothstep(t)
    local alpha = from + (to - from) * eased
    table.insert(steps, alpha)
  end
  return steps
end

-- Tab text size: MARVIN Term is a pixel font, and 12.5 pt (half the terminal's 25) keeps its pixels on the screen's
-- grid; 11 pt smeared them (Gil, 2026-12-09: "the text in the tab is hard to read").
M.TAB_FONT_SIZE = 12.5

function M.is_macos()
  local triple = wezterm.target_triple
  return triple and triple:find('darwin') ~= nil or false
end

function M.frame_font()
  return wezterm.font_with_fallback({ 'MARVIN Term Mono', 'IBM 3270', 'Menlo' })
end

-- The tab bar's frame (the strip behind the tabs and the window buttons) in the window's own glass.
function M.frame(t, alpha)
  local g = glass(alpha)
  return {
    font = M.frame_font(), font_size = M.TAB_FONT_SIZE,
    active_titlebar_bg = g, inactive_titlebar_bg = g,
    active_titlebar_fg = t.foreground, inactive_titlebar_fg = t.tab_inactive_fg,
    active_titlebar_border_bottom = g, inactive_titlebar_border_bottom = g,
    button_bg = g, button_fg = t.tab_inactive_fg,
    button_hover_bg = t.tab_active_bg, button_hover_fg = t.tab_active_fg,
    border_left_width = 0, border_right_width = 0, border_top_height = 0, border_bottom_height = 0,
  }
end

-- The glass settings from the palette, clamped: steps 1..60 (1 = an instant change), seconds >= 0.
function M.glass_settings(t)
  local steps = math.floor(tonumber(t.glass_fade_steps) or 1)
  if steps ~= steps then steps = 1 end   -- NaN
  local seconds = tonumber(t.glass_fade_seconds) or 0.18
  if seconds ~= seconds or seconds < 0 then seconds = 0.18 end
  return {
    focused = t.glass_focused or 0.6,
    unfocused = t.glass_unfocused or 0.3,
    steps = math.min(60, math.max(1, steps)),
    seconds = seconds,
  }
end

-- The window-focus-changed handler (#1070), built from its parts so tests can drive it with a fake window and a fake
-- call_after. Every opacity change also redraws the tab bar and frame at the same alpha, so the whole window is one
-- piece of glass. A newer focus change cancels the steps of an older one (a per-window generation), a step that throws
-- is contained (pcall), and a window already at its target does nothing.
function M.focus_handler(t, s, call_after)
  local gen = {}
  return function(window)
    local id = tostring(window:window_id())
    local target = window:is_focused() and s.focused or s.unfocused
    local current = (window:get_config_overrides() or {}).window_background_opacity or s.focused
    -- A window someone made solid (readability.lua's toggle, #1073) stays solid: the fade only moves glass.
    if current >= 1.0 and s.focused < 1.0 then return end
    if math.abs(current - target) < 0.001 then return end
    gen[id] = (gen[id] or 0) + 1
    local mine = gen[id]
    local function set_glass(alpha)
      local overrides = window:get_config_overrides() or {}
      if (overrides.window_background_opacity or 0) >= 1.0 and s.focused < 1.0 then return end  -- made solid mid-fade
      overrides.window_background_opacity = alpha
      overrides.colors = M.colors(t, alpha)
      overrides.window_frame = M.frame(t, alpha)
      window:set_config_overrides(overrides)
    end
    if s.steps <= 1 then
      pcall(set_glass, target)
      return
    end
    local steps = M.fade_steps(current, target, s.steps)
    local each = s.seconds / (s.steps - 1)
    for i, alpha in ipairs(steps) do
      call_after((i - 1) * each, function()
        if gen[id] == mine then pcall(set_glass, alpha) end
      end)
    end
  end
end

function M.apply(config)
  local t = read_palette()
  if t then
    config.colors = M.colors(t, t.glass_focused or 0.6)
    config.window_background_opacity = t.glass_focused or 0.6
    config.macos_window_background_blur = t.blur or 24
  end

  local dirs = config.font_dirs or {}
  table.insert(dirs, AGENTS .. 'design/fonts')
  config.font_dirs = dirs
  config.font = wezterm.font_with_fallback({ 'MARVIN Term Mono', 'IBM 3270', 'Menlo' })
  -- MARVIN Term is drawn on a pixel grid: 25 pt puts each font pixel on exactly two screen pixels on a Retina
  -- display (macOS Retina), the size it was reviewed at. Linux uses a smaller size; other crisp sizes come with the
  -- readability keys (#1073).
  config.font_size = M.is_macos() and 25.0 or 13.0
  config.line_height = 1.0
  local font_path = AGENTS .. 'design/fonts/MarvinTermMono-Beam.ttf'
  local font_file = io.open(font_path, 'r')
  if not font_file then
    -- names the folder, not the file: the font tests read the file's name in WezTerm's output as 'this font was used'
    wezterm.log_warn('MARVIN Term Mono is missing from ' .. AGENTS .. 'design/fonts; falling back to system fonts')
  else
    font_file:close()
  end

  config.scrollback_lines = math.max(config.scrollback_lines or 0, 10000)

  if t then
    wezterm.on('window-focus-changed', M.focus_handler(t, M.glass_settings(t), wezterm.time.call_after))
  end

  -- No macOS title bar: the window buttons sit in the tab bar, and the tab bar's frame is the same glass as the
  -- window (no grey strip). Without a palette the frame keeps WezTerm's own colours but the title bar still goes.
  config.window_decorations = 'INTEGRATED_BUTTONS|RESIZE'
  config.window_frame = t and M.frame(t, t.glass_focused or 0.6) or { font = M.frame_font(), font_size = M.TAB_FONT_SIZE }

  -- Tab titles: group colours for helper tabs (#753), and titles that don't fit scroll (tab_marquee.lua). The tab bar
  -- redraws on each status update, so a short interval is what moves them; tabs are wider before they need to.
  -- The retro tab bar draws tabs on the terminal's own grid, in MARVIN Term at the terminal's size: the same letters as
  -- the window, and nothing to re-lay out as a title scrolls. The fancy bar used a separate small font (unreadable)
  -- and bounced while scrolling (Gil, 2026-12-09).
  config.use_fancy_tab_bar = false
  config.tab_max_width = 32
  config.status_update_interval = 250
  -- The status alternates between '' and an invisible space so every update is a change, which is what makes WezTerm
  -- redraw the tab bar (an unchanged status can be skipped).
  -- The right status also carries the status line (status_line.lua, marvin#1074): one writer, so the two never fight.
  local tick = false
  local ok_status, status_line = pcall(require, 'status_line')
  wezterm.on('update-status', function(window, pane)
    tick = not tick
    local text = (ok_status and pane) and status_line.text(window, pane) or ''
    pcall(function() window:set_right_status(text .. (tick and ' ' or '')) end)
  end)
  local ok, links = pcall(function() return require('links') end)
  if ok and links then
    config.hyperlink_rules = links.rules(config.hyperlink_rules or wezterm.default_hyperlink_rules())
    config.quick_select_patterns = links.quick_select_patterns()
    wezterm.on('open-uri', function(window, pane, uri)
      -- Extract cwd from the pane: get_current_working_dir() returns a Url object; extract .file_path for local panes
      local cwd = os.getenv('HOME')
      local url = pane:get_current_working_dir()
      if url and url.file_path then
        cwd = url.file_path
      end
      local result = links.resolve_uri(uri, cwd)
      if result.intercept then
        local argv = result.argv
        -- Pass the pane's cwd to marvin-show so it runs in the right directory
        if result.cwd then
          table.insert(argv, '--cwd')
          table.insert(argv, result.cwd)
        end
        wezterm.background_child_process(argv)
        return false
      end
      return true
    end)
  end
  -- Keybindings for chat helpers (marvin#1077)
  local keys = config.keys or {}
  table.insert(keys, { key = 'd', mods = 'CMD', action = wezterm.action.SplitPane { direction = 'Right' } })
  table.insert(keys, { key = 't', mods = 'CMD|SHIFT',
    action = wezterm.action.SplitPane {
      direction = 'Right',
      command = { args = { os.getenv('HOME') .. '/.agents/venv/bin/python',
                           os.getenv('HOME') .. '/.agents/lib/chat_tests_split.py' } }
    }
  })
  config.keys = keys

  pcall(function() require('helper_tabs_marvin') end)
  pcall(function() require('command_palette_marvin') end)   -- command palette actions (marvin#1076)
  pcall(function() require('readability').apply(config, t, {
    size_keys = 'B',      -- new dedicated keys (CMD+SHIFT+= and CMD+SHIFT+-)
    toggle_key = 'A',     -- CMD+SHIFT+G (Glass)
  }) end)  -- glass/solid + crisp sizes (#1073)
  return config
end

return M
