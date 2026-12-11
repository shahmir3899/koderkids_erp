import { presetRange, matchPreset, rangeLabel } from './datePresets';

const today = new Date(2026, 0, 15); // 15 Jan 2026 — exercises year rollover

test('last month rolls back into the previous year', () => {
  expect(presetRange('lastMonth', today)).toEqual({ start: '2025-12-01', end: '2025-12-31' });
});

test('this month, quarter, last 3 months, years', () => {
  expect(presetRange('thisMonth', today)).toEqual({ start: '2026-01-01', end: '2026-01-31' });
  expect(presetRange('thisQuarter', today)).toEqual({ start: '2026-01-01', end: '2026-03-31' });
  expect(presetRange('last3Months', today)).toEqual({ start: '2025-11-01', end: '2026-01-31' });
  expect(presetRange('thisYear', today)).toEqual({ start: '2026-01-01', end: '2026-12-31' });
  expect(presetRange('lastYear', today)).toEqual({ start: '2025-01-01', end: '2025-12-31' });
  expect(presetRange('all', today)).toEqual({ start: '', end: '' });
});

test('February end date handles leap years', () => {
  expect(presetRange('thisMonth', new Date(2028, 1, 10)).end).toBe('2028-02-29');
});

test('matchPreset and rangeLabel', () => {
  expect(matchPreset('', '', today)).toBe('all');
  expect(matchPreset('2025-12-01', '2025-12-31', today)).toBe('lastMonth');
  expect(matchPreset('2025-12-02', '2025-12-31', today)).toBe('custom');
  expect(rangeLabel('2026-11-01', '2026-11-30')).toBe('1 Nov 2026 – 30 Nov 2026');
  expect(rangeLabel('', '')).toBe('All time');
});
