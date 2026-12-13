import { useEffect, useState } from 'react'
import { LineChart, Line, XAxis, YAxis, Tooltip, Legend, ResponsiveContainer } from 'recharts'

const PART_TIERS = {
  disposable: { color: '#10b981', label: '♻️ Disposable' },
  costly: { color: '#f59e0b', label: '⏱️ Costly' },
  irreplaceable: { color: '#ef4444', label: '💎 Irreplaceable' }
}

const PART_COLORS = {
  venv: '#10b981',
  node_modules: '#10b981',
  graphify_out: '#f59e0b',
  transcripts: '#ef4444',
  chroma: '#f59e0b',
  logs: '#10b981',
  sync_repo: '#10b981',
  worktrees_clones: '#f59e0b',
  worktrees_pipeline: '#f59e0b',
  models_borrowed: '#f59e0b',
}

function formatBytes(kb) {
  if (kb < 1024) return `${kb} KB`
  if (kb < 1024 * 1024) return `${(kb / 1024).toFixed(1)} MB`
  return `${(kb / 1024 / 1024).toFixed(1)} GB`
}

export function MarvinSizeView({ totals, trend, folders, attribution, borrowed }) {
  const [selectedPart, setSelectedPart] = useState(null)
  const [selectedDate, setSelectedDate] = useState(null)

  if (!totals) return <p className="text-neutral-500">No MARVIN size data</p>

  // Exclude borrowed models from main total (they're tracked separately)
  const parts = Object.entries(totals || {})
    .filter(([key]) => key !== 'models_borrowed')
    .sort((a, b) => b[1] - a[1])
  const totalKb = parts.reduce((sum, [_, kb]) => sum + (typeof kb === 'number' ? kb : 0), 0)

  return (
    <div className="p-6 space-y-6">
      <div>
        <h3 className="font-mono text-sm font-semibold text-white mb-4">Total MARVIN usage</h3>
        <p className="text-2xl font-mono text-white">{formatBytes(totalKb)}</p>
      </div>

      {trend && trend.length > 0 && (
        <div className="rounded border border-neutral-800 bg-neutral-900 p-4">
          <h4 className="font-mono text-sm font-semibold text-white mb-4">30-day trend</h4>
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={trend}>
              <XAxis
                dataKey="date"
                stroke="#525252"
                fontSize={11}
                tick={{ fontSize: 11 }}
                tickFormatter={(date) => new Date(date).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })}
              />
              <YAxis stroke="#525252" fontSize={11} tickFormatter={v => `${(v / 1024 / 1024).toFixed(0)}GB`} />
              <Tooltip
                formatter={v => formatBytes(v)}
                contentStyle={{ backgroundColor: '#1a1a1a', border: '1px solid #404040' }}
                labelStyle={{ color: '#e5e7eb' }}
              />
              {Object.keys(PART_COLORS).map(part => (
                <Line
                  key={part}
                  type="monotone"
                  dataKey={`parts.${part}`}
                  stroke={PART_COLORS[part]}
                  connectNulls
                  dot={false}
                  strokeWidth={2}
                  name={part}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      <div className="rounded border border-neutral-800 bg-neutral-900 p-4">
        <h4 className="font-mono text-sm font-semibold text-white mb-4">Parts breakdown</h4>
        <div className="space-y-2">
          {parts.map(([part, kb]) => (
            <div
              key={part}
              className="flex items-center justify-between p-2 rounded hover:bg-neutral-800 cursor-pointer"
              onClick={() => setSelectedPart(selectedPart === part ? null : part)}
            >
              <div className="flex items-center gap-2 flex-1">
                <div
                  className="w-3 h-3 rounded"
                  style={{ backgroundColor: PART_COLORS[part] || '#6b7280' }}
                />
                <span className="font-mono text-sm text-white">{part}</span>
              </div>
              <span className="font-mono text-sm text-neutral-400">{formatBytes(kb)}</span>
            </div>
          ))}
        </div>
      </div>

      {selectedPart && folders && folders[selectedPart] && (
        <div className="rounded border border-neutral-700 bg-neutral-800 p-4">
          <h4 className="font-mono text-sm font-semibold text-white mb-2">{selectedPart} folders</h4>
          <div className="space-y-1">
            {Object.entries(folders[selectedPart] || {}).map(([label, kb]) => (
              <div key={label} className="flex justify-between text-xs text-neutral-400">
                <span>{label}</span>
                <span className="font-mono">{formatBytes(kb)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export default function MarvinSizePanel({ device, onClose }) {
  const [totals, setTotals] = useState(null)
  const [trend, setTrend] = useState([])
  const [folders, setFolders] = useState({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    let cancelled = false

    async function loadData() {
      try {
        const totalsData = await window.api.disk.marvinTotals(device)
        if (totalsData?.error) throw new Error(totalsData.error)

        const trendData = await window.api.disk.marvinTrend(device, 30)
        if (trendData?.error) throw new Error(trendData.error)

        const foldersData = await window.api.disk.marvinFolders(device)
        if (foldersData?.error) throw new Error(foldersData.error)

        if (!cancelled) {
          setTotals(totalsData || {})
          setTrend(trendData || [])
          setFolders(foldersData || {})
        }
      } catch (err) {
        if (!cancelled) {
          setError(String(err?.message || err))
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    loadData()
    return () => {
      cancelled = true
    }
  }, [device])

  return (
    <div>
      {onClose && (
        <button onClick={onClose} className="mb-4 text-sm text-neutral-400 hover:text-neutral-200">
          ← Back
        </button>
      )}
      <h2 className="mb-2 font-mono text-lg font-semibold text-white">MARVIN size — {device}</h2>
      <p className="mb-4 text-sm text-neutral-400">Code repository, caches, transcripts, and dependent storage</p>

      {loading && <p className="text-neutral-500">Loading…</p>}
      {error && <p className="text-red-400">Error: {error}</p>}
      {!loading && !error && (
        <MarvinSizeView
          totals={totals}
          trend={trend}
          folders={folders}
          attribution={{}}
          borrowed={{}}
        />
      )}
    </div>
  )
}
