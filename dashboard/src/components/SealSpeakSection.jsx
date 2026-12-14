import { useEffect, useState } from 'react'
import { deviceRows, buildRows, formatColumnValue, DEFAULT_COLUMNS } from '../lib/seal_beta_view.js'

export default function SealSpeakSection() {
  const [dash, setDash] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [visibleColumns, setVisibleColumns] = useState(new Set(DEFAULT_COLUMNS))
  const [overrideHours, setOverrideHours] = useState('')
  const [settingOverride, setSettingOverride] = useState(false)

  useEffect(() => {
    async function fetch() {
      try {
        const { view, error: err } = await window.api.sealBeta.view()
        if (err) {
          setError(err)
        } else {
          setDash(view)
          if (view.override !== null) {
            setOverrideHours(String(view.override))
          }
        }
      } catch (e) {
        setError(e.message)
      } finally {
        setLoading(false)
      }
    }
    fetch()
  }, [])

  const handleSetOverride = async () => {
    setSettingOverride(true)
    try {
      const hours = overrideHours.trim() === '' ? null : parseInt(overrideHours, 10)
      const { ok, error: err } = await window.api.sealBeta.setOverride(hours)
      if (err) {
        setError(err)
      } else {
        const { view, error: err2 } = await window.api.sealBeta.view()
        if (err2) {
          setError(err2)
        } else {
          setDash(view)
        }
      }
    } catch (e) {
      setError(e.message)
    } finally {
      setSettingOverride(false)
    }
  }

  if (loading) return <div className="p-4">Loading Seal Speak beta data...</div>
  if (error) return <div className="p-4 text-red-600">Error: {error}</div>
  if (!dash) return <div className="p-4">No data available</div>

  const devices = deviceRows(dash.summary)
  const builds = buildRows(dash.summary)

  return (
    <div className="space-y-8">
      <div className="bg-blue-50 dark:bg-blue-900/20 p-4 rounded">
        <h2 className="text-lg font-semibold mb-2">Seal Speak Beta</h2>
        <div className="grid grid-cols-4 gap-4 text-sm">
          <div>
            <div className="text-gray-600 dark:text-gray-400">Conversations</div>
            <div className="font-semibold">{dash.summary.totals?.conversations ?? 0}</div>
          </div>
          <div>
            <div className="text-gray-600 dark:text-gray-400">Reports</div>
            <div className="font-semibold">{dash.summary.totals?.reports ?? 0}</div>
          </div>
          <div>
            <div className="text-gray-600 dark:text-gray-400">Devices</div>
            <div className="font-semibold">{dash.summary.totals?.devices ?? 0}</div>
          </div>
          <div>
            <div className="text-gray-600 dark:text-gray-400">Last Report</div>
            <div className="font-semibold text-xs">{dash.status?.last_report_at ? new Date(dash.status.last_report_at).toLocaleString() : '-'}</div>
          </div>
        </div>
      </div>

      {devices.length > 0 && (
        <div>
          <h3 className="text-md font-semibold mb-3">By Device</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-sm border-collapse">
              <thead className="bg-gray-100 dark:bg-gray-800">
                <tr>
                  {DEFAULT_COLUMNS.map(col => (
                    <th key={col} className="border px-3 py-2 text-left">{col}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {devices.map((dev, i) => (
                  <tr key={i} className="border-b hover:bg-gray-50 dark:hover:bg-gray-900/50">
                    {DEFAULT_COLUMNS.map(col => (
                      <td key={col} className="border px-3 py-2">
                        {formatColumnValue(col, dev[col.replace(/-/g, '_')])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {builds.length > 0 && (
        <div>
          <h3 className="text-md font-semibold mb-3">By Build</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-sm border-collapse">
              <thead className="bg-gray-100 dark:bg-gray-800">
                <tr>
                  {DEFAULT_COLUMNS.map(col => (
                    <th key={col} className="border px-3 py-2 text-left">{col}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {builds.map((bld, i) => (
                  <tr key={i} className="border-b hover:bg-gray-50 dark:hover:bg-gray-900/50">
                    {DEFAULT_COLUMNS.map(col => (
                      <td key={col} className="border px-3 py-2">
                        {formatColumnValue(col, bld[col.replace(/-/g, '_')])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="bg-amber-50 dark:bg-amber-900/20 p-4 rounded">
        <h3 className="font-semibold mb-2">Manual Override</h3>
        <p className="text-sm text-gray-600 dark:text-gray-400 mb-3">Set hours to suppress alerts. Leave blank to clear.</p>
        <div className="flex gap-2">
          <input
            type="number"
            value={overrideHours}
            onChange={(e) => setOverrideHours(e.target.value)}
            placeholder="Hours (or empty to clear)"
            className="px-3 py-2 border rounded flex-1"
            disabled={settingOverride}
          />
          <button
            onClick={handleSetOverride}
            disabled={settingOverride}
            className="px-4 py-2 bg-blue-600 text-white rounded hover:bg-blue-700 disabled:opacity-50"
          >
            {settingOverride ? 'Setting...' : 'Set'}
          </button>
        </div>
      </div>

      {dash.summary.by_device?.[0]?.notes?.length > 0 && (
        <div>
          <h3 className="text-md font-semibold mb-3">Tester Notes</h3>
          <div className="space-y-3">
            {dash.summary.by_device.flatMap(dev => dev.notes || []).map((note, i) => (
              <div key={i} className="bg-gray-50 dark:bg-gray-900/50 p-3 rounded border-l-4 border-blue-500">
                <div className="text-sm text-gray-600 dark:text-gray-400">Build {note.build} • Rating: {note.rating ?? '-'}</div>
                <div className="mt-1">{note.note}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="text-xs text-gray-500 dark:text-gray-400">
        <p>This data is private to this Mac and never syncs to GitHub.</p>
      </div>
    </div>
  )
}
