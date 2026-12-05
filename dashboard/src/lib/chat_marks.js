// Chat state labels and status messages (marvin#1065): visual marks, text, and color codes for the Sessions panel.

export const STATE_MARKS = {
  working: { glyph: '▸', word: 'Working', hex: '#6b9ff7' },
  waiting: { glyph: '◆', word: 'Waiting on you', hex: '#ffb84d' },
  'your-turn': { glyph: '▪', word: 'Your turn', hex: '#e5e7eb' },
  done: { glyph: '✓', word: 'Done', hex: '#10b981' },
  unknown: { glyph: '?', word: 'Not responding', hex: '#9ca3af' }
}

export function stateMark(state, waitingFor) {
  const mark = STATE_MARKS[state] || STATE_MARKS.unknown
  if (state === 'waiting' && waitingFor === 'question') {
    return { ...mark, word: 'Waiting for input' }
  }
  return mark
}

export function chatLabel(chat) {
  if (!chat) return ''
  if (chat.ticket) return `#${chat.ticket}`
  if (chat.repo) return chat.repo
  return chat.cwd || '(unknown)'
}

export function macStatusMessage(mac) {
  if (!mac) return ''
  if (mac.status === 'wezterm-down') return 'WezTerm is not running'
  if (mac.status === 'unreachable') return 'Mac not reachable on the network'
  if (mac.status === 'error') {
    const msg = (mac.error || '').slice(0, 100)
      .replace(/[<>"&]/g, (c) => ({ '<': '&lt;', '>': '&gt;', '"': '&quot;', '&': '&amp;' }[c]))
    return `Error: ${msg}`
  }
  if (mac.status === 'ok' && (!mac.chats || mac.chats.length === 0)) return 'No chats open'
  return ''
}

export function visibleRows(total) {
  // Shows up to SHOWN_ROWS rows, adding a "Show all N" link if more exist
  // Returns { shown: N, total, truncated: bool }
  const SHOWN_ROWS = 15 // matches workshop_feed.js
  return { shown: Math.min(total, SHOWN_ROWS), total, truncated: total > SHOWN_ROWS }
}
