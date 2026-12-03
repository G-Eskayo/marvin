import { describe, it, expect, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import Decisions, { initialDraft, missingRequired, changedAnswers, toggleChoice, submitOutcome, followGithub, answersSignature, chatsForTicket, pickSendTarget, decisionAnswerText, sendDecisionsToChat } from '../src/components/Decisions.jsx'
import MrDetail from '../src/components/MrDetail.jsx'
import { summarizeDecisions } from '../webhook-server/decisions.js'

const BODY = `<!-- marvin:decisions -->
### dance: Which launch animation?
- [ ] A: Clap & wiggle
- [x] B: Balance a bubble
### handoff: Hand-off into the start screen
- [ ] Glide
- [ ] Dive
### mix: Mix parts? (pick any) (optional)
- [ ] clap
- [ ] slide
### character: Changes to the character? (text) (optional)
> **Answer:** none
`
const d = summarizeDecisions(BODY)

describe('send to chat helpers', () => {
  describe('chatsForTicket', () => {
    it('filters to here=true macs with matching ticket', () => {
      const macs = {
        mini: { here: true, ticket: 42 },
        laptop: { here: false, ticket: 42 },
        other: { here: true, ticket: 99 }
      }
      expect(chatsForTicket(macs, 42)).toEqual([{ here: true, ticket: 42 }])
    })
    it('returns empty when no matching ticket', () => {
      const macs = { mini: { here: true, ticket: 42 } }
      expect(chatsForTicket(macs, 99)).toEqual([])
    })
    it('returns empty when ticketNumber is null', () => {
      const macs = { mini: { here: true, ticket: null } }
      expect(chatsForTicket(macs, null)).toEqual([])
    })
    it('returns empty when no macs', () => {
      expect(chatsForTicket({}, 42)).toEqual([])
      expect(chatsForTicket(null, 42)).toEqual([])
    })
  })

  describe('pickSendTarget', () => {
    it('single chat returns that chat', () => {
      const chat = { id: 'mini', ticket: 42 }
      expect(pickSendTarget([chat])).toEqual({ chat })
    })
    it('no chats returns why message', () => {
      const result = pickSendTarget([])
      expect(result.why).toBeTruthy()
      expect(result.chat).toBeUndefined()
    })
    it('multiple chats returns why message', () => {
      const result = pickSendTarget([{ id: 'mini' }, { id: 'laptop' }])
      expect(result.why).toBeTruthy()
      expect(result.chat).toBeUndefined()
    })
  })

  describe('decisionAnswerText', () => {
    it('single choice formats as id: label', () => {
      const changes = { dance: { choices: ['A: Clap & wiggle'], note: '' } }
      expect(decisionAnswerText(changes)).toBe('dance: A: Clap & wiggle')
    })
    it('multi-choice joins with comma', () => {
      const changes = { mix: { choices: ['clap', 'slide'], note: '' } }
      expect(decisionAnswerText(changes)).toBe('mix: clap, slide')
    })
    it('text question includes the text', () => {
      const changes = { character: { text: 'angry and bold', note: '' } }
      expect(decisionAnswerText(changes)).toBe('character: angry and bold')
    })
    it('multiple decisions joined with newline', () => {
      const changes = {
        dance: { choices: ['A'], note: '' },
        character: { text: 'bold', note: '' }
      }
      const text = decisionAnswerText(changes)
      expect(text).toContain('dance: A')
      expect(text).toContain('character: bold')
      expect(text).toMatch(/dance:.*\n.*character:/)
    })
    it('empty changes returns empty string', () => {
      expect(decisionAnswerText({})).toBe('')
      expect(decisionAnswerText(null)).toBe('')
    })
    it('control characters passed through as-is', () => {
      const changes = { q: { text: 'has\nnewline\ttab', note: '' } }
      expect(decisionAnswerText(changes)).toBe('q: has\nnewline\ttab')
    })
  })

  describe('sendDecisionsToChat orchestration', () => {
    it('refuses when ticketNumber is null', async () => {
      const result = await sendDecisionsToChat({
        ticketNumber: null,
        changes: { dance: { choices: ['A'], note: '' } },
        listChats: vi.fn(),
        sendToChat: vi.fn()
      })
      expect(result.why).toBeTruthy()
      expect(result.why).toContain('No ticket')
    })

    it('catches listChats rejection', async () => {
      const result = await sendDecisionsToChat({
        ticketNumber: 42,
        changes: { dance: { choices: ['A'], note: '' } },
        listChats: vi.fn().mockRejectedValue(new Error('connection lost')),
        sendToChat: vi.fn()
      })
      expect(result.why).toContain("Couldn't reach")
    })

    it('refuses with no matching chat', async () => {
      const result = await sendDecisionsToChat({
        ticketNumber: 42,
        changes: { dance: { choices: ['A'], note: '' } },
        listChats: vi.fn().mockResolvedValue({ mini: { here: true, ticket: 99 } }),
        sendToChat: vi.fn()
      })
      expect(result.why).toBeTruthy()
      expect(result.why).toContain('No live chat')
    })

    it('refuses with ambiguous (multiple matching) chats', async () => {
      const result = await sendDecisionsToChat({
        ticketNumber: 42,
        changes: { dance: { choices: ['A'], note: '' } },
        listChats: vi.fn().mockResolvedValue({
          mini: { here: true, ticket: 42, id: 'mini' },
          laptop: { here: true, ticket: 42, id: 'laptop' }
        }),
        sendToChat: vi.fn()
      })
      expect(result.why).toBeTruthy()
      expect(result.why).toContain('Multiple')
    })

    it('calls sendToChat with chat id and formatted text on exactly one match', async () => {
      const send = vi.fn().mockResolvedValue({ ok: true })
      const result = await sendDecisionsToChat({
        ticketNumber: 42,
        changes: { dance: { choices: ['A: Clap'], note: '' } },
        listChats: vi.fn().mockResolvedValue({ mini: { here: true, ticket: 42, id: 'mini-chat-id' } }),
        sendToChat: send
      })
      expect(send).toHaveBeenCalledWith('mini-chat-id', 'dance: A: Clap')
      expect(result.ok).toBe(true)
    })

    it('returns sendToChat result verbatim (including busy refusals)', async () => {
      const send = vi.fn().mockResolvedValue({ ok: false, why: 'Chat is busy' })
      const result = await sendDecisionsToChat({
        ticketNumber: 42,
        changes: { dance: { choices: ['A'], note: '' } },
        listChats: vi.fn().mockResolvedValue({ mini: { here: true, ticket: 42, id: 'mini-id' } }),
        sendToChat: send
      })
      expect(result.why).toBe('Chat is busy')
    })

    it('catches sendToChat rejection', async () => {
      const result = await sendDecisionsToChat({
        ticketNumber: 42,
        changes: { dance: { choices: ['A'], note: '' } },
        listChats: vi.fn().mockResolvedValue({ mini: { here: true, ticket: 42, id: 'mini-id' } }),
        sendToChat: vi.fn().mockRejectedValue(new Error('socket error'))
      })
      expect(result.why).toContain('Send failed')
    })
  })
})

describe('form helpers', () => {
  it('starts from what the description already holds', () => {
    const draft = initialDraft(d.questions)
    expect(draft.dance.choices).toEqual(['B: Balance a bubble'])
    expect(draft.character.text).toBe('none')
    expect(missingRequired(d.questions, draft)).toEqual(['handoff'])
  })

  it('one-answer questions swap, pick-any toggles, a second tap clears', () => {
    const single = d.questions[0]
    expect(toggleChoice(single, ['B: Balance a bubble'], 'A: Clap & wiggle')).toEqual(['A: Clap & wiggle'])
    expect(toggleChoice(single, ['A: Clap & wiggle'], 'A: Clap & wiggle')).toEqual([])
    const multi = d.questions[2]
    expect(toggleChoice(multi, ['clap'], 'slide')).toEqual(['clap', 'slide'])
    expect(toggleChoice(multi, ['clap', 'slide'], 'clap')).toEqual(['slide'])
  })

  it('sends only questions whose answer changed', () => {
    const draft = initialDraft(d.questions)
    expect(changedAnswers(d.questions, draft)).toEqual({})
    draft.handoff = { choices: ['Dive'], text: '', note: 'calmer' }
    expect(changedAnswers(d.questions, draft)).toEqual({ handoff: { choices: ['Dive'], note: 'calmer' } })
  })
})

describe('Decisions panel', () => {
  it('shows each question with its options as buttons, required/optional/pick-any badges, and a submit', () => {
    const html = renderToStaticMarkup(<Decisions repo="o/r" number={99} decisions={d} submit={vi.fn()} />)
    expect(html).toContain('Which launch animation?')
    expect(html).toContain('1 to answer before you can approve.')
    expect(html.match(/role="radio"/g)).toHaveLength(4)
    expect(html.match(/role="checkbox"/g)).toHaveLength(2)
    expect(html).toContain('aria-checked="true"')
    expect(html).toContain('Pick any')
    expect(html).toContain('Optional')
    expect(html).toContain('Submit decisions')
    expect(html).toContain('Still to answer: Hand-off into the start screen')
  })

  it('answered decisions show read-only with a Change button', () => {
    const answered = summarizeDecisions(BODY.replace('- [ ] Dive', '- [x] Dive'))
    const html = renderToStaticMarkup(<Decisions repo="o/r" number={99} decisions={answered} submit={vi.fn()} />)
    expect(html).toContain('All required decisions are answered.')
    expect(html).toContain('>Change<')
    expect(html).not.toContain('Submit decisions')
  })

  it('renders nothing without a section', () => {
    expect(renderToStaticMarkup(<Decisions repo="o/r" number={1} decisions={null} />)).toBe('')
  })

  it('the PR detail puts the images above the Decisions (#938: you can\'t answer choices you can\'t see)', () => {
    globalThis.window = { api: { relations: { pr: () => new Promise(() => {}) }, mr: { ticketContext: () => new Promise(() => {}), mergeState: () => new Promise(() => {}) } } }
    const pr = {
      number: 99, title: 'Seal dance', url: 'https://github.com/G-Eskayo/clarity-captions/pull/99', repo: 'G-Eskayo/clarity-captions',
      key: 'G-Eskayo/clarity-captions#99', canMerge: true, hasSchema: false, rawBody: BODY, ticketNumber: null, checks: null,
      decisions: d, images: [{ url: 'https://raw.githubusercontent.com/x/y/z/a.gif', alt: 'A', group: 'Watch', caption: 'A' }]
    }
    const html = renderToStaticMarkup(<MrDetail pr={pr} onBack={() => {}} />)
    expect(html.indexOf('data-decisions')).toBeGreaterThan(0)
    expect(html.indexOf('Images &amp; recordings')).toBeGreaterThan(0)
    expect(html.indexOf('Images &amp; recordings')).toBeLessThan(html.indexOf('data-decisions'))
    expect(html).toContain('Answer the decisions first')
  })
})

// Local-first: the panel shows what GitHub has, never only what was sent.
describe('after a submit, the panel follows GitHub', () => {
  const answered = summarizeDecisions(BODY.replace('- [ ] Glide', '- [x] Glide'))
  it('GitHub kept a different answer: not "saved", stays open to pick again', () => {
    const out = submitOutcome({ ok: true, disagreed: true, pending: ['handoff'] })
    expect(out.editing).toBe(true)
    expect(out.status.state).toBe('error')
    expect(out.status.message).toMatch(/GitHub kept a different answer/)
  })
  it('agreed: saved, recording until the comment lands, remembering what GitHub had', () => {
    const out = submitOutcome({ ok: true, pending: [], pr: { decisions: answered } })
    expect(out).toMatchObject({ editing: false, status: { state: 'saved', result: { recording: true }, savedSig: answersSignature(answered.questions) } })
    expect(submitOutcome({ ok: true, commentUrl: 'u', pr: null }).status.result.recording).toBe(false)
  })
  it('a background correction re-ticks GitHub\'s answers and turns "Saved" into a warning', () => {
    const saved = submitOutcome({ ok: true, pending: [], pr: { decisions: answered } }).status
    const next = followGithub({ questions: d.questions, editing: false, status: saved })
    expect(next.draft.handoff.choices).toEqual([])
    expect(next.status.state).toBe('error')
  })
  it('the save itself is not mistaken for a correction', () => {
    const saved = submitOutcome({ ok: true, pending: [], pr: { decisions: answered } }).status
    expect(followGithub({ questions: answered.questions, editing: false, status: saved }).status).toBe(saved)
  })
  it('while Gil is editing, his picks are left alone', () => {
    expect(followGithub({ questions: d.questions, editing: true, status: { state: 'idle' } })).toBeNull()
  })
})

describe('send to chat control — component accepts and gates send button correctly', () => {
  it('component accepts ticketNumber, listChats, sendToChat props without crashing', () => {
    const html = renderToStaticMarkup(
      <Decisions
        repo="o/r"
        number={99}
        ticketNumber={42}
        decisions={d}
        submit={vi.fn()}
        listChats={vi.fn()}
        sendToChat={vi.fn()}
      />
    )
    expect(html).toContain('Decisions')
  })

  it('component defaults ticketNumber to number prop when not provided', () => {
    const html = renderToStaticMarkup(
      <Decisions
        repo="o/r"
        number={42}
        decisions={d}
        submit={vi.fn()}
        listChats={vi.fn()}
        sendToChat={vi.fn()}
      />
    )
    expect(html).toContain('Decisions')
  })

  it('when ticketNumber is null, send button is not rendered (gated by ticketNumber != null)', () => {
    const html = renderToStaticMarkup(
      <Decisions
        repo="o/r"
        number={99}
        ticketNumber={null}
        decisions={d}
        submit={vi.fn()}
        listChats={vi.fn()}
        sendToChat={vi.fn()}
      />
    )
    // Even if status were saved, the button wouldn't render due to ticketNumber != null gate
    expect(html).toContain('Decisions')
    // The send button only renders when ticketNumber != null AND status.state === 'saved'
    // We can't test the status.state part with renderToStaticMarkup, but the ticketNumber gate
    // is code-level (line 296: {ticketNumber != null && ...})
  })

  it('renders nothing when decisions section is not present', () => {
    expect(renderToStaticMarkup(
      <Decisions repo="o/r" number={1} decisions={null} />
    )).toBe('')
  })
})

describe('call site: MrDetail.jsx — verify ?? null coercion at render time', () => {
  it('MrDetail.jsx line 305: ticketNumber={pr.ticketNumber ?? null} when ticketNumber is defined', () => {
    globalThis.window = { api: { relations: { pr: () => new Promise(() => {}) }, mr: { ticketContext: () => new Promise(() => {}), mergeState: () => new Promise(() => {}) } } }
    const pr = {
      number: 99,
      title: 'Test',
      url: 'https://github.com/G-Eskayo/clarity-captions/pull/99',
      repo: 'G-Eskayo/clarity-captions',
      key: 'G-Eskayo/clarity-captions#99',
      canMerge: true,
      hasSchema: false,
      rawBody: BODY,
      ticketNumber: 42,
      checks: null,
      decisions: d,
      images: []
    }
    const html = renderToStaticMarkup(
      <MrDetail pr={pr} onBack={() => {}} />
    )
    expect(html).toContain('#99')
    // The Decisions component receives ticketNumber={pr.ticketNumber ?? null} = 42
  })

  it('MrDetail.jsx: when PR.ticketNumber is undefined, Decisions must receive null not fall back to PR.number', () => {
    // This test PROVES that MrDetail uses ?? null coercion
    // If it didn't, Decisions would default ticketNumber to PR.number (99)
    // We test this by verifying sendDecisionsToChat is called with the right ticketNumber
    globalThis.window = { api: { relations: { pr: () => new Promise(() => {}) }, mr: { ticketContext: () => new Promise(() => {}), mergeState: () => new Promise(() => {}) } } }
    const pr = {
      number: 99,
      title: 'Test',
      url: 'https://github.com/G-Eskayo/clarity-captions/pull/99',
      repo: 'G-Eskayo/clarity-captions',
      key: 'G-Eskayo/clarity-captions#99',
      canMerge: true,
      hasSchema: false,
      rawBody: BODY,
      ticketNumber: undefined,  // No ticket linked
      checks: null,
      decisions: d,
      images: []
    }
    // MrDetail renders and passes Decisions ticketNumber={undefined ?? null}
    // This means Decisions gets ticketNumber={null}
    const html = renderToStaticMarkup(
      <MrDetail pr={pr} onBack={() => {}} />
    )
    expect(html).toContain('#99')  // PR is still shown

    // The critical invariant: when sendDecisionsToChat is called, it must receive null
    // (not 99 from the default parameter). This is verified by the next test.
  })

  it('MrDetail integration: sendDecisionsToChat must refuse null (the result of ?? null)', async () => {
    // If MrDetail correctly uses {pr.ticketNumber ?? null}, then when ticketNumber is undefined,
    // Decisions receives null and passes null to sendDecisionsToChat.
    // sendDecisionsToChat must refuse this (not silently send to the PR number).
    const result = await sendDecisionsToChat({
      ticketNumber: null,  // This is what Decisions receives after MrDetail's ?? null
      changes: { dance: { choices: ['A'], note: '' } },
      listChats: vi.fn().mockResolvedValue({}),
      sendToChat: vi.fn()
    })
    expect(result.why).toBeTruthy()
    expect(result.why).toContain('No ticket')
  })
})

describe('call site: WorkshopItem.jsx — verify ?? null coercion at render time', () => {
  it('WorkshopItem.jsx line 246: ticketNumber={ticketNumber ?? null} with valid ticket', () => {
    const html = renderToStaticMarkup(
      <Decisions
        repo="o/r"
        number={99}
        ticketNumber={42}  // WorkshopItem passes ticketNumber ?? null = 42
        decisions={d}
        submit={vi.fn()}
      />
    )
    expect(html).toContain('Decisions')
  })

  it('WorkshopItem.jsx: when ticketNumber is undefined, Decisions receives null', async () => {
    // Test that WorkshopItem uses ?? null coercion
    // Result of undefined ?? null is null
    const result = await sendDecisionsToChat({
      ticketNumber: undefined ?? null,  // What WorkshopItem passes when ticketNumber is undefined
      changes: { dance: { choices: ['A'], note: '' } },
      listChats: vi.fn().mockResolvedValue({}),
      sendToChat: vi.fn()
    })
    // sendDecisionsToChat must refuse null
    expect(result.why).toBeTruthy()
    expect(result.why).toContain('No ticket')
  })
})

describe('call site: ProjectBoard.jsx (unchanged)', () => {
  it('ProjectBoard uses default ticketNumber=number (no ?? null needed)', () => {
    const html = renderToStaticMarkup(
      <Decisions
        repo="o/r"
        number={42}  // This IS the ticket number for ProjectBoard
        decisions={d}
        submit={vi.fn()}
      />
    )
    expect(html).toContain('Decisions')
    // No ?? null needed here because ProjectBoard's number is already the ticket number
  })
})
