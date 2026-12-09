import { describe, it, expect } from 'vitest'
import { buildNow, ticketStep, prStep } from '../src/lib/next_step.js'
import testCases from './fixtures/stuck_sweep_cases.json'

describe('stuck sweep: next_step.js matches stuck_sweep.py classification', () => {
  testCases.cases.forEach((testCase) => {
    it(testCase.name, () => {
      const now = testCase.nowIso ? new Date(testCase.nowIso).getTime() : Date.now()
      let sources, item

      if (testCase.ticket) {
        sources = {
          tickets: [testCase.ticket],
          prs: [],
          running: [],
          queue: [],
          events: new Map(),
          projects: []
        }

        if (testCase.events) {
          sources.events.set(`${testCase.ticket.repo}#${testCase.ticket.number}`, testCase.events)
        }

        const result = buildNow(sources, now)
        const stuck = result.sections.stuck
        item = result.items.find((i) => i.number === testCase.ticket.number)
      } else if (testCase.pr) {
        sources = {
          tickets: [],
          prs: [testCase.pr],
          running: [],
          queue: [],
          events: new Map(),
          projects: []
        }

        const result = buildNow(sources, now)
        const stuck = result.sections.stuck
        item = result.items.find((i) => i.number === testCase.pr.number)
      }

      if (testCase.expectedStuck) {
        expect(item, `item should be stuck: ${testCase.name}`).toBeDefined()
        expect(item.step.section).toBe('stuck')
        if (testCase.expectedReason) {
          expect(item.step.verb.toLowerCase() + ' ' + (item.step.detail || '')).toMatch(
            new RegExp(testCase.expectedReason.toLowerCase())
          )
        }
      } else {
        expect(item?.step?.section).not.toBe('stuck')
      }
    })
  })
})
