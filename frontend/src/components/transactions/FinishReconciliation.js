// The last step of a full reconciliation: finish as it is, fix kept entries, or add a balance adjustment.
import React, { useState } from 'react';
import { adjustReconciliation, completeReconciliation } from '../../services/reconcileService';
import { mergeStyles as s, pkr } from './DuplicateMerge';

const CATEGORY = 'Reconciliation Adjustment';

/**
 * @param report the full report
 * @param left [text], what still has to be looked at (empty when done)
 * @param keptCount number of entries the user kept
 * @param onShowKept () => void
 * @param onAdjusted () => void
 * @param onFinished () => void
 */
export function FinishReconciliation({ sessionId, report, left, keptCount, onShowKept, onAdjusted, onFinished }) {
  const [adjusting, setAdjusting] = useState(false);
  const [form, setForm] = useState({ date: report.period.to || '', reason: '' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const difference = report.gap ? report.gap.difference : 0;
  const differs = Math.abs(difference) >= 0.01;
  const set = (field) => (e) => setForm({ ...form, [field]: e.target.value });

  const run = async (call, done) => {
    setBusy(true);
    setError('');
    const res = await call();
    setBusy(false);
    if (!res.ok) return setError(res.error);
    done();
  };
  const finish = () => {
    if (differs && !window.confirm(`Finish with a difference of ${pkr(difference, true)}? No adjustment will be added.`)) return;
    run(() => completeReconciliation(sessionId), onFinished);
  };
  const adjust = () => {
    if (!window.confirm(`Add a balance adjustment of ${pkr(difference, true)}? `
      + 'The account balance will change. You can undo it later.')) return;
    run(() => adjustReconciliation(sessionId, difference, form), () => {
      setAdjusting(false);
      onAdjusted();
    });
  };

  if (left.length > 0) {
    return <p style={s.muted}>Before you can finish or adjust the balance, settle: {left.join(', ')}.</p>;
  }
  return (
    <>
      <p style={{ margin: '6px 0 10px' }}>
        {!differs && 'Everything is checked and the balances match.'}
        {differs && (
          <>
            Everything is checked. The difference is <strong>{pkr(difference, true)}</strong>
            {keptCount > 0 && Math.abs(difference - report.gap.kept) < 0.01
              && `, all from ${keptCount === 1 ? 'the entry' : `the ${keptCount} entries`} you kept`}.
          </>
        )}
      </p>
      {error && <div role="alert" style={{ color: '#FCA5A5', margin: '8px 0' }}>{error}</div>}
      {adjusting && (
        <>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, margin: '6px 0' }}>
            <label style={s.label}>Date
              <input type="date" aria-label="Adjustment date" style={s.input} value={form.date} onChange={set('date')}
                min={report.period.from || undefined} max={report.period.to || undefined} />
            </label>
            <label style={{ ...s.label, flexGrow: 3 }}>Reason
              <input aria-label="Adjustment reason" style={s.input} value={form.reason} maxLength={300} onChange={set('reason')} />
            </label>
          </div>
          <p style={s.muted}>
            {pkr(difference, true)} as &ldquo;{CATEGORY}&rdquo;. Your books will then be {pkr(report.statement_closing)}. It shows
            in the account ledger but is left out of income and expense reports.
          </p>
          <button type="button" style={s.btn(true)} disabled={busy || !form.date || !form.reason.trim()} onClick={adjust}>
            Add adjustment
          </button>
          <button type="button" style={s.btn(false)} disabled={busy} onClick={() => setAdjusting(false)}>Cancel</button>
        </>
      )}
      {!adjusting && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          <button type="button" style={s.btn(true)} disabled={busy} onClick={finish}>
            {differs ? 'Finish without adjusting' : 'Finish'}
          </button>
          {keptCount > 0 && differs && (
            <button type="button" style={s.btn(false)} disabled={busy} onClick={onShowKept}>Fix kept entries</button>
          )}
          {differs && !report.has_adjustment && (
            <button type="button" style={s.btn(false)} disabled={busy} onClick={() => setAdjusting(true)}>Add an adjustment</button>
          )}
        </div>
      )}
    </>
  );
}

export default FinishReconciliation;
