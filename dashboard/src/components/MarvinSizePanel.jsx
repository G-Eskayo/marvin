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

// Borrowed storage (models MARVIN uses but doesn't own) is never a MARVIN part: not in the total, not on the trend.
// The ledger stopped filing it under parts; older entries still did.
const BORROWED = new Set(['models_borrowed'])

const isKb = (v) => typeof v === 'number' && Number.isFinite(v)

export function formatBytes(kb) {
  if (!isKb(kb)) return String(kb ?? 'not measured')
  if (kb < 1024) return `${kb} KB`
  if (kb < 1024 * 1024) return `${(kb / 1024).toFixed(1)} MB`
  return `${(kb / 1024 / 1024).toFixed(1)} GB`
}

// The trend's axis: the same units as the rows, so a part of a few MB reads as MB, not "0GB".
export function axisTick(kb) {
  if (!isKb(kb) || kb === 0) return '0'
  if (kb < 1024) return `${Math.round(kb)} KB`
  if (kb < 1024 * 1024) return `${+(kb / 1024).toFixed(1)} MB`
  return `${+(kb / 1024 / 1024).toFixed(1)} GB`
}

// The lines the trend draws: MARVIN's own parts only.
export const TREND_PARTS = Object.keys(PART_COLORS).filter((p) => !BORROWED.has(p))

// Parts, largest first; a part the ledger couldn't measure keeps its reason and sorts last, outside the total.
export function summarize(totals) {
  const parts = Object.entries(totals || {}).filter(([key]) => !BORROWED.has(key))
  const measured = parts.filter(([, kb]) => isKb(kb)).sort((a, b) => b[1] - a[1])
  const unmeasured = parts.filter(([, kb]) => !isKb(kb))
  return { rows: [...measured, ...unmeasured], totalKb: measured.reduce((sum, [, kb]) => sum + kb, 0), unmeasured: unmeasured.length }
}

// Pure: everything drawn from props, the selected part included, so it can be rendered and clicked without a DOM.
export function MarvinSizeBody({ totals, trend, folders, selectedPart = null, onSelectPart = () => {} }) {
  if (!totals) return <p className="text-neutral-500">No MARVIN size data</p>
  const { rows, totalKb, unmeasured } = summarize(totals)
  const shown = selectedPart && folders && folders[selectedPart]

  return (
    <div className="p-6 space-y-6">
      <div>
        <h3 className="font-mono text-sm font-semibold text-white mb-4">Total MARVIN usage</h3>
        <p className="text-2xl font-mono text-white">{unmeasured ? 'at least ' : ''}{formatBytes(totalKb)}</p>
        {unmeasured > 0 && (
          <p className="text-xs text-amber-400">{unmeasured} part{unmeasured === 1 ? '' : 's'} not measured</p>
        )}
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
              <YAxis stroke="#525252" fontSize={11} width={64} tickFormatter={axisTick} />
              <Tooltip
                formatter={v => formatBytes(v)}
                contentStyle={{ backgroundColor: '#1a1a1a', border: '1px solid #404040' }}
                labelStyle={{ color: '#e5e7eb' }}
              />
              {TREND_PARTS.map(part => (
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
          {rows.map(([part, kb]) => (
            <div
              key={part}
              data-part={part}
              className="flex items-center justify-between gap-2 p-2 rounded hover:bg-neutral-800 cursor-pointer"
              onClick={() => onSelectPart(selectedPart === part ? null : part)}
            >
              <div className="flex min-w-0 items-center gap-2 flex-1">
                <div
                  className="w-3 h-3 shrink-0 rounded"
                  style={{ backgroundColor: PART_COLORS[part] || '#6b7280' }}
                />
                <span className="truncate font-mono text-sm text-white">{part}</span>
              </div>
              <span className={`shrink-0 font-mono text-sm ${isKb(kb) ? 'text-neutral-400' : 'text-amber-400'}`}>{formatBytes(kb)}</span>
            </div>
          ))}
        </div>
      </div>

      {shown && (
        <div className="rounded border border-neutral-700 bg-neutral-800 p-4" data-folders={selectedPart}>
          <h4 className="font-mono text-sm font-semibold text-white mb-2">{selectedPart} folders</h4>
          <div className="space-y-1">
            {Object.entries(folders[selectedPart] || {}).map(([label, kb]) => (
              <div key={label} className="flex justify-between gap-2 text-xs text-neutral-400">
                <span className="min-w-0 break-all">{label}</span>
                <span className="shrink-0 font-mono">{formatBytes(kb)}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

export function MarvinSizeView(props) {
  const [selectedPart, setSelectedPart] = useState(null)
  return <MarvinSizeBody {...props} selectedPart={selectedPart} onSelectPart={setSelectedPart} />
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

        const foldersData = await window.api.disk.marvinFolders(device, null) // null: every part's folders, by part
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
