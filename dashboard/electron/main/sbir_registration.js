import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'fs'
import path from 'path'
import { instancePath } from './instance.js'

// SBIR registration tracking: steps toward registering for Small Business Innovation Research programs.
// Each step has a name, dependencies, lead time, and official URL for more information.

export const HELP_LINKS = {
  apex: { title: 'APEX Accelerator', url: 'https://www.sbir.gov/apex' },
  sbdc: { title: 'SBDC', url: 'https://www.sba.gov/sbdc' }
}

export const STEPS = {
  llc: {
    name: 'LLC Registration',
    depends: [],
    leadTimeDays: [1, 7],
    officialUrl: 'https://www.sba.gov/business-guides/launch-your-business/choose-business-structure',
    renewable: false,
    description: 'Register your business as a Limited Liability Company'
  },
  ein: {
    name: 'EIN Assignment',
    depends: ['llc'],
    leadTimeDays: [0, 1],
    officialUrl: 'https://www.irs.gov/ein',
    renewable: false,
    description: 'Obtain an Employer Identification Number from the IRS'
  },
  bank: {
    name: 'Business Bank Account',
    depends: ['llc', 'ein'],
    leadTimeDays: [1, 3],
    officialUrl: 'https://www.sba.gov/business-guides/manage-your-business/open-business-bank-account',
    renewable: false,
    description: 'Open a business bank account'
  },
  sam: {
    name: 'SAM Registration',
    depends: ['llc', 'ein'],
    leadTimeDays: [5, 14],
    officialUrl: 'https://sam.gov',
    renewable: true,
    description: 'Register on SAM.gov to do business with the federal government'
  },
  cage: {
    name: 'CAGE Code',
    depends: ['sam'],
    leadTimeDays: [1, 1],
    officialUrl: 'https://cage.dla.mil',
    renewable: false,
    description: 'Get a Commercial and Government Entity code (issued as part of SAM registration)'
  },
  sba: {
    name: 'SBA 8(a) Program',
    depends: ['sam'],
    leadTimeDays: [30, 60],
    officialUrl: 'https://www.sba.gov/8a',
    renewable: true,
    description: 'Apply for SBA 8(a) business development program'
  },
  dsip: {
    name: 'DSIP Certification',
    depends: ['sam'],
    leadTimeDays: [14, 30],
    officialUrl: 'https://www.sbir.gov/nodes/submission-portal',
    renewable: true,
    description: 'Register on the SBIR submission portal for DSIP-eligible programs'
  },
  sbir: {
    name: 'SBIR.gov Registration',
    depends: ['sam'],
    leadTimeDays: [1, 3],
    officialUrl: 'https://www.sbir.gov/registration',
    renewable: false,
    description: 'Register your company on SBIR.gov'
  }
}

const STEPS_ORDER = ['llc', 'ein', 'bank', 'sam', 'cage', 'sba', 'dsip', 'sbir']

export const DEFAULT_DECISIONS_BODY = `## Decisions
<!-- marvin:decisions -->
### entity-type: Business entity type? (single)
- [ ] LLC
- [ ] C-Corp
- [ ] S-Corp
- [ ] Other

### state: Which state? (text)
`

function getRegistrationPath() {
  return instancePath('config', 'sbir', 'registration.json')
}

function getProfilePath() {
  return instancePath('config', 'sbir', 'profile.json')
}

function ensureDir() {
  const dir = path.dirname(getRegistrationPath())
  if (!existsSync(dir)) {
    mkdirSync(dir, { recursive: true })
  }
}

function readRegistrationFile() {
  try {
    return JSON.parse(readFileSync(getRegistrationPath(), 'utf8'))
  } catch {
    return { steps: {} }
  }
}

export function isEnabled() {
  return existsSync(getProfilePath())
}

export function load() {
  const data = readRegistrationFile()
  return {
    enabled: isEnabled(),
    steps: data.steps || {},
    lastUpdated: data.lastUpdated || null
  }
}

export function save(data) {
  if (!isEnabled()) {
    throw new Error('SBIR registration is not enabled')
  }
  ensureDir()
  const current = readRegistrationFile()
  const updated = {
    steps: data.steps || current.steps || {},
    lastUpdated: new Date().toISOString()
  }
  writeFileSync(getRegistrationPath(), JSON.stringify(updated, null, 2))
  return updated
}

export function setStep(stepName, state) {
  if (!isEnabled()) {
    throw new Error('SBIR registration is not enabled')
  }
  if (!STEPS_ORDER.includes(stepName)) {
    throw new Error(`Unknown step: ${stepName}`)
  }
  const data = load()
  data.steps[stepName] = {
    ...data.steps[stepName],
    state: state || 'pending',
    completedAt: state === 'completed' ? new Date().toISOString() : null
  }
  return save(data)
}

export function submitDecisionAnswers(answers) {
  if (!isEnabled()) {
    throw new Error('SBIR registration is not enabled')
  }
  const data = load()
  data.steps = {
    ...data.steps,
    decisions: {
      answers: answers || {},
      submittedAt: new Date().toISOString()
    }
  }
  return save(data)
}

export function view() {
  const data = load()
  const now = new Date()
  const steps = {}
  let nextStepFound = false

  STEPS_ORDER.forEach((stepName) => {
    const stepDef = STEPS[stepName]
    const stepState = data.steps[stepName] || {}
    const depends = stepDef.depends || []

    // Check if dependencies are completed
    const dependenciesMet = depends.every((dep) => data.steps[dep]?.state === 'completed')
    // Only the first non-completed step with met dependencies is "next"
    const isNext = !nextStepFound && stepState.state !== 'completed' && dependenciesMet
    if (isNext) nextStepFound = true

    // Calculate if renewal is overdue
    let renewalOverdue = false
    if (stepDef.renewable && stepState.completedAt) {
      const completed = new Date(stepState.completedAt)
      // Assume 1 year renewal period (can be customized per step)
      const renewalDue = new Date(completed.getTime() + 365 * 24 * 60 * 60 * 1000)
      renewalOverdue = renewalDue < now
    }

    // Check if out of order (marked completed before dependencies met)
    const outOfOrder = stepState.state === 'completed' && !dependenciesMet

    steps[stepName] = {
      ...stepDef,
      currentState: stepState.state || 'pending',
      completedAt: stepState.completedAt || null,
      dependenciesMet,
      isNext,
      renewalOverdue,
      outOfOrder
    }
  })

  return {
    enabled: data.enabled,
    steps,
    decisions: data.steps.decisions || { answers: {} }
  }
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
