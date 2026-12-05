-- WezTerm right-status: Mac label, health, plan, waiting chats, session time (marvin#1223, part of the session-awareness build).
-- Runs every ~15-20s via a timer calling `~/.agents/lib/wezterm_status.py refresh`, which writes a stamped JSON.
-- This hook reads that file, looks up the pane, picks a tier (full/compact/minimal) by width, and renders.
local wezterm = require 'wezterm'

local HERE = ((package.searchpath('status_line', package.path) or ''):match('(.*/)')) or './'
local AGENTS = HERE .. '../../'
local CACHE_PATH = os.getenv('HOME') .. '/.claude/logs/wezterm-status.json'
local TOLERANCE_S = 20

local function read_cache()
  local f = io.open(CACHE_PATH, 'r')
  if not f then return nil end
  local ok, bundle = pcall(wezterm.json_parse, f:read('*a'))
  f:close()
  if not ok or not bundle then return nil end

  -- Check freshness: written_at + tolerance_s
  local written_at = bundle.written_at
  if not written_at or not os.time then return nil end
  local age = os.time() - written_at
  if age > TOLERANCE_S then return nil end

  return bundle
end

local function schedule_refresh()
  local py = AGENTS .. 'venv/bin/python'
  local script = AGENTS .. 'lib/wezterm_status.py'
  -- Fire-and-forget background refresh every 15s
  wezterm.time.call_after(15, function()
    wezterm.background_child_process { py, script, 'refresh' }
    schedule_refresh()  -- reschedule
  end)
end

wezterm.on('update-right-status', function(window, pane)
  local bundle = read_cache()
  if not bundle then
    window:set_right_status ''
    return
  end

  -- Look up this pane in chats (keyed by pane id as string)
  local pane_id = tostring(pane:pane_id())
  local chat_info = bundle.chats and bundle.chats[pane_id] or nil

  -- Pick tier by window width
  local cols = window:get_dimensions().cols
  local status = ''

  if cols >= 80 then
    -- Full tier
    local parts = {}
    if bundle.label then table.insert(parts, bundle.label) end

    if bundle.health then
      local overall = bundle.health.overall or ''
      local crit = bundle.health.critical or 0
      if overall == 'critical' then
        table.insert(parts, '🔴')
      elseif crit > 0 then
        table.insert(parts, '⚠️')
      else
        table.insert(parts, '✓')
      end
    end

    if bundle.plan then
      local binding = bundle.plan.binding_limit or ''
      if binding == 'five_hour' then
        table.insert(parts, '5h📊')
      elseif binding == 'seven_day' then
        table.insert(parts, '7d📊')
      end
    end

    local waiting_here = (bundle.waiting and bundle.waiting.here) or 0
    if waiting_here > 0 then
      table.insert(parts, waiting_here .. 'w')
    end

    local remote = bundle.waiting and bundle.waiting.remote or {}
    for device_id, info in pairs(remote) do
      local w = info.waiting or 0
      if w > 0 then
        table.insert(parts, string.sub(device_id, 1, 4) .. ':' .. w .. 'w')
      end
    end

    if chat_info and chat_info.started_at then
      local duration_s = os.time() - chat_info.started_at
      local duration_m = math.floor(duration_s / 60)
      if duration_m < 60 then
        table.insert(parts, duration_m .. 'm')
      else
        table.insert(parts, math.floor(duration_m / 60) .. 'h' .. (duration_m % 60) .. 'm')
      end
    end

    status = table.concat(parts, ' · ')
  elseif cols >= 40 then
    -- Compact tier
    local parts = {}
    if bundle.label then table.insert(parts, bundle.label) end

    if bundle.health then
      local overall = bundle.health.overall or ''
      local crit = bundle.health.critical or 0
      if overall == 'critical' then
        table.insert(parts, '🔴')
      elseif crit > 0 then
        table.insert(parts, '⚠️')
      end
    end

    local waiting_here = (bundle.waiting and bundle.waiting.here) or 0
    if waiting_here > 0 then
      table.insert(parts, waiting_here .. 'w')
    end

    status = table.concat(parts, ' · ')
  else
    -- Minimal tier
    local waiting_here = (bundle.waiting and bundle.waiting.here) or 0
    status = waiting_here > 0 and ('🕐 ' .. waiting_here) or ''
  end

  window:set_right_status(status)
end)

-- Start the refresh scheduler once, with guard to prevent multiple timer chains on config reload
if not wezterm.GLOBAL._status_line_scheduled then
  wezterm.GLOBAL._status_line_scheduled = true
  -- Run first refresh immediately, then schedule periodic updates
  local py = AGENTS .. 'venv/bin/python'
  local script = AGENTS .. 'lib/wezterm_status.py'
  wezterm.background_child_process { py, script, 'refresh' }
  schedule_refresh()
end

return {}
