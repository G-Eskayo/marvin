import { useEffect, useState } from 'react'
import { stateMark, chatLabel, macStatusMessage, visibleRows } from '../lib/chat_marks.js'

const POLL_MS = 15000 // backstop only: local file watch has no push channel

function useTriggers(topic, pollMs = POLL_MS) {
  const [triggered, setTriggered] = useState(false)
  useEffect(() => {
    const unsubscribe = window.triggers?.on(topic, () => setTriggered((t) => !t))
    return () => unsubscribe?.()
  }, [topic])
  return triggered
}

function useChats() {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const refresh = () => {
    window.api.marvin.listChats()
      .then((r) => { setData(r); setError(null) })
      .catch((e) => { setError(e.message); setData(null) })
  }

  const chatsChanged = useTriggers('chats')
  useEffect(refresh, [chatsChanged])

  useEffect(() => {
    refresh()
    const timer = setInterval(refresh, POLL_MS)
    return () => clearInterval(timer)
  }, [])

  return { data, error }
}

function createFocusHandler(id) {
  return async (e) => {
    e.preventDefault()
    const result = await window.api.marvin.focusChat(id)
    if (!result.ok) {
      console.warn(`Focus failed: ${result.why}`)
    }
  }
}

export default function SessionsPanel() {
  const { data, error } = useChats()

  if (error) {
    return (
      <div className="mb-4 rounded-lg border border-red-900/50 bg-red-950/30 p-3">
        <p className="text-xs text-red-400">Can't read the chat list: {error}</p>
      </div>
    )
  }

  if (!data || !data.macs) {
    return (
      <div className="mb-4 rounded-lg border border-neutral-800 bg-neutral-900/50 p-3">
        <p className="text-xs text-neutral-500">Loading chats...</p>
      </div>
    )
  }

  return (
    <div className="mb-4 space-y-4">
      {data.macs.map((mac) => {
        const statusMsg = macStatusMessage(mac)
        const { shown, total, truncated } = visibleRows((mac.chats || []).length)
        const rows = (mac.chats || []).slice(0, shown)
        const hasRows = rows.length > 0

        return (
          <div key={mac.id} className="rounded-lg border border-neutral-800 bg-neutral-900 p-3">
            <p className="mb-2 text-xs text-neutral-400">
              {mac.id} {!mac.here && <span className="text-neutral-600">(other Mac)</span>}
            </p>

            {statusMsg && (
              <p className="mb-2 text-xs text-neutral-500">{statusMsg}</p>
            )}

            {hasRows && (
              <div className="space-y-1">
                {rows.map((chat) => {
                  const mark = stateMark(chat.state, chat.waitingFor)
                  const label = chatLabel(chat)
                  const canFocus = mac.here && chat.canFocus

                  return (
                    <div
                      key={chat.id}
                      className="flex items-center gap-2 rounded px-2 py-1.5 text-xs text-neutral-200 hover:bg-neutral-800/50"
                    >
                      <span className="shrink-0" style={{ color: mark.hex }} title={mark.word}>
                        {mark.glyph}
                      </span>
                      <span className="truncate flex-1">{label}</span>
                      <span className="shrink-0 text-neutral-500">{mark.word}</span>
                      {canFocus && (
                        <button
                          className="shrink-0 rounded px-1.5 py-0.5 text-neutral-400 hover:bg-neutral-700 hover:text-neutral-200"
                          onClick={createFocusHandler(chat.id)}
                          title="Focus this chat"
                        >
                          Focus
                        </button>
                      )}
                    </div>
                  )
                })}

                {truncated && (
                  <p className="pt-1 text-xs text-neutral-500">
                    + {total - shown} more (showing {shown} of {total})
                  </p>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
