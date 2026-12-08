// Entries that add up to several statement rows (one payment split up): choose which side stays, then merge.
import React, { useState } from 'react';
import { mergeSplit } from '../../services/reconcileService';
import { mergeStyles as s, pkr } from './DuplicateMerge';

/**
 * @param split one item of the full report's "splits"
 * @param onMerged (report) => void, with the refreshed full report
 * @param onSeparate () => void, the user says they are separate payments
 */
export function SplitMerge({ sessionId, split, onMerged, onSeparate }) {
  const [open, setOpen] = useState(false);
  const [keep, setKeep] = useState(split.keep);
  const [rows, setRows] = useState(split.rows.map((r) => ({ line_id: r.line_id, category: r.category, notes: r.notes })));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const total = split.rows.reduce((sum, r) => sum + r.amount, 0);
  const inBooks = split.rows.filter((r) => r.in_books).length;
  const deleted = keep === 'rows' ? split.entries.length : inBooks;
  const change = (i, field) => (e) => setRows(rows.map((r, n) => (n === i ? { ...r, [field]: e.target.value } : r)));

  const merge = async () => {
    const added = keep === 'rows' ? split.rows.length - inBooks : 0;
    if (!window.confirm(`Delete ${deleted} entr${deleted === 1 ? 'y' : 'ies'}`
      + `${added ? ` and add ${added}` : ''}, keeping ${keep === 'rows' ? "the statement's rows" : 'your entries'}?`
      + '\n\nThe account balance will change. You can undo this afterwards.')) return;
    setBusy(true);
    setError('');
    const res = await mergeSplit(sessionId, { keep, entry_ids: split.entries.map((e) => e.id), rows });
    setBusy(false);
    if (res.ok) onMerged(res.data);
    else setError(res.error);
  };

  const option = (value, title, items) => (
    <label style={s.side(keep === value)}>
      <input type="radio" name={`split-${split.key}`} checked={keep === value} onChange={() => setKeep(value)}
        aria-label={title} style={{ width: 'auto', margin: '0 8px 0 0', display: 'inline-block' }} />
      <strong>{title}</strong>
      {items}
    </label>
  );

  return (
    <div style={s.wrap}>
      <div style={s.head}>
        <span>
          <strong>{pkr(total, true)}</strong>
          <div style={s.muted}>
            {split.entries.map((e) => `${e.date} ${e.notes || e.category}`).join('  +  ')} = {split.rows.length} statement
            row{split.rows.length === 1 ? '' : 's'}
          </div>
          <div style={s.muted}>{split.reasons.join(', ')}</div>
        </span>
        {!open && <button type="button" style={s.btn(true)} onClick={() => setOpen(true)}>Compare</button>}
      </div>
      {open && (
        <>
          <div role="radiogroup" aria-label="Which to keep" style={s.sides}>
            {option('entries', 'Keep my entries', split.entries.map((e) => (
              <div key={e.id}>{e.date} · {pkr(e.effect, true)} · {e.category}<div style={s.muted}>{e.notes || 'No description'}</div></div>
            )))}
            {option('rows', 'Keep the statement rows', split.rows.map((r) => (
              <div key={r.line_id}>
                {r.date} · {pkr(r.amount, true)}
                <div style={s.muted}>{r.description || 'No description'}{r.in_books ? '' : ' (will be added)'}</div>
              </div>
            )))}
          </div>
          {keep === 'entries' && (
            <p style={s.muted}>Your entries stay as they are, including their schools, and count as matched with these rows.</p>
          )}
          {keep === 'rows' && split.rows.map((r, i) => (
            <div key={r.line_id} style={{ display: 'flex', flexWrap: 'wrap', gap: 10, marginBottom: 10 }}>
              <label style={s.label}>{pkr(r.amount, true)} category
                <select style={s.input} value={rows[i].category} onChange={change(i, 'category')}>
                  {r.categories.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </label>
              <label style={{ ...s.label, flexGrow: 3 }}>Description
                <input style={s.input} value={rows[i].notes} onChange={change(i, 'notes')} />
              </label>
            </div>
          ))}
          {error && <div role="alert" style={{ color: '#FCA5A5', margin: '8px 0' }}>{error}</div>}
          <button type="button" style={s.btn(true)} disabled={busy} onClick={merge}>{busy ? 'Merging…' : 'Merge'}</button>
          <button type="button" style={s.btn(false)} disabled={busy} onClick={onSeparate}>Separate payments</button>
        </>
      )}
    </div>
  );
}

export default SplitMerge;
