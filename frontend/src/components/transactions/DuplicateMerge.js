// Two entries that look like one payment: compare them side by side, edit the result, then merge.
import React, { useState } from 'react';
import { mergeDuplicate } from '../../services/reconcileService';

export const pkr = (n, sign = false) => `${n < 0 ? '−' : sign ? '+' : ''}PKR ${Math.abs(Number(n) || 0).toLocaleString(undefined, {
  minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const mergeStyles = {
  wrap: { padding: '12px 0', borderTop: '1px solid rgba(255,255,255,0.12)', marginTop: 8 },
  head: { display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' },
  tag: (likely) => ({
    marginLeft: 8, padding: '1px 8px', borderRadius: 6, fontSize: '0.75rem', fontWeight: 700, color: '#fff',
    background: likely ? '#B45309' : '#4B5563',
  }),
  muted: { color: 'rgba(255,255,255,0.75)', fontSize: '0.85rem' },
  sides: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10, margin: '10px 0' },
  side: (on) => ({
    display: 'block', padding: 10, borderRadius: 10, cursor: 'pointer', overflowWrap: 'anywhere',
    border: on ? '2px solid #6EE7B7' : '1px solid rgba(255,255,255,0.25)',
    background: on ? 'rgba(16,185,129,0.12)' : 'rgba(255,255,255,0.05)',
  }),
  label: { display: 'block', fontSize: '0.85rem', flex: '1 1 160px' },
  input: {
    display: 'block', width: '100%', marginTop: 4, padding: '8px 10px', borderRadius: 8, boxSizing: 'border-box',
    border: '1px solid rgba(255,255,255,0.3)', background: 'rgba(255,255,255,0.1)', color: '#fff',
  },
  btn: (primary) => ({
    padding: '7px 14px', marginRight: 8, borderRadius: 8, cursor: 'pointer', fontWeight: 600, color: '#fff',
    border: primary ? 'none' : '1px solid rgba(255,255,255,0.5)', background: primary ? '#047857' : 'transparent',
  }),
};

const s = mergeStyles;

/**
 * @param pair one item of the full report's "duplicates"
 * @param onMerged (report) => void, with the refreshed full report
 * @param onNotDuplicate () => void
 */
export function DuplicateMerge({ sessionId, pair, onMerged, onNotDuplicate }) {
  const [open, setOpen] = useState(false);
  const [keepId, setKeepId] = useState(pair.keep_id);
  const [form, setForm] = useState({
    date: pair.date, notes: pair.notes, category: pair.entries.find((e) => e.id === pair.keep_id).category,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const keep = pair.entries.find((e) => e.id === keepId);
  const remove = pair.entries.find((e) => e.id !== keepId);
  const set = (field) => (e) => setForm({ ...form, [field]: e.target.value });
  const choose = (entry) => {
    setKeepId(entry.id);
    setForm({ ...form, category: entry.category });
  };

  const merge = async () => {
    const changes = remove.changes.map((c) => `${c.account}: ${pkr(-c.amount, true)}`).join('\n');
    if (!window.confirm(`Delete the entry dated ${remove.date} (${remove.notes || remove.category}) and keep the other one?`
      + `\n\nBalances will change:\n${changes}\n\nYou can undo this afterwards.`)) return;
    setBusy(true);
    setError('');
    const res = await mergeDuplicate(sessionId, { keep_id: keep.id, remove_id: remove.id, ...form });
    setBusy(false);
    if (res.ok) onMerged(res.data);
    else setError(res.error);
  };

  return (
    <div style={s.wrap}>
      <div style={s.head}>
        <span>
          <strong>{pkr(pair.entries[0].effect, true)}</strong>
          <span style={s.tag(pair.likely)}>{pair.likely ? 'Likely' : 'Possible'}</span>
          <div style={s.muted}>{pair.entries.map((e) => `${e.date} ${e.notes || e.category}`).join('  ·  ')}</div>
          <div style={s.muted}>{pair.reasons.join(', ')}</div>
        </span>
        {!open && <button type="button" style={s.btn(true)} onClick={() => setOpen(true)}>Compare</button>}
      </div>
      {open && (
        <>
          <div role="radiogroup" aria-label="Entry to keep" style={s.sides}>
            {pair.entries.map((e) => (
              <label key={e.id} style={s.side(e.id === keepId)}>
                <input type="radio" name={`keep-${pair.entries[0].id}`} checked={e.id === keepId}
                  aria-label={`Keep entry ${e.id}`} onChange={() => choose(e)}
                  style={{ width: 'auto', margin: '0 8px 0 0', display: 'inline-block' }} />
                <strong>{e.id === keepId ? 'Keep this one' : 'Delete this one'}</strong>
                <div>{e.date} · {e.type} · {e.category}</div>
                <div>{e.from_account || '—'} → {e.to_account || '—'}</div>
                <div>{e.notes || 'No description'}</div>
                <div style={s.muted}>{e.on_statement ? 'Matches the statement now' : 'Not on the statement'}</div>
              </label>
            ))}
          </div>
          <strong>After merging</strong>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, margin: '6px 0 10px' }}>
            <label style={s.label}>Date
              <input type="date" aria-label="Merged date" style={s.input} value={form.date} onChange={set('date')} />
            </label>
            <label style={s.label}>Category
              <select aria-label="Merged category" style={s.input} value={form.category} onChange={set('category')}>
                {keep.categories.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </label>
            <label style={{ ...s.label, flexBasis: '100%' }}>Description
              <input aria-label="Merged description" style={s.input} value={form.notes} onChange={set('notes')} />
            </label>
          </div>
          {error && <div role="alert" style={{ color: '#FCA5A5', margin: '8px 0' }}>{error}</div>}
          <button type="button" style={s.btn(true)} disabled={busy || !form.date} onClick={merge}>
            {busy ? 'Merging…' : 'Merge'}
          </button>
          <button type="button" style={s.btn(false)} disabled={busy} onClick={onNotDuplicate}>Not a duplicate</button>
        </>
      )}
    </div>
  );
}

export default DuplicateMerge;
