import { readFileSync } from 'fs'
import { join } from 'path'

export function readThemeBackground() {
  try {
    const paletteFile = join(__dirname, '../../..', 'config', 'palette', 'marvin.json')
    const palette = JSON.parse(readFileSync(paletteFile, 'utf8'))
    return palette.terminal?.background || '#000000'
  } catch (err) {
    console.error('Failed to read theme background:', err)
    return '#000000'
  }
}
