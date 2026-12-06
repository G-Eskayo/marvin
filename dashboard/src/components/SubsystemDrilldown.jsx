import { useEffect, useState } from 'react'
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts'

function formatTick(iso) {
  try {
    return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  } catch {
    return iso
  }
}

// Compare last K vs previous K values to judge trend direction (marvin#1241)
function windowDirection(points, k = 5, higherIsBetter = true) {
  if (points.length < 2 * k) return null

  const lastWindow = points.slice(-k)
  const prevWindow = points.slice(-2 * k, -k)

  const lastAvg = lastWindow.reduce((sum, v) => sum + v, 0) / lastWindow.length
  const prevAvg = prevWindow.reduce((sum, v) => sum + v, 0) / prevWindow.length

  // Small change tolerance: if change < 1%, call it stable
  let direction
  if (prevAvg > 0) {
    const relChange = Math.abs(lastAvg - prevAvg) / prevAvg
    if (relChange < 0.01) {
      direction = 'stable'
    } else {
      direction = (lastAvg > prevAvg) === higherIsBetter ? 'up' : 'down'
    }
  } else {
    // Can't compare percentages to 0; use absolute change
    if (Math.abs(lastAvg - prevAvg) < 0.001) {
      direction = 'stable'
    } else {
      direction = (lastAvg > prevAvg) === higherIsBetter ? 'up' : 'down'
    }
  }

  return { direction, lastAvg, prevAvg }
}

function CustomTooltip({ active, payload, label }) {
  if (active && payload && payload.length) {
    const data = payload[0].payload
    return (
      <div className="rounded border border-neutral-600 bg-neutral-800 p-2 text-xs text-neutral-100">
        <p>{formatTick(data.timestamp)}</p>
        <p className="font-semibold">{payload[0].value}</p>
        {data.machine && <p className="text-neutral-400">{data.machine}</p>}
      </div>
    )
  }
  return null
}

// One small chart per metric rather than one combined chart -- metrics on
// wildly different scales (e.g. a percentage next to a token count) would
// be unreadable stacked on shared axes, and "legible to a lay person" is
// this ticket's own explicit acceptance bar.
function MetricChart({ name, points, higherIsBetter }) {
  // Filter to points with actual values (exclude gaps)
  const validValues = points
    .filter((p) => typeof p.value === 'number' && !('gap' in p))
    .map((p) => p.value)

  // Compute windowed trend using last 5 vs previous 5
  let trendGood = false
  let trendDir = null
  if (validValues.length >= 10) {
    const trend = windowDirection(validValues, 5, higherIsBetter)
    if (trend) {
      trendDir = trend.direction
      trendGood = trend.direction === 'up' && higherIsBetter
      trendGood = trendGood || (trend.direction === 'down' && !higherIsBetter)
    }
  } else if (validValues.length >= 2) {
    // Fall back to first vs last if not enough points for windowing
    const trendUp = validValues[validValues.length - 1] > validValues[0]
    trendGood = higherIsBetter ? trendUp : !trendUp
    trendDir = trendUp ? 'up' : 'down'
  }

  // Prepare chart data: include gaps as visual breaks (no connecting line)
  const chartPoints = points.map((p, idx) => ({
    timestamp: p.timestamp,
    value: p.value,
    gap: 'gap' in p,
    machine: p.machine,
    _idx: idx
  }))

  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-4">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="font-mono text-sm text-neutral-200">{name}</h4>
        {validValues.length >= 2 && trendDir && (
          <span className={`text-xs ${trendGood ? 'text-green-400' : 'text-amber-400'}`}>
            {trendDir === 'up' ? '↑' : trendDir === 'down' ? '↓' : '→'} {higherIsBetter ? '(higher is better)' : '(lower is better)'}
          </span>
        )}
      </div>
      {validValues.length === 0 ? (
        <p className="font-mono text-sm text-neutral-500">No measured values yet</p>
      ) : validValues.length === 1 ? (
        <p className="font-mono text-2xl text-white">{validValues[0]}</p>
      ) : (
        <ResponsiveContainer width="100%" height={160}>
          <LineChart data={chartPoints}>
            <CartesianGrid strokeDasharray="3 3" stroke="#262626" />
            <XAxis dataKey="timestamp" tickFormatter={formatTick} stroke="#525252" fontSize={11} />
            <YAxis stroke="#525252" fontSize={11} width={40} />
            <Tooltip content={<CustomTooltip />} />
            <Line
              type="monotone"
              dataKey="value"
              stroke="#60a5fa"
              strokeWidth={2}
              dot={{ r: 3 }}
              isAnimationActive={false}
              connectNulls={false}
            />
          </LineChart>
        </ResponsiveContainer>
      )}
    </div>
  )
}

export default function SubsystemDrilldown({ subsystem, onBack }) {
  const [history, setHistory] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let cancelled = false
    window.api.metrics
      .history(subsystem)
      .then((result) => {
        if (!cancelled) setHistory(result)
      })
      .catch((err) => {
        if (!cancelled) setError(String(err))
      })
    return () => {
      cancelled = true
    }
  }, [subsystem])

  return (
    <div className="p-6">
      <button onClick={onBack} className="mb-4 text-sm text-neutral-400 hover:text-neutral-200">
        ← Back to all subsystems
      </button>
      <h2 className="mb-4 font-mono text-lg font-semibold text-white">{subsystem}</h2>

      {error && <p className="text-red-400">Failed to load history: {error}</p>}
      {!error && history === null && <p className="text-neutral-500">Loading…</p>}
      {!error && history !== null && history.length === 0 && (
        <p className="text-neutral-500">No snapshots recorded for this subsystem.</p>
      )}

      {history && history.length > 0 && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {Object.keys(history[history.length - 1].metrics)
            .sort()
            .map((metricName) => {
              const points = history
                .filter((snapshot) => metricName in snapshot.metrics)
                .map((snapshot) => {
                  const metric = snapshot.metrics[metricName]
                  const point = {
                    timestamp: snapshot.timestamp,
                    value: metric.value,
                    machine: snapshot.machine
                  }
                  if (metric.gap) {
                    point.gap = metric.gap
                  }
                  return point
                })
              const higherIsBetter = history[history.length - 1].metrics[metricName].higher_is_better
              return (
                <MetricChart key={metricName} name={metricName} points={points} higherIsBetter={higherIsBetter} />
              )
            })}
        </div>
      )}
    </div>
  )
}
