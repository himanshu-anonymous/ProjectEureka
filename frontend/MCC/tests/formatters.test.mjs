import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  computeAttainmentPercent,
  formatDateTime,
  formatDelta,
  formatDistrictLabel,
  formatDurationHHMMSS,
  formatFixed,
  formatNumber,
  formatPercent,
} from '../src/utils/formatters.ts';

describe('Shared Formatters Utility Suite', () => {
  it('formats numbers using en-IN grouping and safe fallbacks', () => {
    assert.equal(formatNumber(1482), '1,482');
    assert.equal(formatNumber(123456), '1,23,456');
    assert.equal(formatNumber('4500'), '4,500');
    assert.equal(formatNumber(null), '—');
    assert.equal(formatNumber(undefined), '—');
    assert.equal(formatNumber(''), '—');
    assert.equal(formatNumber('N/A'), 'N/A');
  });

  it('formats fixed decimals and handles non-finite inputs', () => {
    assert.equal(formatFixed(96.751, 2), '96.75');
    assert.equal(formatFixed(null), '—');
    assert.equal(formatFixed(Number.NaN, 1, 'n/a'), 'n/a');
  });

  it('formats percentages for plain values, ratios, and signed deltas', () => {
    assert.equal(formatPercent(84.91, 1), '84.9%');
    assert.equal(formatPercent(0.842, 1, { isRatio: true }), '84.2%');
    assert.equal(formatPercent(4.2, 1, { signed: true }), '+4.2%');
    assert.equal(formatPercent(-2.5, 1, { signed: true }), '-2.5%');
    assert.equal(formatPercent(undefined), '—');
  });

  it('formats sentiment deltas and durations accurately', () => {
    assert.equal(formatDelta(0.1234, 3), '+0.123');
    assert.equal(formatDelta(-0.05, 2), '-0.05');
    assert.equal(formatDelta(0, 2), '0.00');
    assert.equal(formatDelta(null), 'n/a');
    assert.equal(formatDurationHHMMSS(0), '00:00:00');
    assert.equal(formatDurationHHMMSS(3661), '01:01:01');
    assert.equal(formatDurationHHMMSS(-15), '00:00:00');
  });

  it('formats timestamps, district labels, and bounded attainment percentages', () => {
    const formatted = formatDateTime('2026-12-21T10:30:00Z');
    assert.ok(formatted.includes('2026') && formatted.includes('Dec'));
    assert.equal(formatDateTime('not-a-date'), '—');
    assert.equal(formatDateTime(null), '—');

    assert.equal(formatDistrictLabel('chhatrapati-sambhajinagar'), 'Chhatrapati Sambhajinagar');
    assert.equal(formatDistrictLabel(''), 'Statewide');

    assert.equal(computeAttainmentPercent(300, 300), 100);
    assert.equal(computeAttainmentPercent(450, 300), 100);
    assert.equal(computeAttainmentPercent(75, 150), 50);
    assert.equal(computeAttainmentPercent(10, 0), 0);
  });
});
