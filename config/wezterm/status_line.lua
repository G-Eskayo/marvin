-- WezTerm right-status: Mac label, health, plan, waiting chats, session time (marvin#1074, part of PRD #1058).
-- A timer runs `~/.agents/lib/wezterm_status.py refresh` every 15 s, which writes a stamped JSON bundle. marvin.lua's
-- one update-status handler calls M.text for this pane and adds its own redraw tick, so there is a single writer of the
-- right status (main's tab marquee needs every update to be a change). Rendering lives only here: Python ships no copy.
local wezterm = require 'wezterm'

local M = {}

local HERE = ((package.searchpath('status_line', package.path) or ''):match('(.*/)')) or './'
local AGENTS = HERE .. '../../'
local CACHE_PATH = (os.getenv('HOME') or '') .. '/.claude/logs/wezterm-status.json'
local TOLERANCE_S = 20

function M.read_cache()
  local f = io.open(CACHE_PATH, 'r')
  if not f then return nil end
  local ok, bundle = pcall(wezterm.json_parse, f:read('*a'))
  f:close()
  if not ok or type(bundle) ~= 'table' then return nil end
  local written_at = tonumber(bundle.written_at)
  if not written_at or os.time() - written_at > TOLERANCE_S then return nil end
  return bundle
end

local function health_mark(h, show_green)
  if type(h) ~= 'table' then return nil end
  if h.overall == 'red' then return '🔴' end
  if h.overall == 'yellow' then return '⚠️' end
  if h.overall == 'green' and show_green then return '✓' end
  return nil
end

local function duration(started_at, now)
  local s = tonumber(started_at)
  if not s or not now or now < s then return nil end
  local m = math.floor((now - s) / 60)
  if m < 60 then return m .. 'm' end
  return math.floor(m / 60) .. 'h' .. (m % 60) .. 'm'
end

-- Pure: the status text for a bundle at this width (columns) for this pane at time `now`. '' when there's nothing.
function M.render(bundle, cols, pane_id, now)
  if type(bundle) ~= 'table' or type(cols) ~= 'number' then return '' end
  local waiting = type(bundle.waiting) == 'table' and bundle.waiting or {}
  local here = tonumber(waiting.here) or 0
  if cols < 40 then
    return here > 0 and ('🕐 ' .. here) or ''
  end
  local parts = {}
  local function add(x) if x and x ~= '' then table.insert(parts, x) end end
  add(bundle.label)
  add(health_mark(bundle.health, cols >= 80))
  if cols >= 80 and type(bundle.plan) == 'table' then
    if bundle.plan.binding_limit == 'five_hour' then add('5h📊') elseif bundle.plan.binding_limit == 'seven_day' then add('7d📊') end
  end
  if here > 0 then add(here .. 'w') end
  if cols >= 80 then
    local remote = type(waiting.remote) == 'table' and waiting.remote or {}
    local ids = {}
    for id in pairs(remote) do table.insert(ids, id) end
    table.sort(ids)
    for _, id in ipairs(ids) do
      local w = type(remote[id]) == 'table' and tonumber(remote[id].waiting) or 0
      if w and w > 0 then add(string.sub(id, 1, 4) .. ':' .. w .. 'w') end
    end
    local chat = type(bundle.chats) == 'table' and bundle.chats[pane_id] or nil
    if type(chat) == 'table' then add(duration(chat.started_at, now)) end
  end
  return table.concat(parts, ' · ')
end

-- The text for this window and pane, never raising. Width comes from the pane: a window's dimensions are pixels and
-- have no cols (review finding). `read` is the cache reader (a seam for tests).
function M.text(window, pane, read)
  local ok, text = pcall(function()
    local dims = pane:get_dimensions()
    return M.render((read or M.read_cache)(), dims and dims.cols, tostring(pane:pane_id()), os.time())
  end)
  return (ok and type(text) == 'string') and text or ''
end

local function refresh()
  pcall(wezterm.background_child_process, { AGENTS .. 'venv/bin/python', AGENTS .. 'lib/wezterm_status.py', 'refresh' })
end

local function schedule_refresh()
  wezterm.time.call_after(15, function()
    refresh()
    schedule_refresh()
  end)
end

-- One timer chain per GUI process, even across config reloads
if wezterm.GLOBAL and not wezterm.GLOBAL._status_line_scheduled and wezterm.time and wezterm.time.call_after then
  wezterm.GLOBAL._status_line_scheduled = true
  refresh()
  schedule_refresh()
end

return M
