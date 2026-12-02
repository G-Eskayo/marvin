// State → {glyph, word, Tailwind classes} for chat tabs and sessions (marvin#1061, PRD #1058)
export const chatStateMarks = {
  working: {
    glyph: '◐',
    word: 'working',
    classes: 'text-sky-400'
  },
  'waiting': {
    glyph: '◑',
    word: 'waiting',
    classes: 'text-amber-400'
  },
  'your-turn': {
    glyph: '◒',
    word: 'your turn',
    classes: 'text-neutral-300'
  },
  done: {
    glyph: '◓',
    word: 'done',
    classes: 'text-emerald-400'
  },
  unknown: {
    glyph: '?',
    word: 'unknown',
    classes: 'text-neutral-500'
  }
}

export function markFor(state) {
  return chatStateMarks[state] || chatStateMarks.unknown
}
