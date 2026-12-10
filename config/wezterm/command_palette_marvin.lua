-- MARVIN command palette actions (marvin#1076): open ticket session, show on dashboard, hand off, dispatch to the Mini.
-- Loaded via marvin.lua, guarded with pcall so a broken Lua file doesn't break WezTerm globally.
-- wezterm.run_child_process is synchronous: it takes a plain argv and returns (success, stdout, stderr). The Python
-- side prints one JSON line on stdout whether it succeeds or not, so the reason is read from stdout every time.

local wezterm = require 'wezterm'
local HOME = os.getenv('HOME') or ''
local PYTHON = HOME .. '/.agents/venv/bin/python'
local MARVIN_PALETTE = HOME .. '/.agents/lib/marvin_palette.py'

local M = {}

-- The toast text for one finished run: the JSON message from stdout, else whatever explains the failure.
function M.message(success, stdout, stderr)
  local ok, result = pcall(wezterm.json_parse, stdout or '')
  if ok and type(result) == 'table' then
    return result.message or (result.ok and 'done' or 'failed')
  end
  local why = (stderr and stderr ~= '' and stderr) or (stdout and stdout ~= '' and stdout) or 'no output'
  return 'Error: ' .. tostring(why):sub(1, 200)
end

-- Runs marvin_palette.py with these arguments and returns the toast text. `spawn` is run_child_process (a seam for tests).
function M.run(args, spawn)
  spawn = spawn or wezterm.run_child_process
  local argv = { PYTHON, MARVIN_PALETTE }
  for _, a in ipairs(args) do table.insert(argv, a) end
  local ok, success, stdout, stderr = pcall(spawn, argv)
  if not ok then return 'Error: ' .. tostring(success) end
  return M.message(success, stdout, stderr)
end

local function toast(window, msg)
  if window then window:toast_notification('MARVIN', msg, nil, 4000) end
end

local function action(name)
  return wezterm.action_callback(function(window, pane)
    toast(window, M.run({ name, '--pane', tostring(pane:pane_id()) }))
  end)
end

local function dispatch_action()
  return wezterm.action_callback(function(window, pane)
    local pane_id = tostring(pane:pane_id())
    window:perform_action(wezterm.action.PromptInputLine {
      description = 'Command to send to the Mac Mini:',
      action = wezterm.action_callback(function(inner_window, _, line)
        if not line or line == '' then return end
        toast(inner_window, M.run({ 'dispatch', '--pane', pane_id, '--command', line }))
      end),
    }, pane)
  end)
end

-- Built once, not per palette open, so handlers don't pile up.
local ENTRIES = {
  { brief = "MARVIN: Open this ticket's session", icon = 'md_folder_open', action = action('open') },
  { brief = 'MARVIN: Show this ticket in the dashboard', icon = 'md_eye', action = action('show') },
  { brief = 'MARVIN: Hand off this chat', icon = 'md_transfer_up', action = action('handoff') },
  { brief = 'MARVIN: Send a command to the Mac Mini', icon = 'md_send', action = dispatch_action() },
}

function M.entries() return ENTRIES end

wezterm.on('augment-command-palette', function(window, pane)
  return ENTRIES
end)

return M
