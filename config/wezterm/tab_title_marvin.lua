-- Tab title dispatcher (marvin#1071, #1075, #1078, #1079): the single format-tab-title event handler,
-- trying chat render → helper render → nil. Wrapped in pcall to protect WezTerm's tab bar.
local wezterm = require 'wezterm'

-- Find this file like require did (the loader put its folder on the path)
local HERE = ((package.searchpath('tab_title_marvin', package.path) or ''):match('(.*/)')) or './'

local function chat_render_safe(tab, max_width)
  local ok, chat_mod = pcall(require, 'chat_tabs_marvin')
  if not ok or type(chat_mod) ~= 'table' then
    return nil
  end

  -- Read chats from the state file
  local now = os.time()
  local state_path = os.getenv('HOME') .. '/.claude/logs/sessions-active.json'
  local chats = chat_mod.read_chats(now, state_path, io.open, wezterm.json_parse)

  -- Extract pane ID from the tab
  local pane_id = tab.pane:pane_id()
  local rec = chat_mod.chat_for_pane(chats, pane_id, now)
  if not rec then
    return nil
  end

  -- Render the chat tab
  return chat_mod.render(rec, tab.tab_title, max_width, wezterm.truncate_right)
end

local function helper_render_safe(tab, max_width)
  local ok, helper_mod = pcall(require, 'helper_tabs_marvin')
  if not ok or type(helper_mod) ~= 'table' then
    return nil
  end
  return helper_mod.render(tab, max_width)
end

wezterm.on('format-tab-title', function(tab, _, _, _, _, max_width)
  local ok, result = pcall(function()
    -- Try chat render first
    local chat_result = chat_render_safe(tab, max_width)
    if chat_result then
      return chat_result
    end

    -- Fall back to helper render
    local helper_result = helper_render_safe(tab, max_width)
    if helper_result then
      return helper_result
    end

    -- Default: nil (WezTerm's own default)
    return nil
  end)

  if not ok then
    return nil
  end
  return result
end)
