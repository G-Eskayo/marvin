import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, writeFileSync, rmSync, mkdirSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import * as sbir from '../electron/main/sbir_registration.js'

let root, saved

const at = (config = {}) => {
  const dir = mkdtempSync(path.join(root, 'inst-'))
  process.env.MARVIN_INSTANCE_DIR = dir
  if (config !== undefined && Object.keys(config).length > 0) {
    const cfgDir = path.join(dir, 'config', 'sbir')
    mkdirSync(cfgDir, { recursive: true })
    writeFileSync(path.join(cfgDir, 'registration.json'), JSON.stringify(config))
  }
  return dir
}

beforeEach(() => {
  root = mkdtempSync(path.join(tmpdir(), 'sbir-test-'))
  saved = { i: process.env.MARVIN_INSTANCE_DIR }
})

afterEach(() => {
  if (saved.i === undefined) delete process.env.MARVIN_INSTANCE_DIR
  else process.env.MARVIN_INSTANCE_DIR = saved.i
  rmSync(root, { recursive: true, force: true })
})

describe('sbir_registration', () => {
  it('task 1: returns disabled when no registration file exists', () => {
    at()
    expect(sbir.isEnabled()).toBe(false)
  })

  it('task 2: returns enabled only when profile.json exists', () => {
    at()
    expect(sbir.isEnabled()).toBe(false)

    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    expect(sbir.isEnabled()).toBe(true)
  })

  it('task 3: loads step state from disk', () => {
    at({ steps: { llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' } } })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const data = sbir.load()
    expect(data.steps.llc.state).toBe('completed')
    expect(data.steps.llc.completedAt).toBe('2026-01-01T00:00:00Z')
  })

  it('task 4: saves registration data with updated timestamp', () => {
    at()
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const result = sbir.save({ steps: { llc: { state: 'completed' } } })
    expect(result.lastUpdated).toBeTruthy()
    expect(new Date(result.lastUpdated).getTime()).toBeGreaterThan(Date.now() - 5000)
  })

  it('task 5: marks a step as completed when setStep is called', () => {
    at()
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    sbir.setStep('llc', 'completed')
    const data = sbir.load()
    expect(data.steps.llc.state).toBe('completed')
    expect(data.steps.llc.completedAt).toBeTruthy()
  })

  it('task 6: throws error for unknown step', () => {
    at()
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    expect(() => sbir.setStep('unknown', 'completed')).toThrow('Unknown step')
  })

  it('task 7: marks steps as next only when dependencies are met', () => {
    at({ steps: { llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' } } })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const result = sbir.view()
    expect(result.steps.llc.isNext).toBe(false)
    expect(result.steps.ein.isNext).toBe(true)
    expect(result.steps.bank.isNext).toBe(false)
  })

  it('task 8: identifies out of order steps', () => {
    at({ steps: { ein: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' } } })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const result = sbir.view()
    expect(result.steps.ein.outOfOrder).toBe(true)
    expect(result.steps.llc.dependenciesMet).toBe(true)
  })

  it('task 9: computes dependencies met correctly', () => {
    at({
      steps: {
        llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' },
        ein: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' }
      }
    })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const result = sbir.view()
    expect(result.steps.bank.dependenciesMet).toBe(true)
    expect(result.steps.sam.dependenciesMet).toBe(true)
    expect(result.steps.cage.dependenciesMet).toBe(false)
  })

  it('task 10: detects renewable steps that are overdue', () => {
    const now = new Date()
    const pastYear = new Date(now.getTime() - 400 * 24 * 60 * 60 * 1000)
    at({
      steps: {
        llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' },
        ein: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' },
        sam: { state: 'completed', completedAt: pastYear.toISOString() }
      }
    })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const result = sbir.view()
    expect(result.steps.sam.renewalOverdue).toBe(true)
    expect(result.steps.llc.renewalOverdue).toBe(false)
  })

  it('task 11: saves decision answers', () => {
    at()
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    sbir.submitDecisionAnswers({ 'entity-type': { choices: ['LLC'] }, 'state': { text: 'CA' } })
    const data = sbir.load()
    expect(data.steps.decisions.answers['entity-type'].choices).toEqual(['LLC'])
    expect(data.steps.decisions.answers['state'].text).toBe('CA')
  })

  it('task 12: creates IPC handlers that return step view', async () => {
    at({ steps: { llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' } } })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const handlers = sbir.createSbirRegistrationHandlers()
    const result = await handlers.get()
    expect(result.enabled).toBe(true)
    expect(result.steps.llc.currentState).toBe('completed')
  })

  it('task 13: setStep IPC handler updates and returns view', async () => {
    at({ enabled: true })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const handlers = sbir.createSbirRegistrationHandlers()
    const result = await handlers.setStep(null, 'llc', 'completed')
    expect(result.steps.llc.currentState).toBe('completed')
    expect(result.steps.ein.isNext).toBe(true)
  })

  it('defect: out-of-order only marks completed steps, not in-progress', () => {
    at({
      steps: {
        ein: { state: 'in-progress' }
      }
    })
    const result = sbir.view()
    expect(result.steps.ein.outOfOrder).toBe(false)
    expect(result.steps.ein.currentState).toBe('in-progress')
  })

  it('defect: out-of-order marks completed steps with unmet dependencies', () => {
    at({
      steps: {
        ein: { state: 'completed' }
      }
    })
    const result = sbir.view()
    expect(result.steps.ein.outOfOrder).toBe(true)
  })

  it('defect: handlers throw when SBIR is disabled', async () => {
    at()
    const handlers = sbir.createSbirRegistrationHandlers()
    await expect(async () => {
      await handlers.setStep(null, 'llc', 'completed')
    }).rejects.toThrow('not enabled')
  })

  it('defect: load() returns enabled based on profile.json presence', () => {
    at()
    const beforeProfile = sbir.load()
    expect(beforeProfile.enabled).toBe(false)

    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const afterProfile = sbir.load()
    expect(afterProfile.enabled).toBe(true)
  })

  it('defect: CAGE code reflects correct lead time and URL', () => {
    const cage = sbir.STEPS.cage
    expect(cage.leadTimeDays).toEqual([1, 1])
    expect(cage.officialUrl).toBe('https://cage.dla.mil')
    expect(cage.description).toContain('issued as part of SAM')
  })

  it('defect: DSIP no longer depends on SBA', () => {
    const dsip = sbir.STEPS.dsip
    expect(dsip.depends).not.toContain('sba')
    expect(dsip.depends).toContain('sam')
  })

  it('defect: SBIR.gov registration step exists', () => {
    expect(sbir.STEPS.sbir).toBeTruthy()
    expect(sbir.STEPS.sbir.name).toBe('SBIR.gov Registration')
  })

  it('defect: only one step marked as next at a time', () => {
    at({ steps: { llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' } } })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    const result = sbir.view()
    const nextSteps = Object.values(result.steps).filter(s => s.isNext)
    expect(nextSteps).toHaveLength(1)
    expect(nextSteps[0].name).toBe('EIN Assignment')
  })

  it('defect: isNext works after setting step back to pending', () => {
    at({ steps: { llc: { state: 'completed', completedAt: '2026-01-01T00:00:00Z' } } })
    // Create profile.json to enable SBIR
    const profilePath = process.env.MARVIN_INSTANCE_DIR + '/config/sbir/profile.json'
    mkdirSync(process.env.MARVIN_INSTANCE_DIR + '/config/sbir', { recursive: true })
    writeFileSync(profilePath, JSON.stringify({}))

    // Complete EIN
    sbir.setStep('ein', 'completed')
    let result = sbir.view()
    expect(result.steps.bank.isNext).toBe(true)
    expect(result.steps.sam.isNext).toBe(false)

    // Set EIN back to pending
    sbir.setStep('ein', 'pending')
    result = sbir.view()
    expect(result.steps.ein.isNext).toBe(true)
    expect(result.steps.bank.isNext).toBe(false)
  })
})
