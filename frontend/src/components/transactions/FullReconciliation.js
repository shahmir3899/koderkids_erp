// Full (two-way) reconciliation report: what is on the statement but not in the books, what is in
// the books but not on the statement, and where the balance difference comes from.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { API_URL, getAuthHeaders } from '../../api';
import { bulkReconcile, decideEntries, getFullReport, undoReconcile } from '../../services/reconcileService';
import { DuplicateMerge } from './DuplicateMerge';
import { SplitMerge } from './SplitMerge';
import { FinishReconciliation } from './FinishReconciliation';
import { LedgerEntryForm, ENDPOINT } from '../finance/LedgerEntryForm';

const pkr = (n, plus = false) =>
  `${n < 0 ? '−' : plus && n > 0 ? '+' : ''}PKR ${Math.abs(Number(n) || 0).toLocaleString(undefined, {
    minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const GAP_LABELS = [
  ['missing', 'Statement rows not in your books'],
  ['extra', 'Entries in your books but not on the statement'],
  ['kept', 'Entries you chose to keep'],
  ['adjustments', 'Balance adjustments you added'],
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
  keepForm: { display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 },
  input: {
    flex: '1 1 160px', minWidth: 0, margin: 0, padding: '6px 10px', borderRadius: 8, color: '#fff',
    border: '1px solid rgba(255,255,255,0.3)', background: 'rgba(255,255,255,0.1)',
  },
  check: { width: 18, height: 18, margin: '0 10px 0 0', display: 'inline-block', flexShrink: 0 },
  tools: { display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', margin: '8px 0' },
  error: { margin: '8px 0', color: '#FCA5A5' },
};

/**
 * @param sessionId reconciliation session
 * @param accounts  all accounts, for the edit form
 * @param onReview  (lineId) => void, open a statement row in the review screen
 * @param onBack    () => void
 * @param onChanged () => void, after an entry was edited or deleted
 * @param onFinished () => void, after the reconciliation was finished
 */
export function FullReconciliation({ sessionId, accounts = [], onReview, onBack, onChanged, onFinished }) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [showKept, setShowKept] = useState(false);
  const [ticks, setTicks] = useState({}); // 'section:key' -> ticked, where the user changed it
  const [bulkReason, setBulkReason] = useState('');
  const [bulkBusy, setBulkBusy] = useState(false);
  const [result, setResult] = useState(null); // {text, failed: [text]} of the last bulk action
  const keptRef = useRef(null);
  const [keeping, setKeeping] = useState(null); // {id, reason}: entry being kept

  const load = useCallback(async () => {
    const res = await getFullReport(sessionId);
    if (res.ok) setReport(res.data);
    else setError(res.error);
  }, [sessionId]);
  useEffect(() => { load(); }, [load]);

  const changed = () => {
    setEditing(null);
    setResult(null);
    load();
    if (onChanged) onChanged();
  };

  // Remembered for this account: entries to keep, and entries that are separate payments.
  const decide = async (body) => {
    setError('');
    const res = await decideEntries(sessionId, body);
    if (!res.ok) return setError(res.error);
    setKeeping(null);
    setReport(res.data);
  };
  const merged = (data) => {
    setReport(data);
    if (onChanged) onChanged();
  };

  // ---- bulk actions ------------------------------------------------------
  // item: {key, label, body (sent to the server), delta (change in the difference), ready (ticked at first)}
  const ticked = (section, item) => ticks[`${section}:${item.key}`] ?? Boolean(item.ready);
  const setTick = (section, items, on) =>
    setTicks({ ...ticks, ...Object.fromEntries(items.map((i) => [`${section}:${i.key}`, on])) });
  const box = (section, item) => item && (
    <input type="checkbox" style={s.check} aria-label={`Select ${item.label}`} checked={ticked(section, item)}
      onChange={(ev) => setTick(section, [item], ev.target.checked)} />
  );

  const runBulk = async (section, chosen, verb) => {
    const before = report.gap?.difference;
    const after = before == null ? null : before + chosen.reduce((sum, i) => sum + i.delta, 0);
    if (!window.confirm(`${verb} ${chosen.length} selected?`
      + (after == null ? '' : `\n\nDifference now: ${pkr(before, true)}\nExpected after: ${pkr(after, true)}`)
      + '\n\nYou can undo this afterwards.')) return;
    setBulkBusy(true);
    setError('');
    setResult(null);
    const res = await bulkReconcile(sessionId, {
      action: section, items: chosen.map((i) => i.body), ...(section === 'keep' ? { reason: bulkReason } : {}) });
    setBulkBusy(false);
    if (!res.ok) return setError(res.error);
    setBulkReason('');
    const labels = new Map(chosen.map((i) => [JSON.stringify(i.body), i.label]));
    setResult({ text: `${res.data.bulk.done} of ${chosen.length} done.`,
      failed: res.data.bulk.failed.map((f, n) => `${labels.get(JSON.stringify(f.item)) || `Item ${n + 1}`}: ${f.error}`) });
    merged(res.data);
  };

  const bulkBar = (section, items, verb) => {
    if (!items.length || report.status === 'completed') return null;
    const chosen = items.filter((i) => ticked(section, i));
    return (
      <div style={s.tools}>
        <label style={{ display: 'flex', alignItems: 'center', cursor: 'pointer' }}>
          <input type="checkbox" style={s.check} checked={chosen.length === items.length}
            onChange={(ev) => setTick(section, items, ev.target.checked)} />
          Select all
        </label>
        {section === 'keep' && chosen.length > 0 && (
          <input aria-label="Reason for all" placeholder="Why keep them? (optional)" style={s.input} maxLength={300}
            value={bulkReason} onChange={(ev) => setBulkReason(ev.target.value)} />
        )}
        <button type="button" style={{ ...s.btn('#6EE7B7'), marginLeft: 0, opacity: chosen.length ? 1 : 0.5 }}
          disabled={!chosen.length || bulkBusy} onClick={() => runBulk(section, chosen, verb)}>
          {`${verb} selected (${chosen.length})`}
        </button>
      </div>
    );
  };

  const undoLast = async (h) => {
    if (!window.confirm(`Undo "${h.label}"? The entries and balances go back to how they were.`)) return;
    setBulkBusy(true);
    setError('');
    setResult(null);
    const res = await undoReconcile(sessionId, h.id);
    setBulkBusy(false);
    if (!res.ok) return setError(res.error);
    merged(res.data);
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

  const entryRow = (e, note, item) => (
    <div key={e.id} style={s.row}>
      {box('keep', item)}
      <span style={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>
        {e.date || 'No date'} · {e.notes || e.category}
        {e.likely_duplicate && <span style={s.tag}>Likely duplicate</span>}
        <div style={s.muted}>
          {e.type === 'Transfer' ? `Transfer ${e.from_account || '?'} → ${e.to_account || '?'}` : `${e.type} · ${e.category}`}
        </div>
        <strong>{note || pkr(e.effect, true)}</strong>
        {e.kept && <div style={s.muted}>Kept{e.reason ? `: ${e.reason}` : ''}</div>}
        {keeping?.id === e.id && (
          <form style={s.keepForm} onSubmit={(ev) => {
            ev.preventDefault();
            decide({ kind: 'keep', ids: [e.id], reason: keeping.reason });
          }}>
            <input aria-label="Reason to keep" placeholder="Why keep it? (optional)" style={s.input} value={keeping.reason}
              maxLength={300} autoFocus onChange={(ev) => setKeeping({ id: e.id, reason: ev.target.value })} />
            <button type="submit" style={s.btn('#6EE7B7')}>Save</button>
            <button type="button" style={s.btn()} onClick={() => setKeeping(null)}>Cancel</button>
          </form>
        )}
      </span>
      <span style={{ whiteSpace: 'nowrap' }}>
        <button type="button" style={s.btn()} aria-label={`Edit entry ${e.id}`} onClick={() => setEditing(e)}>Edit</button>
        <button type="button" style={s.btn('#FCA5A5')} aria-label={`Delete entry ${e.id}`} disabled={busyId === e.id}
          onClick={() => remove(e)}>Delete</button>
        {!note && !e.kept && (
          <button type="button" style={s.btn('#6EE7B7')} aria-label={`Keep entry ${e.id}`}
            onClick={() => setKeeping({ id: e.id, reason: '' })}>Keep</button>
        )}
        {!note && e.kept && (
          <button type="button" style={s.btn()} aria-label={`Stop keeping entry ${e.id}`}
            onClick={() => decide({ kind: 'keep', ids: [e.id], undo: true })}>Undo</button>
        )}
      </span>
    </div>
  );

  const back = <button type="button" style={{ ...s.btn(), marginLeft: 0 }} onClick={onBack}>← Back to review</button>;
  const problem = error && <div role="alert" style={s.error}>{error}</div>;
  if (!report) return <div style={{ paddingTop: 16 }}>{back}{problem || <p>Checking your books against the statement…</p>}</div>;

  const gap = report.gap;
  const pairKey = (d) => d.entries.map((e) => e.id).join('-');
  const duplicates = report.duplicates || [];
  const splits = report.splits || [];
  const kept = report.extra.filter((e) => e.kept);
  const inPair = new Set([...duplicates, ...splits].flatMap((d) => d.entries.map((e) => e.id)));
  // Likely duplicates first: they are the quickest to settle.
  const extra = report.extra.filter((e) => !e.kept && !inPair.has(e.id))
    .sort((a, b) => Number(b.likely_duplicate) - Number(a.likely_duplicate));

  const open = report.status !== 'completed';
  const dupItems = duplicates.map((d) => {
    const gone = d.entries.find((e) => e.id !== d.keep_id);
    return { key: pairKey(d), label: `${gone.date} ${gone.notes || gone.category}`, ready: d.likely, delta: gone.effect || 0,
      body: { keep_id: d.keep_id, remove_id: gone.id } };
  });
  const splitItems = splits.map((d) => {
    const total = (rows) => rows.reduce((sum, r) => sum + r.amount, 0);
    return { key: d.key, label: d.entries.map((e) => e.notes || e.category).join(' + '),
      delta: total(d.rows.filter((r) => r.in_books)),
      body: { keep: d.keep, entry_ids: d.entries.map((e) => e.id),
        rows: d.rows.map((r) => ({ line_id: r.line_id, category: r.category, notes: r.notes })) } };
  });
  // A row that may be part of a split payment is settled there, not added again.
  const inSplit = new Set(splits.flatMap((d) => d.rows.map((r) => r.line_id)));
  const addItems = new Map(report.missing.filter((l) => l.ready && !inSplit.has(l.id)).map((l) => [l.id, {
    key: l.id, label: `${l.date || 'No date'} ${l.description}`, ready: true, delta: l.withdrawal - l.deposit, body: l.id }]));
  const keepItems = new Map(open ? extra.map((e) => [e.id, {
    key: e.id, label: `${e.date || 'No date'} ${e.notes || e.category}`, delta: 0, body: e.id }]) : []);
  const last = report.history?.[0];
  const count = (n, one, many) => (n ? [`${n} ${n === 1 ? one : many}`] : []);
  const left = [
    ...count(report.pending, 'row waiting for review', 'rows waiting for review'),
    ...count(duplicates.length, 'possible duplicate', 'possible duplicates'),
    ...count(splits.length, 'split payment', 'split payments'),
    ...count(extra.length, 'entry not on the statement', 'entries not on the statement'),
  ];

  return (
    <div style={{ paddingTop: 16 }}>
      {back}
      <h3 style={{ margin: '12px 0 4px' }}>Full reconciliation</h3>
      <div style={s.muted}>
        {report.period.from} to {report.period.to} · {report.matched} of {report.rows} statement rows are in your books
      </div>
      {problem}
      {result && (
        <div role="status" style={s.card}>
          {result.text}{result.failed.length > 0 && ` ${result.failed.length} skipped:`}
          {result.failed.map((f) => <div key={f} style={s.error}>{f}</div>)}
        </div>
      )}
      {last && open && (
        <div style={s.tools}>
          <span style={s.muted}>Last action: {last.label}</span>
          <button type="button" style={{ ...s.btn(), marginLeft: 0 }} disabled={bulkBusy} onClick={() => undoLast(last)}>
            Undo last action
          </button>
        </div>
      )}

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

      {duplicates.length > 0 && (
        <div style={s.card}>
          <strong>Entered twice? ({duplicates.length})</strong>
          <div style={s.muted}>These look like one payment entered twice. Nothing changes until you merge. Merge selected uses
            the suggested result; use Compare to change it first.</div>
          {bulkBar('merge_duplicates', dupItems, 'Merge')}
          {duplicates.map((d, i) => (
            <div key={pairKey(d)} style={{ display: 'flex', alignItems: 'flex-start' }}>
              <span style={{ paddingTop: 24 }}>{open && box('merge_duplicates', dupItems[i])}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <DuplicateMerge
                  sessionId={sessionId}
                  pair={d}
                  onMerged={merged}
                  onNotDuplicate={() => decide({ kind: 'not_duplicate', ids: d.entries.map((e) => e.id) })}
                />
              </div>
            </div>
          ))}
        </div>
      )}

      {splits.length > 0 && (
        <div style={s.card}>
          <strong>Split payments? ({splits.length})</strong>
          <div style={s.muted}>Your entries add up exactly to these statement rows. Nothing changes until you merge. Merge
            selected uses the suggested result; use Compare to change it first.</div>
          {bulkBar('merge_splits', splitItems, 'Merge')}
          {splits.map((d, i) => (
            <div key={d.key} style={{ display: 'flex', alignItems: 'flex-start' }}>
              <span style={{ paddingTop: 24 }}>{open && box('merge_splits', splitItems[i])}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <SplitMerge
                  sessionId={sessionId}
                  split={d}
                  onMerged={merged}
                  onSeparate={() => decide({ kind: 'not_duplicate', ids: d.entry_ids })}
                />
              </div>
            </div>
          ))}
        </div>
      )}

      <div style={s.card}>
        <strong>On the statement, not in your books ({report.missing.length})</strong>
        {bulkBar('add_rows', [...addItems.values()], 'Add')}
        {report.missing.map((l) => (
          <div key={l.id} style={s.row}>
            {open && box('add_rows', addItems.get(l.id))}
            <span style={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}>
              {l.date || 'No date'} · {l.description}
              {addItems.has(l.id) && <div style={s.muted}>Will be added as {l.type}{l.category ? ` · ${l.category}` : ''}</div>}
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
        {bulkBar('keep', [...keepItems.values()], 'Keep')}
        {extra.map((e) => entryRow(e, null, keepItems.get(e.id)))}
      </div>

      {kept.length > 0 && (
        <div style={s.card} ref={keptRef}>
          <strong>Kept by you ({kept.length})</strong>
          <button type="button" style={s.btn()} aria-expanded={showKept} onClick={() => setShowKept(!showKept)}>
            {showKept ? 'Hide' : 'Show'}
          </button>
          {showKept && kept.map((e) => entryRow(e))}
        </div>
      )}

      {report.differing.length > 0 && (
        <div style={s.card}>
          <strong>Matched, but the balance changes differently ({report.differing.length})</strong>
          {report.differing.map((d) => entryRow(d.entry,
            `Statement ${pkr(d.statement, true)} · Your books ${pkr(d.entry.effect, true)}`))}
        </div>
      )}

      {report.adjustments?.length > 0 && (
        <div style={s.card}>
          <strong>Balance adjustments ({report.adjustments.length})</strong>
          <div style={s.muted}>Left out of income and expense reports.</div>
          {report.adjustments.map((e) => entryRow(e, pkr(e.effect, true)))}
        </div>
      )}

      {open && (
        <div style={s.card}>
          <strong>Finish</strong>
          <FinishReconciliation
            sessionId={sessionId}
            report={report}
            left={left}
            keptCount={kept.length}
            onShowKept={() => {
              setShowKept(true);
              keptRef.current?.scrollIntoView?.({ behavior: 'smooth' });
            }}
            onAdjusted={changed}
            onFinished={onFinished}
          />
        </div>
      )}

      {editing && (
        <LedgerEntryForm entry={editing} accounts={accounts} onClose={() => setEditing(null)} onSaved={changed} />
      )}
    </div>
  );
}

export default FullReconciliation;
