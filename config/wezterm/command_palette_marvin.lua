-- MARVIN command palette actions (marvin#1076): open ticket session, show on dashboard, dispatch to Mini
-- Loaded via marvin.lua, guarded with pcall so a broken Lua file doesn't break WezTerm globally

local wezterm = require 'wezterm'
local PYTHON = os.getenv('HOME') .. '/.agents/venv/bin/python'
local MARVIN_PALETTE = os.getenv('HOME') .. '/.agents/lib/marvin_palette.py'

local function run_action_async(action, pane_id, window)
    -- Run action asynchronously to avoid freezing the GUI thread
    wezterm.run_child_process {
        args = { PYTHON, MARVIN_PALETTE, action, '--pane', tostring(pane_id) },
        stdout_capture = 'Temporary',
    }:and_then(function(success, stdout, stderr)
        local output = success and stdout or stderr
        local ok, result = pcall(wezterm.json_parse, output)
        if ok and type(result) == 'table' then
            local msg = result.message or (result.ok and 'done' or 'failed')
            if window then
                window:toast_notification('MARVIN', msg, nil, 4000)
            end
        else
            if window then
                window:toast_notification('MARVIN', 'Error: ' .. tostring(output), nil, 4000)
            end
        end
    end)
end

local function run_dispatch_action_async(pane_id, window, pane)
    -- Prompt for command text
    pane:send_text('', false) -- ensure pane is ready
    wezterm.time.call_after(0, function()
        window:perform_action(
            wezterm.action.PromptInputLine {
                description = 'Command to dispatch to Mac Mini:',
                action = wezterm.action_callback(function(inner_window, inner_pane, line)
                    if not line or line == '' then
                        return
                    end
                    -- Dispatch the command asynchronously
                    local tmp = os.tmpname()
                    local f = io.open(tmp, 'w')
                    f:write(wezterm.json_encode({ command = line }))
                    f:close()

                    wezterm.run_child_process {
                        args = { 'bash', '-c', string.format('%s %s dispatch --pane %d < %s', PYTHON, MARVIN_PALETTE, pane_id, tmp) },
                        stdout_capture = 'Temporary',
                    }:and_then(function(success, stdout, stderr)
                        os.remove(tmp)
                        local output = success and stdout or stderr
                        local ok, result = pcall(wezterm.json_parse, output)
                        if ok and type(result) == 'table' then
                            local msg = result.message or (result.ok and 'dispatched' or 'failed')
                            if inner_window then
                                inner_window:toast_notification('MARVIN', msg, nil, 4000)
                            end
                        else
                            if inner_window then
                                inner_window:toast_notification('MARVIN', 'Error: ' .. tostring(output), nil, 4000)
                            end
                        end
                    end)
                end),
            },
            inner_pane
        )
    end)
end

wezterm.on('augment-command-palette', function(window, pane)
    if not window then
        return {}
    end
    local pane_id = pane:pane_id()

    return {
        {
            brief = 'MARVIN: Open this ticket\'s session',
            icon = 'md_folder_open',
            action = wezterm.action_callback(function(cb_window, cb_pane)
                run_action_async('open', pane_id, cb_window)
            end),
        },
        {
            brief = 'MARVIN: Show this ticket in the dashboard',
            icon = 'md_eye',
            action = wezterm.action_callback(function(cb_window, cb_pane)
                run_action_async('show', pane_id, cb_window)
            end),
        },
        {
            brief = 'MARVIN: Hand off this chat',
            icon = 'md_transfer_up',
            action = wezterm.action_callback(function(cb_window, cb_pane)
                run_action_async('handoff', pane_id, cb_window)
            end),
        },
        {
            brief = 'MARVIN: Send a command to the Mac Mini',
            icon = 'md_send',
            action = wezterm.action_callback(function(cb_window, cb_pane)
                run_dispatch_action_async(pane_id, cb_window, cb_pane)
            end),
        },
    }
end)
