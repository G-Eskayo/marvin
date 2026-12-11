/**
 * Pure functions for metric trend analysis.
 * Following the pattern of next_step.js / workshop_feed.js: logic-in-lib, imported by components.
 */

export function windowDirection(points, k = 5, higherIsBetter = true) {
  if (!Array.isArray(points) || points.length < 2) {
    return 'stable';
  }

  let window_k = Math.min(k, Math.floor(points.length / 2)) || 1;

  let lastK, prevK;
  if (points.length < 2 * window_k) {
    lastK = points.slice(-window_k);
    prevK = points.slice(0, points.length - window_k);
  } else {
    lastK = points.slice(-window_k);
    prevK = points.slice(-2 * window_k, -window_k);
  }

  if (!prevK.length || !lastK.length) {
    return 'stable';
  }

  const lastAvg = lastK.reduce((a, b) => a + b, 0) / lastK.length;
  const prevAvg = prevK.reduce((a, b) => a + b, 0) / prevK.length;
  const delta = lastAvg - prevAvg;

  const tol = Math.max(1e-9, Math.abs(prevAvg) * 1e-3);
  if (Math.abs(delta) <= tol) {
    return 'stable';
  }

  return delta > 0 ? 'up' : 'down';
}

export function isGapPoint(value) {
  return value === null || value === undefined;
}

export function transformPointsForChart(history, metricName) {
  if (!Array.isArray(history)) {
    return [];
  }

  const points = [];
  for (const snapshot of history) {
    const metrics = snapshot.metrics || {};
    const metric = metrics[metricName];
    if (!metric) {
      continue;
    }

    const value = metric.value;
    if (isGapPoint(value)) {
      points.push({ value: null, gap: true, timestamp: snapshot.timestamp });
    } else {
      points.push({ value, gap: false, timestamp: snapshot.timestamp });
    }
  }
  return points;
}
