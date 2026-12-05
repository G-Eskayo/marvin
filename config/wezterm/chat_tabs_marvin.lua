-- Chat tabs (marvin#1075, #1078, #1079, PRD #1058): a tab running an interactive Claude Code chat gets
-- a mark + colour showing its state (working, waiting, your-turn, done) and a ticket number if the cwd
-- is a git repo with a recognized ticket in the branch name.
local wezterm = require 'wezterm'

-- Mark, word, colour scheme (Option A from marvin#1071 Decisions, adapted to remove red/green per #1071 criterion)
local MARKS = {
  working = { glyph = '●', word = 'working', colour = '#ff6a1f' },      -- orange
  waiting = { glyph = '▲', word = 'waiting', colour = '#f0b32a' },      -- amber (not red)
  ['your-turn'] = { glyph = '◆', word = 'your turn', colour = '#7fe0c8' }, -- cyan (not amber)
  done = { glyph = '✓', word = 'done', colour = '#cfd6e6' }              -- moon (not green)
}

-- Bounded staleness window: a record older than this is ignored (tradeoff: chat might show wrong state
-- for up to this duration after a WezTerm GUI restart, but we avoid stale pane IDs persisting forever)
local STALE_WINDOW_S = 5 * 60  -- 5 minutes

-- File reader cache (file read once per TTL, stays in memory)
local FILE_CACHE_TTL_S = 1
local cached_chats = nil
local cache_expires_at = 0

function read_chats(now, path, io_open, json_parse)
  -- Read chats from the JSON state file, cached for TTL_S.
  -- Fail-closed: returns {} on any error (missing file, corrupt JSON, schema mismatch).
  -- Args: now (seconds since epoch), path (file path), io_open (io.open), json_parse (wezterm.json_parse).
  if now < cache_expires_at and cached_chats ~= nil then
    return cached_chats
  end

  local chats = {}
  local f = io_open(path, 'r')
  if not f then
    cache_expires_at = now + FILE_CACHE_TTL_S
    cached_chats = {}
    return {}
  end

  local ok, text = pcall(function() return f:read('*a') end)
  f:close()
  if not ok or not text then
    cache_expires_at = now + FILE_CACHE_TTL_S
    cached_chats = {}
    return {}
  end

  local ok, state = pcall(json_parse, text)
  if not ok or type(state) ~= 'table' then
    cache_expires_at = now + FILE_CACHE_TTL_S
    cached_chats = {}
    return {}
  end

  if type(state.chats) == 'table' then
    chats = state.chats
  end

  cache_expires_at = now + FILE_CACHE_TTL_S
  cached_chats = chats
  return chats
end

function chat_for_pane(chats, pane_id, now)
  -- Find a chat record matching the pane_id that isn't stale.
  -- Returns the record or nil.
  if type(chats) ~= 'table' or not pane_id then
    return nil
  end

  -- Chat records are keyed by "mac|socket|pane", but pane_id is just the integer pane.
  -- Scan for a matching pane ID in any key.
  for key, rec in pairs(chats) do
    if type(rec) == 'table' and rec.pane == pane_id then
      -- Check staleness: if seen_at is too old, ignore it
      local seen_at = tonumber(rec.seen_at) or 0
      if now - seen_at <= STALE_WINDOW_S then
        return rec
      end
    end
  end
  return nil
end

function ticket_label(rec)
  -- Extract a readable ticket label from a chat record.
  -- Returns a string like "#1234" or falls back to repo/cwd on parse error.
  if not rec then return nil end

  local ticket = tonumber(rec.ticket)
  if ticket and ticket > 0 then
    return '#' .. tostring(ticket)
  end

  -- Fallback: show repo or cwd
  if rec.repo and rec.repo ~= '' then
    return rec.repo
  end
  if rec.cwd and rec.cwd ~= '' then
    -- Extract just the last component of the path
    local cwd = rec.cwd:match('([^/]+)/*$')
    if cwd then return cwd end
  end
  return nil
end

function render(rec, raw_title, max_width, truncate)
  -- Render a chat tab with mark, ticket label, and WezTerm's truncation.
  -- Args:
  --   rec (table): chat record with pane, state, ticket, repo, cwd fields
  --   raw_title (string): the pane's current title (what Claude Code set)
  --   max_width (int): max displayed width in cells
  --   truncate (function): wezterm.truncate_right(text, width) to fit max_width
  -- Returns: WezTerm tab attribute table or nil.
  if not rec or not rec.state then
    return nil
  end

  local mark = MARKS[rec.state]
  if not mark then
    return nil
  end

  local ticket = ticket_label(rec)
  local display_title = mark.glyph .. ' ' .. (ticket or raw_title) .. ' · ' .. raw_title
  local text = truncate(' ' .. display_title .. ' ', max_width)

  return { { Foreground = { Color = mark.colour } }, { Text = text } }
end

local M = {}
M.MARKS = MARKS
M.read_chats = read_chats
M.chat_for_pane = chat_for_pane
M.ticket_label = ticket_label
M.render = render
return M
