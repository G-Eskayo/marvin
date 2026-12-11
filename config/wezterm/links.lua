-- Hyperlink rules, quick-select patterns, and URI resolution for MARVIN tickets and files (marvin#1072).
-- Loaded by marvin.lua's M.apply, wired into WezTerm's config.

local wezterm = require 'wezterm'

local M = {}

function M.rules(default_rules)
  -- Build upon WezTerm's own hyperlink rules: defaults first, then MARVIN's.
  local result = {}
  for _, rule in ipairs(default_rules or {}) do
    table.insert(result, rule)
  end
  local marvin_rules = {
    -- owner/repo#N: GitHub issue/PR (from recent conversation history, messages, etc.)
    {
      regex = [[\b([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)#(\d+)\b]],
      format = 'marvin://ticket/$1/$2',
      highlight = 1,  -- skip the leading /#
    },
    -- Bare #N (with hex-length exclusion: excludes 6 and 8-digit numbers that could be color codes)
    -- Commits are always at least 7 chars (git rev-parse --short uses that by default), so a bare #123 is a local ticket.
    -- Matches: #1-#99999 (1-5 digits), #1234567 (7 digits), #123456789 (9+ digits)
    -- Excludes: #808080 (6 digits, looks like RGB color), #80808080 (8 digits, looks like RGBA color)
    {
      regex = [[(?<!\w)#(?!\d{6}(?!\w))(?!\d{8}(?!\w))(\d+)(?!\w)]],
      format = 'marvin://ticket/$1',
      highlight = 1,
    },
    -- file:line pattern: path/to/file.ext:123 or ~/file.txt:45
    {
      regex = [[([~/a-zA-Z0-9._/-]+\.[a-zA-Z][a-zA-Z0-9]*):(\d+)\b]],  -- extension starts with a letter: 10.0.0.1:22 is a host
      format = 'marvin://file/$1/$2',
      highlight = 1,
    },
  }
  for _, rule in ipairs(marvin_rules) do
    table.insert(result, rule)
  end
  return result
end

function M.quick_select_patterns()
  -- Quick-select patterns for common item types: ticket/PR numbers, branch patterns, and defaults.
  -- WezTerm's own defaults already include commit SHAs, so we don't re-add those.
  return {
    -- Ticket or PR number: #123, owner/repo#456
    '[#]?([0-9]+)',
    -- Pipeline branch pattern: pipeline/user/repo#ticket
    'pipeline/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+#[0-9]+',
  }
end

function M.resolve_uri(uri, cwd)
  -- Parse marvin:// URIs and return {intercept=true, argv, cwd} to open them, or {intercept=false} for pass-through.
  if not uri or not uri:match('^marvin://') then
    return { intercept = false }
  end

  local scheme, rest = uri:match('^marvin://([^/]+)/(.+)$')
  if not scheme or not rest then
    return { intercept = false }
  end

  if scheme == 'ticket' then
    -- marvin://ticket/owner/repo/N or marvin://ticket/N (local ticket)
    local repo, number = rest:match('^([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/(%d+)$')
    if repo and number then
      return {
        intercept = true,
        argv = { 'marvin-show', '--ticket', number, '--repo', repo },
        cwd = cwd,
      }
    end
    number = rest:match('^(%d+)$')
    if number then
      return {
        intercept = true,
        argv = { 'marvin-show', '--ticket', number },
        cwd = cwd,
      }
    end
  elseif scheme == 'file' then
    -- marvin://file/path/to/file/line_number
    -- The path may contain slashes, so split from the right: last part is the line number
    local line = rest:match('/(%d+)$')
    local path = rest:sub(1, -(#tostring(line) + 2))  -- everything except /line
    if path and line then
      return {
        intercept = true,
        argv = { 'marvin-show', path, '--line', line },
        cwd = cwd,
      }
    end
  end

  return { intercept = false }
end

return M
