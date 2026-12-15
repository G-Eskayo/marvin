import { useMemo } from 'react'

function Stat({ label, value, hint }) {
  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-3">
      <p className="text-[11px] uppercase tracking-wide text-neutral-500">{label}</p>
      <p className="text-xl font-semibold text-white">{value}</p>
      {hint && <p className="text-[11px] text-neutral-600">{hint}</p>}
    </div>
  )
}

function RepoSection({ repo, data }) {
  if (!data || !data.time_series || data.time_series.length === 0) {
    return <p className="text-sm text-neutral-500">No data for {repo}</p>
  }

  const latest = data.time_series[data.time_series.length - 1]
  const totalViews = data.time_series.reduce((sum, d) => sum + (d.views_count || 0), 0)

  return (
    <div className="rounded-lg border border-neutral-800 bg-neutral-900 p-4">
      <h4 className="font-mono text-sm font-semibold text-neutral-200">{repo}</h4>
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="Views (cumulative)" value={totalViews.toLocaleString()} hint={`latest day: ${latest.views_count || 0}`} />
        <Stat label="Unique viewers (latest)" value={(latest.views_uniques || 0).toLocaleString()} />
        <Stat label="Clones (cumulative)" value={data.time_series.reduce((sum, d) => sum + (d.clones_count || 0), 0).toLocaleString()} hint={`latest day: ${latest.clones_count || 0}`} />
        <Stat label="Stargazers" value={latest.stargazers_count ? latest.stargazers_count.toLocaleString() : '—'} />
      </div>

      <div className="mt-4">
        <h5 className="text-xs font-semibold text-neutral-300">Recent activity</h5>
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-neutral-500">
              <tr>
                <th className="pb-1 pr-2 font-normal">Date</th>
                <th className="pb-1 pr-2 text-right font-normal">Views</th>
                <th className="pb-1 pr-2 text-right font-normal">Clones</th>
              </tr>
            </thead>
            <tbody className="text-neutral-300">
              {data.time_series.slice(-14).reverse().map((day) => (
                <tr key={day.date} className="border-t border-neutral-800">
                  <td className="py-1 pr-2">{day.date}</td>
                  <td className="py-1 pr-2 text-right">{day.views_count || '—'}</td>
                  <td className="py-1 pr-2 text-right">{day.clones_count || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

export default function GithubTrafficCard({ report, error }) {
  if (error) {
    return <p className="mb-3 text-sm text-amber-300">Could not load traffic data: {error}</p>
  }

  if (!report || !report.repos || Object.keys(report.repos).length === 0) {
    return <p className="p-2 text-neutral-500">No GitHub traffic data yet. Configure repos in ~/.agents/instance/config/traffic.json</p>
  }

  return (
    <div className="max-w-6xl space-y-4">
      {Object.entries(report.repos).map(([repo, data]) => (
        <RepoSection key={repo} repo={repo} data={data} />
      ))}
    </div>
  )
}
