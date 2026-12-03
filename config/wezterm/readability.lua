-- WezTerm readability controls: glass/solid toggle and crisp font sizes (marvin#1073).
-- Pure functions for toggling window opacity and stepping through crisp font sizes on a pixel grid.
-- Loaded from marvin.lua by a guarded pcall (same defensive pattern as helper_tabs_marvin).

local wezterm = require 'wezterm'

local M = {}

-- Font pixel-grid constants, matching design/fonts/src/build.py:
-- P = 40 (font units per pixel), upm = 1000 (units per em, FontBuilder arg).
-- Derivation: crisp size = 25pt at scale=2 (Retina) puts each font pixel on exactly 2 screen pixels.
-- General rule: size_pt * backing_scale must be a multiple of (P / upm) = 0.04, so multiples of 25pt.
local P = 40
local UPM = 1000

-- DECISIONS: placeholder bindings. Once toggle-key and size-keys decisions are answered, update these.
-- A: CMD+SHIFT+G (G for glass), B: CMD+SHIFT+O (O for opacity), C: custom
local TOGGLE_KEY = 'CMD+SHIFT+G'
-- A: Replace defaults (CMD+=/CMD+-), B: New dedicated keys (e.g. CMD+SHIFT+=/CMD+SHIFT+-)
local SIZE_UP_KEY = 'CMD+SHIFT+='
local SIZE_DOWN_KEY = 'CMD+SHIFT+-'

-- Shared palette reference for action handlers
local _palette = nil

-- crisp_sizes(scale, lo, hi): list of crisp font sizes for the given DPI scale,
-- bounded by lo and hi (inclusive). Returns empty list if bounds are invalid.
-- At scale=2 (Retina), steps by 12.5pt; at scale=1 (non-Retina), steps by 25pt.
function M.crisp_sizes(scale, lo, hi)
  if not scale or scale <= 0 then scale = 2 end
  if lo > hi then return {} end

  -- Step size = (P / UPM) * 25 = 0.04 * 25 = 1 point, scaled by backing_scale:
  -- at scale=2: 1 * 2 / 2 = 1pt? No: we want steps that land on grid.
  -- At scale=2, steps should be 12.5pt (so 12.5*2=25pt at the backing buffer).
  -- At scale=1, steps should be 25pt.
  local step = 25 / scale

  local sizes = {}
  local current = math.ceil(lo / step) * step
  while current <= hi do
    table.insert(sizes, current)
    current = current + step
  end
  return sizes
end

-- step(current, scale, dir, lo, hi): next crisp size in direction dir (1 for up, -1 for down).
-- If current is not on the grid, snaps to the nearest crisp size in the requested direction.
-- Clamps at boundaries (no overshoot).
function M.step(current, scale, dir, lo, hi)
  if not scale or scale <= 0 then scale = 2 end

  local sizes = M.crisp_sizes(scale, lo, hi)
  if #sizes == 0 then return current end

  -- Find the next size or snap to nearest in the requested direction.
  for i, s in ipairs(sizes) do
    if dir > 0 then
      if s > current then return s end
    else
      if s >= current then
        if i > 1 then return sizes[i - 1] else return sizes[i] end
      end
    end
  end

  -- Out of range: clamp to boundary.
  return dir > 0 and sizes[#sizes] or sizes[1]
end

-- is_solid(overrides): true if the override table specifies solid (opacity == 1.0), false otherwise.
-- glass values are always < 1.0 per the palette; solid is always 1.0, never any other value.
function M.is_solid(overrides)
  if not overrides then return false end
  local opacity = overrides.window_background_opacity
  if opacity == nil then return false end
  return opacity == 1.0
end

-- toggle_override(overrides, palette): new override table with glass/solid toggled.
-- If solid, switches to the palette's focused glass level (or 0.6 if palette is nil).
-- If glass, switches to solid (1.0).
function M.toggle_override(overrides, palette)
  local new = {}
  if overrides then
    for k, v in pairs(overrides) do
      new[k] = v
    end
  end

  if M.is_solid(overrides) then
    local glass = (palette and palette.glass_focused) or 0.6
    new.window_background_opacity = glass
  else
    new.window_background_opacity = 1.0
  end
  return new
end

-- Action handlers used by both key bindings and palette entries
function M._toggle_action(window)
  local overrides = window:get_config_overrides() or {}
  local new = M.toggle_override(overrides, _palette)
  window:set_config_overrides(new)
end

function M._size_up_action(window)
  local current = window:effective_config().font_size or 25
  local scale = window:effective_config().dpi_by_screen and 2 or 1
  local next_size = M.step(current, scale, 1, 10, 200)
  window:set_config_overrides({ font_size = next_size })
end

function M._size_down_action(window)
  local current = window:effective_config().font_size or 25
  local scale = window:effective_config().dpi_by_screen and 2 or 1
  local next_size = M.step(current, scale, -1, 10, 200)
  window:set_config_overrides({ font_size = next_size })
end

-- palette_entries(): 3 command-palette entries (toggle, size up, size down).
-- Each entry has a brief label and an action callback (same actions used by key bindings).
function M.palette_entries()
  return {
    { brief = 'Toggle glass/solid (window opacity)', action = M._toggle_action },
    { brief = 'Increase font size (crisp)', action = M._size_up_action },
    { brief = 'Decrease font size (crisp)', action = M._size_down_action },
  }
end

-- M.apply(config, palette): Wire readability controls into WezTerm config.
-- Appends key bindings (without clearing existing ones) and registers palette hook.
-- Stores the palette reference for use by action handlers.
function M.apply(config, palette)
  _palette = palette

  if not config.keys then config.keys = {} end

  -- Helper: parse 'CMD+SHIFT+G' into { key='G', mods='CMD|SHIFT' }
  local function parse_key_binding(binding_str)
    local parts = {}
    for part in string.gmatch(binding_str, '[^+]+') do
      table.insert(parts, part)
    end
    local key = table.remove(parts)
    local mods = table.concat(parts, '|')
    return { key = key, mods = mods }
  end

  -- Append key bindings (don't clear pre-existing ones).
  local toggle_binding = parse_key_binding(TOGGLE_KEY)
  table.insert(config.keys, { key = toggle_binding.key, mods = toggle_binding.mods, action = wezterm.action_callback(M._toggle_action) })
  table.insert(config.keys, { key = '=', mods = 'CMD|SHIFT', action = wezterm.action_callback(M._size_up_action) })
  table.insert(config.keys, { key = '-', mods = 'CMD|SHIFT', action = wezterm.action_callback(M._size_down_action) })

  -- Register augment-command-palette event to inject readability entries.
  wezterm.on('augment-command-palette', function(window, pane)
    return M.palette_entries()
  end)

  return config
end

return M
