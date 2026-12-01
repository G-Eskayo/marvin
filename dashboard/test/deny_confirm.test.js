import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import { denyNeedsConfirm } from '../electron/main/mr_actions.js'

// marvin#1460, Gil 2026-12-01: "the deny button. it has a popup after I hit to submit and it is kind of annoying".
// Feedback was already written and submitted in the panel; only Drop (closes PR and ticket, no undo here) confirms.
describe('denyNeedsConfirm', () => {
  it('send feedback goes straight through', () => {
    expect(denyNeedsConfirm('send_feedback')).toBe(false)
  })
  it('drop still asks', () => {
    expect(denyNeedsConfirm('drop')).toBe(true)
  })
  it('anything unknown or missing asks, never sends silently', () => {
    for (const a of [undefined, null, '', 'DROP', 'Send_Feedback', 'close', 42, {}]) expect(denyNeedsConfirm(a)).toBe(true)
  })
})

describe('the mr:deny handler', () => {
  const src = readFileSync(new URL('../electron/main/index.js', import.meta.url), 'utf8')
  const handler = src.slice(src.indexOf("ipcMain.handle('mr:deny'"), src.indexOf("ipcMain.handle('mr:deny'") + 2000)
  it('shows the dialog only when denyNeedsConfirm says so', () => {
    expect(handler).toMatch(/if \(denyNeedsConfirm\(action\)\) \{/)
    expect(handler.indexOf('denyNeedsConfirm(action)')).toBeLessThan(handler.indexOf('showMessageBox'))
  })
})
