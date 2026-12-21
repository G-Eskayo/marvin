import { useEffect, useState } from 'react'

export default function StoragePanel() {
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    const loadStatus = async () => {
      try {
        setLoading(true)
        const result = await window.api.storage.status()
        setStatus(result)
        setError(null)
      } catch (err) {
        setError(err.message || 'Failed to load storage status')
        setStatus(null)
      } finally {
        setLoading(false)
      }
    }
    loadStatus()
  }, [])

  return <StoragePanelView status={status} loading={loading} error={error} />
}

// What the panel shows for a given status (#1611 review: split out so every state can be rendered in a test).
export function StoragePanelView({ status = null, loading = false, error = null }) {
  const [groupBy, setGroupBy] = useState('kind')

  if (loading) {
    return <div className="p-4 text-neutral-400">Loading storage status...</div>
  }

  if (error || !status || status.error) {
    return <div className="p-4 text-red-400">Error: {error || status?.error || 'No storage data'}</div>
  }

  const catalogData = status.catalog
  const coldDrive = status.cold_drive
  const dispatchGuard = status.dispatch_guard

  const isCatalogEmpty = !catalogData || catalogData.error || (catalogData.total_count || 0) === 0
  const isColdDriveConnected = coldDrive?.connected
  const rawGrouped = catalogData?.grouped || {}

  const grouped = groupBy === 'project' ? _regroupByProject(rawGrouped) : rawGrouped

  return (
    <div className="space-y-6 p-4">
      {/* Dispatch Guard / SSD Free */}
      <div className="rounded border border-neutral-700 bg-neutral-900 p-4">
        <h3 className="mb-3 font-mono text-sm text-neutral-400">Dispatch Guard Status</h3>
        {dispatchGuard?.error ? (
          <p className="text-sm text-red-400">{dispatchGuard.error}</p>
        ) : (
          <div className="space-y-2 text-sm">
            <p>Min Disk: <span className="text-neutral-300">{dispatchGuard?.min_disk_gb || '?'} GB</span></p>
            {dispatchGuard?.available_gb != null && (
              <p>Available: <span className="text-neutral-300">{(+dispatchGuard.available_gb).toFixed(1)} GB</span></p>
            )}
            <p>Slots: <span className={dispatchGuard?.has_slots ? 'text-green-400' : 'text-orange-400'}>
              {dispatchGuard?.has_slots ? 'Available' : 'All in use'}
            </span></p>
          </div>
        )}
      </div>

      {/* Cold Drive Health */}
      <div className="rounded border border-neutral-700 bg-neutral-900 p-4">
        <h3 className="mb-3 font-mono text-sm text-neutral-400">MARVIN-Cold Status</h3>
        {!isColdDriveConnected ? (
          <p className="text-sm text-orange-400">⚠️ Cold drive not connected</p>
        ) : coldDrive?.error ? (
          <p className="text-sm text-red-400">{coldDrive.error}</p>
        ) : (
          <HealthCard health={coldDrive?.health} />
        )}
      </div>

      {/* Catalog */}
      {isCatalogEmpty ? (
        <div className="rounded border border-neutral-700 bg-neutral-900 p-8 text-center">
          <p className="text-neutral-400">No items stored yet</p>
          {catalogData?.error && <p className="mt-2 text-sm text-red-400">{catalogData.error}</p>}
        </div>
      ) : (
        <div className="rounded border border-neutral-700 bg-neutral-900 p-4">
          <div className="mb-4 flex items-center justify-between">
            <h3 className="font-mono text-sm text-neutral-400">Storage Items ({catalogData?.total_count || 0})</h3>
            <select
              value={groupBy}
              onChange={(e) => setGroupBy(e.target.value)}
              className="rounded bg-neutral-800 px-2 py-1 text-xs text-neutral-300"
            >
              <option value="kind">Group by kind</option>
              <option value="project">Group by project</option>
            </select>
          </div>

          {Object.keys(grouped).length === 0 ? (
            <p className="text-sm text-neutral-500">No items to display</p>
          ) : (
            <div className="space-y-4">
              {Object.entries(grouped).map(([groupKey, subGroups]) => (
                <div key={groupKey} className="space-y-2">
                  <h4 className="text-xs font-semibold text-neutral-300">{groupKey}</h4>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead>
                        <tr className="border-b border-neutral-700 text-neutral-500">
                          <th className="text-left px-2 py-1">{groupBy === 'project' ? 'Kind' : 'Project'}</th>
                          <th className="text-right px-2 py-1">Count</th>
                          <th className="text-right px-2 py-1">Size</th>
                          <th className="text-right px-2 py-1">Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(subGroups).map(([subKey, group]) => (
                          <tr key={`${groupKey}-${subKey}`} className="border-b border-neutral-800 hover:bg-neutral-800">
                            <td className="px-2 py-2 text-neutral-300">{subKey}</td>
                            <td className="px-2 py-2 text-right text-neutral-400">{group.count}</td>
                            <td className="px-2 py-2 text-right text-neutral-400">
                              {formatBytes(group.size_stored)} / {formatBytes(group.size_raw)}
                            </td>
                            <td className="px-2 py-2 text-right">
                              {group.items?.length > 0 && (
                                <button
                                  onClick={() => alert(`Items: ${group.items.map(i => i.id).join(', ')}`)}
                                  className="text-xs text-blue-400 hover:text-blue-300"
                                >
                                  Details
                                </button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Catalog Diff */}
      {coldDrive?.catalog_diff && !coldDrive.catalog_diff.error && (
        <CatalogDiffCard diff={coldDrive.catalog_diff} />
      )}
    </div>
  )
}

function HealthCard({ health }) {
  if (!health) return <p className="text-sm text-neutral-400">No health data</p>
  if (health.error) return <p className="text-sm text-red-400">{health.error}</p>

  const status = health.status || 'unknown'
  const statusColor = status === 'ok' ? 'text-green-400' : status === 'warning' ? 'text-orange-400' : 'text-red-400'

  return (
    <div className="space-y-1 text-sm">
      <p>Status: <span className={statusColor}>{status}</span></p>
      {health.message && <p className="text-neutral-400">{health.message}</p>}
    </div>
  )
}

function CatalogDiffCard({ diff }) {
  const hasIssues = (diff.only_local?.length || 0) + (diff.only_drive?.length || 0) + (diff.differ?.length || 0) > 0

  if (!hasIssues) return null

  return (
    <div className="rounded border border-orange-900 bg-orange-950 p-4">
      <h3 className="mb-2 font-mono text-sm text-orange-300">⚠️ Catalog Mismatch</h3>
      <div className="space-y-1 text-xs text-orange-200">
        {diff.only_local?.length > 0 && <p>Local only: {diff.only_local.join(', ')}</p>}
        {diff.only_drive?.length > 0 && <p>Drive only: {diff.only_drive.join(', ')}</p>}
        {diff.differ?.length > 0 && <p>Different: {diff.differ.join(', ')}</p>}
      </div>
    </div>
  )
}

function formatBytes(bytes) {
  if (!bytes) return '0 B'
  const gb = bytes / 1e9
  return gb >= 1 ? `${gb.toFixed(2)} GB` : `${(bytes / 1e6).toFixed(0)} MB`
}

function _regroupByProject(kindToProjects) {
  const result = {}
  for (const [kind, projects] of Object.entries(kindToProjects)) {
    for (const [project, group] of Object.entries(projects)) {
      if (!result[project]) {
        result[project] = {}
      }
      result[project][kind] = group
    }
  }
  return result
}
