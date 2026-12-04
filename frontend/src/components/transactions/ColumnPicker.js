// Lets the user say which spreadsheet columns hold what, so the statement is read exactly
// instead of guessed. Two layouts: Debit / Credit / Balance, or one +/- Amount and Balance.
import React, { useMemo, useState } from 'react';

const LAYOUTS = [
  { value: 'debit_credit', label: '3 columns: Debit, Credit and Balance' },
  { value: 'signed', label: '2 columns: one +/− Amount and Balance' },
];

const s = {
  box: { marginTop: 12, padding: 14, borderRadius: 10, background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.25)' },
  grid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10, margin: '10px 0' },
  label: { display: 'block', fontSize: '0.85rem', color: 'rgba(255,255,255,0.85)' },
  input: {
    display: 'block', width: '100%', marginTop: 4, padding: '7px 9px', borderRadius: 8, boxSizing: 'border-box',
    border: '1px solid rgba(255,255,255,0.35)', background: 'rgba(255,255,255,0.12)', color: '#fff',
  },
  layout: (on) => ({
    flex: 1, padding: '9px 10px', borderRadius: 8, cursor: 'pointer', fontWeight: 700, color: '#fff', textAlign: 'left',
    border: on ? '2px solid #fff' : '1px solid rgba(255,255,255,0.35)',
    background: on ? 'rgba(255,255,255,0.25)' : 'rgba(255,255,255,0.06)',
  }),
  tableWrap: { overflowX: 'auto', marginTop: 10 },
  table: { borderCollapse: 'collapse', fontSize: 12, color: '#fff', minWidth: '100%' },
  th: (role) => ({
    padding: '5px 8px', textAlign: 'left', whiteSpace: 'nowrap', borderBottom: '1px solid rgba(255,255,255,0.3)',
    background: role ? 'rgba(16,185,129,0.35)' : 'transparent',
  }),
  td: (role) => ({
    padding: '4px 8px', whiteSpace: 'nowrap', borderBottom: '1px solid rgba(255,255,255,0.1)',
    background: role ? 'rgba(16,185,129,0.15)' : 'transparent',
  }),
  row: { display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 },
  primary: { padding: '10px 16px', borderRadius: 8, border: 'none', background: '#059669', color: '#fff', fontWeight: 700, cursor: 'pointer' },
  secondary: { padding: '10px 16px', borderRadius: 8, border: '1px solid rgba(255,255,255,0.5)', background: 'transparent', color: '#fff', cursor: 'pointer' },
  error: { color: '#FCA5A5', marginTop: 8, fontSize: '0.9rem' },
  hint: { color: 'rgba(255,255,255,0.75)', fontSize: '0.8rem', marginTop: 4 },
};
const opt = { color: '#000' };
const str = (v) => (v === null || v === undefined ? '' : String(v));

export function ColumnPicker({ preview, busy, onStart, onGuess, onCancel }) {
  const g = preview.guess || {};
  const [m, setM] = useState({
    layout: g.layout || 'debit_credit',
    date: str(g.date),
    description: str((g.description || [])[0]),
    details: '',
    debit: str(g.debit),
    credit: str(g.credit),
    amount: str(g.amount),
    balance: str(g.balance),
    positive: g.positive || 'auto',
  });
  const [error, setError] = useState('');
  const set = (key) => (e) => setM({ ...m, [key]: e.target.value });

  // Which role each column has, to highlight it in the sample.
  const roles = useMemo(() => {
    const out = {};
    const add = (key, name) => { if (m[key] !== '') out[m[key]] = name; };
    add('date', 'Date');
    add('description', 'Description');
    add('details', 'Details');
    if (m.layout === 'debit_credit') { add('debit', 'Debit (out)'); add('credit', 'Credit (in)'); } else { add('amount', '+/− Amount'); }
    add('balance', 'Balance');
    return out;
  }, [m]);

  const select = (key, label, optional = false) => (
    <label style={s.label}>
      {label}
      <select aria-label={label} style={s.input} value={m[key]} onChange={set(key)}>
        <option style={opt} value="">{optional ? 'None' : 'Choose column…'}</option>
        {preview.columns.map((c) => (
          <option style={opt} key={c.index} value={String(c.index)}>{c.name}</option>
        ))}
      </select>
    </label>
  );

  const start = () => {
    const needed = m.layout === 'debit_credit' ? ['date', 'debit', 'credit'] : ['date', 'amount'];
    const names = { date: 'Date', debit: 'Debit', credit: 'Credit', amount: '+/− Amount' };
    const missing = needed.find((k) => m[k] === '');
    if (missing) return setError(`Choose the ${names[missing]} column.`);
    const money = m.layout === 'debit_credit' ? [m.debit, m.credit, m.balance] : [m.amount, m.balance];
    const picked = [m.date, ...money].filter((v) => v !== '');
    if (new Set(picked).size !== picked.length) return setError('Each of Date, amount and Balance needs its own column.');
    setError('');
    const num = (v) => (v === '' ? null : Number(v));
    onStart({
      header_row: preview.header_row,
      layout: m.layout,
      date: num(m.date),
      description: [m.description, m.details].filter((v) => v !== '').map(Number),
      balance: num(m.balance),
      ...(m.layout === 'debit_credit'
        ? { debit: num(m.debit), credit: num(m.credit) }
        : { amount: num(m.amount), positive: m.positive }),
    });
  };

  return (
    <div style={s.box}>
      <strong>2. Tell us which columns to use</strong>
      <div style={s.hint}>{preview.row_count} rows found. Pick the layout of your file, then the columns.</div>

      <div role="group" aria-label="Layout" style={{ ...s.row, marginTop: 10 }}>
        {LAYOUTS.map((l) => (
          <button key={l.value} type="button" aria-pressed={m.layout === l.value} style={s.layout(m.layout === l.value)}
            onClick={() => setM({ ...m, layout: l.value })}>
            {l.label}
          </button>
        ))}
      </div>

      <div style={s.grid}>
        {select('date', 'Date')}
        {select('description', 'Description', true)}
        {select('details', 'Extra details', true)}
        {m.layout === 'debit_credit' ? (
          <>
            {select('debit', 'Debit (money out)')}
            {select('credit', 'Credit (money in)')}
          </>
        ) : (
          <>
            {select('amount', '+/− Amount')}
            <label style={s.label}>
              A positive amount means
              <select aria-label="A positive amount means" style={s.input} value={m.positive} onChange={set('positive')}>
                <option style={opt} value="auto">Work it out from Balance</option>
                <option style={opt} value="in">Money in</option>
                <option style={opt} value="out">Money out</option>
              </select>
            </label>
          </>
        )}
        {select('balance', 'Balance', true)}
      </div>
      {m.balance === '' && (
        <div style={s.hint}>Without a Balance column the rows cannot be checked against each other.</div>
      )}

      <div style={s.tableWrap}>
        <table style={s.table}>
          <thead>
            <tr>
              {preview.columns.map((c) => (
                <th key={c.index} style={s.th(roles[c.index])}>
                  {c.name}
                  {roles[c.index] && <div style={{ fontWeight: 400 }}>→ {roles[c.index]}</div>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.sample.map((r, i) => (
              <tr key={i}>
                {r.map((v, j) => <td key={j} style={s.td(roles[preview.columns[j].index])}>{v}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {error && <div role="alert" style={s.error}>{error}</div>}
      <div style={s.row}>
        <button type="button" style={s.primary} disabled={busy} onClick={start}>
          {busy ? 'Reading statement…' : 'Read with these columns'}
        </button>
        <button type="button" style={s.secondary} disabled={busy} onClick={onGuess}>Let the agent guess</button>
        <button type="button" style={s.secondary} disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export default ColumnPicker;
