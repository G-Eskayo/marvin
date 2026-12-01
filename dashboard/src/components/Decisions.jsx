import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { decisionAction, canPress } from '../lib/decision_action.js'

// The owner answers a PR's or ticket's Decisions section here (2026-10-09): big tappable options, a note per question,
// and text boxes for written answers. Submitting writes the answers into the description on GitHub (decisions_submit.js)
// and Approve unlocks once every required one is answered. Format: docs/agents/decisions-format.md.

// What the form starts with: whatever the description already holds. For new-format decisions with built markers,
// also sets the built flag on each option so decisionAction can decide the button.
export function initialDraft(questions) {
  return Object.fromEntries((questions || []).map((q) => [q.id, {
    choices: q.options.filter((o) => o.checked).map((o) => o.label),
    text: q.answer || '',
    note: q.note || '',
    built: q.kind !== 'text' ? q.options.filter((o) => o.built).map((o) => o.label) : undefined
  }]))
}

export function isDraftAnswered(q, d) {
  if (q.kind === 'text') return !!(d?.text || '').trim()
  const n = (d?.choices || []).length
  return q.kind === 'single' ? n === 1 : n >= 1
}

// Convert draft format to decisionAction format for new-format decisions
export function draftToDecisionActionInput(questions, draft, notes) {
  return {
    decisions: questions,
    picks: Object.fromEntries(questions.map((q) => [q.id, draft[q.id]?.choices || []])),
    notes: notes || {}
  }
}

export function missingRequired(questions, draft) {
  return (questions || []).filter((q) => q.required && !isDraftAnswered(q, draft[q.id])).map((q) => q.id)
}

// Only questions whose answer changed are sent, so an untouched one is never rewritten.
export function changedAnswers(questions, draft) {
  const start = initialDraft(questions)
  const out = {}
  for (const q of questions || []) {
    const a = draft[q.id] || {}
    const b = start[q.id]
    const same = (a.text || '') === b.text && (a.note || '') === b.note &&
      [...(a.choices || [])].sort().join('\u0000') === [...b.choices].sort().join('\u0000')
    if (!same) out[q.id] = q.kind === 'text' ? { text: a.text || '', note: a.note || '' } : { choices: a.choices || [], note: a.note || '' }
  }
  return out
}

export function toggleChoice(q, choices, label) {
  const has = choices.includes(label)
  if (q.kind === 'multi') return has ? choices.filter((c) => c !== label) : [...choices, label]
  return has ? [] : [label]
}

function Badge({ children, tone }) {
  const tones = { req: 'border-amber-700 text-amber-300', done: 'border-emerald-700 text-emerald-300', opt: 'border-neutral-700 text-neutral-400', multi: 'border-sky-800 text-sky-300' }
  return <span className={`rounded-full border px-2 py-0.5 text-[11px] ${tones[tone]}`}>{children}</span>
}

function Question({ q, d, onChange, readOnly, refs = [], onSeeImage }) {
  const [showNote, setShowNote] = useState(!!d.note)
  const answered = isDraftAnswered(q, d)
  return (
    <fieldset className="rounded-lg border border-neutral-800 bg-neutral-950/60 p-4" data-question={q.id}>
      <legend className="sr-only">{q.question}</legend>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <p className="text-base font-medium text-white">{q.question}</p>
        {q.required ? <Badge tone={answered ? 'done' : 'req'}>{answered ? 'Answered' : 'Required'}</Badge> : <Badge tone="opt">Optional</Badge>}
        {q.kind === 'multi' && <Badge tone="multi">Pick any</Badge>}
        {/* What the question is about, when it names a scene or quotes a screenshot's caption (#938). */}
        {refs.map((r) => (
          <button key={r.index} type="button" data-see-image={r.index} onClick={() => onSeeImage?.(r.index)} className="text-xs text-sky-400 hover:text-sky-300 hover:underline">
            See {r.label} ↑
          </button>
        ))}
      </div>
      {q.kind === 'text' ? (
        <textarea
          value={d.text}
          disabled={readOnly}
          onChange={(e) => onChange({ ...d, text: e.target.value })}
          rows={2}
          placeholder="Type your answer"
          aria-label={q.question}
          className="w-full rounded-md border border-neutral-700 bg-neutral-900 p-2 text-sm text-neutral-100 placeholder:text-neutral-600 disabled:opacity-70"
        />
      ) : (
        <div className="flex flex-wrap gap-2" role={q.kind === 'multi' ? 'group' : 'radiogroup'} aria-label={q.question}>
          {q.options.map((o) => {
            const on = d.choices.includes(o.label)
            return (
              <div key={o.label} className="relative">
                <button
                  type="button"
                  role={q.kind === 'multi' ? 'checkbox' : 'radio'}
                  aria-checked={on}
                  disabled={readOnly}
                  onClick={() => onChange({ ...d, choices: toggleChoice(q, d.choices, o.label) })}
                  className={`min-h-[44px] rounded-xl border-2 px-4 py-2 text-left text-sm font-medium transition-transform active:scale-95 disabled:cursor-default ${
                    on ? 'border-emerald-500 bg-emerald-500/15 text-emerald-200' : 'border-neutral-700 bg-neutral-900 text-neutral-200 hover:border-neutral-500'
                  } ${readOnly && !on ? 'opacity-40' : ''}`}
                >
                  {on && <span aria-hidden="true" className="mr-1.5">✓</span>}
                  {o.label}
                </button>
                {o.built && <span className="absolute -top-2 -right-2 inline-block rounded-full bg-emerald-600 px-2 py-0.5 text-[10px] font-semibold text-white">Built</span>}
              </div>
            )
          })}
        </div>
      )}
      {q.kind !== 'text' && (showNote || d.note ? (
        <textarea
          value={d.note}
          disabled={readOnly}
          onChange={(e) => onChange({ ...d, note: e.target.value })}
          rows={1}
          placeholder="Add a note (optional)"
          aria-label={`Note for: ${q.question}`}
          className="mt-3 w-full rounded-md border border-neutral-800 bg-neutral-900 p-2 text-sm text-neutral-200 placeholder:text-neutral-600 disabled:opacity-70"
        />
      ) : !readOnly && (
        <button type="button" onClick={() => setShowNote(true)} className="mt-2 text-xs text-neutral-400 hover:text-neutral-200">+ Add a note</button>
      ))}
    </fieldset>
  )
}

// Which options are ticked (and text answers), as one comparable string: what GitHub's copy currently says.
export const answersSignature = (questions = []) => JSON.stringify(questions.map((q) => [q.id, (q.options || []).filter((o) => o.checked).map((o) => o.label), q.answer || '']))

// What the panel shows after a submit. GitHub's reply decides it, not what was sent: if GitHub kept something else, the
// answers were not saved, the panel stays open to pick again, and the note above the panel says what GitHub has.
export function submitOutcome(r) {
  if (r?.disagreed) return { editing: true, status: { state: 'error', message: 'GitHub kept a different answer than the one you sent (the note above says what it has). Pick again and submit.' } }
  return { editing: false, status: { state: 'saved', result: { ...r, recording: !r?.unchanged && !r?.commentUrl && !r?.commentError }, savedSig: r?.pr?.decisions ? answersSignature(r.pr.decisions.questions) : null } }
}

// The panel follows GitHub's copy while it is not being edited: a background correction re-ticks what GitHub has, and
// a "Saved" message that no longer holds becomes a plain warning.
export function followGithub({ questions, editing, status }) {
  if (editing) return null
  const sig = answersSignature(questions)
  const stale = status?.state === 'saved' && status.savedSig && status.savedSig !== sig
  return { draft: initialDraft(questions), status: stale ? { state: 'error', message: 'GitHub now has different answers than the ones you saved (the note above says what changed).' } : status }
}

// `submitSlot` (the Workshop item page's next-step bar, #863): an element the Submit button renders into instead of the
// panel's foot. The same button and the same rules; only where it sits changes.
export default function Decisions({ repo, number, decisions, ticketNumber, onSubmitted, refsFor = () => [], onSeeImage, submitSlot = null, submit = (p) => window.api.decisions.submit(p), onRecorded = (cb) => window.api.decisions.onRecorded?.(cb), sendBackWithAnswers = (p) => window.api.decisions.sendBackWithAnswers?.(p) }) {
  const questions = decisions?.questions || []
  const isNewFormat = decisions?.plan || questions.some((q) => q.options?.some?.((o) => o.built))
  const [draft, setDraft] = useState(() => initialDraft(questions))
  const [editing, setEditing] = useState(() => (decisions?.pending || []).length > 0)
  const [status, setStatus] = useState({ state: 'idle' }) // idle | saving | saved | error | sending | merge-failed
  // Local-first: the answers show as soon as GitHub accepted the edit; the record comment lands a moment later.
  const sig = answersSignature(questions)
  useEffect(() => {
    const next = followGithub({ questions, editing, status })
    if (!next) return
    setDraft(next.draft)
    if (next.status !== status) setStatus(next.status)
  }, [sig])
  useEffect(() => onRecorded((rec) => {
    if (rec?.repo !== repo || Number(rec?.number) !== Number(number)) return
    setStatus((s) => (s.state === 'saved' ? { ...s, result: { ...s.result, ...rec, recording: false } } : s))
  }), [repo, number])
  if (!decisions?.present || !questions.length) return null

  const missing = missingRequired(questions, draft)
  const changes = changedAnswers(questions, draft)
  const dirty = Object.keys(changes).length > 0
  const pendingNow = decisions.pending || []

  // For new-format: use decisionAction to determine button state
  const decisionState = isNewFormat ? decisionAction({
    decisions: questions,
    picks: Object.fromEntries(questions.map((q) => {
      const d = draft[q.id] || {}
      // Text questions store answer in .text, choice questions in .choices
      return [q.id, q.kind === 'text' ? (d.text || '') : (d.choices || [])]
    })),
    notes: Object.fromEntries(questions.map((q) => [q.id, draft[q.id]?.note || ''])),
    plan: decisions.plan || false,
    status: status.state === 'sending' ? 'sending' : status.state === 'merge-failed' ? 'merge-failed' : 'idle',
    failure: status.failure
  }) : null

  async function onSubmit() {
    setStatus({ state: 'saving' })
    try {
      const r = await submit({ repo, number, answers: changes })
      const out = submitOutcome(r)
      setStatus(out.status)
      setEditing(out.editing)
      onSubmitted?.(r)
    } catch (err) {
      setStatus({ state: 'error', message: String(err?.message || err).replace(/^Error invoking remote method '[^']+': (Error: )?/, '') })
    }
  }

  async function onDecisionAction(action) {
    if (!canPress(decisionState)) return
    if (action === 'merge') {
      // Merge requires both unsent built defaults and changed answers
      const allAnswers = { ...Object.fromEntries(decisionState.unsent.map((qid) => [qid, decisionState.picks[qid] ? { choices: decisionState.picks[qid] } : {}])), ...changes }
      setStatus({ state: 'sending' })
      try {
        const r = await submit({ repo, number, answers: allAnswers })
        const out = submitOutcome(r)
        setStatus(out.status)
        setEditing(out.editing)
        onSubmitted?.(r)
        // After successful submit and answers saved, trigger the approve & merge action
        if (out.status?.state === 'saved' && number && repo) {
          try {
            setStatus({ state: 'merge-failed' })
            await window.api.mr?.approve?.({ number: Number(number), url: `https://github.com/${repo}/pull/${number}` })
            setStatus({ state: 'saved', result: { ...out.status.result, merged: true } })
          } catch (approveErr) {
            setStatus({ state: 'merge-failed', failure: String(approveErr?.message || approveErr) })
          }
        }
      } catch (err) {
        setStatus({ state: 'error', message: String(err?.message || err).replace(/^Error invoking remote method '[^']+': (Error: )?/, '') })
      }
    } else if (action === 'send-back') {
      setStatus({ state: 'sending' })
      try {
        await sendBackWithAnswers({ repo, number, answers: changes, prUrl: `https://github.com/${repo}/pull/${number}`, ticketNumber: ticketNumber || null })
        setStatus({ state: 'saved', result: { commentUrl: null } })
      } catch (err) {
        setStatus({ state: 'error', message: String(err?.message || err).replace(/^Error invoking remote method '[^']+': (Error: )?/, '') })
      }
    } else if (action === 'send') {
      setStatus({ state: 'sending' })
      try {
        const r = await submit({ repo, number, answers: changes })
        const out = submitOutcome(r)
        setStatus(out.status)
        setEditing(out.editing)
        onSubmitted?.(r)
      } catch (err) {
        setStatus({ state: 'error', message: String(err?.message || err).replace(/^Error invoking remote method '[^']+': (Error: )?/, '') })
      }
    } else if (action === 'two-step') {
      // Two-step: submit answers, then approve separately
      setStatus({ state: 'saving' })
      try {
        const r = await submit({ repo, number, answers: changes })
        const out = submitOutcome(r)
        setStatus(out.status)
        setEditing(out.editing)
        onSubmitted?.(r)
      } catch (err) {
        setStatus({ state: 'error', message: String(err?.message || err).replace(/^Error invoking remote method '[^']+': (Error: )?/, '') })
      }
    }
  }

  const submitButton = isNewFormat ? (
    <button
      type="button"
      onClick={() => onDecisionAction(decisionState?.action)}
      disabled={!canPress(decisionState)}
      data-submit-decisions="1"
      className={submitSlot
        ? 'min-h-[40px] rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white transition-transform hover:bg-blue-500 active:scale-95 disabled:opacity-50'
        : 'min-h-[44px] rounded-xl bg-blue-600 px-5 py-2 text-sm font-semibold text-white transition-transform hover:bg-blue-500 active:scale-95 disabled:opacity-40'}
    >
      {decisionState?.label || 'Answer questions'}
    </button>
  ) : (
    <button
      type="button"
      onClick={onSubmit}
      disabled={!dirty || status.state === 'saving'}
      data-submit-decisions="1"
      className={submitSlot
        ? 'min-h-[40px] rounded-lg bg-amber-500 px-4 py-2 text-sm font-semibold text-black transition-transform hover:bg-amber-400 active:scale-95 disabled:opacity-50'
        : 'min-h-[44px] rounded-xl bg-emerald-600 px-5 py-2 text-sm font-semibold text-white transition-transform hover:bg-emerald-500 active:scale-95 disabled:opacity-40'}
    >
      {status.state === 'saving' ? 'Saving…' : 'Submit decisions'}
    </button>
  )

  return (
    <div className="rounded-lg border-2 border-sky-800 bg-sky-950/20 p-4" data-decisions={pendingNow.length ? 'pending' : 'answered'}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h4 className="font-mono text-sm font-semibold text-white">Decisions</h4>
          <p className="text-xs text-neutral-400">
            {pendingNow.length
              ? `${pendingNow.length} to answer before you can approve.`
              : 'All required decisions are answered.'}
          </p>
        </div>
        {!editing && (
          <button type="button" onClick={() => setEditing(true)} className="rounded-md border border-neutral-700 px-3 py-1 text-sm text-neutral-200 hover:bg-neutral-800">
            Change
          </button>
        )}
      </div>
      <div className="flex flex-col gap-3">
        {questions.map((q) => (
          <Question
            key={q.id}
            q={q}
            d={draft[q.id]}
            readOnly={!editing}
            refs={refsFor(q)}
            onSeeImage={onSeeImage}
            onChange={(d) => setDraft((prev) => ({ ...prev, [q.id]: d }))}
          />
        ))}
      </div>
      {editing && (
        <div className="mt-4 flex flex-wrap items-center justify-end gap-3">
          {missing.length > 0 && (
            <p className="text-xs text-amber-300">Still to answer: {questions.filter((q) => missing.includes(q.id)).map((q) => q.question).join(' · ')}</p>
          )}
          {!submitSlot && submitButton}
        </div>
      )}
      {editing && submitSlot && createPortal(submitButton, submitSlot)}
      {status.state === 'saved' && (
        <p className="mt-3 text-right text-sm text-emerald-300">
          Saved to the description.{' '}
          {status.result?.commentUrl && <a href={status.result.commentUrl} target="_blank" rel="noreferrer" className="underline">Recorded on GitHub ↗</a>}
          {status.result?.recording && <span className="text-neutral-400">Recording on GitHub…</span>}
          {status.result?.commentError && <span className="block text-amber-300">{status.result.commentError}</span>}
          {status.result?.labelsChanged && <span className="block">The ticket is now ready for an agent.</span>}
        </p>
      )}
      {status.state === 'error' && <p className="mt-3 text-right text-sm text-red-400">Not saved: {status.message}</p>}
    </div>
  )
}
