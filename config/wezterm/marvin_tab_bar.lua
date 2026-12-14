-- MARVIN's WezTerm tab bar module (marvin#1069): tab configuration, status updates, helper tabs.
-- Extracted from marvin.lua as a reusable module. Part of the modular look orchestrator (#1069).
local wezterm = require 'wezterm'

local M = { NAME = 'tab_bar' }

function M.apply(config)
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
  pcall(function() require('helper_tabs_marvin') end)
end

return M
