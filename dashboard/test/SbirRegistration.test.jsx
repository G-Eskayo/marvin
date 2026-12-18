import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { SbirCard, StepRowView, saveStep } from '../src/components/SbirRegistration.jsx'
import Decisions from '../src/components/Decisions.jsx'
import * as sbir from '../electron/main/sbir_registration.js'

// The card is rendered from the real main-process view() over a temp instance, so what's tested is what Gil sees.
let root, saved
beforeEach(() => {
  root = mkdtempSync(path.join(tmpdir(), 'sbir-card-'))
  saved = process.env.MARVIN_INSTANCE_DIR
  process.env.MARVIN_INSTANCE_DIR = root
  mkdirSync(path.join(root, 'config', 'sbir'), { recursive: true })
  writeFileSync(path.join(root, 'config', 'sbir', 'profile.json'), '{}')
})
afterEach(() => {
  if (saved === undefined) delete process.env.MARVIN_INSTANCE_DIR
  else process.env.MARVIN_INSTANCE_DIR = saved
  rmSync(root, { recursive: true, force: true })
})

const html = (data, api = {}) => renderToStaticMarkup(<SbirCard data={data} api={api} onSaved={() => {}} />)
const rows = (markup) => [...markup.matchAll(/data-step="([^"]+)"/g)].map((m) => m[1])

// Walk a rendered element tree (function components with no hooks are expanded) to find an element.
function find(node, test) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) { for (const n of node) { const f = find(n, test); if (f) return f } return null }
  if (test(node)) return node
  return find(node.props?.children, test)
}

describe('SbirRegistration card', () => {
  it('14: renders nothing when the pack is off', () => {
    expect(html({ enabled: false })).toBe('')
    expect(html(null)).toBe('')
  })

  it('15: one row per step in catalog order, with state, lead time, official link, help links and the banner', () => {
    sbir.setStep('llc', 'completed')
    const out = html(sbir.view())
    expect(rows(out)).toEqual(sbir.STEP_ORDER)
    expect(out).toContain('MARVIN never fills in or submits any government form')
    expect(out).toContain('href="https://www.apexaccelerators.us/"')
    expect(out).toContain('href="https://www.sba.gov/sbdc"')
    expect(out).toContain('href="https://www.dodsbirsttr.mil/submissions/"')
    expect(out).toContain('data-state="completed"')
    expect(out).toContain('5-14d')
    expect(out).toContain('Next')
  })

  it('an out-of-order step is flagged and its status can still be edited', () => {
    sbir.setStep('sam', 'completed')
    const v = sbir.view()
    const row = renderToStaticMarkup(<StepRowView id="sam" step={v.steps.sam} steps={v.steps} />)
    expect(row).toContain('data-out-of-order')
    expect(row).toContain('Marked done before: LLC Registration, EIN Assignment')
    const button = find(StepRowView({ id: 'sam', step: v.steps.sam, steps: v.steps, onEdit: () => {} }), (n) => n.props?.['data-edit-status'])
    expect(button.props.disabled).toBeFalsy()
  })

  it('the status picker offers Skipped as well as the three working states', () => {
    const v = sbir.view()
    const row = renderToStaticMarkup(<StepRowView id="bank" step={v.steps.bank} steps={v.steps} editing />)
    expect([...row.matchAll(/<option value="([^"]+)"/g)].map((m) => m[1])).toEqual(['pending', 'in-progress', 'completed', 'skipped'])
  })

  it('a renewable step shows its renewal date, and overdue when past', () => {
    sbir.setStep('llc', 'completed')
    sbir.setStep('ein', 'completed')
    sbir.setStep('sam', 'completed', new Date('2026-01-10T00:00:00Z'))
    const soon = sbir.view(new Date('2026-06-01T00:00:00Z'))
    expect(renderToStaticMarkup(<StepRowView id="sam" step={soon.steps.sam} steps={soon.steps} />)).toContain('Renews by 2027-01-10')
    const late = sbir.view(new Date('2027-02-01T00:00:00Z'))
    expect(renderToStaticMarkup(<StepRowView id="sam" step={late.steps.sam} steps={late.steps} />)).toContain('Renewal overdue (was due 2027-01-10)')
  })

  it('16: a failed save comes back as an inline error; the row keeps its prior state', async () => {
    const api = { setStep: vi.fn(async () => { throw new Error("Error invoking remote method 'sbirRegistration:setStep': Error: Unknown state: x") }) }
    const r = await saveStep(api, 'llc', 'x')
    expect(r).toEqual({ error: expect.stringContaining('Unknown state: x') })
    expect(r.error).not.toMatch(/Error invoking remote method/)
    const v = sbir.view()
    const row = renderToStaticMarkup(<StepRowView id="llc" step={v.steps.llc} steps={v.steps} error={r.error} />)
    expect(row).toContain('role="alert"')
    expect(row).toContain('Couldn&#x27;t save: Unknown state: x')
    expect(row).toContain('data-state="pending"')
  })

  it('16: a successful save hands back the new view', async () => {
    const api = { setStep: vi.fn(async (id, state) => ({ id, state })) }
    expect(await saveStep(api, 'llc', 'completed')).toEqual({ view: { id: 'llc', state: 'completed' } })
    expect(api.setStep).toHaveBeenCalledWith('llc', 'completed')
  })

  it('17: the reused Decisions panel shows the stored questions and submits to the local store', async () => {
    const data = sbir.view()
    expect(html(data)).toContain('Business entity type?')
    const onSaved = vi.fn()
    const api = { submitDecisions: vi.fn(async (answers) => { sbir.submitDecisionAnswers(answers); return sbir.view() }) }
    const panel = find(SbirCard({ data, api, onSaved }), (n) => n.type === Decisions)
    expect(panel.props.decisions.questions.map((q) => q.id)).toEqual(['entity-type', 'state'])
    const r = await panel.props.submit({ repo: 'sbir-registration', number: 0, answers: { state: { text: 'Colorado' } } })
    expect(api.submitDecisions).toHaveBeenCalledWith({ state: { text: 'Colorado' } })
    expect(onSaved.mock.calls[0][0].decisions.questions.find((q) => q.id === 'state').answer).toBe('Colorado')
    expect(r).toEqual({ unchanged: true })
  })
})
