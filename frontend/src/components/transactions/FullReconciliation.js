// Full (two-way) reconciliation report: what is on the statement but not in the books, what is in
// the books but not on the statement, and where the balance difference comes from.
import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { API_URL, getAuthHeaders } from '../../api';
import { getFullReport } from '../../services/reconcileService';
import { LedgerEntryForm, ENDPOINT } from '../finance/LedgerEntryForm';

const pkr = (n, plus = false) =>
  `${n < 0 ? '−' : plus && n > 0 ? '+' : ''}PKR ${Math.abs(Number(n) || 0).toLocaleString(undefined, {
    minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const GAP_LABELS = [
  ['missing', 'Statement rows not in your books'],
  ['extra', 'Entries in your books but not on the statement'],
  ['differing', 'Matched entries that change the balance by a different amount'],
  ['before', "Balance before the statement starts (statement's opening vs your earlier entries)"],
  ['stored_balance', "Account's saved balance vs the sum of its entries (a starting balance shows here too)"],
  ['unexplained', 'Statement rows that do not add up to its closing balance'],
];

const s = {
  card: { margin: '10px 0', padding: 12, borderRadius: 10, background: 'rgba(255,255,255,0.08)', border: '1px solid rgba(255,255,255,0.25)' },
  row: {
    display: 'flex', justifyContent: 'space-between', gap: 10, alignItems: 'center', padding: '8px 0',
    borderTop: '1px solid rgba(255,255,255,0.12)',
  },
  btn: (color) => ({
    padding: '5px 10px', marginLeft: 6, borderRadius: 6, background: 'transparent', cursor: 'pointer', fontWeight: 600,
    color: color || '#fff', border: `1px solid ${color || 'rgba(255,255,255,0.5)'}`,
  }),
  muted: { color: 'rgba(255,255,255,0.75)', fontSize: '0.85rem' },
  tag: { marginLeft: 6, padding: '1px 6px', borderRadius: 6, background: '#B45309', fontSize: '0.75rem', fontWeight: 700 },
  error: { margin: '8px 0', color: '#FCA5A5' },
};

/**
 * @param sessionId reconciliation session
 * @param accounts  all accounts, for the edit form
 * @param onReview  (lineId) => void, open a statement row in the review screen
 * @param onBack    () => void
 * @param onChanged () => void, after an entry was edited or deleted
 */
export function FullReconciliation({ sessionId, accounts = [], onReview, onBack, onChanged }) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [kept, setKept] = useState([]); // entries the user looked at and chose to keep

  const load = useCallback(async () => {
    const res = await getFullReport(sessionId);
    if (res.ok) setReport(res.data);
    else setError(res.error);
  }, [sessionId]);
  useEffect(() => { load(); }, [load]);

  const changed = () => {
    setEditing(null);
    load();
    if (onChanged) onChanged();
  };

  const remove = async (e) => {
    const other = e.from_account && e.to_account ? ` It affects both ${e.from_account} and ${e.to_account}.` : '';
    if (!window.confirm(`Delete this ${e.type} of ${pkr(e.amount)} on ${e.date || 'no date'}`
      + `${e.notes ? ` (${e.notes})` : ''}?${other} Account balances will be updated. This cannot be undone.`)) return;
    setBusyId(e.id);
    setError('');
    try {
      await axios.delete(`${API_URL}/api/${ENDPOINT[e.type]}/${e.id}/`, { headers: getAuthHeaders() });
      changed();
    } catch (err) {
      setError(err.response?.data?.message || err.response?.data?.error || 'Could not delete the entry.');
    } finally {
      setBusyId(null);
    }
  };

  const entryRow = (e, note) => (
    <div key={e.id} style={s.row}>
      <span>
        {e.date || 'No date'} · {e.notes || e.category}
        {e.likely_duplicate && <span style={s.tag}>Likely duplicate</span>}
        <div style={s.muted}>
          {e.type === 'Transfer' ? `Transfer ${e.from_account || '?'} → ${e.to_account || '?'}` : `${e.type} · ${e.category}`}
        </div>
        <strong>{note || pkr(e.effect, true)}</strong>
      </span>
      <span style={{ whiteSpace: 'nowrap' }}>
        <button type="button" style={s.btn()} aria-label={`Edit entry ${e.id}`} onClick={() => setEditing(e)}>Edit</button>
        <button type="button" style={s.btn('#FCA5A5')} aria-label={`Delete entry ${e.id}`} disabled={busyId === e.id}
          onClick={() => remove(e)}>Delete</button>
        {!note && (
          <button type="button" style={s.btn('#6EE7B7')} aria-label={`Keep entry ${e.id}`}
            onClick={() => setKept([...kept, e.id])}>Keep</button>
        )}
      </span>
    </div>
  );

  const back = <button type="button" style={{ ...s.btn(), marginLeft: 0 }} onClick={onBack}>← Back to review</button>;
  const problem = error && <div role="alert" style={s.error}>{error}</div>;
  if (!report) return <div style={{ paddingTop: 16 }}>{back}{problem || <p>Checking your books against the statement…</p>}</div>;

  const gap = report.gap;
  // Likely duplicates first: they are the quickest to settle.
  const extra = report.extra.filter((e) => !kept.includes(e.id))
    .sort((a, b) => Number(b.likely_duplicate) - Number(a.likely_duplicate));

  return (
    <div style={{ paddingTop: 16 }}>
      {back}
      <h3 style={{ margin: '12px 0 4px' }}>Full reconciliation</h3>
      <div style={s.muted}>
        {report.period.from} to {report.period.to} · {report.matched} of {report.rows} statement rows are in your books
      </div>
      {problem}

      <div style={s.card}>
        <strong>Where the difference comes from</strong>
        {!gap && <p style={s.muted}>The statement has no closing balance to compare with.</p>}
        {gap && (
          <>
            <div style={s.muted}>
              Statement {pkr(report.statement_closing)} · Your books {pkr(report.books_balance)}
            </div>
            {GAP_LABELS.filter(([k]) => Math.abs(gap[k]) >= 0.01).map(([k, label]) => (
              <div key={k} style={s.row}><span>{label}</span><strong style={{ whiteSpace: 'nowrap' }}>{pkr(gap[k], true)}</strong></div>
            ))}
            <div style={{ ...s.row, color: Math.abs(gap.difference) < 0.01 ? '#6EE7B7' : '#FCD34D' }}>
              <strong>{Math.abs(gap.difference) < 0.01 ? '✓ Balances match' : 'Total difference'}</strong>
              <strong style={{ whiteSpace: 'nowrap' }}>{pkr(gap.difference, true)}</strong>
            </div>
          </>
        )}
        {report.before_count > 0 && (
          <div style={s.muted}>
            {report.before_count} entr{report.before_count === 1 ? 'y is' : 'ies are'} dated before this file starts, so
            they could not be checked. Use a file covering the account's whole history to check everything.
          </div>
        )}
      </div>

      <div style={s.card}>
        <strong>On the statement, not in your books ({report.missing.length})</strong>
        {report.missing.map((l) => (
          <div key={l.id} style={s.row}>
            <span>
              {l.date || 'No date'} · {l.description}
              <div><strong>{pkr(l.deposit - l.withdrawal, true)}</strong></div>
            </span>
            {['pending', 'skipped'].includes(l.status)
              ? <button type="button" style={s.btn()} onClick={() => onReview(l.id)}>Review</button>
              : <span style={s.muted}>Its entry was removed or changed. Upload the file again to add it.</span>}
          </div>
        ))}
      </div>

      <div style={s.card}>
        <strong>In your books, not on the statement ({extra.length})</strong>
        {kept.length > 0 && (
          <button type="button" style={s.btn()} onClick={() => setKept([])}>Show {kept.length} kept</button>
        )}
        {extra.map((e) => entryRow(e))}
      </div>

      {report.differing.length > 0 && (
        <div style={s.card}>
          <strong>Matched, but the balance changes differently ({report.differing.length})</strong>
          {report.differing.map((d) => entryRow(d.entry,
            `Statement ${pkr(d.statement, true)} · Your books ${pkr(d.entry.effect, true)}`))}
        </div>
      )}

      {editing && (
        <LedgerEntryForm entry={editing} accounts={accounts} onClose={() => setEditing(null)} onSaved={changed} />
      )}
    </div>
  );
}

export default FullReconciliation;
