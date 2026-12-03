import { existsSync, readFileSync, writeFileSync } from 'fs'

// Read/write stage view flag from ~/.claude/stage-view.json. Only known keys, only bool type.
export const DEFAULT_STAGE_VIEW = {
  on: false
}

export function readStageView(file) {
  if (!existsSync(file)) return { ...DEFAULT_STAGE_VIEW }
  try {
    const raw = JSON.parse(readFileSync(file, 'utf-8'))
    const out = { ...DEFAULT_STAGE_VIEW }
    if (typeof raw.on === 'boolean') out.on = raw.on
    return out
  } catch {
    return { ...DEFAULT_STAGE_VIEW }
  }
}

export function writeStageView(file, state) {
  const toWrite = { ...DEFAULT_STAGE_VIEW }
  if (typeof state.on === 'boolean') toWrite.on = state.on
  writeFileSync(file, JSON.stringify(toWrite, null, 2) + '\n', 'utf-8')
  return toWrite
}
