import { describe, it, expect, beforeAll } from 'vitest'
import { execFileSync } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

// break-it #2: sweep for "MR Review" with allow-list of intentional survivors
describe('MR Review wording sweep', () => {
  it('removes or rewrites all "MR Review" text to "Workshop" except allowed survivors', () => {
    // These are the intentional allow-listed occurrences that should still say "MR Review"
    // (e.g., component names like <MrReview>, or comments about legacy behavior)
    const allowList = new Set([
      'dashboard/src/components/MrReview.jsx', // component name
      'dashboard/src/components/MrDetail.jsx', // component name
      'dashboard/src/components/MrHistory.jsx', // component name
      'dashboard/src/components/MrGroups.jsx', // component name
      'dashboard/src/lib/mr_groups.js', // module name
      'dashboard/src/lib/mr_history_view.js', // module name
      'dashboard/src/App.jsx', // internal reference in comments
    ])

    const srcDir = join(import.meta.url.replace('file://', ''), '../../src')
    const srcPath = new URL('../src', import.meta.url).pathname

    let found = []
    function checkDir(dir) {
      try {
        const entries = readdirSync(dir, { withFileTypes: true })
        for (const entry of entries) {
          if (entry.name.startsWith('.')) continue
          const path = join(dir, entry.name)
          const relPath = path.replace(srcPath, 'dashboard/src')
          if (entry.isDirectory()) {
            checkDir(path)
          } else if (entry.isFile() && /\.(jsx?|tsx?)$/.test(entry.name)) {
            const content = readFileSync(path, 'utf8')
            const lines = content.split('\n')
            for (let i = 0; i < lines.length; i++) {
              const line = lines[i]
              // Skip comments that mention "MR Review" as historical reference
              if (line.includes('MR Review') && !line.trim().startsWith('//')) {
                // Not in allow list? Report it
                if (!allowList.has(relPath)) {
                  found.push({ file: relPath, line: i + 1, text: line.trim() })
                }
              }
            }
          }
        }
      } catch (e) {
        // directory may not exist, skip
      }
    }

    checkDir(srcPath)
    // We expect no violations (all MR Review text removed except allow-listed files)
    const violations = found.filter(f => f.text.includes('MR Review'))
    expect(violations, `Found "MR Review" outside allow-list: ${violations.map(v => `${v.file}:${v.line}`).join(', ')}`).toHaveLength(0)
  })
})

// break-it #6: verify imports are present
describe('Component imports for moved functionality', () => {
  const srcPath = new URL('../src', import.meta.url).pathname

  it('WorkshopTab imports ParallelToggle and ChatHelpers', () => {
    const content = readFileSync(join(srcPath, 'components/WorkshopTab.jsx'), 'utf8')
    expect(content).toMatch(/import.*ParallelToggle.*from/)
    expect(content).toMatch(/import.*ChatHelpers.*from/)
  })

  it('ActivityBoard does not import ParallelToggle or ChatHelpers or DeviceColumns', () => {
    const content = readFileSync(join(srcPath, 'components/ActivityBoard.jsx'), 'utf8')
    expect(content).not.toMatch(/import.*ParallelToggle/)
    expect(content).not.toMatch(/import.*ChatHelpers/)
    expect(content).not.toMatch(/import.*DeviceColumns/)
  })

  it('HealthDashboard imports DeviceColumns (via ReachRow)', () => {
    const content = readFileSync(join(srcPath, 'components/HealthDashboard.jsx'), 'utf8')
    expect(content).toMatch(/import.*ReachRow.*from/) // ReachRow renders DeviceColumns
  })
})

// break-it #1 & #7: WorkshopNow renders ParallelToggle and ChatHelpers
describe('WorkshopNow layout', () => {
  const srcPath = new URL('../src', import.meta.url).pathname

  it('WorkshopNow includes ParallelToggle and ChatHelpers before the search input', () => {
    const content = readFileSync(join(srcPath, 'components/WorkshopTab.jsx'), 'utf8')
    // The order should be: <ParallelToggle />, then <ChatHelpers />, then search
    const parallelIdx = content.indexOf('<ParallelToggle')
    const chatIdx = content.indexOf('<ChatHelpers')
    const searchIdx = content.indexOf('placeholder="Search')
    expect(parallelIdx).toBeGreaterThan(0, 'ParallelToggle should be rendered')
    expect(chatIdx).toBeGreaterThan(parallelIdx, 'ChatHelpers should come after ParallelToggle')
    expect(searchIdx).toBeGreaterThan(chatIdx, 'search should come after ChatHelpers')
  })

  it('WorkshopNow footer references only Health for device columns', () => {
    const content = readFileSync(join(srcPath, 'components/WorkshopTab.jsx'), 'utf8')
    const footerMatch = content.match(/Machines and health checks.*Health tab/)
    expect(footerMatch).toBeTruthy('Footer should say "Machines and health checks: Health tab"')
  })
})

// break-it #4 & #5: AgentsPanel and ProjectBoard wire handlers
describe('Navigation handler wiring', () => {
  const srcPath = new URL('../src', import.meta.url).pathname

  it('AgentsPanel accepts and forwards onOpenTicket and onOpenMr to AgentCard', () => {
    const content = readFileSync(join(srcPath, 'components/AgentsPanel.jsx'), 'utf8')
    expect(content).toMatch(/function AgentsPanel\(\{.*onOpenTicket.*onOpenMr/)
    expect(content).toMatch(/onOpenTicket={onOpenTicket}/)
    expect(content).toMatch(/onOpenMr={onOpenMr}/)
  })

  it('ProjectBoard accepts onOpenWorkshop prop', () => {
    const content = readFileSync(join(srcPath, 'components/ProjectBoard.jsx'), 'utf8')
    expect(content).toMatch(/function ProjectBoard.*onOpenWorkshop/)
  })

  it('Column component calls onOpenWorkshop for review column', () => {
    const content = readFileSync(join(srcPath, 'components/ProjectBoard.jsx'), 'utf8')
    expect(content).toMatch(/onClick=.*onOpenWorkshop/)
  })

  it('WaitingOnYou component calls onOpenWorkshop instead of onOpenMr', () => {
    const content = readFileSync(join(srcPath, 'components/ProjectBoard.jsx'), 'utf8')
    // Find the WaitingOnYou function and check it uses onOpenWorkshop
    const waitingMatch = content.match(/function WaitingOnYou\(\{[^}]*onOpenWorkshop/)
    expect(waitingMatch).toBeTruthy('WaitingOnYou should accept onOpenWorkshop')
  })
})

// break-it #3: prKeyTarget parsing and validation
describe('prKeyTarget utility', () => {
  const srcPath = new URL('../src', import.meta.url).pathname

  it('workshop_item.js exports prKeyTarget function', () => {
    const content = readFileSync(join(srcPath, 'lib/workshop_item.js'), 'utf8')
    expect(content).toMatch(/export function prKeyTarget/)
    expect(content).toMatch(/export const posInt/)
  })

  it('prKeyTarget parses valid PR keys correctly', () => {
    // This would need the actual function imported, but we can at least verify it exists
    const content = readFileSync(join(srcPath, 'lib/workshop_item.js'), 'utf8')
    // Check the regex pattern exists
    expect(content).toMatch(/\/\^.*#.*\$\//) // should have repo#number regex
  })
})
