import { useEffect, useState } from 'react'
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts'
import { windowDirection, isGapPoint } from '../lib/metric_trend.js'

function formatTick(iso) {
  try {
    return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })
  } catch {
    return iso
  }
}

function CustomTooltip({ active, payload, label }) {
  if (active && payload && payload.length) {
    const data = payload[0].payload
    return (
      <div className="rounded border border-neutral-600 bg-neutral-800 p-2 text-xs text-neutral-100">
        <p>{formatTick(data.timestamp)}</p>
        {data.gap ? (
          <p className="font-semibold text-neutral-400">not measured</p>
        ) : (
          <>
            <p className="font-semibold">{payload[0].value}</p>
            {data.machine && <p className="text-neutral-400">{data.machine}</p>}
          </>
        )}
      </div>
    )
  }
  return null
}

function transformPointsForChart(points) {
  return points.map((p) => ({
    ...p,
    displayValue: isGapPoint(p.value) ? null : p.value
  }))
}

export function MetricChart({ name, points, higherIsBetter }) {
  const displayPoints = transformPointsForChart(points)
  const validValues = displayPoints.filter((p) => !isGapPoint(p.value)).map((p) => p.value)

  let direction = 'stable'
  if (validValues.length >= 2) {
    direction = windowDirection(validValues, 5, higherIsBetter)
  }

  const trendGood = direction !== 'stable' && (higherIsBetter ? direction === 'up' : direction === 'down')

  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-4">
      <div className="mb-2 flex items-center justify-between">
        <h4 className="font-mono text-sm text-neutral-200">{name}</h4>
        {validValues.length >= 2 && direction !== 'stable' && (
          <span className={`text-xs ${trendGood ? 'text-green-400' : 'text-amber-400'}`}>
            {direction === 'up' ? '↑' : '↓'} {higherIsBetter ? '(higher is better)' : '(lower is better)'}
          </span>
        )}
      </div>
      {displayPoints.length === 1 ? (
        <p className="font-mono text-2xl text-white">{displayPoints[0].gap ? 'not measured' : displayPoints[0].value}</p>
      ) : (
        <ResponsiveContainer width="100%" height={160}>
          <LineChart data={displayPoints}>
            <CartesianGrid strokeDasharray="3 3" stroke="#262626" />
            <XAxis dataKey="timestamp" tickFormatter={formatTick} stroke="#525252" fontSize={11} />
            <YAxis stroke="#525252" fontSize={11} width={40} />
            <Tooltip content={<CustomTooltip />} />
            <Line
              type="monotone"
              dataKey="displayValue"
              stroke="#60a5fa"
              strokeWidth={2}
              dot={{ r: 3 }}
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
                  return {
                    timestamp: snapshot.timestamp,
                    value: metric.value,
                    gap: metric.value === null,
                    machine: snapshot.machine
                  }
                })
              const newestWithMetric = [...history].reverse().find((s) => metricName in s.metrics)
              const higherIsBetter = newestWithMetric?.metrics[metricName]?.higher_is_better ?? true
              return (
                <MetricChart key={metricName} name={metricName} points={points} higherIsBetter={higherIsBetter} />
              )
            })}
        </div>
      )}
    </div>
  )
}
