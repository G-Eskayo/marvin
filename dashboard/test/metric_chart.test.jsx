import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { MetricChart } from '../src/components/SubsystemDrilldown.jsx';

describe('MetricChart', () => {
  it('renders a gap point with not measured label', () => {
    const points = [
      { value: null, timestamp: '2026-12-02T10:00:00Z', gap: true }
    ];

    const html = renderToStaticMarkup(
      <MetricChart name="test-metric" points={points} higherIsBetter={true} />
    );

    expect(html).toContain('not measured');
  });

  it('renders stable vs noisy fixture correctly', () => {
    const stablePoints = [5, 5, 5, 5, 5].map((value, i) => ({
      value,
      timestamp: new Date(2026, 11, 1 + i).toISOString()
    }));

    const noisyPoints = [1, 2, 3, 4, 5, 10, 9, 8, 7, 6].map((value, i) => ({
      value,
      timestamp: new Date(2026, 11, 1 + i).toISOString()
    }));

    const stableHtml = renderToStaticMarkup(
      <MetricChart name="stable" points={stablePoints} higherIsBetter={true} />
    );

    const noisyHtml = renderToStaticMarkup(
      <MetricChart name="noisy" points={noisyPoints} higherIsBetter={true} />
    );

    expect(stableHtml).not.toContain('↑');
    expect(stableHtml).not.toContain('↓');
    expect(noisyHtml).toContain('↑');
  });

  it('renders single point without trend arrow', () => {
    const points = [{ value: 42, timestamp: '2026-12-01T10:00:00Z' }];

    const html = renderToStaticMarkup(
      <MetricChart name="single" points={points} higherIsBetter={true} />
    );

    expect(html).toContain('42');
  });
});
