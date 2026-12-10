import { useCallback, useState } from 'react'
import { itemTarget, targetKey } from '../../lib/workshop_item.js'

export function useOpenItem(nav) {
  const [state, setState] = useState(() => ({ at: nav?.at ?? null, target: nav?.tab === 'workshop' ? itemTarget(nav) : null }))
  let current = state
  if ((nav?.at ?? null) !== state.at && nav?.tab === 'workshop') {
    current = { at: nav.at, target: itemTarget(nav) }
    setState(current)
  }
  const open = useCallback((t) => setState((s) => ({ ...s, target: t ? itemTarget({ item: t }) : null })), [])
  return [current.target, open]
}

export function openHandler(item, setTarget, navigate) {
  if (item.type === 'pr') setTarget({ repo: item.repo, pr: item.number })
  else if (item.type === 'ticket') setTarget({ repo: item.repo, ticket: item.number })
  else navigate('mr-review', { view: 'proposals' })
}

export function pickHandler(id, navigate) {
  if (id === 'projects') navigate('activity')
  else if (id === 'shipped') navigate('mr-review', { view: 'merged' })
  else if (id === 'proposals') navigate('mr-review', { view: 'proposals' })
}
