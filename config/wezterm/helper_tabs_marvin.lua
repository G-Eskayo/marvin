-- Tab drawing (marvin#1071, marvin#753): a handler that draws both helper tabs and chat tabs. Helper tabs
-- titled "<mark> <group> · <work>" by helper-tab get their group's colour so a window full of helpers reads as
-- groups. Chat tabs show "<state> <label> · <session-title>" with state-specific colours. Must be one handler
-- (PRD #1058: "Lua uses only the first handler"); both branches coexist, helper-tab checked first. Loaded from
-- wezterm.lua by `helper-tab --install-wezterm`; lives in ~/.agents so every machine gets the same colours.
local wezterm = require 'wezterm'

-- Group palette: Tokyo Night accents, readable on dark tab bar; replaced green #9ece6a and red #f7768e with
-- lavender #c0caf5 and cyan #2ac3de (Decision A, marvin#1071) so group colours are never red or green.
local palette = { '#7aa2f7', '#c0caf5', '#e0af68', '#bb9af7', '#7dcfff', '#2ac3de', '#ff9e64', '#73daca' }

local function group_colour(group)
  local h = 0
  for i = 1, #group do h = (h * 31 + group:byte(i)) % 2147483647 end
  return palette[(h % #palette) + 1]
end

-- Chat tab state marks: glyph + colour (from Decision option B, marvin#1071)
local function chat_mark(state)
  local marks = {
    working = { glyph = '○', colour = '#ff6a1f' },      -- open circle, orange (in progress)
    waiting = { glyph = '⚠', colour = '#ff645a' },      -- warning triangle, red
    ['your-turn'] = { glyph = '●', colour = '#f0b32a' }, -- filled circle, amber (default)
    done = { glyph = '✓', colour = '#54ff8a' }           -- check, green (ok)
  }
  return marks[state] or marks['your-turn']
end

-- Chat label: ticket → repo → cwd, matching session_work.py:641 exactly
-- Note: in Lua, '' and 0 are truthy; guard explicitly with ~= '' and ~= 0
local function chat_label(ticket, repo, cwd)
  if ticket ~= nil and ticket ~= 0 then return '#' .. ticket end
  if repo ~= nil and repo ~= '' then return repo end
  if cwd ~= nil and cwd ~= '' then return cwd end
  return ''
end

-- Chat tab text: format mark + label + pane title, truncate from right
local function chat_text(mark, label, pane_title, max_width)
  local text = string.format(' %s %s · %s ', mark, label, pane_title)
  return wezterm.truncate_right(text, max_width)
end

-- Cache for chats_by_pane, TTL 1 second via os.time()
local chats_cache = {}
local chats_cache_time = 0

-- Read chats from ~/.claude/logs/sessions-active.json, cache with 1s TTL
local function chats_by_pane()
  local now = os.time()
  if chats_cache_time and (now - chats_cache_time) < 1 then
    return chats_cache  -- Reuse cached table within TTL window
  end

  local by_pane = {}
  local home = os.getenv('HOME')
  if home then
    local sessions_file = home .. '/.claude/logs/sessions-active.json'
    local f = io.open(sessions_file, 'r')
    if f then
      local content = f:read('*a')
      f:close()

      local ok, data = pcall(wezterm.json_parse, content)
      if ok and data and type(data.chats) == 'table' then
        for key, chat in pairs(data.chats) do
          -- Match only local chats: (socket == nil or socket == "")
          if (chat.socket == nil or chat.socket == '') and type(chat.pane) == 'number' and chat.pane >= 0 then
            by_pane[chat.pane] = chat
          end
        end
      end
    end
  end

  chats_cache = by_pane
  chats_cache_time = now
  return by_pane
end

wezterm.on('format-tab-title', function(tab, _, _, _, _, max_width)
  local title = tab.tab_title

  -- Helper tab branch: matches "^[●✓✗] (.-) · " pattern, runs first, returns before chat lookup
  local group = title and title:match('^[●✓✗] (.-) · ')
  if group then
    local colour = group_colour(group)
    local text = wezterm.truncate_right(' ' .. title .. ' ', max_width)
    if tab.is_active then
      return { { Background = { Color = colour } }, { Foreground = { Color = '#1a1b26' } }, { Text = text } }
    end
    return { { Foreground = { Color = colour } }, { Text = text } }
  end

  -- Chat tab branch: check if this pane has a chat record
  local pane_id = tab.active_pane.pane_id
  local by_pane = chats_by_pane()
  local chat = by_pane[pane_id]

  if chat then
    local mark_data = chat_mark(chat.state)
    local label = chat_label(chat.ticket, chat.repo, chat.cwd)
    local pane_title = tab.active_pane.title or 'Claude'
    local text = chat_text(mark_data.glyph, label, pane_title, max_width)
    local colour = mark_data.colour

    if tab.is_active then
      return { { Background = { Color = colour } }, { Foreground = { Color = '#1a1b26' } }, { Text = text } }
    end
    return { { Foreground = { Color = colour } }, { Text = text } }
  end

  -- No helper title, no chat record -> return nil, WezTerm draws default
  return nil
end)
