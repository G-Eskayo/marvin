import { useEffect, useState } from 'react'

// Live chat sessions on this Mac and the other, for the Workshop tab (marvin#1067): one Mac per status line, one chat per row.
// This Mac's chats can be focused; the other Mac's are read-only.
const REMOTE_POLL_MS = 30000

const STATE_CLASS = {
  working: 'text-sky-300',
  'your-turn': 'text-amber-300',
  waiting: 'text-neutral-300',
  done: 'text-emerald-300',
  unknown: 'text-neutral-500'
}

const STATE_DOT = {
  working: 'bg-sky-500 animate-pulse',
  'your-turn': 'bg-amber-500',
  waiting: 'bg-neutral-600',
  done: 'bg-emerald-500',
  unknown: 'bg-neutral-700'
}

function SessionRow({ chat, canFocus, onFocus, onOpenTicket }) {
  const handleFocus = async () => {
    if (canFocus && onFocus) {
      const result = await onFocus(chat.id)
      if (!result.ok) {
        console.error('Focus failed:', result.why)
      }
    }
  }

  const stateLabel = chat.state || 'unknown'

  return (
    <div className="flex items-start gap-3 px-4 py-2">
      <span className={`mt-1 h-2.5 w-2.5 shrink-0 rounded-full ${STATE_DOT[stateLabel] || STATE_DOT.unknown}`} title={`State: ${stateLabel}`} />
      <div className="min-w-0 flex-1">
        <p className={`text-sm ${STATE_CLASS[stateLabel] || STATE_CLASS.unknown}`}>
          <span className="font-medium">{chat.title || `Pane ${chat.pane}`}</span>
          <span className="ml-2 text-xs text-neutral-300">[{stateLabel}]</span>
          {chat.branch && <span className="ml-2 text-xs text-neutral-300">{chat.branch}</span>}
        </p>
        {chat.ticket && (
          <p className="mt-0.5">
            <button
              onClick={() => onOpenTicket?.(chat.repo, chat.ticket)}
              className="text-xs text-blue-300 hover:text-blue-200"
            >
              Ticket #{chat.ticket}
            </button>
          </p>
        )}
      </div>
      {canFocus && (
        <button
          onClick={handleFocus}
          className="shrink-0 rounded bg-neutral-800 px-2 py-1 text-xs text-neutral-300 hover:bg-neutral-700 hover:text-white"
        >
          Focus
        </button>
      )}
    </div>
  )
}

function MacSection({ mac, here, onFocus, onOpenTicket }) {
  const [expanded, setExpanded] = useState(here)
  const hasChats = mac.chats && mac.chats.length > 0

  const chatsSorted = hasChats ? [...mac.chats].sort((a, b) => a.pane - b.pane) : []
  const shownChats = expanded && hasChats ? chatsSorted : chatsSorted.slice(0, 3)
  const hidden = chatsSorted.length - shownChats.length

  const shouldShowExpandButton = hasChats || mac.status !== 'ok'

  return (
    <div className="mb-3 overflow-hidden rounded-lg border border-neutral-800 bg-neutral-900/70">
      {shouldShowExpandButton ? (
        <button
          onClick={() => setExpanded(!expanded)}
          className="w-full px-4 py-3 text-left text-sm font-medium text-neutral-300 hover:bg-neutral-800/50"
        >
          <span className="mr-2">{expanded ? '▾' : '▸'}</span>
          {mac.id}
          {mac.status !== 'ok' && (
            <span className="ml-2 text-xs text-neutral-500">
              ({mac.status === 'wezterm-down' ? 'WezTerm not running' : mac.status === 'unreachable' ? 'unreachable' : mac.status === 'error' ? 'error' : 'unknown'})
            </span>
          )}
          {hasChats && <span className="ml-2 text-xs text-neutral-500">· {mac.chats.length} chat{mac.chats.length !== 1 ? 's' : ''}</span>}
        </button>
      ) : (
        <div className="px-4 py-3 text-sm font-medium text-neutral-300">
          <span className="mr-2">▸</span>
          {mac.id}
          {mac.status !== 'ok' && (
            <span className="ml-2 text-xs text-neutral-500">
              ({mac.status === 'wezterm-down' ? 'WezTerm not running' : mac.status === 'unreachable' ? 'unreachable' : mac.status === 'error' ? 'error' : 'unknown'})
            </span>
          )}
        </div>
      )}
      {expanded && hasChats && (
        <div className="divide-y divide-neutral-800 border-t border-neutral-800">
          {shownChats.map((chat) => (
            <SessionRow
              key={`${mac.id}:${chat.id}`}
              chat={chat}
              canFocus={here && chat.canFocus}
              onFocus={onFocus}
              onOpenTicket={onOpenTicket}
            />
          ))}
          {hidden > 0 && (
            <button
              onClick={() => setExpanded(true)}
              className="w-full px-4 py-2 text-left text-xs text-neutral-400 hover:text-neutral-200"
            >
              Show {hidden} more
            </button>
          )}
        </div>
      )}
    </div>
  )
}

export function SessionsPanelView({ data, onFocus, onOpenTicket }) {
  // Design forbids returning null: always render something, never a blank panel
  if (!data || !data.macs) {
    return (
      <div className="max-w-3xl">
        <p className="mb-3 text-xs text-neutral-500">
          Live chat sessions on this Mac and the other: state of each tab, ticket, and a focus button for this Mac.
        </p>
        <div className="rounded-lg border border-neutral-800 bg-neutral-900/70 px-4 py-3 text-sm text-neutral-400">
          Unable to load chat sessions.
        </div>
      </div>
    )
  }

  if (data.macs.length === 0) {
    return (
      <div className="max-w-3xl">
        <p className="mb-3 text-xs text-neutral-500">
          Live chat sessions on this Mac and the other: state of each tab, ticket, and a focus button for this Mac.
        </p>
        <div className="rounded-lg border border-neutral-800 bg-neutral-900/70 px-4 py-3 text-sm text-neutral-400">
          No machines found.
        </div>
      </div>
    )
  }

  const hasAnyChats = data.macs.some((m) => m.chats?.length > 0)
  const macsToShow = hasAnyChats ? data.macs.filter((m) => m.chats?.length > 0 || m.status !== 'ok') : data.macs

  return (
    <div className="max-w-3xl">
      <p className="mb-3 text-xs text-neutral-500">
        Live chat sessions on this Mac and the other: state of each tab, ticket, and a focus button for this Mac.
      </p>
      {macsToShow.length > 0 ? (
        macsToShow.map((mac) => (
          <MacSection key={mac.id} mac={mac} here={mac.here} onFocus={onFocus} onOpenTicket={onOpenTicket} />
        ))
      ) : (
        <div className="rounded-lg border border-neutral-800 bg-neutral-900/70 px-4 py-3 text-sm text-neutral-400">
          No active chats on this Mac or the other.
        </div>
      )}
    </div>
  )
}

export function SessionRow_Exported({ chat, canFocus, onFocus, onOpenTicket }) {
  return <SessionRow chat={chat} canFocus={canFocus} onFocus={onFocus} onOpenTicket={onOpenTicket} />
}

export default function SessionsPanel({ onOpenTicket }) {
  const [data, setData] = useState(null)

  useEffect(() => {
    let cancelled = false
    const refresh = () => {
      window.api.marvin.listChats()
        .then((r) => !cancelled && setData(r || { macs: [] }))
        .catch(() => !cancelled && setData({ macs: [] }))
    }
    refresh()
    const off = window.api.triggers.on((t) => t.topic === 'chats' && refresh())
    const i = setInterval(refresh, REMOTE_POLL_MS)
    return () => { cancelled = true; off(); clearInterval(i) }
  }, [])

  const handleFocus = async (id) => {
    return window.api.marvin.focusChat(id).catch(() => ({ ok: false, why: 'focus failed' }))
  }

  return <SessionsPanelView data={data} onFocus={handleFocus} onOpenTicket={onOpenTicket} />
}
