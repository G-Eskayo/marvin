import { useEffect, useState } from 'react'
import { markFor } from '../lib/chat_state_marks.js'

const SHOWN_ROWS = 10

// Chats on this Mac only, grouped by status (active on this Mac first). Focus activates the pane and raises WezTerm.
export function SessionsPanelView({ data, now, onFocus }) {
  const [showAll, setShowAll] = useState(false)

  if (!data?.macs) return null

  const thisMac = data.macs.find((m) => m.here)
  const chats = thisMac?.chats || []

  if (!chats.length) return null

  const rows = chats.sort((a, b) => {
    const orderA = a.state === 'working' ? 0 : a.state === 'waiting' ? 1 : 2
    const orderB = b.state === 'working' ? 0 : b.state === 'waiting' ? 1 : 2
    return orderA - orderB
  })

  const shown = rows.slice(0, SHOWN_ROWS)
  const hasMore = rows.length > SHOWN_ROWS

  const displayed = showAll ? rows : shown

  return (
    <div className="mb-4" data-testid="sessions-panel">
      <p className="mb-2 text-xs text-neutral-400">
        Active chats on this Mac. Click to focus.
      </p>
      <div className="flex flex-col gap-1 rounded-lg border border-neutral-800 bg-neutral-900/70 overflow-hidden">
        {displayed.map((chat) => (
          <ChatRow key={chat.id} chat={chat} onFocus={onFocus} />
        ))}
        {hasMore && (
          <button
            onClick={() => setShowAll(!showAll)}
            className="px-4 py-2 text-left text-sm text-neutral-400 hover:text-neutral-200 hover:bg-neutral-800/50"
          >
            {showAll ? '▾ Show fewer' : `▸ Show all ${rows.length}`}
          </button>
        )}
      </div>
    </div>
  )
}

function ChatRow({ chat, onFocus }) {
  const mark = markFor(chat.state)
  const ticket = chat.ticket ? `#${chat.ticket}` : (chat.repo || chat.cwd || '')

  return (
    <div className="flex items-center justify-between gap-4 border-b border-neutral-800 px-4 py-2 last:border-0 hover:bg-neutral-800/40">
      <div className="flex items-center gap-2 flex-1 min-w-0">
        <span className={`text-sm font-medium shrink-0 ${mark.classes}`} title={mark.word}>
          {mark.glyph}
        </span>
        <span className="text-xs text-neutral-400 shrink-0">
          {mark.word}
        </span>
        <span className="text-xs text-neutral-400 shrink-0">
          {ticket}
        </span>
        <span className="text-xs text-neutral-300 truncate">
          {chat.title}
        </span>
      </div>
      {chat.canFocus && (
        <button
          onClick={() => onFocus(chat.id)}
          className="shrink-0 rounded px-2 py-1 text-xs font-medium bg-neutral-700 text-white hover:bg-neutral-600"
        >
          Focus
        </button>
      )}
    </div>
  )
}

export default function SessionsPanel() {
  const [data, setData] = useState(null)

  useEffect(() => {
    let cancelled = false
    const refresh = () => {
      window.api.marvin.listChats()
        .then((r) => !cancelled && setData(r))
        .catch(() => {})
    }
    refresh()
    const off = window.api.triggers.on((t) => t.topic === 'chat-tabs' && refresh())
    return () => {
      cancelled = true
      off()
    }
  }, [])

  const handleFocus = async (id) => {
    const result = await window.api.marvin.focusChat(id)
    if (!result.ok) {
      console.warn('Focus failed:', result.why)
    }
  }

  return <SessionsPanelView data={data} now={Date.now()} onFocus={handleFocus} />
}
