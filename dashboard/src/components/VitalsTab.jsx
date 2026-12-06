import { useEffect, useState, useMemo } from 'react'
import { MoonIcon } from './HealthDashboard.jsx'

const GB = (bytes) => (bytes / (1024 ** 3)).toFixed(2)
const MB = (bytes) => (bytes / (1024 ** 2)).toFixed(0)

function SystemPane({ system, machine }) {
  if (system.error) {
    return (
      <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-4">
        <p className="text-sm text-red-400">Error reading system: {system.error}</p>
      </div>
    )
  }

  const stats = [
    { label: 'CPU', value: `${system.cpu_percent_overall?.toFixed(1)}%`, hint: `${system.cpu_count_logical} cores` },
    { label: 'Memory', value: `${system.memory_percent?.toFixed(1)}%`, hint: `${GB(system.memory_used_bytes)} / ${GB(system.memory_total_bytes)} GB` },
    { label: 'Disk', value: `${system.disk_percent?.toFixed(1)}%`, hint: `${GB(system.disk_used_bytes)} / ${GB(system.disk_total_bytes)} GB` },
    system.thermal_celsius !== null && { label: 'Thermal', value: system.thermal_celsius > 0 ? 'Throttled' : 'Normal' },
    system.gpu_percent !== 'n/a' && { label: 'GPU', value: system.gpu_percent },
  ].filter(Boolean)

  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-4">
      <h3 className="mb-3 text-sm font-medium text-neutral-200">{machine}</h3>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        {stats.map((stat) => (
          <div key={stat.label} className="rounded border border-neutral-800 p-2">
            <p className="text-[11px] uppercase tracking-wide text-neutral-500">{stat.label}</p>
            <p className="text-lg font-semibold text-white">{stat.value}</p>
            {stat.hint && <p className="text-[10px] text-neutral-600">{stat.hint}</p>}
          </div>
        ))}
      </div>
    </div>
  )
}

function ProcessTable({ processes, searchQuery }) {
  const [sortKey, setSortKey] = useState('cpu_percent')
  const [sortAsc, setSortAsc] = useState(false)

  const filtered = useMemo(() => {
    const q = searchQuery.toLowerCase()
    return processes.filter((p) => p.name.toLowerCase().includes(q) || String(p.pid).includes(q))
  }, [processes, searchQuery])

  const sorted = useMemo(() => {
    const sorted = [...filtered]
    sorted.sort((a, b) => {
      let aVal = a[sortKey]
      let bVal = b[sortKey]
      if (aVal === null || aVal === undefined) aVal = -1
      if (bVal === null || bVal === undefined) bVal = -1
      return sortAsc ? aVal - bVal : bVal - aVal
    })
    return sorted
  }, [filtered, sortKey, sortAsc])

  const toggleSort = (key) => {
    if (sortKey === key) {
      setSortAsc(!sortAsc)
    } else {
      setSortKey(key)
      setSortAsc(false)
    }
  }

  return (
    <div className="mt-4 rounded-lg border border-neutral-800 bg-neutral-900">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-neutral-800 text-left text-xs text-neutral-500">
              <th className="px-3 py-2 font-normal">PID</th>
              <th className="px-3 py-2 font-normal cursor-pointer hover:text-neutral-300" onClick={() => toggleSort('name')}>
                Process {sortKey === 'name' && (sortAsc ? '↑' : '↓')}
              </th>
              <th className="px-3 py-2 text-right font-normal cursor-pointer hover:text-neutral-300" onClick={() => toggleSort('cpu_percent')}>
                CPU% {sortKey === 'cpu_percent' && (sortAsc ? '↑' : '↓')}
              </th>
              <th className="px-3 py-2 text-right font-normal cursor-pointer hover:text-neutral-300" onClick={() => toggleSort('memory_percent')}>
                MEM% {sortKey === 'memory_percent' && (sortAsc ? '↑' : '↓')}
              </th>
              <th className="px-3 py-2 text-right font-normal">Threads</th>
              <th className="px-3 py-2 font-normal">User</th>
            </tr>
          </thead>
          <tbody className="font-mono text-neutral-300">
            {sorted.slice(0, 50).map((proc) => (
              <tr key={proc.pid} className="border-t border-neutral-800 hover:bg-neutral-800/50">
                <td className="px-3 py-1 text-neutral-400">{proc.pid}</td>
                <td className="px-3 py-1 max-w-xs truncate" title={proc.name}>
                  {proc.name}
                </td>
                <td className="px-3 py-1 text-right text-neutral-200">{proc.cpu_percent?.toFixed(1)}%</td>
                <td className="px-3 py-1 text-right text-neutral-200">{proc.memory_percent?.toFixed(1)}%</td>
                <td className="px-3 py-1 text-right text-neutral-400">{proc.num_threads}</td>
                <td className="px-3 py-1 text-neutral-500 text-xs">{proc.user || '?'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {sorted.length === 0 && (
        <p className="px-3 py-2 text-xs text-neutral-600">No processes matching "{searchQuery}"</p>
      )}
      {sorted.length > 50 && (
        <p className="px-3 py-2 text-xs text-neutral-600">Showing top 50 of {sorted.length} processes</p>
      )}
    </div>
  )
}

export default function VitalsTab({ ipc }) {
  const [status, setStatus] = useState(null)
  const [history, setHistory] = useState(null)
  const [loading, setLoading] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [selectedMachine, setSelectedMachine] = useState('mac-mini-1')
  const [machines, setMachines] = useState([])

  useEffect(() => {
    const refreshStatus = async () => {
      setLoading(true)
      try {
        const result = await ipc.invoke('vitals:status')
        setStatus(result)
        if (result?.machines) {
          setMachines(result.machines)
        }
      } catch (err) {
        console.error('Failed to fetch vitals status:', err)
      } finally {
        setLoading(false)
      }
    }

    refreshStatus()
    const interval = setInterval(refreshStatus, 5000)
    return () => clearInterval(interval)
  }, [ipc])

  if (loading && !status) {
    return <p className="p-4 text-neutral-500">Loading vitals...</p>
  }

  if (!status) {
    return <p className="p-4 text-red-400">Failed to load vitals</p>
  }

  const machineStatus = status.by_machine?.[selectedMachine]

  return (
    <div className="max-w-6xl p-4">
      <section>
        <h2 className="text-lg font-medium text-neutral-200 mb-4">System Vitals</h2>

        {machines.length > 0 && (
          <div className="mb-4 flex gap-2">
            {machines.map((m) => (
              <button
                key={m}
                onClick={() => setSelectedMachine(m)}
                className={`px-3 py-1 rounded text-sm font-medium transition-colors ${
                  selectedMachine === m
                    ? 'bg-blue-900 text-blue-300'
                    : 'bg-neutral-800 text-neutral-300 hover:bg-neutral-700'
                }`}
              >
                {m}
              </button>
            ))}
          </div>
        )}

        {machineStatus?.system && (
          <SystemPane system={machineStatus.system} machine={selectedMachine} />
        )}
      </section>

      <section className="mt-6">
        <div className="mb-3 flex items-center gap-2">
          <h3 className="text-sm font-medium text-neutral-200">Processes</h3>
          <input
            type="text"
            placeholder="Search by name or PID..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="flex-1 rounded border border-neutral-700 bg-neutral-900 px-3 py-1.5 text-sm text-neutral-200 placeholder-neutral-600 focus:border-blue-600 focus:outline-none"
          />
        </div>

        {machineStatus?.processes ? (
          <ProcessTable processes={machineStatus.processes} searchQuery={searchQuery} />
        ) : (
          <p className="text-xs text-neutral-600">No process data available</p>
        )}
      </section>

      <section className="mt-6">
        <h3 className="text-sm font-medium text-neutral-200 mb-2">Reservations</h3>
        <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-4">
          <p className="text-xs text-neutral-500">No reservations held</p>
        </div>
      </section>
    </div>
  )
}
