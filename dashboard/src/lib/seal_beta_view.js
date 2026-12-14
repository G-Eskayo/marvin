export const DEFAULT_COLUMNS = ['device', 'build', 'conversations', 'rating', 'lag_p95', 'thermal']

export const ALL_COLUMNS = [
  'device', 'model_ids', 'build', 'conversations', 'low_sample', 'rated', 'skipped', 'unrated',
  'rating', 'lag_p50', 'lag_p95', 'rewrite_rate', 'relabels_per_min', 'battery_drop',
  'thermal', 'endings', 'minutes'
]

const COLUMN_LABELS = {
  device: 'Device',
  model_ids: 'Model IDs',
  build: 'Build',
  conversations: 'Conversations',
  low_sample: 'Short Sessions',
  rated: 'Rated',
  skipped: 'Skipped',
  unrated: 'Unrated',
  rating: 'Median Rating',
  lag_p50: 'Lag p50 (s)',
  lag_p95: 'Lag p95 (s)',
  rewrite_rate: 'Rewrite Rate',
  relabels_per_min: 'Relabels/min',
  battery_drop: 'Battery/30min (%)',
  thermal: 'Max Thermal',
  endings: 'Endings',
  minutes: 'Total Minutes'
}

export function formatColumnValue(column, value) {
  if (value === null || value === undefined) return '-'
  switch (column) {
    case 'lag_p50':
    case 'lag_p95':
      return typeof value === 'number' ? value.toFixed(2) : value
    case 'rating':
      return typeof value === 'number' ? value.toFixed(1) : value
    case 'rewrite_rate':
    case 'relabels_per_min':
      return typeof value === 'number' ? value.toFixed(2) : value
    case 'battery_drop':
      return typeof value === 'number' ? value.toFixed(1) : value
    case 'minutes':
      return typeof value === 'number' ? value.toFixed(1) : value
    case 'model_ids':
      return Array.isArray(value) ? value.join(', ') : value
    case 'endings':
      if (typeof value === 'object' && value !== null) {
        return Object.entries(value).map(([k, v]) => `${k}: ${v}`).join(', ')
      }
      return value
    default:
      return String(value)
  }
}

export function getColumnLabel(column) {
  return COLUMN_LABELS[column] || column
}

export function deviceRows(summary) {
  if (!summary?.by_device) return []
  return summary.by_device.map(device => ({
    type: 'device',
    device: device.device,
    modelIds: device.model_ids,
    ...device
  }))
}

export function buildRows(summary) {
  if (!summary?.by_build) return []
  return summary.by_build.map(build => ({
    type: 'build',
    build: build.build,
    ...build
  }))
}
