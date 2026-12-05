import { describe, it, expect } from 'vitest'
import { mkdtempSync, writeFileSync, rmSync, mkdirSync, utimesSync } from 'fs'
import { tmpdir } from 'os'
import path from 'path'
import { buildBootData, createBootGate, STALE_MINUTES, ageLabel } from '../electron/main/boot_data.js'

// The boot's verdict banner says "ALL SYSTEMS NOMINAL" at every launch, so these tests try hard to make it lie:
// stale snapshots, an `overall: green` that still holds red checks, missing or corrupt files, unknown severities.
// Everything runs against a temp tree, never the real ~/.claude (see the 2026-10-09 logs wipe).

const NOW = new Date('2026-10-14T17:00:00Z')
const minutesAgo = (m) => new Date(NOW.getTime() - m * 60_000).toISOString()
const check = (id, severity, label = id, detail = '') => ({ id, label, severity, detail })

function tree({ health, memoryIndex = '- [A](a.md) — x\n- [B](b.md) — y\n', memoryFiles = ['a.md', 'b.md'], skills = ['tdd', 'diagnose'], handoffs = [], registry = {}, selfId = null } = {}) {
  const root = mkdtempSync(path.join(tmpdir(), 'boot-data-'))
  const p = {
    healthPath: path.join(root, 'logs', 'health-status.json'),
    memoryDir: path.join(root, 'memory'),
    skillsDir: path.join(root, 'skills'),
    handoffsDir: path.join(root, 'handoffs'),
    registry,
    selfId
  }
  for (const d of [path.dirname(p.healthPath), p.memoryDir, p.skillsDir, p.handoffsDir]) mkdirSync(d, { recursive: true })
  if (health !== undefined) writeFileSync(p.healthPath, typeof health === 'string' ? health : JSON.stringify(health))
  if (memoryIndex !== null) writeFileSync(path.join(p.memoryDir, 'MEMORY.md'), '# Memory Index\n\n' + memoryIndex)
  for (const f of memoryFiles) writeFileSync(path.join(p.memoryDir, f), 'x')
  for (const s of skills) { mkdirSync(path.join(p.skillsDir, s)); writeFileSync(path.join(p.skillsDir, s, 'SKILL.md'), 'x') }
  handoffs.forEach(([name, mtime]) => {
    const f = path.join(p.handoffsDir, name); writeFileSync(f, 'x'); utimesSync(f, mtime, mtime)
  })
  return { ...p, now: NOW, done: () => rmSync(root, { recursive: true, force: true }) }
}

const GREEN = (extra = []) => ({
  generated_at: minutesAgo(5), overall: 'green',
  checks: [
    check('repo:sync:~/.claude@macbook-pro-1', 'green', '~/.claude sync -- macbook-pro-1'),
    check('repo:sync:~/.claude@mac-mini-1', 'green', '~/.claude sync -- mac-mini-1'),
    check('machine:mac-mini-1', 'green', 'Machine: mac-mini-1'),
    check('disk:space@mac-mini-1', 'green', 'Disk space -- mac-mini-1', '120 GiB free of 228 (52%)'),
    check('jobs:exit@mac-mini-1', 'green', 'Scheduled jobs -- mac-mini-1', 'all jobs exited cleanly'),
    check('main:green', 'green', 'Main is green', 'main @ abc1234: 2143 passed, 9 skipped in 331.58s (0:05:31)'),
    ...extra
  ]
})
const line = (data, chip) => data.lines.find((l) => l.chip === chip)

describe('the verdict: ALL SYSTEMS NOMINAL only when it is true', () => {
  it('is nominal when health says green, every check is green, and the snapshot is fresh', () => {
    const t = tree({ health: GREEN() })
    const d = buildBootData(t)
    expect(d.verdict).toEqual({ nominal: true, tone: 'nominal', text: 'ALL SYSTEMS NOMINAL' })
    t.done()
  })

  it('is NOT nominal when the snapshot is older than the stale limit, and says so with a STALE line', () => {
    const t = tree({ health: { ...GREEN(), generated_at: minutesAgo(STALE_MINUTES + 1) } })
    const d = buildBootData(t)
    expect(d.verdict.nominal).toBe(false)
    expect(d.verdict.text).not.toMatch(/NOMINAL/)
    const staleLine = line(d, 'STALE')
    expect(staleLine.text).toMatch(/AGE · /)
    expect(staleLine.level).toBe('yellow')
    t.done()
  })

  it('is NOT nominal when overall claims green but a check inside is red (trust the worst check, not the summary)', () => {
    const t = tree({ health: GREEN([check('disk:space@macbook-pro-1', 'red', 'Disk space -- macbook-pro-1')]) })
    const d = buildBootData(t)
    expect(d.verdict).toMatchObject({ nominal: false, tone: 'issues', text: '1 CRITICAL · OPEN HEALTH' })
    t.done()
  })

  it('a warning alone also blocks nominal, and counts are pluralised correctly', () => {
    const one = tree({ health: { ...GREEN([check('x', 'yellow')]), overall: 'yellow' } })
    expect(buildBootData(one).verdict.text).toBe('1 WARNING · OPEN HEALTH')
    one.done()
    const many = tree({ health: { ...GREEN([check('a', 'red'), check('b', 'red'), check('c', 'yellow'), check('d', 'yellow')]), overall: 'red' } })
    expect(buildBootData(many).verdict.text).toBe('2 CRITICAL · 2 WARNINGS · OPEN HEALTH')
    many.done()
  })

  it('a missing health file is unknown, never green', () => {
    const t = tree({})
    const d = buildBootData(t)
    expect(d.verdict).toEqual({ nominal: false, tone: 'unknown', text: 'HEALTH UNKNOWN · OPEN HEALTH' })
    expect(d.feed).toEqual([])
    expect(line(d, 'SYNC').level).not.toBe('green')
    expect(line(d, 'LINK').level).not.toBe('green')
    t.done()
  })

  it('a corrupt or wrongly-shaped health file is unknown, never green, and never throws', () => {
    for (const bad of ['{not json', '[]', '{"overall":"green","checks":"lots"}', '{"overall":"green","checks":[null, 7, "x"]}']) {
      const t = tree({ health: bad })
      const d = buildBootData(t)
      expect(d.verdict.nominal).toBe(false)
      t.done()
    }
  })

  it('a check with an unknown or missing severity counts as a warning, not green', () => {
    const t = tree({ health: GREEN([{ id: 'weird', label: 'Weird', severity: 'purple' }, { id: 'none', label: 'None' }]) })
    const d = buildBootData(t)
    expect(d.verdict.nominal).toBe(false)
    expect(d.counts.yellow).toBe(2)
    expect(d.feed.filter((f) => f.level === 'yellow').map((f) => f.label)).toEqual(['Weird', 'None'])
    t.done()
  })
})

describe('the summary lines read real sources', () => {
  it('SYNC takes the worst of the memory-sync checks and names the reason', () => {
    const t = tree({ health: GREEN([check('repo:integrity:~/.claude', 'red', '~/.claude stash/conflict integrity')]) })
    const s = line(buildBootData(t), 'SYNC')
    expect(s.level).toBe('red')
    expect(s.text).toMatch(/STASH\/CONFLICT INTEGRITY/)
    t.done()
  })

  it('memories are the links in MEMORY.md; a broken link turns the line into a warning', () => {
    const ok = tree({ health: GREEN() })
    expect(line(buildBootData(ok), 'OK').text).toBe('2 MEMORIES CHARTED · 2 SKILLS WIRED')
    ok.done()
    const broken = tree({ health: GREEN(), memoryFiles: ['a.md'] })
    const b = line(buildBootData(broken), 'WARN')
    expect(b.level).toBe('yellow')
    expect(b.text).toMatch(/1 BROKEN LINK$/)
    broken.done()
  })

  it('skills are the skill folders with a SKILL.md, not slash-command files', () => {
    // 2026-10-22 the line said 36: it counted ~/.claude/commands (3 third-party commands, one dead link) for 33 skills.
    const t = tree({ health: GREEN(), skills: ['tdd', 'diagnose', 'variable-tracker'] })
    mkdirSync(path.join(t.skillsDir, 'empty-folder'))                                  // no SKILL.md: not a skill
    writeFileSync(path.join(t.skillsDir, 'conftest.py'), 'x')                           // a file, not a folder
    mkdirSync(path.join(t.skillsDir, 'renamed')); writeFileSync(path.join(t.skillsDir, 'renamed', 'skill.md'), 'x')
    mkdirSync(path.join(t.skillsDir, 'SKILL.md'))                                       // a folder named like the file
    expect(line(buildBootData(t), 'OK').text).toBe('2 MEMORIES CHARTED · 3 SKILLS WIRED')
    t.done()
  })

  it('a missing skills folder reads as 0 skills, never a crash', () => {
    const t = tree({ health: GREEN() })
    rmSync(t.skillsDir, { recursive: true, force: true })
    expect(line(buildBootData(t), 'OK').text).toBe('2 MEMORIES CHARTED · 0 SKILLS WIRED')
    t.done()
  })

  it('a missing memory index is a warning, not a zero-memories green', () => {
    const t = tree({ health: GREEN(), memoryIndex: null, memoryFiles: [] })
    const m = buildBootData(t).lines.find((l) => l.chip === 'OK' || l.chip === 'WARN')
    expect(m.level).toBe('yellow')
    expect(m.text).toMatch(/MEMORY INDEX MISSING/)
    t.done()
  })

  it('LINK shows device problem in plain words: disk percent, failed job count', () => {
    const disk = tree({ health: GREEN([]), registry: { 'mac-mini-1': { kind: 'desktop', tailscale_hostname: 'mini' } }, selfId: 'macbook-1' })
    // replace the disk check with a red one
    const h = GREEN(); h.checks = h.checks.map((c) => c.id === 'disk:space@mac-mini-1' ? { ...c, severity: 'red', detail: '22 GiB free of 228 (10%); 30 pipeline worktrees use 8.2 GiB' } : c)
    writeFileSync(disk.healthPath, JSON.stringify(h))
    expect(line(buildBootData(disk), 'LINK')).toEqual({ chip: 'LINK', level: 'red', text: 'MAC-MINI-1 · DISK 10% FREE', target: { tab: 'health', check: 'disk:space@mac-mini-1' } })
    disk.done()
    const jobs = tree({ health: GREEN(), registry: { 'mac-mini-1': { kind: 'desktop', tailscale_hostname: 'mini' } }, selfId: 'macbook-1' })
    const j = GREEN(); j.checks = j.checks.map((c) => c.id === 'jobs:exit@mac-mini-1' ? { ...c, severity: 'red', detail: 'last run failed: a (exit 1), b (exit 1), c (exit 78)' } : c)
    writeFileSync(jobs.healthPath, JSON.stringify(j))
    expect(line(buildBootData(jobs), 'LINK').text).toBe('MAC-MINI-1 · 3 JOBS FAILED')
    jobs.done()
  })

  it('LINK is a warning, not green, when no Mac Mini check exists at all', () => {
    const t = tree({ health: { generated_at: minutesAgo(1), overall: 'green', checks: [check('main:green', 'green', 'Main', '5 passed')] } })
    expect(line(buildBootData(t), 'LINK').level).toBe('yellow')
    t.done()
  })

  it('PLOT names the newest handoff by modification time, with its topic', () => {
    const t = tree({ health: GREEN(), handoffs: [
      ['handoff-2026-10-14-memory-sync-alarms.md', new Date('2026-10-14T10:00:00Z')],
      ['handoff-2026-10-13-18-48.md', new Date('2026-10-14T12:00:00Z')]
    ] })
    expect(line(buildBootData(t), 'PLOT').text).toBe('HANDOFF · 2026-10-13')
    t.done()
  })

  it('TEST reads the real counts from main:green, and is a warning when that check is missing', () => {
    const t = tree({ health: GREEN() })
    expect(line(buildBootData(t), 'TEST')).toEqual({ chip: 'TEST', level: 'green', text: 'TESTS · 2143 PASSED · 9 SKIPPED', target: { tab: 'health', check: 'main:green' } })
    t.done()
    const u = tree({ health: { generated_at: minutesAgo(1), overall: 'green', checks: [] } })
    expect(line(buildBootData(u), 'TEST')).toMatchObject({ level: 'yellow', text: 'TESTS · UNKNOWN' })
    u.done()
  })

  it('the feed is every check in order, with label and level only', () => {
    const t = tree({ health: GREEN() })
    const d = buildBootData(t)
    expect(d.feed).toHaveLength(6)
    expect(Object.keys(d.feed[0]).sort()).toEqual(['label', 'level'])
    expect(d.counts).toEqual({ green: 6, yellow: 0, red: 0, total: 6 })
    t.done()
  })
})

describe('each summary line knows where its real thing lives (#433)', () => {
  it('SYNC, LINK and TEST point at the exact check behind them; STALE at Health when stale, AGE at nothing when fresh; LOCK, OK and PLOT at nothing', () => {
    const h = GREEN([check('repo:integrity:~/.claude', 'red', 'stash integrity')])
    h.checks = h.checks.map((c) => c.id === 'disk:space@mac-mini-1' ? { ...c, severity: 'red', detail: '22 GiB free of 228 (10%)' } : c)
    const t = tree({ health: { ...h, generated_at: minutesAgo(STALE_MINUTES + 5) } })
    const d = buildBootData(t)
    expect(line(d, 'SYNC').target).toEqual({ tab: 'health', check: 'repo:integrity:~/.claude' })
    expect(line(d, 'LINK').target).toEqual({ tab: 'health', check: 'disk:space@mac-mini-1' })
    expect(line(d, 'TEST').target).toEqual({ tab: 'health', check: 'main:green' })
    // When stale, the AGE chip is used but it's called STALE (the chip name) and has a target
    expect(line(d, 'STALE').target).toEqual({ tab: 'health' })
    for (const chip of ['LOCK', 'OK', 'PLOT']) expect(line(d, chip).target ?? null).toBeNull()
    t.done()
  })

  it('a healthy line still points at its check (the first one), so you can look at it; fresh AGE line points nowhere', () => {
    const t = tree({ health: GREEN() })
    const d = buildBootData(t)
    expect(line(d, 'SYNC').target).toEqual({ tab: 'health', check: 'repo:sync:~/.claude@macbook-pro-1' })
    expect(line(d, 'LINK').target).toEqual({ tab: 'health', check: 'machine:mac-mini-1' })
    expect(line(d, 'AGE').target).toBeNull()
    t.done()
  })

  it('when the checks behind a line are missing, it points at Health, not at a check that does not exist', () => {
    const t = tree({})
    const d = buildBootData(t)
    expect(line(d, 'SYNC').target).toEqual({ tab: 'health' })
    expect(line(d, 'LINK').target).toEqual({ tab: 'health' })
    expect(line(d, 'TEST').target).toEqual({ tab: 'health' })
    t.done()
  })
})

describe('device lines for multi-machine setups', () => {
  it('shows each peer device with its status from the registry', () => {
    const t = tree({ health: GREEN(), registry: { 'mac-mini-1': { kind: 'desktop' }, 'macbook-1': { kind: 'laptop', display_name: 'MacBook Pro' } }, selfId: 'macbook-1' })
    const d = buildBootData(t)
    const link = line(d, 'LINK')
    expect(link.text).toMatch(/MAC-MINI-1 · NOMINAL/)
    t.done()
  })

  it('uses the device display_name from the registry when available', () => {
    const t = tree({ health: GREEN(), registry: { 'mac-mini-1': { kind: 'desktop', display_name: 'Primary Host' } }, selfId: 'macbook-1' })
    const d = buildBootData(t)
    const link = line(d, 'LINK')
    expect(link.text).toMatch(/PRIMARY HOST · NOMINAL/)
    t.done()
  })

  it('skips the self device and only shows peers', () => {
    const t = tree({ registry: { 'mac-mini-1': { kind: 'desktop' }, 'macbook-1': { kind: 'laptop' } }, selfId: 'mac-mini-1' })
    const h = GREEN(); h.checks = h.checks.concat([
      check('machine:macbook-1', 'green', 'Machine: macbook-1'),
      check('disk:space@macbook-1', 'green', 'Disk space -- macbook-1', '200 GiB free of 250 (80%)'),
      check('jobs:exit@macbook-1', 'green', 'Scheduled jobs -- macbook-1', 'all jobs exited cleanly')
    ])
    writeFileSync(t.healthPath, JSON.stringify(h))
    const d = buildBootData(t)
    const link = line(d, 'LINK')
    expect(link.text).toMatch(/MACBOOK-1/)
    t.done()
  })

  it('falls back to hardcoded mac-mini-1 behavior when registry is empty or missing', () => {
    const t = tree({ health: GREEN() })
    const h = GREEN(); h.checks = h.checks.map((c) => c.id === 'disk:space@mac-mini-1' ? { ...c, severity: 'red', detail: '2 GiB free of 228 (1%)' } : c)
    writeFileSync(t.healthPath, JSON.stringify(h))
    const d = buildBootData(t)
    const link = line(d, 'LINK')
    expect(link.text).toMatch(/MAC-MINI · DISK 1% FREE/)
    t.done()
  })

  it('shows UNKNOWN when no registry and no mac-mini-1 checks exist', () => {
    const t = tree({ health: { generated_at: minutesAgo(1), overall: 'green', checks: [check('main:green', 'green', 'Main', '5 passed')] } })
    const d = buildBootData(t)
    const link = line(d, 'LINK')
    expect(link.level).toBe('yellow')
    expect(link.text).toMatch(/UNKNOWN/)
    t.done()
  })

  it('shows all peer devices in multi-device setups, not just the first', () => {
    const h = GREEN(); h.checks = h.checks.concat([
      check('machine:mac-studio-1', 'red', 'Machine: mac-studio-1'),
      check('disk:space@mac-studio-1', 'red', 'Disk space -- mac-studio-1', '2 GiB free of 228 (1%)'),
      check('jobs:exit@mac-studio-1', 'green', 'Scheduled jobs -- mac-studio-1', 'all jobs exited cleanly')
    ])
    const t = tree({
      health: h,
      registry: {
        'mac-mini-1': { kind: 'desktop' },
        'mac-studio-1': { kind: 'desktop' },
        'macbook-1': { kind: 'laptop' }
      },
      selfId: 'macbook-1'
    })
    writeFileSync(t.healthPath, JSON.stringify(h))
    const d = buildBootData(t)
    const links = d.lines.filter((l) => l.chip === 'LINK')
    expect(links.length).toBe(2)
    expect(links[0].text).toMatch(/MAC-MINI-1/)
    expect(links[1].text).toMatch(/MAC-STUDIO-1/)
    t.done()
  })

  it('does not fall back to hardcoded mac-mini-1 when registry has peers but they have no checks yet', () => {
    const t = tree({
      health: { generated_at: minutesAgo(1), overall: 'green', checks: [check('main:green', 'green', 'Main', '5 passed')] },
      registry: { 'mac-mini-1': { kind: 'desktop' }, 'mac-studio-1': { kind: 'desktop' } },
      selfId: 'macbook-1'
    })
    const d = buildBootData(t)
    const links = d.lines.filter((l) => l.chip === 'LINK')
    // Should show UNKNOWN, not the hardcoded fallback
    expect(links.length).toBe(1)
    expect(links[0].level).toBe('yellow')
    expect(links[0].text).toMatch(/DEVICES · UNKNOWN/)
    t.done()
  })
})

describe('first-run detection: fresh install with no health and no peers', () => {
  it('detects first-run when health is null and there are no peer devices', () => {
    const t = tree({ health: undefined, registry: {}, selfId: 'macbook-1' })
    const d = buildBootData(t)
    expect(d.verdict).toEqual({ nominal: false, tone: 'first-run', text: 'MARVIN STARTING' })
    t.done()
  })

  it('is NOT first-run when health exists, even with no peers', () => {
    const t = tree({ health: GREEN(), registry: {}, selfId: 'macbook-1' })
    const d = buildBootData(t)
    expect(d.verdict.tone).not.toBe('first-run')
    t.done()
  })

  it('is NOT first-run when peers exist, even with no health', () => {
    const t = tree({ health: undefined, registry: { 'mac-mini-1': { kind: 'desktop' } }, selfId: 'macbook-1' })
    const d = buildBootData(t)
    expect(d.verdict.tone).not.toBe('first-run')
    t.done()
  })

  it('is NOT first-run when selfId is not set (unknown which device this is)', () => {
    const t = tree({ health: undefined, registry: {}, selfId: null })
    const d = buildBootData(t)
    expect(d.verdict.tone).not.toBe('first-run')
    t.done()
  })

  it('shows TESTS · PENDING with lock level on first-run, not yellow UNKNOWN', () => {
    const t = tree({ health: undefined, registry: {}, selfId: 'macbook-1' })
    const d = buildBootData(t)
    const test = line(d, 'TEST')
    expect(test.level).toBe('lock')
    expect(test.text).toBe('TESTS · PENDING')
    expect(test.target).toBeNull()
    t.done()
  })

  it('shows all lines with lock level on first-run, no yellow or red', () => {
    const t = tree({ health: undefined, registry: {}, selfId: 'macbook-1' })
    const d = buildBootData(t)
    const hasYellowOrRed = d.lines.some((l) => l.level === 'yellow' || l.level === 'red')
    expect(hasYellowOrRed).toBe(false)
    t.done()
  })
})

describe('the boot plays once per app launch', () => {
  it('the first window load gets the boot; reloads after it do not', () => {
    const gate = createBootGate()
    expect(gate()).toBe(true)
    expect(gate()).toBe(false)
    expect(gate()).toBe(false)
  })
})

describe('ageLabel: format age in minutes for display', () => {
  it('formats minutes under 60', () => {
    expect(ageLabel(0)).toBe('0 min')
    expect(ageLabel(1)).toBe('1 min')
    expect(ageLabel(59)).toBe('59 min')
  })

  it('formats hours for 60 minutes and above', () => {
    expect(ageLabel(60)).toBe('1 h')
    expect(ageLabel(120)).toBe('2 h')
    expect(ageLabel(1440)).toBe('24 h')
  })

  it('handles null and non-finite values gracefully', () => {
    expect(ageLabel(null)).toBeNull()
    expect(ageLabel(undefined)).toBeNull()
    expect(ageLabel(NaN)).toBeNull()
    expect(ageLabel(Infinity)).toBeNull()
    expect(ageLabel(-1)).toBeNull()
  })

  it('rounds down fractional minutes', () => {
    expect(ageLabel(59.9)).toBe('59 min')
    expect(ageLabel(119.5)).toBe('1 h')
  })
})

describe('verdict and AGE line: age in stale text and always-present age chip', () => {
  it('stale verdict includes age when available', () => {
    const t = tree({ health: { ...GREEN(), generated_at: minutesAgo(STALE_MINUTES + 5) } })
    const d = buildBootData(t)
    expect(d.verdict.text).toMatch(/HEALTH STALE.*25 min old/)
    t.done()
  })

  it('unconfirmed verdict includes age when available', () => {
    const t = tree({ health: { ...GREEN(), generated_at: minutesAgo(10), overall: 'yellow' } })
    const d = buildBootData(t)
    expect(d.verdict.text).toMatch(/HEALTH UNCONFIRMED.*10 min old/)
    t.done()
  })

  it('always has an AGE line when health is present', () => {
    const t = tree({ health: GREEN() })
    const d = buildBootData(t)
    const ageLine = line(d, 'AGE')
    expect(ageLine).toBeDefined()
    expect(ageLine.level).toBe('green')
    expect(ageLine.text).toMatch(/AGE · \d+ min/)
    t.done()
  })

  it('AGE line is yellow when stale', () => {
    const t = tree({ health: { ...GREEN(), generated_at: minutesAgo(STALE_MINUTES + 1) } })
    const d = buildBootData(t)
    const ageLine = line(d, 'STALE')
    expect(ageLine.level).toBe('yellow')
    expect(ageLine.text).toMatch(/AGE · /)
    t.done()
  })

  it('AGE line says UNDATED when timestamp is null', () => {
    const t = tree({ health: { ...GREEN(), generated_at: null } })
    const d = buildBootData(t)
    const ageLine = line(d, 'STALE')
    expect(ageLine.text).toBe('AGE · UNDATED')
    t.done()
  })

  it('AGE line handles garbage timestamps (not crashing, turning to yellow)', () => {
    const t = tree({ health: { ...GREEN(), generated_at: 'not a date' } })
    const d = buildBootData(t)
    const ageLine = line(d, 'STALE')
    expect(ageLine.level).toBe('yellow')
    expect(ageLine.text).toMatch(/AGE/)
    t.done()
  })

  it('clock-backward safety: age cannot go negative', () => {
    // Simulate a time in the future (from boot data\'s perspective)
    const future = new Date(NOW.getTime() + 60_000).toISOString() // 1 minute in the future
    const t = tree({ health: { ...GREEN(), generated_at: future } })
    const d = buildBootData({ ...t, now: NOW })
    // With negative age, it's clamped to 0, so it's not stale
    const ageLine = line(d, 'AGE')
    expect(ageLine).toBeDefined()
    expect(ageLine.text).not.toContain('null')
    expect(ageLine.text).toMatch(/AGE · (?:UNDATED|\d+ \w+)/)
    t.done()
  })
})

describe('stale+red precedence: stale overrides non-green overall', () => {
  it('when stale, AGE line is yellow even if overall is green', () => {
    const t = tree({ health: { ...GREEN(), generated_at: minutesAgo(STALE_MINUTES + 1) } })
    const d = buildBootData(t)
    const ageLine = line(d, 'STALE')
    expect(ageLine.level).toBe('yellow')
    expect(d.verdict.nominal).toBe(false)
    t.done()
  })

  it('when red and stale, verdict reports the critical issue, not just stale', () => {
    const t = tree({ health: { ...GREEN([check('disk:space@macbook-pro-1', 'red', 'Disk space')]), overall: 'red', generated_at: minutesAgo(STALE_MINUTES + 1) } })
    const d = buildBootData(t)
    // The critical issue takes precedence over "HEALTH STALE"
    expect(d.verdict.text).toMatch(/CRITICAL/)
    expect(d.verdict.nominal).toBe(false)
    t.done()
  })

  it('missing health file: no AGE line', () => {
    const t = tree({})
    const d = buildBootData(t)
    const ageLine = d.lines.find((l) => l.chip === 'AGE' || l.chip === 'STALE')
    expect(ageLine).toBeUndefined()
    t.done()
  })
})
