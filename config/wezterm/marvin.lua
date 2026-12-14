-- MARVIN's WezTerm look orchestrator (marvin#1069, PRD #1058). Lives in ~/.agents, so every Mac gets the same look when it syncs.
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

-- Load modules with error containment: a syntax error or missing module file doesn't break the loader
local function safe_require(name)
  local ok, result = pcall(require, name)
  if ok then return result end
  wezterm.log_error('marvin: failed to load ' .. name .. ': ' .. tostring(result))
  return nil
end

local look = safe_require('marvin_look')
local tab_bar = safe_require('marvin_tab_bar')

M.MODULES = {}
if type(look) == 'table' and look.apply then table.insert(M.MODULES, look) end
if type(tab_bar) == 'table' and tab_bar.apply then table.insert(M.MODULES, tab_bar) end

-- Re-export look functions for backward compatibility with existing tests
if look then
  M.colors = look.colors
  M.fade_steps = look.fade_steps
  M.TAB_FONT_SIZE = look.TAB_FONT_SIZE
  M.frame_font = look.frame_font
  M.frame = look.frame
  M.glass_settings = look.glass_settings
  M.focus_handler = look.focus_handler
end

function M.apply(config)
  for _, module in ipairs(M.MODULES) do
    local ok, err = pcall(function() module.apply(config) end)
    if not ok then
      wezterm.log_error('marvin: ' .. (module.NAME or 'unknown') .. ' failed: ' .. tostring(err))
    end
  end
  -- Bindings and controls that belong to no one module (main's, kept beside the modules that took the rest of the old
  -- apply): the chat-helper splits (marvin#1077) and the readability keys (#1073), which need the palette.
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

  local t = look and look.read_palette and look.read_palette() or nil
  pcall(function() require('readability').apply(config, t, {
    size_keys = 'B',      -- new dedicated keys (CMD+SHIFT+= and CMD+SHIFT+-)
    toggle_key = 'A',     -- CMD+SHIFT+G (Glass)
  }) end)  -- glass/solid + crisp sizes (#1073)
  return config
end

return M
