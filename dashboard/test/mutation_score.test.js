import { describe, it, expect } from 'vitest'
import { readFileSync } from 'fs'
import path from 'path'
import { fileURLToPath } from 'url'
import { mutationScore } from '../electron/main/mutation_score.js'

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)
const fixtures = JSON.parse(readFileSync(path.join(__dirname, 'fixtures', 'mutation_score_cases.json'), 'utf-8'))

describe('mutationScore', () => {
  for (const tc of fixtures.cases) {
    it(tc.name, () => {
      expect(mutationScore(tc.body)).toBe(tc.expected)
    })
  }
})
