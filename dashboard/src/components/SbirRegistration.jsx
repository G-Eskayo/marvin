import { useEffect, useState } from 'react'
import { cleanIpcError } from '../lib/ipcError.js'
import Decisions from './Decisions.jsx'

const STATE_COLORS = {
  pending: { dot: 'bg-neutral-500', bg: 'bg-neutral-950', border: 'border-neutral-700', text: 'text-neutral-300' },
  'in-progress': { dot: 'bg-blue-500', bg: 'bg-blue-950', border: 'border-blue-800', text: 'text-blue-300' },
  completed: { dot: 'bg-emerald-500', bg: 'bg-emerald-950', border: 'border-emerald-800', text: 'text-emerald-300' },
  'out-of-order': { dot: 'bg-red-500', bg: 'bg-red-950', border: 'border-red-800', text: 'text-red-300' }
}

function StepChip({ step, stepName, onUpdate }) {
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState(false)
  const state = step.outOfOrder ? 'out-of-order' : step.currentState
  const colors = STATE_COLORS[state] || STATE_COLORS.pending
  const [min, max] = step.leadTimeDays || [0, 1]
  const leadTimeStr = min === max ? `${min}d` : `${min}-${max}d`

  async function handleStateChange(newState) {
    setBusy(true)
    try {
      await window.api.sbirRegistration.setStep(stepName, newState)
      onUpdate?.()
      setEditing(false)
    } catch (err) {
      console.error('Failed to update step:', err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className={`rounded-lg border ${colors.border} ${colors.bg} p-3`}>
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-2">
          <span className={`inline-block h-2.5 w-2.5 rounded-full ${colors.dot}`} />
          <span className={`text-sm font-medium ${colors.text}`}>{step.name}</span>
        </div>
        <div className="text-xs text-neutral-500">{leadTimeStr}</div>
      </div>

      {step.renewalOverdue && (
        <div className="mb-2 text-xs text-orange-400">⚠ Renewal overdue</div>
      )}

      <p className="text-xs text-neutral-400 mb-2">{step.description}</p>

      {step.officialUrl && (
        <div className="mb-2">
          <a href={step.officialUrl} target="_blank" rel="noopener noreferrer" className="text-xs text-sky-400 hover:text-sky-300">
            Official info ↗
          </a>
        </div>
      )}

      <div className="mt-3">
        {editing ? (
          <div className="space-y-2">
            <select
              value={step.currentState}
              onChange={(e) => handleStateChange(e.target.value)}
              disabled={busy}
              className="w-full text-sm rounded px-2 py-1 bg-neutral-800 border border-neutral-700 text-neutral-200"
            >
              <option value="pending">Pending</option>
              <option value="in-progress">In Progress</option>
              <option value="completed">Completed</option>
            </select>
            <button
              type="button"
              onClick={() => setEditing(false)}
              disabled={busy}
              className="text-xs text-neutral-500 hover:text-neutral-400"
            >
              Cancel
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setEditing(true)}
            disabled={step.outOfOrder}
            className="text-xs text-sky-400 hover:text-sky-300 disabled:text-neutral-600"
          >
            {step.outOfOrder ? 'Complete dependencies first' : 'Edit status'}
          </button>
        )}
      </div>

      {!step.dependenciesMet && (
        <div className="mt-2 text-xs text-neutral-500">
          Waiting for: {step.depends?.join(', ')}
        </div>
      )}
    </div>
  )
}

export default function SbirRegistration() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  async function load() {
    try {
      setError(null)
      const result = await window.api.sbirRegistration.get()
      setData(result)
      // Only clear loading on initial load (when data was null)
      setLoading(false)
    } catch (err) {
      setError(cleanIpcError(err))
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
    return window.api.sbirRegistration.onTrigger?.(() => load())
  }, [])

  if (loading) {
    return (
      <div className="rounded-lg border border-neutral-800 bg-neutral-950 p-6">
        <p className="text-sm text-neutral-500">Loading SBIR registration…</p>
      </div>
    )
  }

  if (error) {
    return (
      <div className="rounded-lg border border-red-800 bg-red-950/20 p-4">
        <p className="text-sm text-red-400">Error loading SBIR registration: {error}</p>
      </div>
    )
  }

  if (!data?.enabled) return null

  const stepEntries = Object.entries(data.steps || {}).filter(([k]) => k !== 'decisions')
  const sortedSteps = stepEntries.sort(([a], [b]) => {
    const aIdx = ['llc', 'ein', 'bank', 'sam', 'cage', 'sba', 'dsip', 'sbir'].indexOf(a)
    const bIdx = ['llc', 'ein', 'bank', 'sam', 'cage', 'sba', 'dsip', 'sbir'].indexOf(b)
    return aIdx - bIdx
  })

  const hasNeverFilled = !data.decisions?.answers || Object.keys(data.decisions.answers).length === 0

  return (
    <div className="space-y-6 rounded-lg border border-neutral-800 bg-neutral-950/40 p-6">
      <div>
        <h2 className="text-lg font-semibold text-white mb-2">SBIR Registration</h2>
        <p className="text-sm text-neutral-400">Track your progress through SBIR registration steps</p>
      </div>

      {hasNeverFilled && (
        <div className="rounded-lg border border-amber-800/50 bg-amber-950/20 p-3">
          <p className="text-sm text-amber-400">
            ⚠ This form has never been filled in with entity details. Use the Decisions section below to provide business information.
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {sortedSteps.map(([stepName, step]) => (
          <StepChip key={stepName} stepName={stepName} step={step} onUpdate={load} />
        ))}
      </div>

      <div>
        <Decisions
          repo="sbir-registration"
          number={0}
          decisions={{
            present: true,
            questions: [
              {
                id: 'entity-type',
                question: 'Business entity type?',
                kind: 'single',
                required: true,
                options: [
                  { label: 'LLC', checked: data.decisions?.answers?.['entity-type']?.choices?.includes('LLC') || false },
                  { label: 'C-Corp', checked: data.decisions?.answers?.['entity-type']?.choices?.includes('C-Corp') || false },
                  { label: 'S-Corp', checked: data.decisions?.answers?.['entity-type']?.choices?.includes('S-Corp') || false },
                  { label: 'Other', checked: data.decisions?.answers?.['entity-type']?.choices?.includes('Other') || false }
                ]
              },
              {
                id: 'state',
                question: 'Which state?',
                kind: 'text',
                required: true,
                answer: data.decisions?.answers?.state?.text || ''
              }
            ]
          }}
          submit={async (payload) => {
            try {
              await window.api.sbirRegistration.submitDecisions(payload.answers)
              await load()
              return { ok: true }
            } catch (err) {
              console.error('Failed to submit decisions:', err)
              return { ok: false, reason: err.message }
            }
          }}
        />
      </div>
    </div>
  )
}
