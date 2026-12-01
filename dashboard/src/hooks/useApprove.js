import { useEffect, useState } from 'react'
import { opForHead } from '../lib/merge_progress.js'

export const MERGE_STATUSES = new Set(['approving', 'error', 'reengaged', 'interrupted', 'merged', 'queued', 'waiting-memory'])

export function statusFromOp(m) {
  if (!m || !m.state || m.state === 'idle') return { status: 'idle', errorMessage: null, progress: null }
  if (m.state === 'merging') return { status: 'approving', errorMessage: m.notice || null, progress: m.progress || null }
  // marvin#940: merged on a backup Mac: which one, and the OS flag when its tests ran on another OS.
  if (m.state === 'merged' && m.mergedOn && !m.elsewhere) return { status: 'merged', errorMessage: m.note || null, progress: m.progress || null, machine: m.mergedOn }
  if (m.state === 'merged') return { status: 'merged', errorMessage: m.elsewhere ? m.reason || 'Merged on GitHub' : null, progress: m.progress || null }
  return { status: m.state, errorMessage: m.reason || null, progress: m.progress || null, machine: m.machine || null }
}

// Extract the merge status machine: manages the state of an in-flight approval/merge.
// Returns { status, errorMessage, progress, machine }
export function useApprove(prUrl, headRefOid) {
  const [status, setStatus] = useState('idle') // idle | approving | error | reengaged | interrupted | merged | queued | waiting-memory
  const [errorMessage, setErrorMessage] = useState(null)
  const [progress, setProgress] = useState(null) // the merge's stages (marvin#568)
  const [mergedAt, setMergedAt] = useState(null) // when GitHub confirmed it (the merged line inside an MR, #838)
  const [machine, setMachine] = useState(null) // the Mac an approval waits on for memory (marvin#940)

  // The merge runs in the main process, so this hook can be unmounted (you navigate away) and remounted mid-merge.
  // One read when the component mounts (or the PR's head changes) picks up a merge already running; after that every
  // change is pushed (mr:mergeEvent), never re-read on a timer (marvin#568, CONTEXT "Triggers over polling").
  useEffect(() => {
    let cancelled = false
    let pushed = false
    const apply = (m) => {
      const v = statusFromOp(m)
      setProgress(v.progress)
      if (v.status === 'merged') setMergedAt((t) => t ?? m.at ?? Date.now())
      if (v.status === 'idle') {
        // Nothing running, or the last failure was on an older commit than this PR's head (a fix was pushed).
        setStatus((s) => (MERGE_STATUSES.has(s) ? 'idle' : s))
        setErrorMessage(null)
      } else {
        setStatus(v.status)
        setErrorMessage(v.errorMessage)
        setMachine(v.machine || null)
      }
    }
    const off = window.api.mr.onMergeEvent?.((url, op) => {
      if (cancelled || url !== prUrl) return
      pushed = true
      apply(opForHead(op, headRefOid))
    })
    window.api.mr.mergeState(prUrl, headRefOid)
      .then((m) => { if (!cancelled && !pushed) apply(m) }) // a push that arrived first is newer than this read
      .catch(() => { /* keep whatever this component already knows */ })
    return () => { cancelled = true; off?.() }
  }, [prUrl, headRefOid])

  return { status, errorMessage, progress, machine, mergedAt, setStatus, setErrorMessage, setMachine }
}
