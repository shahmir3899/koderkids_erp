// Quick date-range presets for finance filters. Dates are built in local time
// (never toISOString, which shifts to UTC and can land on the previous day).

const pad = (n) => String(n).padStart(2, '0');
export const toYMD = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

const monthStart = (y, m) => new Date(y, m, 1);
const monthEnd = (y, m) => new Date(y, m + 1, 0);   // day 0 of next month = last day of this one

export const DATE_PRESETS = [
  { key: 'all', label: 'All Time' },
  { key: 'thisMonth', label: 'This Month' },
  { key: 'lastMonth', label: 'Last Month' },
  { key: 'last3Months', label: 'Last 3 Months' },
  { key: 'thisQuarter', label: 'This Quarter' },
  { key: 'thisYear', label: 'This Year' },
  { key: 'lastYear', label: 'Last Year' },
];

/** Returns { start, end } as 'YYYY-MM-DD' strings ('' = open-ended) for a preset key. */
export function presetRange(key, today = new Date()) {
  const y = today.getFullYear();
  const m = today.getMonth();
  switch (key) {
    case 'thisMonth':
      return { start: toYMD(monthStart(y, m)), end: toYMD(monthEnd(y, m)) };
    case 'lastMonth':
      return { start: toYMD(monthStart(y, m - 1)), end: toYMD(monthEnd(y, m - 1)) };
    case 'last3Months':   // the two previous months plus this one
      return { start: toYMD(monthStart(y, m - 2)), end: toYMD(monthEnd(y, m)) };
    case 'thisQuarter': {
      const q = Math.floor(m / 3) * 3;
      return { start: toYMD(monthStart(y, q)), end: toYMD(monthEnd(y, q + 2)) };
    }
    case 'thisYear':
      return { start: `${y}-01-01`, end: `${y}-12-31` };
    case 'lastYear':
      return { start: `${y - 1}-01-01`, end: `${y - 1}-12-31` };
    case 'all':
    default:
      return { start: '', end: '' };
  }
}

/** Which preset (if any) a start/end pair matches; 'custom' otherwise. */
export function matchPreset(start, end, today = new Date()) {
  const hit = DATE_PRESETS.find((p) => {
    const r = presetRange(p.key, today);
    return r.start === start && r.end === end;
  });
  return hit ? hit.key : 'custom';
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const pretty = (ymd) => {
  const [y, m, d] = ymd.split('-').map(Number);
  return `${d} ${MONTHS[m - 1]} ${y}`;
};

/** Human label for a range, e.g. "1 Nov 2026 – 30 Nov 2026", "All time", "Up to 5 Mar 2026". */
export function rangeLabel(start, end) {
  if (!start && !end) return 'All time';
  if (start && end) return `${pretty(start)} – ${pretty(end)}`;
  return start ? `From ${pretty(start)}` : `Up to ${pretty(end)}`;
}
