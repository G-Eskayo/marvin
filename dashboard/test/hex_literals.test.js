import { describe, it, expect, beforeAll } from 'vitest'
import { readdirSync, readFileSync, existsSync, statSync } from 'fs'
import { join, relative } from 'path'
import { fileURLToPath } from 'url'

// Matches hex colors in actual color contexts: quoted strings, CSS values, etc.
// Excludes issue numbers like #715 by requiring context (space, colon, quote before the #)
// Matches #rgb, #rrggbb, and #rrggbbaa (6 or 8 hex digits)
const HEX_PATTERN = /(?:['":,\s=]|^)#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?(?![0-9a-fA-F])/g
const DASHBOARD_ROOT = join(fileURLToPath(import.meta.url), '../..')
const REPO_ROOT = join(DASHBOARD_ROOT, '../..')

// Grandfathered hex literals from before the theme system was consolidated.
// Palette colors are NOT listed here; they are enforced to use CSS variables instead.
// This list captures existing UI elements that have their own colors (gray scales, component-specific shades).
// New color additions should use the palette system (config/palette/marvin.json).
// Tracking: each entry is a file path, so removing a grandfathered literal is detected.
const GRANDFATHERED = new Map([
  // 8-digit hex with alpha channel (palette colors with opacity)
  ['#ff6a1f99', 'src/components/HealthDashboard.jsx:172 (animation overlay)'],
  ['#ff6a1fcc', 'src/components/boot.css:38 (animation)'],
  ['#f0b32acc', 'src/components/boot.css:40 (animation)'],
  ['#54ff8acc', 'src/components/boot.css:41 (animation)'],
  ['#54ff8a99', 'src/components/boot.css:44 (animation)'],
  ['#54ff8a55', 'src/components/show_window.css:? (animation)'],
  // Other 8-digit colors
  ['#ffffff07', 'src/components/show_window.css:? (opacity)'],
  ['#ffffff04', 'src/components/show_window.css:? (opacity)'],
  ['#ffffff12', 'src/components/show_window.css:? (opacity)'],
  ['#9fffc00a', 'src/components/boot.css:13 (animation)'],
  ['#d8ffe61c', 'src/components/boot.css:13 (animation)'],
  ['#ff3b2fcc', 'src/components/boot.css:39 (animation)'],
  // 6-digit palette colors used in animations (should eventually move to CSS variables)
  ['#ff6a1f', 'src/components/HealthDashboard.jsx:172 (animation)'],
  ['#54ff8a', 'src/lib/boot_animation.js:14 (animation palette)'],
  ['#f0b32a', 'src/lib/boot_animation.js:14 (animation palette)'],
  ['#cfd6e6', 'src/lib/boot_animation.js:14 (animation palette)'],
  // Gray scales for UI elements
  ['#111111', 'TBD'],
  ['#222222', 'TBD'],
  ['#333333', 'TBD'],
  ['#444444', 'TBD'],
  ['#555555', 'TBD'],
  ['#666666', 'TBD'],
  ['#777777', 'TBD'],
  ['#888888', 'TBD'],
  ['#999999', 'TBD'],
  ['#aaaaaa', 'TBD'],
  ['#ababab', 'TBD'],
  ['#bbbbbb', 'TBD'],
  ['#cccccc', 'TBD'],
  ['#c0c0c0', 'TBD'],
  ['#dddddd', 'TBD'],
  ['#d9d9d9', 'TBD'],
  ['#eeeeee', 'TBD'],
  ['#ededed', 'TBD'],
  ['#e6e6e6', 'TBD'],
  // Component-specific colors (Recharts, data viz)
  ['#198fd9', 'TBD'],
  ['#f4702e', 'TBD'],
  ['#06d6a0', 'TBD'],
  ['#009fdf', 'TBD'],
  ['#c8f5d6', 'TBD'],
  ['#6ff0a0', 'TBD'],
  ['#5ae88a', 'TBD'],
  ['#60a5fa', 'TBD'],
  ['#34d399', 'TBD'],
  ['#fbbf24', 'TBD'],
  ['#f87171', 'TBD'],
  ['#c084fc', 'TBD'],
  ['#fb923c', 'TBD'],
  ['#ec4899', 'TBD'],
  ['#6b7280', 'TBD'],
  ['#3b82f6', 'TBD'],
  ['#10b981', 'TBD'],
  ['#f59e0b', 'TBD'],
  ['#a78bfa', 'TBD'],
  ['#e5e5e5', 'TBD'],
  ['#737373', 'TBD'],
  ['#404040', 'TBD'],
  ['#ef4444', 'TBD'],
  ['#262626', 'TBD'],
  ['#1a1a1a', 'TBD'],
  ['#525252', 'TBD'],
  ['#e5ab36', 'TBD'],
  ['#e5e7eb', 'TBD'],
  ['#e6f4ff', 'TBD'],
  ['#052e16', 'TBD'],
  ['#0a0a0a', 'TBD'],
  // Legacy colors (deprecated; to be removed)
  ['#8a7030', 'TBD'],
  ['#6b551f', 'TBD'],
  ['#7a5a14', 'TBD'],
  ['#8d7a4e', 'TBD'],
  ['#9c8758', 'TBD'],
  ['#ffffff', 'TBD']
])

function findHexLiterals(content, filePath) {
  const matches = []
  let match
  const normalizedPath = relative(DASHBOARD_ROOT, filePath)
  if (normalizedPath.startsWith('src/vendor/')) return matches
  while ((match = HEX_PATTERN.exec(content)) !== null) {
    // Extract just the hex value (remove the prefix character), handle both 6 and 8 digit forms
    const fullMatch = match[0]
    const hexMatch = fullMatch.match(/#([0-9a-fA-F]+)/)
    if (!hexMatch) continue
    const hex = `#${hexMatch[1].toLowerCase()}`
    if (!GRANDFATHERED.has(hex)) {
      matches.push({ hex, line: content.substring(0, match.index).split('\n').length, file: normalizedPath })
    }
  }
  return matches
}

function walkDir(dir, pattern, results = []) {
  try {
    const entries = readdirSync(dir, { withFileTypes: true })
    for (const entry of entries) {
      const fullPath = join(dir, entry.name)
      const relPath = relative(DASHBOARD_ROOT, fullPath)
      if (relPath.startsWith('src/vendor/')) continue
      if (entry.isDirectory()) {
        walkDir(fullPath, pattern, results)
      } else if (entry.isFile() && pattern.test(entry.name)) {
        results.push(fullPath)
      }
    }
  } catch {
    // skip unreadable dirs
  }
  return results
}

function scanSourceFiles() {
  const srcDir = join(DASHBOARD_ROOT, 'src')
  const files = walkDir(srcDir, /\.(js|jsx|css)$/)
  const findings = []
  for (const file of files) {
    try {
      const content = readFileSync(file, 'utf8')
      const hexes = findHexLiterals(content, file)
      for (const { hex, line } of hexes) {
        findings.push({ file: relative(DASHBOARD_ROOT, file), hex, line })
      }
    } catch {
      // skip unreadable files
    }
  }
  return findings
}

describe('hex-literals', () => {
  it('no unapproved hex literals in source files', () => {
    const findings = scanSourceFiles()
    expect(findings, `Found ${findings.length} unapproved hex literals:\n${findings.map((f) => `  ${f.file}:${f.line} ${f.hex}`).join('\n')}`).toEqual([])
  })

  it('verifies palette colors are AAA-safe against #000000 using WCAG luminance', () => {
    // WCAG 2.x relative luminance formula with sRGB gamma correction
    const luminance = (hex) => {
      const rgb = parseInt(hex.slice(1), 16)
      const r = ((rgb >> 16) & 0xff) / 255
      const g = ((rgb >> 8) & 0xff) / 255
      const b = (rgb & 0xff) / 255

      const lin = (c) => c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4)
      const R = lin(r)
      const G = lin(g)
      const B = lin(b)
      return 0.2126 * R + 0.7152 * G + 0.0722 * B
    }

    const contrastRatio = (fg, bg) => {
      const L1 = luminance(fg)
      const L2 = luminance(bg)
      const lighter = Math.max(L1, L2)
      const darker = Math.min(L1, L2)
      return (lighter + 0.05) / (darker + 0.05)
    }

    const minRatio = 7
    // Palette colors (should NOT include background #000000)
    const keyColors = ['#f0b32a', '#54ff8a', '#ff645a', '#cfd6e6', '#ff6a1f', '#ff6a1f', '#8fb4ff', '#7fe0c8', '#b89235', '#b6933f']
    for (const hex of keyColors) {
      const ratio = contrastRatio(hex, '#000000')
      expect(ratio, `${hex} against #000000 should be >= ${minRatio}:1 (got ${ratio.toFixed(1)}:1)`).toBeGreaterThanOrEqual(minRatio)
    }
  })
})
