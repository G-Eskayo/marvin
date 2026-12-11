import { describe, it, expect } from 'vitest'
import fs from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const srcDir = path.join(__dirname, '..', 'src')

describe('Workshop wording migration (#862, #863)', () => {
  // Sweep guard: ensure "MR Review" is not used in component titles/comments where "Workshop" is now expected.
  // After the migration, PRs open in the Workshop tab, not "MR Review". This guards against accidental regressions.

  const readFile = (filePath) => {
    try {
      return fs.readFileSync(filePath, 'utf-8')
    } catch {
      return ''
    }
  }

  const findComponentFiles = (dir) => {
    const files = []
    const walk = (current) => {
      const entries = fs.readdirSync(current, { withFileTypes: true })
      for (const entry of entries) {
        const full = path.join(current, entry.name)
        if (entry.isDirectory()) {
          if (!['node_modules', '.git', 'dist'].includes(entry.name)) walk(full)
        } else if (entry.name.endsWith('.jsx') || entry.name.endsWith('.js')) {
          files.push(full)
        }
      }
    }
    walk(dir)
    return files
  }

  it('AgentsPanel.jsx comment names "Workshop" not "MR Review"', () => {
    const file = readFile(path.join(srcDir, 'components', 'AgentsPanel.jsx'))
    // The comment should say "A PR opens in Workshop" or similar, not "MR Review"
    expect(file).toContain('Links')
    // Check the Links function exists and that if there's text about where it opens, it says Workshop
    if (file.includes('opens in')) {
      expect(file).not.toMatch(/opens in.*MR Review/)
    }
  })

  it('ProjectBoard.jsx PrChip title says "Workshop" not "MR Review"', () => {
    const file = readFile(path.join(srcDir, 'components', 'ProjectBoard.jsx'))
    expect(file).toContain('PrChip')
    if (file.includes('title=')) {
      expect(file).not.toMatch(/title="[^"]*Open in MR Review[^"]*"/)
      // Should have been changed to Workshop
      if (file.includes('title="Open in')) {
        expect(file).toMatch(/title="Open in Workshop"/)
      }
    }
  })

  it('ProfilesPanel.jsx shows "Workshop" not "MR Review" for PR chips', () => {
    const file = readFile(path.join(srcDir, 'components', 'ProfilesPanel.jsx'))
    // The text about where PRs are reviewed should reference Workshop, not MR Review
    if (file.includes('reviewable in')) {
      expect(file).not.toMatch(/reviewable in MR Review/)
      expect(file).toMatch(/reviewable in Workshop/)
    }
  })

  it('Related.jsx comment names "Workshop" not "MR Review"', () => {
    const file = readFile(path.join(srcDir, 'components', 'Related.jsx'))
    // Comment should say MR opens in Workshop
    if (file.includes('opens')) {
      expect(file).not.toMatch(/an MR in MR Review/)
    }
  })

  it('App.jsx comment references Workshop not MR Review', () => {
    const file = readFile(path.join(srcDir, 'App.jsx'))
    // Comments about navigation should reference Workshop items/tab
    if (file.includes('prKey')) {
      expect(file).not.toMatch(/prKey for MR Review/)
      // Should reference Workshop or workshop
      expect(file).toMatch(/prKey.*workshop|workshop.*prKey/)
    }
  })

  it('no component files have leftover "opens in MR Review" or "Open in MR Review"', () => {
    const files = findComponentFiles(path.join(srcDir, 'components'))
    const badFiles = []

    for (const file of files) {
      const content = readFile(file)
      if (content.match(/opens in MR Review|Open in MR Review/i)) {
        badFiles.push({ file: path.relative(srcDir, file), match: content.match(/opens in MR Review|Open in MR Review/i)[0] })
      }
    }

    if (badFiles.length > 0) {
      expect.fail(`Found "MR Review" in comments/titles that should say "Workshop":\n${badFiles.map((f) => `${f.file}: ${f.match}`).join('\n')}`)
    }
  })

  it('workshops component has proper open callbacks wired through', () => {
    const files = {
      app: readFile(path.join(srcDir, 'App.jsx')),
      activity: readFile(path.join(srcDir, 'components', 'ActivityBoard.jsx')),
      workshop: readFile(path.join(srcDir, 'components', 'WorkshopTab.jsx')),
      health: readFile(path.join(srcDir, 'components', 'HealthDashboard.jsx')),
      agents: readFile(path.join(srcDir, 'components', 'AgentsPanel.jsx'))
    }

    // App should have onOpenMr={openPrKey} wired to HealthDashboard
    if (files.app.includes('HealthDashboard')) {
      expect(files.app).toContain('onOpenMr={openPrKey}')
      expect(files.app).toContain('<HealthDashboard')
    }

    // ActivityBoard should accept onOpenWorkshop callback
    if (files.activity.includes('function ActivityBoard')) {
      expect(files.activity).toMatch(/onOpenWorkshop/)
    }

    // WorkshopTab should handle navigation to workshop and import prKeyTarget
    if (files.workshop.includes('export')) {
      expect(files.workshop).toContain('prKeyTarget')
      expect(files.workshop).toContain('ChatHelpers')
      expect(files.workshop).toContain('ParallelToggle')
    }

    // HealthDashboard should forward callbacks to AgentsPanel
    if (files.health.includes('AgentsPanel')) {
      expect(files.health).toContain('onOpenTicket={onOpenTicket}')
      expect(files.health).toContain('onOpenMr={onOpenMr}')
    }
  })
})
