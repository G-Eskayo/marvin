import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'fs'
import path from 'path'
import { instancePath } from './instance.js'
import { parseDecisions, applyAnswers, summarizeDecisions } from '../../webhook-server/decisions.js'

// SBIR registration checklist (marvin#1167): the steps before a company can submit an SBIR proposal, each with its
// state, what it needs, its typical lead time and, for renewable ones, when it renews. MARVIN only tracks what the
// owner records: it never fills in or submits a government form.
//
// State lives in the private instance at config/sbir/registration.json. The card exists only when the research-desk
// pack is set up (config/sbir/profile.json present, the same signal sbir_monitor.py uses).

export const HELP_LINKS = {
  apex: { title: 'APEX Accelerator', url: 'https://www.apexaccelerators.us/' },
  sbdc: { title: 'SBDC', url: 'https://www.sba.gov/sbdc' }
}

export const STEPS = {
  llc: {
    name: 'LLC Registration',
    depends: [],
    leadTimeDays: [1, 7],
    officialUrl: 'https://www.sba.gov/business-guides/launch-your-business/choose-business-structure',
    renewable: false,
    description: 'Form the company with your state (a new single-member LLC)'
  },
  ein: {
    name: 'EIN Assignment',
    depends: ['llc'],
    leadTimeDays: [0, 1],
    officialUrl: 'https://www.irs.gov/ein',
    renewable: false,
    description: 'Get an Employer Identification Number from the IRS'
  },
  bank: {
    name: 'Business Bank Account',
    depends: ['llc', 'ein'],
    leadTimeDays: [1, 3],
    officialUrl: 'https://www.sba.gov/business-guides/manage-your-business/open-business-bank-account',
    renewable: false,
    description: 'Open a business bank account (SAM.gov asks for it for payments)'
  },
  sam: {
    name: 'SAM.gov Registration (UEI)',
    depends: ['llc', 'ein'],
    leadTimeDays: [5, 14],
    officialUrl: 'https://sam.gov',
    renewable: true,
    description: 'Register on SAM.gov to get a UEI; renew every year'
  },
  cage: {
    name: 'CAGE Code',
    depends: ['sam'],
    leadTimeDays: [1, 1],
    officialUrl: 'https://cage.dla.mil',
    renewable: false,
    description: 'Commercial and Government Entity code, assigned during SAM registration'
  },
  sbaRegistry: {
    name: 'SBA Company Registry',
    depends: ['sam'],
    leadTimeDays: [1, 3],
    officialUrl: 'https://www.sbir.gov/registration',
    renewable: false,
    description: 'Register on SBIR.gov (needs the UEI) to get the SBC Control ID every SBIR proposal asks for'
  },
  dsip: {
    name: 'DSIP Account',
    depends: ['sam', 'sbaRegistry'],
    leadTimeDays: [1, 7],
    officialUrl: 'https://www.dodsbirsttr.mil/submissions/',
    renewable: false,
    description: "Set up the firm on DoD's SBIR/STTR submission portal (UEI, CAGE and SBC Control ID)"
  }
}

export const STEP_ORDER = ['llc', 'ein', 'bank', 'sam', 'cage', 'sbaRegistry', 'dsip']
export const STATES = ['pending', 'in-progress', 'completed', 'skipped']
const RENEWAL_DAYS = 365
const DAY_MS = 24 * 60 * 60 * 1000

export const DEFAULT_DECISIONS_BODY = `## Decisions
<!-- marvin:decisions -->
### entity-type: Business entity type?
- [ ] LLC
- [ ] C-Corp
- [ ] S-Corp
- [ ] Other

### state: Which state is the company formed in? (text)
`

const dir = () => instancePath('config', 'sbir')
const registrationPath = () => path.join(dir(), 'registration.json')
const isPlainObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)
const isKnownStep = (id) => Object.prototype.hasOwnProperty.call(STEPS, id)

export function isEnabled() {
  return existsSync(path.join(dir(), 'profile.json'))
}

function assertEnabled() {
  if (!isEnabled()) throw new Error('SBIR registration is not enabled (no instance/config/sbir/profile.json)')
}

function validDate(v) {
  if (typeof v !== 'string') return null
  const t = Date.parse(v)
  return Number.isNaN(t) ? null : new Date(t).toISOString()
}

// The stored file, normalised. A broken file (bad JSON, conflict markers left by two Macs editing it, a wrong shape)
// reads as a fresh checklist instead of throwing; a step the catalog dropped is ignored, one it added defaults.
function read() {
  let raw = {}
  try {
    raw = JSON.parse(readFileSync(registrationPath(), 'utf8'))
  } catch {
    raw = {}
  }
  if (!isPlainObject(raw)) raw = {}
  const savedSteps = isPlainObject(raw.steps) ? raw.steps : {}
  const steps = {}
  for (const id of STEP_ORDER) {
    const s = isPlainObject(savedSteps[id]) ? savedSteps[id] : {}
    steps[id] = { state: STATES.includes(s.state) ? s.state : 'pending', completedAt: validDate(s.completedAt) }
  }
  const body = typeof raw.decisionsBody === 'string' && parseDecisions(raw.decisionsBody).present
    ? raw.decisionsBody
    : DEFAULT_DECISIONS_BODY
  return { steps, decisionsBody: body }
}

function write(data) {
  mkdirSync(dir(), { recursive: true })
  const out = { steps: data.steps, decisionsBody: data.decisionsBody, lastUpdated: new Date().toISOString() }
  writeFileSync(registrationPath(), JSON.stringify(out, null, 2))
  return out
}

// Record a step's state. Never blocks an out-of-order step (the view flags it). The renewal clock (completedAt) starts
// when a step becomes completed and is kept while it stays completed or goes back in progress (a renewal under way);
// marking it pending clears it.
export function setStep(stepName, state, now = new Date()) {
  assertEnabled()
  if (!isKnownStep(stepName)) throw new Error(`Unknown step: ${stepName}`)
  if (!STATES.includes(state)) throw new Error(`Unknown state: ${state} (one of ${STATES.join(', ')})`)
  const data = read()
  const prev = data.steps[stepName]
  let completedAt = prev.completedAt
  if (state === 'completed' && prev.state !== 'completed') completedAt = now.toISOString()
  if (state === 'pending') completedAt = null
  data.steps[stepName] = { state, completedAt }
  return write(data)
}

// The owner's Decisions answers (entity type, state), written into the stored body by the same writer GitHub PRs use.
export function submitDecisionAnswers(answers) {
  assertEnabled()
  const data = read()
  data.decisionsBody = applyAnswers(data.decisionsBody, isPlainObject(answers) ? answers : {})
  return write(data)
}

const met = (s) => s.state === 'completed' || s.state === 'skipped'

export function view(now = new Date()) {
  if (!isEnabled()) return { enabled: false }
  const data = read()
  const steps = {}
  let next = null
  for (const id of STEP_ORDER) {
    const def = STEPS[id]
    const s = data.steps[id]
    const dependenciesMet = def.depends.every((dep) => met(data.steps[dep]))
    const isNext = next === null && !met(s) && dependenciesMet
    if (isNext) next = id
    const clockRuns = def.renewable && s.completedAt && (s.state === 'completed' || s.state === 'in-progress')
    const renewsOn = clockRuns ? new Date(Date.parse(s.completedAt) + RENEWAL_DAYS * DAY_MS).toISOString() : null
    steps[id] = {
      ...def,
      state: s.state,
      completedAt: s.completedAt,
      dependenciesMet,
      isNext,
      outOfOrder: s.state === 'completed' && !dependenciesMet,
      renewsOn,
      renewalOverdue: renewsOn !== null && Date.parse(renewsOn) < now.getTime()
    }
  }
  return { enabled: true, order: STEP_ORDER, steps, next, helpLinks: HELP_LINKS, decisions: summarizeDecisions(data.decisionsBody) }
}

// The 'sbir' file watch. The directory is made first so the watch is live before the pack is turned on; profile.json
// is watched too, so turning the pack on shows the card without a restart. Null if the directory can't be made.
export function watchTarget() {
  try {
    mkdirSync(dir(), { recursive: true })
  } catch {
    return null
  }
  return { dir: dir(), match: (n) => n === 'registration.json' || n === 'profile.json' }
}

export function createSbirRegistrationHandlers() {
  return {
    get: async () => view(),
    setStep: async (_event, stepName, state) => {
      setStep(stepName, state)
      return view()
    },
    submitDecisions: async (_event, answers) => {
      submitDecisionAnswers(answers)
      return view()
    }
  }
}
