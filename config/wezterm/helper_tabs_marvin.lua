-- Helper tabs (marvin#753) and chat tabs (marvin#1071): a tab titled "<mark> <group> · <work>" gets its group's
-- colour (helpers); other tabs keep WezTerm's default or show a chat state mark (chat). Both rendered by one
-- format-tab-title handler (marvin#1071 decision: Lua runs only the first handler registered for an event).
-- Loaded from wezterm.lua by `helper-tab --install-wezterm`; lives in ~/.agents so every machine gets the same colours.
local wezterm = require 'wezterm'

-- Tokyo Night accents, readable on the dark tab bar. Indices 1 (was green #9ece6a) and 6 (was red #f7768e)
-- replaced with lavender (#c0caf5) and cyan (#2ac3de) to reserve red/green for chat state colours.
local palette = { '#7aa2f7', '#c0caf5', '#e0af68', '#bb9af7', '#7dcfff', '#2ac3de', '#ff9e64', '#73daca' }

local function group_colour(group)
  local h = 0
  for i = 1, #group do h = (h * 31 + group:byte(i)) % 2147483647 end
  return palette[(h % #palette) + 1]
end

-- Chat state marks: state → (glyph, colour_hex). Decision A, marvin#1071.
local function chat_mark(state)
  local marks = {
    working = { "◐", "#ff6a1f" },      -- orange (in progress)
    ["waiting"] = { "▲", "#ff645a" },  -- red (errors; waiting for permission or question)
    ["your-turn"] = { "◆", "#f0b32a" }, -- amber (main text)
    done = { "✓", "#54ff8a" },         -- green (ok / phosphor green)
  }
  local mark = marks[state or "unknown"]
  if not mark then
    mark = { "◆", "#f0b32a" }  -- fallback to your-turn
  end
  return mark[1], mark[2]
end

-- Chat label: ticket→repo→"chat" fallback, matching session_work.py:641
local function chat_label(ticket, repo, cwd)
  if ticket then return "#" .. tostring(ticket) end
  if repo then return repo end
  if cwd then return cwd end
  return "chat"
end

-- Format chat-tab label with mark + fallback label + Claude's pane title, truncated
-- The pane title (Claude's own title) comes after the prefix; both are shown until truncated
local function chat_text(state, ticket, repo, cwd, pane_title, max_width)
  local mark, _ = chat_mark(state)
  local label = chat_label(ticket, repo, cwd)
  local prefix = mark .. " " .. label
  if pane_title and pane_title ~= "" then
    prefix = prefix .. ": "
  end
  local text = prefix .. (pane_title or "")
  return wezterm.truncate_right(" " .. text .. " ", max_width)
end

-- Read and cache chat state from ~/.claude/logs/sessions-active.json (TTL-based, not mtime)
local chats_cache = { data = {}, fetched_at = 0 }
local CHAT_TTL_S = 1

local function chats_by_pane()
  local now = os.time()
  if now - chats_cache.fetched_at < CHAT_TTL_S then
    return chats_cache.data
  end

  local by_pane = {}
  local state_file = os.getenv("HOME") .. "/.claude/logs/sessions-active.json"
  local f = io.open(state_file, "r")
  if not f then
    chats_cache.fetched_at = now
    chats_cache.data = by_pane
    return by_pane
  end

  local ok, result = pcall(function() return wezterm.json_parse(f:read("*a")) end)
  f:close()

  if not ok or not result or not result.chats then
    chats_cache.fetched_at = now
    chats_cache.data = by_pane
    return by_pane
  end

  if type(result.chats) ~= "table" then
    chats_cache.fetched_at = now
    chats_cache.data = by_pane
    return by_pane
  end

  -- Match on (mac, empty_or_nil socket, pane) = (mac|'|pane)
  local my_mac = ""
  local try_mac_file = io.open(os.getenv("HOME") .. "/.claude/machine-profile.json", "r")
  if try_mac_file then
    local ok2, prof = pcall(function() return wezterm.json_parse(try_mac_file:read("*a")) end)
    try_mac_file:close()
    if ok2 and prof and prof.name then
      my_mac = prof.name
    end
  end

  for key, chat in pairs(result.chats) do
    if type(chat) ~= "table" then goto continue end
    if not chat.pane or type(chat.pane) ~= "number" then goto continue end

    -- Only match local chats: socket is nil or empty, and machine matches
    local socket = chat.socket or ""
    if socket ~= "" then goto continue end

    -- Filter on machine to avoid stale state from other machines with colliding pane IDs
    if my_mac ~= "" and (not chat.machine or chat.machine ~= my_mac) then goto continue end

    by_pane[chat.pane] = chat
    ::continue::
  end

  chats_cache.fetched_at = now
  chats_cache.data = by_pane
  return by_pane
end

wezterm.on('format-tab-title', function(tab, _, _, _, _, max_width)
  local title = tab.tab_title
  local pane_id = tab.active_pane.pane_id
  if not pane_id then return nil end

  -- Helper tabs first (early return)
  local group = title and title:match('^[●✓✗] (.-) · ')
  if group then
    local colour = group_colour(group)
    local text = wezterm.truncate_right(' ' .. title .. ' ', max_width)
    if tab.is_active then
      return { { Background = { Color = colour } }, { Foreground = { Color = '#1a1b26' } }, { Text = text } }
    end
    return { { Foreground = { Color = colour } }, { Text = text } }
  end

  -- Chat tabs
  local chats = chats_by_pane()
  local chat = chats[pane_id]
  if chat then
    local mark, colour = chat_mark(chat.state or "your-turn")
    local pane_title = tab.active_pane.title or ""
    local text = chat_text(chat.state or "your-turn", chat.ticket, chat.repo, chat.cwd, pane_title, max_width)
    if tab.is_active then
      return { { Background = { Color = colour } }, { Foreground = { Color = '#1a1b26' } }, { Text = text } }
    end
    return { { Foreground = { Color = colour } }, { Text = text } }
  end

  -- Plain tabs (no helper group, no chat record) → default
  return nil
end)
