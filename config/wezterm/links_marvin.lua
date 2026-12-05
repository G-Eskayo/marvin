-- WezTerm hyperlink rules for MARVIN (marvin#XXXX): turn terminal text patterns into marvin-show commands.
-- Live in ~/.agents, so every Mac gets the same rules. Loaded from wezterm.lua by marvin.lua.
--
-- Separates pure resolve() functions (command construction, URI parsing, regex matching) from the thin
-- wezterm.on('open-uri') glue, so command construction can be exercised without a live WezTerm GUI where possible.
-- Pattern: regex tables + URI-prefix parsing + command building kept separate from wezterm integration.

local wezterm = require 'wezterm'

local M = {}

-- Shell quoting: wrap in single quotes, escape embedded single quotes as '\''
local function shell_quote(s)
  if not s or s == '' then return "''" end
  if not s:match("[%s'\"`$]") then return s end
  return "'" .. s:gsub("'", "'\\''") .. "'"
end

-- URI parsing: split "scheme://[authority]/path?query#fragment" into components
local function parse_uri(uri)
  local scheme, rest = uri:match('^([a-z][a-z0-9+.-]*):(.*)$')
  if not scheme then return nil end
  local authority, path_etc = rest:match('^//([^/?#]*)(.*)$')
  if not authority then path_etc = rest end
  local path, query_frag = path_etc:match('^([^?#]*)(.*)$')
  local query, fragment = query_frag:match('^%?([^#]*)#?(.*)$') or ('', '')
  return { scheme = scheme, authority = authority, path = path, query = query, fragment = fragment }
end

-- Check if a URI matches a pattern and extract components for a marvin-show call
function M.resolve(uri)
  if not uri or uri == '' then return nil end

  -- marvin-show:// URIs: direct commands from scripts or other clients
  local parsed = parse_uri(uri)
  if parsed and parsed.scheme == 'marvin-show' then
    -- marvin-show://file?path=...&line=...&project=...&label=...
    local params = {}
    for key, val in parsed.query:gmatch('([^=&]+)=([^&]*)') do
      params[key] = val:gsub('+', ' '):gsub('%%(%x%x)', function(hex) return string.char(tonumber(hex, 16)) end)
    end
    if params.path then
      local args = { 'marvin-show', params.path }
      if params.line then table.insert(args, '--line'); table.insert(args, params.line) end
      if params.project then table.insert(args, '--project'); table.insert(args, params.project) end
      if params.label then table.insert(args, '--label'); table.insert(args, params.label) end
      return args
    end
  end

  -- GitHub URLs: https://github.com/owner/repo/blob/ref/path#L123
  local gh_blob = uri:match('^https://github%.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/blob/([^#?]+)(/.*)?#?L(%d+)?')
  if gh_blob then
    local repo, ref, path_part, line_num = uri:match('^https://github%.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/blob/([^#?/]+)(/[^#?]*)#?L(%d+)?')
    if repo and ref and path_part then
      local args = { 'marvin-show', uri }
      if line_num then table.insert(args, '--line'); table.insert(args, line_num) end
      return args
    end
  end

  -- GitHub ticket links: https://github.com/owner/repo/issues/123 or /pull/123
  local gh_ticket = uri:match('^https://github%.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/(issues|pull)/(%d+)')
  if gh_ticket then
    local repo, _type, number = uri:match('^https://github%.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/(issues|pull)/(%d+)')
    if repo and number then
      return { 'marvin-show', repo .. '#' .. number }
    end
  end

  -- Terminal line references: path.ext:123 or /absolute/path:456
  local path_line = uri:match('^(/.+):(%d+)$') or uri:match('^([.][/].+):(%d+)$')
  if path_line then
    local path, line_num = uri:match('^(.+):(%d+)$')
    if path and line_num then
      return { 'marvin-show', path, '--line', line_num }
    end
  end

  -- Ticket shorthand in text: #123 or owner/repo#123 (detected by pattern matching, not URI scheme)
  -- Caller should extract these from text and call resolve() on them separately if needed
  local ticket_short = uri:match('^([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)?#(%d+)$')
  if ticket_short then
    return { 'marvin-show', uri }
  end

  return nil
end

-- WezTerm hyperlink rule: each rule is { regex=pattern, format=uri_format }
-- Applied in order; first match wins unless format is nil (then continue to next rule)
function M.hyperlink_rules()
  return {
    -- GitHub blob links with line anchors: https://github.com/owner/repo/blob/ref/path#L123
    { regex = 'https://github\\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/blob/[^\\s]+#L\\d+', format = '$0' },
    -- GitHub issue/PR links: https://github.com/owner/repo/issues/123
    { regex = 'https://github\\.com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+/(issues|pull)/\\d+', format = '$0' },
    -- File paths with line numbers: /path/to/file.ext:123
    { regex = '/[a-zA-Z0-9_/.:-]+\\.[a-zA-Z0-9]+:\\d+', format = '$0' },
    -- Relative file paths with line numbers: ./path/file.ext:123
    { regex = '\\./[a-zA-Z0-9_/.:-]+\\.[a-zA-Z0-9]+:\\d+', format = '$0' },
  }
end

-- Quick select patterns: text sequences that can be clicked to invoke a marvin-show command
-- These are for line references and ticket shorthand detected during text selection
function M.quick_select_patterns()
  return {
    -- Ticket shorthand with explicit repo (always linkable, no digit ambiguity): owner/repo#123
    { regex = '[A-Za-z0-9-]+/[A-Za-z0-9_.-]+#\\d+', action = function(url, _)
      local cmd = M.resolve(url)
      if cmd then return { wezterm.action.SpawnCommandInNewTab({ args = cmd }) } end
    end },
    -- Bare ticket shorthand: #N where N is 1-2 digits, 4-5 digits, or 7+ digits (avoiding 3 and 6 which match hex colors #RGB and #RRGGBB)
    { regex = '#(?:[0-9]{1,2}|[0-9]{4,5}|[0-9]{7,})\\b', action = function(url, _)
      local cmd = M.resolve(url)
      if cmd then return { wezterm.action.SpawnCommandInNewTab({ args = cmd }) } end
    end },
  }
end

return M
