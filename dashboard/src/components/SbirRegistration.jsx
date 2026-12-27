import { useEffect, useState } from 'react'
import { cleanIpcError } from '../lib/ipcError.js'
import Decisions from './Decisions.jsx'

// SBIR registration checklist (marvin#1167). Main process: electron/main/sbir_registration.js. Shows nothing unless the
// research-desk pack is set up. MARVIN only tracks what the owner records; it never fills in or submits a form.

const STATE_LABELS = { pending: 'Not started', 'in-progress': 'In progress', completed: 'Done', skipped: 'Skipped' }

const STATE_COLORS = {
  pending: { dot: 'bg-neutral-500', bg: 'bg-neutral-950', border: 'border-neutral-700', text: 'text-neutral-300' },
  'in-progress': { dot: 'bg-blue-500', bg: 'bg-blue-950', border: 'border-blue-800', text: 'text-blue-300' },
  completed: { dot: 'bg-emerald-500', bg: 'bg-emerald-950', border: 'border-emerald-800', text: 'text-emerald-300' },
  skipped: { dot: 'bg-neutral-700', bg: 'bg-neutral-950', border: 'border-neutral-800', text: 'text-neutral-500' }
}

const leadTime = ([min, max] = [0, 1]) => (min === max ? `${min}d` : `${min}-${max}d`)
const day = (iso) => (iso ? iso.slice(0, 10) : '')

// Save one step's state. Never throws: a failure comes back as { error } so the row keeps what it showed.
export async function saveStep(api, id, state) {
  try {
    return { view: await api.setStep(id, state) }
  } catch (err) {
    return { error: cleanIpcError(err) }
  }
}

export function StepRowView({ id, step, steps, editing, busy, error, onEdit, onCancel, onChange }) {
  const colors = STATE_COLORS[step.state] || STATE_COLORS.pending
  const waitingFor = step.depends.filter((d) => !['completed', 'skipped'].includes(steps[d]?.state)).map((d) => steps[d]?.name || d)
  return (
    <div data-step={id} className={`rounded-lg border ${colors.border} ${colors.bg} p-3`}>
      <div className="mb-2 flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className={`inline-block h-2.5 w-2.5 rounded-full ${colors.dot}`} />
          <span className={`text-sm font-medium ${colors.text}`}>{step.name}</span>
          {step.isNext && <span className="rounded bg-sky-900 px-1.5 text-[10px] uppercase text-sky-200">Next</span>}
        </div>
        <div className="text-xs text-neutral-500" title="Typical lead time">{leadTime(step.leadTimeDays)}</div>
      </div>
      <div className="mb-1 text-xs text-neutral-300" data-state={step.state}>{STATE_LABELS[step.state] || step.state}</div>
      {step.outOfOrder && (
        <div className="mb-2 text-xs text-amber-400" data-out-of-order>Marked done before: {waitingFor.join(', ')}</div>
      )}
      {step.renewsOn && (
        <div className={`mb-2 text-xs ${step.renewalOverdue ? 'text-orange-400' : 'text-neutral-400'}`}>
          {step.renewalOverdue ? `⚠ Renewal overdue (was due ${day(step.renewsOn)})` : `Renews by ${day(step.renewsOn)}`}
        </div>
      )}
      <p className="mb-2 text-xs text-neutral-400">{step.description}</p>
      {step.officialUrl && (
        <a href={step.officialUrl} target="_blank" rel="noopener noreferrer" className="text-xs text-sky-400 hover:text-sky-300">
          Official page ↗
        </a>
      )}
      {!step.outOfOrder && step.state !== 'completed' && step.state !== 'skipped' && waitingFor.length > 0 && (
        <div className="mt-2 text-xs text-neutral-500">Waiting for: {waitingFor.join(', ')}</div>
      )}
      <div className="mt-3">
        {editing ? (
          <div className="space-y-2">
            <select
              aria-label={`Status of ${step.name}`}
              value={step.state}
              onChange={(e) => onChange(e.target.value)}
              disabled={busy}
              className="w-full rounded border border-neutral-700 bg-neutral-800 px-2 py-1 text-sm text-neutral-200"
            >
              {Object.entries(STATE_LABELS).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select>
            <button type="button" onClick={onCancel} disabled={busy} className="text-xs text-neutral-500 hover:text-neutral-400">
              Cancel
            </button>
          </div>
        ) : (
          <button type="button" data-edit-status onClick={onEdit} className="text-xs text-sky-400 hover:text-sky-300">
            Edit status
          </button>
        )}
        {error && <div role="alert" className="mt-2 text-xs text-red-400">Couldn't save: {error}</div>}
      </div>
    </div>
  )
}

function StepRow({ id, step, steps, api, onSaved }) {
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  async function onChange(state) {
    setBusy(true)
    setError(null)
    const r = await saveStep(api, id, state)
    setBusy(false)
    if (r.error) return setError(r.error)
    onSaved(r.view)
    setEditing(false)
  }
  return (
    <StepRowView id={id} step={step} steps={steps} editing={editing} busy={busy} error={error}
      onEdit={() => setEditing(true)} onCancel={() => setEditing(false)} onChange={onChange} />
  )
}

// The card for an enabled checklist (data from main's view()). Hook-free, so tests render it from the real view.
export function SbirCard({ data, api, onSaved }) {
  if (!data?.enabled) return null
  const help = Object.values(data.helpLinks || {})
  return (
    <div className="space-y-6 rounded-lg border border-neutral-800 bg-neutral-950/40 p-6" data-sbir-registration>
      <div>
        <h2 className="mb-2 text-lg font-semibold text-white">SBIR Registration</h2>
        <p className="text-sm text-neutral-400">
          MARVIN never fills in or submits any government form: this tracks what you record.
        </p>
        {help.length > 0 && (
          <p className="mt-1 text-xs text-neutral-500">
            Free help:{' '}
            {help.map((h, i) => (
              <span key={h.url}>
                {i > 0 && ' · '}
                <a href={h.url} target="_blank" rel="noopener noreferrer" className="text-sky-400 hover:text-sky-300">{h.title} ↗</a>
              </span>
            ))}
          </p>
        )}
      </div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {data.order.map((id) => (
          <StepRow key={id} id={id} step={data.steps[id]} steps={data.steps} api={api} onSaved={onSaved} />
        ))}
      </div>
      <Decisions
        repo="sbir-registration"
        number={0}
        decisions={data.decisions}
        submit={async ({ answers }) => {
          onSaved(await api.submitDecisions(answers))
          return { unchanged: true } // saved locally: nothing to record on GitHub
        }}
        onRecorded={() => undefined}
      />
    </div>
  )
}

export default function SbirRegistration() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const api = window.api.sbirRegistration

  async function load() {
    try {
      setData(await api.get())
      setError(null)
    } catch (err) {
      setError(cleanIpcError(err))
    }
  }

  useEffect(() => {
    load()
    return api.onTrigger?.(() => load())
  }, [])

  if (error && !data) {
    return (
      <div className="rounded-lg border border-red-800 bg-red-950/20 p-4">
        <p className="text-sm text-red-400">Error loading SBIR registration: {error}</p>
      </div>
    )
  }
  return <SbirCard data={data} api={api} onSaved={setData} />
}
