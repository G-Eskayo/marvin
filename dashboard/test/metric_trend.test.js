import { describe, it, expect } from 'vitest';
import { windowDirection, isGapPoint } from '../src/lib/metric_trend.js';

describe('windowDirection', () => {
  it('detects upward trend', () => {
    const points = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
    expect(windowDirection(points, 5, true)).toBe('up');
  });

  it('detects downward trend', () => {
    const points = [10, 9, 8, 7, 6, 5, 4, 3, 2, 1];
    expect(windowDirection(points, 5, false)).toBe('down');
  });

  it('detects stable trend', () => {
    const points = [5, 5, 5, 5, 5, 5, 5, 5, 5, 5];
    expect(windowDirection(points, 5, true)).toBe('stable');
  });

  it('handles fewer than 2*k points', () => {
    const points = [1, 2];
    const result = windowDirection(points, 5, true);
    expect(result).toBe('up');
  });

  it('detects noisy metric with disagreement', () => {
    const points = [1, 2, 3, 4, 5, 10, 9, 8, 7, 6];
    const result = windowDirection(points, 3, true);
    expect(result).toBe('down');
  });
});

describe('isGapPoint', () => {
  it('returns true for null', () => {
    expect(isGapPoint(null)).toBe(true);
  });

  it('returns false for valid numbers', () => {
    expect(isGapPoint(42)).toBe(false);
    expect(isGapPoint(0)).toBe(false);
    expect(isGapPoint(-10)).toBe(false);
  });

  it('returns false for 0 (zero is valid)', () => {
    expect(isGapPoint(0)).toBe(false);
  });
});
