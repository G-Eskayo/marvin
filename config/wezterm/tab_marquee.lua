-- Tab titles that don't fit scroll across so they can be read in full (Gil, 2026-12-09). Pure: M.marquee(title,
-- width, now) is what the title reads at time `now` (seconds) in `width` columns. A title that fits never moves. A
-- longer one holds at its start for PAUSE seconds, then moves one character every STEP seconds, with GAP between the
-- end and the start again, and loops. Characters are whole UTF-8 code points and wide ones count as two columns, so
-- the text is never cut mid-character and never wider than `width`.
local wezterm = require 'wezterm'

local M = { STEP = 0.25, PAUSE = 2.0, GAP = '   ·   ' }

local function chars(s)
  local t = {}
  for _, c in utf8.codes(s) do t[#t + 1] = utf8.char(c) end
  return t
end

function M.period(title)
  return M.PAUSE + #chars(title .. M.GAP) * M.STEP
end

function M.marquee(title, width, now)
  if type(title) ~= 'string' or title == '' or not width or width <= 0 then return '' end
  if wezterm.column_width(title) <= width then return title end
  local loop = chars(title .. M.GAP)
  local n = #loop
  local t = (now or 0) % M.period(title)
  local offset = t < M.PAUSE and 0 or (math.floor((t - M.PAUSE) / M.STEP) + 1) % n
  local out, used, i = {}, 0, offset
  for _ = 1, n * 2 do
    local c = loop[i + 1]
    local w = wezterm.column_width(c)
    if used + w > width then break end
    out[#out + 1] = c
    used = used + w
    i = (i + 1) % n
  end
  return table.concat(out)
end

-- Seconds with milliseconds, from WezTerm's clock.
function M.now()
  local t = wezterm.time.now()
  return tonumber(t:format('%s')) + tonumber(t:format('%3f')) / 1000
end

return M
