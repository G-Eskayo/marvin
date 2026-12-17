import { useEffect, useState } from 'react'
import { groupByDay, pageOf } from '../lib/mr_history_view.js'

// marvin#1123: auto-merged PRs with revert capability

const rowKey = (r) => `${r.url}|${r.at}`

function age(at, now = Date.now()) {
  if (!at || typeof at !== 'number') return ''
  const s = Math.max(0, (now - at * 1000) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

function RevertButton({ row, onRevert }) {
  const [showImpact, setShowImpact] = useState(false)
  const [impact, setImpact] = useState(null)
  const [loading, setLoading] = useState(false)
  const [reason, setReason] = useState('')
  const [reverting, setReverting] = useState(false)

  if (row.reverted) {
    return <span className="text-xs text-neutral-500">reverted</span>
  }

  async function checkImpact() {
    setLoading(true)
    try {
      const result = await window.api.mr.revertImpact(row.url)
      setImpact(result)
      setShowImpact(true)
    } catch (e) {
      console.error('Impact check failed:', e)
      setImpact({ dependents: [] })
      setShowImpact(true)
    } finally {
      setLoading(false)
    }
  }

  async function doRevert() {
    setReverting(true)
    try {
      const result = await window.api.mr.revert(row.url, reason)
      if (result.ok) {
        onRevert?.(row, result.url)
        setShowImpact(false)
        setReason('')
      } else {
        alert(`Revert failed: ${result.message || 'Unknown error'}`)
      }
    } catch (e) {
      alert(`Revert error: ${e.message}`)
    } finally {
      setReverting(false)
    }
  }

  if (showImpact && impact) {
    return (
      <div className="flex items-center gap-2 text-xs">
        {impact.dependents?.length > 0 && (
          <span className="rounded bg-amber-900 px-2 py-1 text-amber-200">
            {impact.dependents.length} PR{impact.dependents.length !== 1 ? 's' : ''} depend on this
          </span>
        )}
        <input
          type="text"
          placeholder="Reason (optional)"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          className="rounded bg-neutral-800 px-2 py-1 text-neutral-200 placeholder-neutral-500"
          maxLength={200}
        />
        <button
          onClick={doRevert}
          disabled={reverting}
          className="rounded bg-red-900 px-2 py-1 text-red-300 hover:bg-red-800 disabled:opacity-50"
        >
          {reverting ? 'Reverting…' : 'Revert'}
        </button>
        <button
          onClick={() => { setShowImpact(false); setReason(''); setImpact(null) }}
          disabled={reverting}
          className="rounded bg-neutral-800 px-2 py-1 text-neutral-400 hover:bg-neutral-700 disabled:opacity-50"
        >
          Cancel
        </button>
      </div>
    )
  }

  return (
    <button
      onClick={checkImpact}
      disabled={loading}
      className="rounded bg-red-900 px-2 py-1 text-xs text-red-300 hover:bg-red-800 disabled:opacity-50"
    >
      {loading ? 'Checking…' : 'Revert'}
    </button>
  )
}

function AutoMergedRow({ row, onRevert }) {
  const time = new Date(row.at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  return (
    <button
      className="grid w-full grid-cols-[2rem_1fr_auto_auto_auto_auto] items-center gap-3 rounded px-2 py-1.5 text-left text-sm hover:bg-neutral-800/60"
    >
      <span className="text-xs tabular-nums text-neutral-400">{row.number}</span>
      <span className="truncate text-neutral-200">
        {row.title}
        {row.ticketRef && <span className="ml-2 text-xs text-neutral-500">#{row.ticketRef}</span>}
      </span>
      <span className="text-xs text-neutral-500">{row.mutation}</span>
      <span className="text-xs tabular-nums text-neutral-500">{time}</span>
      <span className="text-xs text-neutral-500">{age(row.at)}</span>
      <RevertButton row={row} onRevert={onRevert} />
    </button>
  )
}

export function AutoMergedListView({ data = { rows: [] }, page = 0, setPage, onRevert = null, now = Date.now() }) {
  const rows = data.rows || []
  if (!rows.length) {
    return <p className="text-sm text-neutral-500">No auto-merged PRs in the last 24 hours.</p>
  }

  const days = groupByDay(rows, now)
  const view = pageOf(days, page)

  return (
    <div>
      {view.days.map((d) => (
        <section key={d.key} className="mb-4">
          <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-neutral-500">{d.label}</h3>
          {d.rows.map((r) => (
            <AutoMergedRow key={rowKey(r)} row={r} onRevert={onRevert} />
          ))}
        </section>
      ))}
      {view.pages > 1 && (
        <div className="flex items-center gap-2 text-xs text-neutral-400">
          <button disabled={view.page === 0} onClick={() => setPage(view.page - 1)} className="rounded bg-neutral-900 px-2 py-1 disabled:opacity-40">← Newer</button>
          <span>Page {view.page + 1} of {view.pages}</span>
          <button disabled={view.page >= view.pages - 1} onClick={() => setPage(view.page + 1)} className="rounded bg-neutral-900 px-2 py-1 disabled:opacity-40">Older →</button>
        </div>
      )}
    </div>
  )
}

export default function AutoMergedList() {
  const [data, setData] = useState({ rows: [] })
  const [loading, setLoading] = useState(true)
  const [page, setPage] = useState(0)
  const [now, setNow] = useState(Date.now())

  function refresh() {
    setLoading(true)
    window.api.mr.autoMerged()
      .then(setData)
      .catch((e) => {
        console.error('Failed to fetch auto-merged list:', e)
        setData({ rows: [] })
      })
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    refresh()
    const interval = setInterval(() => setNow(Date.now()), 60000)
    return () => clearInterval(interval)
  }, [])

  return (
    <div>
      <div className="mb-3 flex items-center gap-3 text-xs text-neutral-500">
        <span>Auto-merged PRs with revert capability.</span>
        <span className="ml-auto">{loading ? 'updating…' : 'ready'}</span>
        <button onClick={refresh} disabled={loading} className="rounded bg-neutral-900 px-2 py-1 text-neutral-400 hover:text-neutral-200 disabled:opacity-50">Refresh</button>
      </div>
      <AutoMergedListView data={data} page={page} setPage={setPage} now={now} />
    </div>
  )
}
