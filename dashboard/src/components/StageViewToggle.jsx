import { useEffect, useState } from 'react'

export default function StageViewToggle() {
  const [on, setOn] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    window.api?.stageView?.get?.()
      .then(setOn)
      .catch((e) => setError(String(e.message || e)))
  }, [])

  const toggle = () => {
    const newState = !on
    window.api?.stageView?.set?.(newState)
      .then((result) => {
        setOn(result)
        setError(null)
      })
      .catch((e) => setError(String(e.message || e)))
  }

  const clean = (e) => String(e.message || e).replace(/^Error invoking remote method '[^']*': (Error: )?/, '')

  return (
    <div className="mb-4 rounded-lg border border-neutral-800 bg-neutral-900 p-3" data-testid="stage-view-toggle">
      <div className="flex flex-wrap items-center gap-4 text-sm">
        <span className="font-medium text-neutral-200">Stage view</span>
        <button
          role="switch" aria-checked={on === true} disabled={on === null}
          onClick={toggle}
          className={`rounded-full px-4 py-1 text-xs font-medium ${on ? 'bg-blue-600 text-white' : 'bg-neutral-800 text-neutral-400'}`}
        >
          {on === null ? 'Loading…' : (on ? 'On' : 'Off')}
        </button>
        <span className="ml-auto text-xs text-neutral-500">
          {on ? 'Names hidden, shapes visible' : 'Full detail shown'}
        </span>
      </div>
      {error && <p className="mt-1 text-xs text-red-400">{error}</p>}
    </div>
  )
}
