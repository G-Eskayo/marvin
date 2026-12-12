-- Command palette augmentation for the MARVIN dashboard — route show/open/handoff/dispatch requests (marvin#1076).
--
-- Adds four entries to the WezTerm command palette:
--   - Open: open the ticket in this chat in a new session
--   - Show: display the ticket in the dashboard
--   - Mini Dispatch: send a command to the desktop Mac
--   - Hand off: send /handoff to this chat
--
-- Each action calls lib/marvin_palette.py and displays the result via toast_notification.

local M = {}

function M.message(success, stdout, stderr)
	-- Parse JSON from stdout/stderr and return a result dict.
	if not success and stderr ~= "" then
		stdout = stderr
	end
	local wezterm = require('wezterm')
	local ok, result = pcall(function()
		return wezterm.json_parse(stdout)
	end)
	if ok then
		return result
	end
	-- Fallback to raw text
	return { ok = not success, message = stdout or stderr or "unknown error" }
end

function M.run(args, spawn)
	-- Execute a marvin_palette action via lib/marvin_palette.py.
	spawn = spawn or require('wezterm').run_child_process
	local agents_dir = os.getenv('HOME') .. '/.agents'
	local palette_py = agents_dir .. '/lib/marvin_palette.py'
	local cmd = { agents_dir .. '/venv/bin/python', palette_py }
	for i, arg in ipairs(args or {}) do
		table.insert(cmd, arg)
	end
	local result = spawn(cmd)
	if type(result) ~= 'table' then
		result = { exitcode = -1, stdout = '', stderr = tostring(result) }
	end
	return M.message(result.exitcode == 0, result.stdout or '', result.stderr or '')
end

-- Four command palette entries: open, show, dispatch, handoff.
M.ENTRIES = {
	{
		label = 'Open: Show the ticket in a new session',
		id = 'marvin-palette-open',
		action = function(window, pane)
			local pane_id = pane:pane_id()
			local result = M.run({ 'open', '--pane', tostring(pane_id) })
			window:toast_notification('MARVIN', result.message or result.reason or 'done', nil, 4000)
		end,
	},
	{
		label = 'Show: Display the ticket in MARVIN',
		id = 'marvin-palette-show',
		action = function(window, pane)
			local pane_id = pane:pane_id()
			local result = M.run({ 'show', '--pane', tostring(pane_id) })
			window:toast_notification('MARVIN', result.message or result.reason or 'shown', nil, 4000)
		end,
	},
	{
		label = 'Mini Dispatch: Send a command to the desktop Mac',
		id = 'marvin-palette-dispatch',
		action = function(window, pane)
			local pane_id = pane:pane_id()
			local wezterm = require('wezterm')
			wezterm.action.PromptInputLine {
				description = 'Command: ',
				action = wezterm.action_callback(function(window, pane, line)
					if not line then return end
					local result = M.run({ 'dispatch', '--pane', tostring(pane_id), '--command=' .. line })
					window:toast_notification('MARVIN', result.message or result.reason or 'dispatched', nil, 4000)
				end),
			}
		end,
	},
	{
		label = 'Hand off: Send /handoff to this chat',
		id = 'marvin-palette-handoff',
		action = function(window, pane)
			local pane_id = pane:pane_id()
			local result = M.run({ 'handoff', '--pane', tostring(pane_id) })
			window:toast_notification('MARVIN', result.message or result.reason or 'handoff sent', nil, 4000)
		end,
	},
}

-- Register the entries with WezTerm's command palette event handler.
-- WezTerm concatenates results from every registered handler for 'augment-command-palette'.
local wezterm = require('wezterm')
wezterm.on('augment-command-palette', function(window, pane)
	return M.ENTRIES
end)

return M
