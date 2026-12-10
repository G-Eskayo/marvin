-- Helper tabs (marvin#753): a tab titled "<mark> <group> · <work>" by helper-tab gets its group's colour, so a
-- window full of helpers reads as groups. Other tabs keep WezTerm's default look. Loaded from wezterm.lua by
-- `helper-tab --install-wezterm`; lives in ~/.agents so every machine gets the same colours.
local wezterm = require 'wezterm'

-- Tokyo Night accents, readable on the dark tab bar
local palette = { '#7aa2f7', '#9ece6a', '#e0af68', '#bb9af7', '#7dcfff', '#f7768e', '#ff9e64', '#73daca' }

local function group_colour(group)
  local h = 0
  for i = 1, #group do h = (h * 31 + group:byte(i)) % 2147483647 end
  return palette[(h % #palette) + 1]
end

local Q = require('tab_marquee')
local M = {}

-- A tab's title as drawn: helper tabs in their group colour, every tab (chats too) scrolling when it doesn't fit.
-- Pure apart from `now`, so tests call it directly.
function M.format(tab, max_width, now)
  local title = tab.tab_title
  if not title or title == '' then title = (tab.active_pane and tab.active_pane.title) or '' end
  local text = ' ' .. Q.marquee(title, max_width - 2, now) .. ' '
  -- Lua patterns work on bytes and the marks are multi-byte, so each mark is tried whole ([●✓✗] never matched one).
  local group
  for _, mark in ipairs({ '●', '✓', '✗' }) do
    group = group or title:match('^' .. mark .. ' (.-) · ')
  end
  -- Bold: MARVIN Term has one weight, and WezTerm thickens it for bold, so tab text gets more weight than the
  -- terminal's without changing the terminal's (Gil, 2026-12-09: thin tab letters strain the eyes).
  local bold = { Attribute = { Intensity = 'Bold' } }
  if not group then return { bold, { Text = text } } end
  local colour = group_colour(group)
  if tab.is_active then
    return { bold, { Background = { Color = colour } }, { Foreground = { Color = '#1a1b26' } }, { Text = text } }
  end
  return { bold, { Foreground = { Color = colour } }, { Text = text } }
end

wezterm.on('format-tab-title', function(tab, _, _, _, _, max_width)
  return M.format(tab, max_width, Q.now())
end)

return M
