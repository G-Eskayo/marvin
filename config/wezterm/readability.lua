-- WezTerm readability controls: glass/solid toggle and crisp font sizes (#1073, PRD #1058).
-- Provides key bindings for window opacity and size steps that land on the pixel grid.
-- Uses per-window overrides, so many windows can be in different states without interference.
-- Reuses marvin.lua's M.colors(t, alpha) so opacity and tab-bar translucency always stay in sync.

local wezterm = require 'wezterm'

local M = {}

-- Font pixel grid: 40 font units = 1 pixel, 1000 units/em. Matches design/fonts/src/build.py.
local P = 40
local UPM = 1000

-- Returns a list of all crisp font sizes (points) where pixel boundaries align on this screen.
-- At scale 2 (Retina): 12.5pt, 25pt, 37.5pt, ... (steps of UPM / (scale * P) = 12.5).
-- At scale 1 (non-Retina): 25pt, 50pt, 75pt, ... (steps of UPM / (scale * P) = 25).
-- Bounds: lo (minimum, points), hi (maximum, points). Returns {} if lo > hi or if scale <= 0.
function M.crisp_sizes(scale, lo, hi)
  scale = (scale and scale > 0) and scale or 2  -- default to Retina if bad input
  lo = lo or 8
  hi = hi or 100
  if lo > hi then return {} end

  local step_pt = UPM / (scale * P)  -- UPM / (scale * P) = crisp size step in points
  local sizes = {}
  local n = math.floor(lo / step_pt)
  local current = step_pt * n
  while current <= hi and #sizes < 1000 do  -- safety bound
    if current >= lo then
      table.insert(sizes, current)
    end
    n = n + 1
    current = step_pt * n
  end
  return sizes
end

-- Steps from a current font size to the next crisp size in the given direction.
-- If current is already on-grid, returns the next size in direction.
-- If current is off-grid, snaps to the nearest crisp size in that direction first.
-- Direction: > 0 for up, < 0 for down.
-- Clamps to [lo, hi] and is idempotent at boundaries.
function M.step(current, scale, dir, lo, hi)
  scale = (scale and scale > 0) and scale or 2
  lo = lo or 8
  hi = hi or 100
  if lo > hi then return current end

  local sizes = M.crisp_sizes(scale, lo, hi)
  if #sizes == 0 then return current end

  -- Find the best grid size to use as a starting point
  local best_index = 1
  local best_dist = math.huge

  for i, s in ipairs(sizes) do
    if math.abs(s - current) < best_dist then
      best_dist = math.abs(s - current)
      best_index = i
    end
  end

  -- If we're off-grid, snap to nearest in the requested direction first
  if best_dist > 0.01 then  -- off-grid
    if dir > 0 then
      -- stepping up: use the first size >= current, or clamp to max if above all
      best_index = #sizes
      for i, s in ipairs(sizes) do
        if s >= current - 0.01 then
          best_index = i
          break
        end
      end
    else
      -- stepping down: use the last size <= current, or clamp to min if below all
      best_index = 1
      for i, s in ipairs(sizes) do
        if s <= current + 0.01 then
          best_index = i
        else
          break
        end
      end
    end
  else
    -- on-grid: move in the requested direction
    if dir > 0 then
      if best_index < #sizes then best_index = best_index + 1 end
    elseif dir < 0 then
      if best_index > 1 then best_index = best_index - 1 end
    end
  end

  return sizes[best_index]
end

-- Checks if the window is in solid (opaque) state.
-- True only if window_background_opacity is exactly 1.0.
function M.is_solid(overrides)
  overrides = overrides or {}
  local opacity = overrides.window_background_opacity
  if opacity == nil then return false end
  return opacity == 1.0
end

-- Toggles between glass and solid, updating overrides in-place and returning them.
-- If solid, switch to glass (opacity from t.glass_focused, translucent tab bar).
-- If glass, switch to solid (opacity 1.0, solid tab bar).
-- Takes the palette table t (from marvin.lua's read_palette()) and marvin.colors() function.
function M.toggle(overrides, t, colors_fn)
  overrides = overrides or {}
  t = t or {}

  local was_solid = M.is_solid(overrides)
  local new_alpha

  if was_solid then
    -- Solid -> Glass: restore from palette, default to 0.6 if not available
    new_alpha = t.glass_focused or 0.6
  else
    -- Glass -> Solid
    new_alpha = 1.0
  end

  overrides.window_background_opacity = new_alpha

  if colors_fn then
    local colors = colors_fn(t, new_alpha)
    if colors then
      overrides.colors = colors
    end
  end

  return overrides
end

-- Steps the font size for a window, updating overrides in-place and returning them.
-- Direction: 1 for up, -1 for down.
-- DPI is read from the window's current dimensions.
-- On macOS, WezTerm reports DPI as 72*backing_scale; scale = dpi / 72.
function M.size_step(overrides, window, dir, lo, hi)
  overrides = overrides or {}
  local dims = window:get_dimensions()

  -- Derive scale from DPI. WezTerm reports DPI as 72*backing_scale on macOS.
  -- scale = dpi / 72 gives us the backing_scale (1 for non-Retina, 2 for Retina).
  local scale = 2  -- default to Retina
  if dims and dims.dpi and dims.dpi > 0 then
    scale = dims.dpi / 72
  end

  local current = overrides.font_size or 25.0
  overrides.font_size = M.step(current, scale, dir, lo, hi)
  return overrides
end

-- Returns the 3 command-palette entries (toggle, size-up, size-down).
-- Each entry's action is the same callback object used by key bindings,
-- so palette and keys can never drift apart.
function M.palette_entries(action_toggle, action_size_up, action_size_down)
  return {
    {
      brief = 'Toggle glass/solid',
      action = action_toggle,
    },
    {
      brief = 'Increase font size (crisp)',
      action = action_size_up,
    },
    {
      brief = 'Decrease font size (crisp)',
      action = action_size_down,
    },
  }
end

-- The key and palette callbacks, built once. apply binds exactly these, and tests drive exactly these, so a test
-- can never pass on a copy of the code while the shipped closure is broken. bounds = { lo, hi } in points (optional).
-- Each callback reads the window's overrides, changes only its own fields, and writes them back.
function M.callbacks(t, bounds)
  t = t or {}
  bounds = bounds or {}
  local function marvin() return require 'marvin' end
  local function toggle(window, pane)
    if not window then return end
    local overrides = window:get_config_overrides() or {}
    local m = marvin()
    M.toggle(overrides, t, m.colors)
    if m.frame then overrides.window_frame = m.frame(t, overrides.window_background_opacity) end  -- one piece of glass (#1070)
    window:set_config_overrides(overrides)
  end
  local function size(dir)
    return function(window, pane)
      if not window then return end
      local overrides = window:get_config_overrides() or {}
      M.size_step(overrides, window, dir, bounds.lo, bounds.hi)
      window:set_config_overrides(overrides)
    end
  end
  return { toggle = toggle, size_up = size(1), size_down = size(-1) }
end

-- Applies readability controls to the config: adds key bindings and palette handler.
-- Requires decisions to be provided to know which keys to use.
function M.apply(config, t, decisions)
  decisions = decisions or {}
  t = t or {}

  local wezterm = require 'wezterm'
  local cb = M.callbacks(t)
  local do_toggle, do_size_up, do_size_down = cb.toggle, cb.size_up, cb.size_down

  -- Create actions once (not inside augment-command-palette) to avoid unbounded handler pileup
  local action_toggle = wezterm.action_callback(do_toggle)
  local action_size_up = wezterm.action_callback(do_size_up)
  local action_size_down = wezterm.action_callback(do_size_down)

  -- Add key bindings (append, don't replace)
  config.keys = config.keys or {}

  -- Add based on size-keys decision:
  -- A: Replace defaults (CMD+= and CMD+-)
  -- B: New dedicated keys (CMD+SHIFT+= and CMD+SHIFT+-)
  local size_key_mod_a = 'CMD'
  local size_key_mod_b = 'CMD|SHIFT'

  if decisions.size_keys == 'A' or not decisions.size_keys then
    -- Replace: use CMD+= and CMD+-
    table.insert(config.keys, { key = '=', mods = size_key_mod_a, action = action_size_up })
    table.insert(config.keys, { key = '-', mods = size_key_mod_a, action = action_size_down })
  else
    -- New dedicated keys: use CMD+SHIFT+= and CMD+SHIFT+-
    table.insert(config.keys, { key = '=', mods = size_key_mod_b, action = action_size_up })
    table.insert(config.keys, { key = '-', mods = size_key_mod_b, action = action_size_down })
  end

  -- Add toggle key based on decision:
  -- A: CMD+SHIFT+G (Glass)
  -- B: CMD+SHIFT+O (Opacity)
  -- C: CMD+SHIFT+<custom>
  local toggle_key = 'g'
  if decisions.toggle_key == 'B' then
    toggle_key = 'o'
  elseif decisions.toggle_key == 'C' then
    toggle_key = decisions.toggle_key_custom or 'g'
  end

  table.insert(config.keys, { key = toggle_key, mods = 'CMD|SHIFT', action = action_toggle })

  -- Register augment-command-palette handler
  local function augment_palette(window, pane)
    return M.palette_entries(action_toggle, action_size_up, action_size_down)
  end

  wezterm.on('augment-command-palette', augment_palette)

  return config
end

return M
