/**
 * Shared theme helper for Electron windows (marvin#1489).
 * Reads config/palette/marvin.json's background colour for use as window backgroundColor.
 * Logs and falls back to #000 on any failure (never throws during window creation).
 */
import { readFileSync } from 'fs'
import { resolve } from 'path'
import { fileURLToPath } from 'url'
import { dirname } from 'path'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)

function getThemeBackground(file = undefined, read = undefined) {
  const DEFAULT = '#000'
  try {
    const paletteFile = file ?? resolve(__dirname, '../../../config/palette/marvin.json')
    const fileReader = read ?? readFileSync
    const palette = JSON.parse(fileReader(paletteFile, 'utf8'))
    if (palette.colours?.background && typeof palette.colours.background === 'string') {
      return palette.colours.background
    }
  } catch (e) {
    console.warn(`theme.js: Failed to read palette background, falling back to ${DEFAULT}:`, e.message)
  }
  return DEFAULT
}

function getThemePalette(file = undefined, read = undefined) {
  const DEFAULT = { colours: { background: '#000' } }
  try {
    const paletteFile = file ?? resolve(__dirname, '../../../config/palette/marvin.json')
    const fileReader = read ?? readFileSync
    const palette = JSON.parse(fileReader(paletteFile, 'utf8'))
    if (palette.colours && typeof palette.colours === 'object') {
      return palette
    }
  } catch (e) {
    console.warn(`theme.js: Failed to read palette, falling back to default:`, e.message)
  }
  return DEFAULT
}

function paletteFilePath({ isPackaged, getAppPath }, resourcesPath) {
  if (isPackaged) {
    return resolve(resourcesPath, 'config/palette/marvin.json')
  }
  // Dev: resolve relative to this file's location
  const appPath = getAppPath()
  return resolve(appPath, '../config/palette/marvin.json')
}

export { getThemeBackground, getThemePalette, paletteFilePath }
