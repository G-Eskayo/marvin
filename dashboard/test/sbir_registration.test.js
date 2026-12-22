import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, writeFileSync, readFileSync, rmSync, mkdirSync, existsSync, statSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import * as sbir from '../electron/main/sbir_registration.js'
import { parseDecisions } from '../webhook-server/decisions.js'

// Every test runs against a temp instance dir (MARVIN_INSTANCE_DIR), never the real instance.
let root, saved, inst

const cfg = (...p) => path.join(inst, 'config', 'sbir', ...p)
const regFile = () => cfg('registration.json')
const enable = () => { mkdirSync(cfg(), { recursive: true }); writeFileSync(cfg('profile.json'), '{}') }
const writeReg = (text) => { mkdirSync(cfg(), { recursive: true }); writeFileSync(regFile(), typeof text === 'string' ? text : JSON.stringify(text)) }
const readReg = () => JSON.parse(readFileSync(regFile(), 'utf8'))
const DAY = 24 * 60 * 60 * 1000

beforeEach(() => {
  root = mkdtempSync(path.join(tmpdir(), 'sbir-test-'))
  saved = process.env.MARVIN_INSTANCE_DIR
  inst = path.join(root, 'instance')
  mkdirSync(inst)
  process.env.MARVIN_INSTANCE_DIR = inst
})

afterEach(() => {
  if (saved === undefined) delete process.env.MARVIN_INSTANCE_DIR
  else process.env.MARVIN_INSTANCE_DIR = saved
  rmSync(root, { recursive: true, force: true })
})

describe('catalog', () => {
  it('is the seven steps the ticket names, in order', () => {
    expect(sbir.STEP_ORDER).toEqual(['llc', 'ein', 'bank', 'sam', 'cage', 'sbaRegistry', 'dsip'])
    expect(Object.keys(sbir.STEPS).sort()).toEqual([...sbir.STEP_ORDER].sort())
  })

  it('every dependency names a step that comes earlier', () => {
    sbir.STEP_ORDER.forEach((id, i) => {
      for (const dep of sbir.STEPS[id].depends) expect(sbir.STEP_ORDER.indexOf(dep)).toBeGreaterThanOrEqual(0)
      for (const dep of sbir.STEPS[id].depends) expect(sbir.STEP_ORDER.indexOf(dep)).toBeLessThan(i)
    })
  })

  it('the SBA step is the SBIR.gov Company Registry (an SBIR prerequisite), not the 8(a) program', () => {
    const s = sbir.STEPS.sbaRegistry
    expect(s.officialUrl).toBe('https://www.sbir.gov/registration')
    expect(s.depends).toContain('sam')
    expect(JSON.stringify(sbir.STEPS)).not.toMatch(/8\(a\)|sba\.gov\/8a/)
  })

  it("DSIP is DoD's portal and needs the SBA registry's SBC Control ID", () => {
    expect(new URL(sbir.STEPS.dsip.officialUrl).hostname).toBe('www.dodsbirsttr.mil')
    expect(sbir.STEPS.dsip.depends).toEqual(expect.arrayContaining(['sam', 'sbaRegistry']))
  })

  it('help links go to the APEX Accelerator locator and the SBDC finder', () => {
    expect(new URL(sbir.HELP_LINKS.apex.url).hostname).toBe('www.apexaccelerators.us')
    expect(sbir.HELP_LINKS.sbdc.url).toBe('https://www.sba.gov/sbdc')
  })
})

describe('enabled only with the research-desk profile', () => {
  it('1: disabled with no profile.json; view() says so and creates nothing', () => {
    expect(sbir.isEnabled()).toBe(false)
    expect(sbir.view()).toEqual({ enabled: false })
    expect(existsSync(path.join(inst, 'config'))).toBe(false)
  })

  it('13: every write handler refuses when disabled, without touching the filesystem', async () => {
    const h = sbir.createSbirRegistrationHandlers()
    await expect(h.setStep(null, 'llc', 'completed')).rejects.toThrow(/not enabled/)
    await expect(h.submitDecisions(null, { 'entity-type': { choices: ['LLC'] } })).rejects.toThrow(/not enabled/)
    expect(existsSync(path.join(inst, 'config'))).toBe(false)
    expect(await h.get()).toEqual({ enabled: false })
  })
})

describe('reading the checklist', () => {
  beforeEach(enable)

  it('2: first run gives every step not started, the default Decisions, and writes nothing', () => {
    const v = sbir.view()
    expect(v.enabled).toBe(true)
    expect(sbir.STEP_ORDER.map((id) => v.steps[id].state)).toEqual(sbir.STEP_ORDER.map(() => 'pending'))
    expect(v.decisions.questions.map((q) => q.id)).toEqual(['entity-type', 'state'])
    expect(existsSync(regFile())).toBe(false)
  })

  it.each([
    ['broken JSON', '{nope'],
    ['git conflict markers (two Macs edited it)', '<<<<<<< HEAD\n{"steps":{}}\n=======\n{"steps":{"llc":{"state":"completed"}}}\n>>>>>>> origin/main\n'],
    ['JSON that is not an object', '[1,2,3]'],
    ['steps that is not an object', '{"steps":"llc"}'],
    ['a null file', 'null']
  ])('3: %s falls back to safe defaults, never throws', (_name, text) => {
    writeReg(text)
    const v = sbir.view()
    expect(sbir.STEP_ORDER.every((id) => v.steps[id].state === 'pending')).toBe(true)
    expect(v.decisions.present).toBe(true)
  })

  it('4: an older save missing some steps keeps what it has and defaults the rest', () => {
    writeReg({ steps: { llc: { state: 'completed', completedAt: '2026-01-01T00:00:00.000Z' }, retired: { state: 'completed' } } })
    const v = sbir.view()
    expect(v.steps.llc.state).toBe('completed')
    expect(v.steps.llc.completedAt).toBe('2026-01-01T00:00:00.000Z')
    expect(v.steps.dsip.state).toBe('pending')
    expect(v.steps.retired).toBeUndefined()
  })

  it('an unknown state on disk reads as pending, not as a state the card cannot show', () => {
    writeReg({ steps: { llc: { state: 'bogus' } } })
    expect(sbir.view().steps.llc.state).toBe('pending')
  })

  it('6: a hand-edited bad date never crashes and never flags a renewal', () => {
    writeReg({ steps: { llc: { state: 'completed' }, ein: { state: 'completed' }, sam: { state: 'completed', completedAt: 'not-a-date' } } })
    const v = sbir.view()
    expect(v.steps.sam.completedAt).toBeNull()
    expect(v.steps.sam.renewalOverdue).toBe(false)
    expect(v.steps.sam.renewsOn).toBeNull()
  })
})

describe('recording a step', () => {
  beforeEach(enable)

  it.each(['pending', 'in-progress', 'completed', 'skipped'])('saves the state %s', (state) => {
    sbir.setStep('llc', state)
    expect(readReg().steps.llc.state).toBe(state)
  })

  it('5: an unknown step or state throws and writes nothing', () => {
    expect(() => sbir.setStep('not-a-step', 'completed')).toThrow(/Unknown step/)
    expect(() => sbir.setStep('llc', 'bogus')).toThrow(/Unknown state/)
    expect(() => sbir.setStep('llc', '')).toThrow(/Unknown state/)
    expect(() => sbir.setStep('llc', undefined)).toThrow(/Unknown state/)
    expect(() => sbir.setStep('__proto__', 'completed')).toThrow(/Unknown step/)
    expect(existsSync(regFile())).toBe(false)
  })

  it('a refused write leaves an existing file byte-for-byte as it was', () => {
    sbir.setStep('llc', 'completed')
    const before = readFileSync(regFile(), 'utf8')
    expect(() => sbir.setStep('llc', 'done')).toThrow()
    expect(readFileSync(regFile(), 'utf8')).toBe(before)
  })

  it('completing stamps completedAt; re-saving completed keeps the first stamp (the renewal clock)', () => {
    sbir.setStep('sam', 'completed', new Date('2026-01-10T00:00:00Z'))
    sbir.setStep('sam', 'completed', new Date('2026-06-10T00:00:00Z'))
    expect(readReg().steps.sam.completedAt).toBe('2026-01-10T00:00:00.000Z')
  })

  it('moving off completed keeps completedAt (a renewal under way is still overdue); completing again restarts it', () => {
    sbir.setStep('sam', 'completed', new Date('2026-01-10T00:00:00Z'))
    sbir.setStep('sam', 'in-progress', new Date('2027-02-01T00:00:00Z'))
    expect(readReg().steps.sam.completedAt).toBe('2026-01-10T00:00:00.000Z')
    sbir.setStep('sam', 'completed', new Date('2027-02-05T00:00:00Z'))
    expect(readReg().steps.sam.completedAt).toBe('2027-02-05T00:00:00.000Z')
  })

  it('a step marked pending loses its stamp: it was never really done', () => {
    sbir.setStep('sam', 'completed', new Date('2026-01-10T00:00:00Z'))
    sbir.setStep('sam', 'pending')
    expect(readReg().steps.sam.completedAt).toBeNull()
  })

  it('setStep on a corrupted file replaces it with a clean one instead of throwing', () => {
    writeReg('<<<<<<< HEAD\n')
    sbir.setStep('llc', 'completed')
    expect(readReg().steps.llc.state).toBe('completed')
  })

  it('setStep keeps the stored Decisions answers', () => {
    sbir.submitDecisionAnswers({ 'entity-type': { choices: ['LLC'] } })
    sbir.setStep('llc', 'completed')
    const q = sbir.view().decisions.questions.find((x) => x.id === 'entity-type')
    expect(q.options.find((o) => o.label === 'LLC').checked).toBe(true)
  })
})

describe('the computed view', () => {
  beforeEach(enable)
  const set = (steps) => writeReg({ steps })

  it('8: a step done out of order is saved as given and flagged, never blocked', () => {
    sbir.setStep('sam', 'completed')
    const v = sbir.view()
    expect(v.steps.sam.state).toBe('completed')
    expect(v.steps.sam.outOfOrder).toBe(true)
    expect(v.steps.llc.outOfOrder).toBe(false)
  })

  it('an in-progress step with unmet dependencies is not out of order', () => {
    set({ sam: { state: 'in-progress' } })
    expect(sbir.view().steps.sam.outOfOrder).toBe(false)
  })

  it('9: a skipped step counts as met for the steps after it', () => {
    set({ llc: { state: 'completed' }, ein: { state: 'completed' }, bank: { state: 'skipped' }, sam: { state: 'skipped' } })
    const v = sbir.view()
    expect(v.steps.cage.dependenciesMet).toBe(true)
    expect(v.steps.cage.isNext).toBe(true)
    expect(v.steps.bank.isNext).toBe(false)
  })

  it('11: next is the first unfinished step whose dependencies are met; only one', () => {
    set({ llc: { state: 'completed' } })
    const v = sbir.view()
    expect(sbir.STEP_ORDER.filter((id) => v.steps[id].isNext)).toEqual(['ein'])
    expect(v.next).toBe('ein')
  })

  it('11: nothing is next once every step is done or skipped', () => {
    set(Object.fromEntries(sbir.STEP_ORDER.map((id, i) => [id, { state: i % 2 ? 'skipped' : 'completed' }])))
    const v = sbir.view()
    expect(v.next).toBeNull()
    expect(sbir.STEP_ORDER.some((id) => v.steps[id].isNext)).toBe(false)
  })

  it('a step whose dependency is in progress is not next', () => {
    set({ llc: { state: 'in-progress' } })
    expect(sbir.view().next).toBe('llc')
  })

  it('10: a renewable step a year past completion is overdue; a day before it is not', () => {
    const now = new Date('2027-03-01T00:00:00Z')
    const done = (ms) => new Date(now.getTime() - ms).toISOString()
    set({ llc: { state: 'completed' }, ein: { state: 'completed' }, sam: { state: 'completed', completedAt: done(366 * DAY) } })
    expect(sbir.view(now).steps.sam.renewalOverdue).toBe(true)
    set({ llc: { state: 'completed' }, ein: { state: 'completed' }, sam: { state: 'completed', completedAt: done(364 * DAY) } })
    const v = sbir.view(now)
    expect(v.steps.sam.renewalOverdue).toBe(false)
    expect(v.steps.sam.renewsOn).toBe(new Date(new Date(done(364 * DAY)).getTime() + 365 * DAY).toISOString())
  })

  it('10: a non-renewable step never flags, however old', () => {
    set({ llc: { state: 'completed', completedAt: '2000-01-01T00:00:00.000Z' } })
    const v = sbir.view(new Date('2027-01-01T00:00:00Z'))
    expect(v.steps.llc.renewalOverdue).toBe(false)
    expect(v.steps.llc.renewsOn).toBeNull()
  })

  it('10: a pending step with a stale stamp on disk does not flag a renewal', () => {
    set({ sam: { state: 'pending', completedAt: '2000-01-01T00:00:00.000Z' } })
    expect(sbir.view().steps.sam.renewalOverdue).toBe(false)
  })
})

describe('12: Decisions go through the real parser and writer', () => {
  beforeEach(enable)

  it('the default body is a valid Decisions block: entity type (one answer) and state (text)', () => {
    const parsed = parseDecisions(sbir.DEFAULT_DECISIONS_BODY)
    expect(parsed.problems).toEqual([])
    expect(parsed.questions.map((q) => [q.id, q.kind, q.required])).toEqual([['entity-type', 'single', true], ['state', 'text', true]])
  })

  it('answers are written into the stored body and read back by a fresh load', () => {
    sbir.submitDecisionAnswers({ 'entity-type': { choices: ['LLC'] }, state: { text: 'Colorado' } })
    const body = readReg().decisionsBody
    expect(body).toContain('- [x] LLC')
    expect(body).toContain('> **Answer:** Colorado')
    const qs = sbir.view().decisions.questions
    expect(qs.find((q) => q.id === 'state').answer).toBe('Colorado')
    expect(qs.find((q) => q.id === 'entity-type').options.filter((o) => o.checked).map((o) => o.label)).toEqual(['LLC'])
  })

  it('the view lists the required questions still unanswered, so the panel never says all are answered too early', () => {
    expect(sbir.view().decisions.pending).toEqual(['entity-type', 'state'])
    sbir.submitDecisionAnswers({ 'entity-type': { choices: ['LLC'] } })
    expect(sbir.view().decisions.pending).toEqual(['state'])
    sbir.submitDecisionAnswers({ state: { text: 'Colorado' } })
    expect(sbir.view().decisions.pending).toEqual([])
  })

  it('a second answer replaces the first', () => {
    sbir.submitDecisionAnswers({ 'entity-type': { choices: ['LLC'] } })
    sbir.submitDecisionAnswers({ 'entity-type': { choices: ['C-Corp'] } })
    const q = sbir.view().decisions.questions.find((x) => x.id === 'entity-type')
    expect(q.options.filter((o) => o.checked).map((o) => o.label)).toEqual(['C-Corp'])
  })

  it('submitting keeps the recorded steps', () => {
    sbir.setStep('llc', 'completed')
    sbir.submitDecisionAnswers({ state: { text: 'Colorado' } })
    expect(readReg().steps.llc.state).toBe('completed')
  })

  it('a stored body that lost its Decisions section is replaced by the default rather than failing', () => {
    writeReg({ steps: {}, decisionsBody: 'just text' })
    expect(sbir.view().decisions.present).toBe(true)
    sbir.submitDecisionAnswers({ state: { text: 'Colorado' } })
    expect(readReg().decisionsBody).toContain('> **Answer:** Colorado')
  })
})

describe('watching for changes', () => {
  it('creates config/sbir so the watch is live before the pack is turned on', () => {
    const t = sbir.watchTarget()
    expect(t.dir).toBe(cfg())
    expect(statSync(cfg()).isDirectory()).toBe(true)
  })

  it('fires on the checklist and on the profile (turning the pack on), nothing else', () => {
    const { match } = sbir.watchTarget()
    expect(match('registration.json')).toBe(true)
    expect(match('profile.json')).toBe(true)
    expect(match('registration.json.tmp')).toBe(false)
    expect(match('notes.md')).toBe(false)
  })

  it('returns null instead of throwing when the directory cannot be made', () => {
    writeFileSync(path.join(inst, 'config'), 'a file where the dir should be')
    expect(sbir.watchTarget()).toBeNull()
  })
})
