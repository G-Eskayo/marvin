-- Helper tabs (marvin#753): a tab titled "<mark> <group> · <work>" by helper-tab gets its group's colour, so a
-- window full of helpers reads as groups. Other tabs keep WezTerm's default look. Loaded from wezterm.lua by
-- `helper-tab --install-wezterm`; lives in ~/.agents so every machine gets the same colours.
local wezterm = require 'wezterm'

-- Non-red/green palette from config/palette/wezterm.json (accessible, contrast-checked 2026-11-03)
local palette = { '#8fb4ff', '#7fe0c8', '#cfd6e6', '#b89235', '#b6933f', '#b5ccff', '#ff9a5f', '#aef0de' }

local function group_colour(group)
  local h = 0
  for i = 1, #group do h = (h * 31 + group:byte(i)) % 2147483647 end
  return palette[(h % #palette) + 1]
end

local M = {}

function M.render(tab, max_width)
  local title = tab.tab_title
  local group = title and title:match('^[●✓✗] (.-) · ')
  if not group then return nil end
  local colour = group_colour(group)
  local text = wezterm.truncate_right(' ' .. title .. ' ', max_width)
  if tab.is_active then
    return { { Background = { Color = colour } }, { Foreground = { Color = '#1a1b26' } }, { Text = text } }
  end
  return { { Foreground = { Color = colour } }, { Text = text } }
end

return M
