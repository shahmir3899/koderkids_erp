// ============================================
// RECONCILIATION WIZARD
// Guided bank-statement reconciliation: pick account, upload statement,
// review each missing entry (approve / skip), check the balance.
// Location: frontend/src/components/transactions/ReconciliationWizard.js
// ============================================

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'react-toastify';
import { AccountSelect } from '../common/ui/AccountSelect';
import { ColumnPicker } from './ColumnPicker';
import { FullReconciliation } from './FullReconciliation';
import { LearnedPanel } from './LearnedPanel';
import {
  getReconciliation,
  getStatementColumns,
  startReconciliation,
  getOpenReconciliation,
  reconcileLineAction,
  adjustReconciliation,
  completeReconciliation,
  discardReconciliation,
  skipEarlierRows,
  getBooksBalanceAt,
} from '../../services/reconcileService';

const money = (n) =>
  `PKR ${Math.abs(Number(n) || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

// Balances can be negative; money() alone drops the sign.
const signedMoney = (n) => `${Number(n) < 0 ? '−' : ''}${money(n)}`;

const TYPES_FOR = { in: ['Income', 'Transfer'], out: ['Expense', 'Transfer'] };
// Statement rows the user decides on (unreadable rows are asked about, not dropped).
const REVIEWABLE = ['new', 'earlier', 'unreadable'];
const LOANS = ['Loan Received', 'Loan Paid'];
const FLAG_LABELS = {
  amount: 'Amount', date: 'Date', category: 'Category', school: 'School', description: 'Description',
  type: 'Type', counter_account: 'Other account', match: 'Already in your books?', duplicate: 'Listed twice?',
};
const isSpreadsheet = (f) => /\.(xlsx|xls|csv)$/i.test(f?.name || '');

const lineDirection = (l) => (l.deposit > 0 && !(l.withdrawal > 0) ? 'in' : l.withdrawal > 0 && !(l.deposit > 0) ? 'out' : '');
const lineAmount = (l) => {
  const d = lineDirection(l);
  return d === 'in' ? String(l.deposit) : d === 'out' ? String(l.withdrawal) : '';
};

export const ReconciliationWizard = ({
  accounts = [],
  schools = [],
  incomeCategories = [],
  expenseCategories = [],
  onRefresh,
}) => {
  const [accountId, setAccountId] = useState('');
  const [file, setFile] = useState(null);
  const [columns, setColumns] = useState(null); // spreadsheet column picker data
  const [session, setSession] = useState(null);
  const [mode, setMode] = useState('quick'); // 'quick' = missing rows only, 'full' = both ways
  const [showFull, setShowFull] = useState(false);
  const [showLearned, setShowLearned] = useState(false);
  const [resumable, setResumable] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [showSkipped, setShowSkipped] = useState(false);
  const [edit, setEdit] = useState({});
  const [applySimilar, setApplySimilar] = useState(false); // approve look-alike rows the same way
  const [booksBalance, setBooksBalance] = useState(null); // {date, books_balance} for the current row
  const [viewId, setViewId] = useState(null); // a line picked with Back/Next; null = next to review
  const [confirmText, setConfirmText] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const fileInput = useRef(null);

  // ---- derived -----------------------------------------------------------
  const lines = useMemo(() => session?.lines || [], [session]);
  // Review order: rows after the last entry already in the books come first;
  // rows from before that point (bucket 'earlier') come last.
  const reviewList = useMemo(() => {
    const own = lines.filter((l) => l.status !== 'matched');
    return [...own.filter((l) => l.bucket !== 'earlier'), ...own.filter((l) => l.bucket === 'earlier')];
  }, [lines]);
  const skipped = useMemo(
    () => lines.filter((l) => l.status === 'skipped' && REVIEWABLE.includes(l.bucket)),
    [lines]
  );
  const current = useMemo(
    () => (viewId && reviewList.find((l) => l.id === viewId)) || reviewList.find((l) => l.status === 'pending') || null,
    [viewId, reviewList]
  );
  const position = current ? reviewList.findIndex((l) => l.id === current.id) : -1;
  const isPending = current?.status === 'pending';
  // Fields of the current line the user must check, e.g. {amount: 'reason', category: 'reason'}.
  const flags = useMemo(() => {
    const out = {};
    (current?.suggestion?.review || []).forEach((f) => {
      out[f.field] = f.reason;
    });
    return out;
  }, [current]);
  const categoryOptions = useMemo(
    () => (edit.transaction_type === 'Income' ? incomeCategories : edit.transaction_type === 'Expense' ? expenseCategories : []),
    [edit.transaction_type, incomeCategories, expenseCategories]
  );
  const otherAccounts = useMemo(
    () => accounts.filter((a) => !session || a.id !== session.account.id),
    [accounts, session]
  );

  // Reset the edit form whenever a different line comes up.
  useEffect(() => {
    if (!current) return;
    const s = current.suggestion || {};
    const direction = lineDirection(current);
    setEdit({
      direction,
      amount: lineAmount(current),
      // A null type means the user asked to choose it on this row: preselect nothing.
      transaction_type: 'type' in s && !s.type ? '' : s.type || (direction === 'in' ? 'Income' : direction === 'out' ? 'Expense' : ''),
      category: s.category || '',
      school: s.school_id ? String(s.school_id) : '',
      notes: current.description || '',
      counter_account_id: s.counter_account_id || '',
      date: current.date || '',
    });
  }, [current?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Books vs statement: the books' balance at the end of the current row's day.
  const approvedCount = session?.counts?.approved;
  useEffect(() => {
    setBooksBalance(null);
    if (!session?.id || !current?.date) return;
    let cancelled = false;
    getBooksBalanceAt(session.id, current.date).then((res) => {
      if (!cancelled && res.ok) setBooksBalance(res.data);
    });
    return () => {
      cancelled = true;
    };
  }, [session?.id, current?.id, current?.date, approvedCount]); // eslint-disable-line react-hooks/exhaustive-deps

  // Offer to resume an unfinished reconciliation for the chosen account.
  useEffect(() => {
    setResumable(null);
    if (!accountId || session) return;
    let cancelled = false;
    getOpenReconciliation(accountId).then((res) => {
      if (!cancelled && res.ok && res.data && res.data.id) setResumable(res.data);
    });
    return () => {
      cancelled = true;
    };
  }, [accountId, session]);

  // ---- actions -----------------------------------------------------------
  // Spreadsheets first show the column picker; other files are read straight away.
  const handleStart = async () => {
    if (!accountId || !file) return;
    if (isSpreadsheet(file) && !columns) {
      setBusy(true);
      setError('');
      const res = await getStatementColumns(file);
      setBusy(false);
      if (res.ok) return setColumns(res.data);
      // If the columns cannot be listed, fall back to reading the file as before.
    }
    return readStatement(null);
  };

  const readStatement = async (mapping) => {
    setBusy(true);
    setError('');
    const res = await startReconciliation(file, accountId, mapping);
    setBusy(false);
    if (!res.ok) return setError(res.error);
    setSession(res.data);
    setShowFull(mode === 'full');
    setViewId(null);
    setFile(null);
    setColumns(null);
  };

  const chooseFile = (f) => {
    setFile(f);
    setColumns(null);
  };

  const act = useCallback(
    async (line, action, body) => {
      if (!session || busy) return;
      setBusy(true);
      setError('');
      const res = await reconcileLineAction(session.id, line.id, action, body);
      setBusy(false);
      if (!res.ok) return setError(res.error);
      setSession(res.data);
      if (res.data.bulk_approved) toast.success(`Also approved ${res.data.bulk_approved} similar row(s)`);
      // After a decision move on to the next line to review; after "review again" stay on it.
      if (action !== 'reopen') setViewId(null);
      if (action === 'approve' && onRefresh) onRefresh();
    },
    [session, busy, onRefresh]
  );

  const go = (step) => {
    const next = reviewList[position + step];
    if (next) {
      setError('');
      setViewId(next.id);
    }
  };

  const approve = useCallback(() => {
    if (!current || !isPending) return;
    const amount = Number(String(edit.amount || '').replace(/,/g, ''));
    if (!edit.direction) return setError('Choose whether the money came in or went out.');
    if (!(amount > 0)) return setError('Enter the amount from the statement.');
    if (!edit.date) return setError('Enter the date of this entry.');
    if (!edit.transaction_type) return setError('Choose the type of this entry.');
    if (edit.transaction_type === 'Transfer' && !edit.counter_account_id) {
      return setError('Choose the other account for this transfer.');
    }
    if (edit.transaction_type !== 'Transfer' && !categoryOptions.includes(edit.category)) {
      return setError('Choose a category for this entry.');
    }
    if (edit.transaction_type === 'Income' && edit.category === 'Loan Received' && !edit.counter_account_id) {
      return setError('Choose who the loan was received from.');
    }
    if (edit.transaction_type === 'Income' && !edit.school) {
      return setError('Choose the school this money came from, or "No school".');
    }
    const near = current.suggestion?.possible_match;
    if (near && !window.confirm(`Your books already have PKR ${Number(near.amount).toLocaleString()} on ${near.date}`
      + `${near.notes ? ` (${near.notes})` : ''}. Add this as a separate payment anyway?`)) return;
    act(current, 'approve', {
      ...(near ? { confirm_not_duplicate: true } : {}),
      direction: edit.direction,
      amount: String(amount),
      transaction_type: edit.transaction_type,
      category: edit.category,
      notes: edit.notes,
      date: edit.date,
      counter_account_id: edit.counter_account_id ? Number(edit.counter_account_id) : undefined,
      ...(edit.transaction_type === 'Income'
        ? { school_id: edit.school === 'none' ? null : Number(edit.school) }
        : {}),
      ...(applySimilar ? { apply_to_similar: true } : {}),
    });
  }, [current, isPending, edit, categoryOptions, act, applySimilar]);

  const earlierPending = lines.filter((l) => l.bucket === 'earlier' && l.status === 'pending').length;
  const handleSkipEarlier = async () => {
    setBusy(true);
    setError('');
    const res = await skipEarlierRows(session.id);
    setBusy(false);
    if (!res.ok) return setError(res.error);
    setSession(res.data);
    setViewId(null);
    toast.success(`Skipped ${res.data.skipped_earlier} row(s) from before the sync point`);
  };

  // Money in/out decides which types fit; keep the type valid when it changes.
  const setDirection = (direction) => {
    const allowed = TYPES_FOR[direction] || [];
    const type = allowed.includes(edit.transaction_type)
      ? edit.transaction_type
      : direction === 'in' ? 'Income' : direction === 'out' ? 'Expense' : '';
    setEdit({ ...edit, direction, transaction_type: type, category: type === edit.transaction_type ? edit.category : '' });
  };

  // Income means money came in and Expense money went out; a transfer can go either way.
  const chooseType = (type) => {
    const direction = type === 'Income' ? 'in' : type === 'Expense' ? 'out' : edit.direction;
    setEdit({ ...edit, direction, transaction_type: type, category: type === edit.transaction_type ? edit.category : '' });
  };

  const skip = useCallback(() => current && isPending && act(current, 'skip'), [current, isPending, act]);

  // Keyboard: A = approve, S = skip (ignored while typing in a field).
  useEffect(() => {
    const onKey = (e) => {
      if (showFull || !current || !isPending || e.metaKey || e.ctrlKey || e.altKey) return;
      const tag = (e.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'select' || tag === 'textarea') return;
      if (e.key === 'a' || e.key === 'A') approve();
      if (e.key === 's' || e.key === 'S') skip();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [current, isPending, approve, skip, showFull]);

  const handleAdjust = async () => {
    setBusy(true);
    setError('');
    const res = await adjustReconciliation(session.id, session.balance.difference);
    setBusy(false);
    if (!res.ok) return setError(res.error);
    setSession(res.data);
    setConfirmText('');
    setConfirmed(false);
    toast.warn('Adjustment entry created');
    if (onRefresh) onRefresh();
  };

  // Throw away the unfinished reconciliation; entries already approved stay in the books.
  const handleDiscard = async () => {
    if (!resumable) return;
    if (!window.confirm('Discard this unfinished reconciliation? Entries you already approved stay in your books; '
      + 'the rest of its review is lost.')) return;
    setBusy(true);
    const res = await discardReconciliation(resumable.id);
    setBusy(false);
    if (!res.ok) return setError(res.error);
    setResumable(null);
    toast.success('Unfinished reconciliation discarded');
  };

  const handleFinish = async () => {
    setBusy(true);
    const res = await completeReconciliation(session.id);
    setBusy(false);
    if (!res.ok) return setError(res.error);
    toast.success('Reconciliation finished');
    setSession(null);
    setShowFull(false);
    if (onRefresh) onRefresh();
  };

  // ---- views -------------------------------------------------------------
  const chosenAccount = accounts.find((a) => String(a.id) === String(accountId));
  if (!session && showLearned && chosenAccount) {
    return (
      <div style={styles.wrap}>
        <LearnedPanel account={chosenAccount} onBack={() => setShowLearned(false)} />
      </div>
    );
  }
  if (!session) {
    return (
      <div style={styles.wrap}>
        <h3 style={{ ...styles.h3, marginTop: 16 }}>Choose the account and upload its statement</h3>
        <div style={styles.label}>
          Account
          <AccountSelect label="Account" accounts={accounts} value={accountId} onChange={setAccountId} style={{ marginTop: 4 }} />
        </div>
        {chosenAccount && (
          <button type="button" style={styles.small} onClick={() => setShowLearned(true)}>What it learned for this account</button>
        )}

        <div role="group" aria-label="Reconciliation type" style={{ display: 'flex', gap: 8, margin: '10px 0' }}>
          {[
            ['quick', 'Quick', 'Review what is missing from your books'],
            ['full', 'Full', 'Check the statement and your books both ways'],
          ].map(([value, label, about]) => (
            <button key={value} type="button" aria-pressed={mode === value} style={{ ...typeButton(mode === value), padding: '10px 12px', textAlign: 'left' }}
              onClick={() => setMode(value)}>
              {label}
              <span style={{ ...styles.hint, display: 'block', fontWeight: 400 }}>{about}</span>
            </button>
          ))}
        </div>

        {resumable && (
          <div style={styles.notice}>
            <strong>Unfinished reconciliation</strong> for this account ({resumable.file_name || 'statement'},{' '}
            {resumable.counts.pending} line(s) waiting).
            <div style={{ marginTop: 8 }}>
              <button type="button" style={styles.primary} onClick={() => { setSession(resumable); setShowFull(mode === 'full'); }}>
                Resume
              </button>
              <button type="button" style={styles.discard} disabled={busy} onClick={handleDiscard}>
                Discard
              </button>
            </div>
          </div>
        )}

        <div
          style={styles.drop}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            if (e.dataTransfer.files[0]) chooseFile(e.dataTransfer.files[0]);
          }}
          onClick={() => fileInput.current && fileInput.current.click()}
        >
          <input
            ref={fileInput}
            type="file"
            accept=".pdf,.xlsx,.xls,.csv,.png,.jpg,.jpeg"
            style={{ display: 'none' }}
            onChange={(e) => chooseFile(e.target.files[0] || null)}
          />
          {file ? <strong>{file.name}</strong> : 'Drop the bank statement here, or click to choose (PDF, Excel, CSV, image)'}
        </div>

        {error && <div style={styles.error}>{error}</div>}
        {columns ? (
          <ColumnPicker
            preview={columns}
            busy={busy}
            onStart={readStatement}
            onGuess={() => readStatement(null)}
            onCancel={() => setColumns(null)}
            accounts={accounts.filter((a) => String(a.id) !== String(accountId))}
          />
        ) : (
          <button type="button" style={styles.primary} disabled={!accountId || !file || busy} onClick={handleStart}>
            {busy ? 'Reading statement…' : 'Read statement'}
          </button>
        )}
        <p style={styles.hint}>Nothing is saved to your books until you approve a line.</p>
      </div>
    );
  }

  // Entries changed in the full report: refresh the session's balance and the page behind it.
  const refreshSession = async () => {
    const res = await getReconciliation(session.id);
    if (res.ok) setSession(res.data);
    if (onRefresh) onRefresh();
  };

  if (showFull) {
    return (
      <div style={styles.wrap}>
        <FullReconciliation
          sessionId={session.id}
          accounts={accounts}
          onBack={() => setShowFull(false)}
          onReview={(id) => { setViewId(id); setShowFull(false); }}
          onChanged={refreshSession}
          onFinished={() => {
            toast.success('Reconciliation finished');
            setSession(null);
            setShowFull(false);
            if (onRefresh) onRefresh();
          }}
        />
      </div>
    );
  }

  const b = session.balance;
  const diff = b.difference;

  return (
    <div style={styles.wrap}>
      {/* Summary and balance bar */}
      <div style={styles.stickyBar}>
        <div style={{ ...styles.barRow, flexWrap: 'nowrap' }}>
          <span style={{ minWidth: 0 }}>
            <strong style={{ display: 'block', fontSize: '1.05rem' }}>{session.account.name}</strong>
            <span style={{ ...styles.muted, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {session.file_name}
            </span>
          </span>
          <button type="button" style={{ ...styles.small, flexShrink: 0 }} disabled={busy} onClick={() => setShowFull(true)}>
            Full reconciliation
          </button>
        </div>
        <div style={styles.tiles}>
          <div>
            <div style={styles.muted}>Statement</div>
            <strong>{b.statement_closing == null ? '—' : signedMoney(b.statement_closing)}</strong>
          </div>
          <div>
            <div style={styles.muted}>Your books</div>
            <strong>{signedMoney(b.system_balance)}</strong>
          </div>
          <div>
            <div style={styles.muted}>Difference</div>
            <strong style={{ color: b.matches ? '#6EE7B7' : diff == null ? '#fff' : '#FCA5A5' }}>
              {b.matches ? '✓ Balances match' : diff == null ? '—' : `${diff > 0 ? '+' : '−'}${money(diff)}`}
            </strong>
          </div>
        </div>
        <div style={styles.muted}>
          {session.counts.pending} to review · {session.counts.matched} in your books · {session.counts.approved} added ·{' '}
          {session.counts.skipped} skipped
        </div>
      </div>

      <p style={styles.hint}>{session.anchor_note}</p>
      {session.parse_mismatches > 0 && (
        <div style={styles.notice}>
          {session.parse_mismatches} statement row(s) do not follow the running balance. Check those amounts
          carefully; they may have been misread.
        </div>
      )}
      {earlierPending > 0 && (
        <div style={styles.notice}>
          {earlierPending} row(s) are dated before the last entry already in your books, so they are probably
          handled already.
          <div style={{ marginTop: 8 }}>
            <button type="button" style={styles.primary} disabled={busy} onClick={handleSkipEarlier}>
              Skip all {earlierPending}
            </button>
          </div>
        </div>
      )}
      {error && <div style={styles.error}>{error}</div>}

      {/* Review card */}
      {current ? (
        <div style={styles.card}>
          <div style={styles.cardTop}>
            <button type="button" style={styles.small} disabled={busy || position <= 0} onClick={() => go(-1)}>
              ← Back
            </button>
            <span style={styles.muted}>
              Entry {position + 1} of {reviewList.length}
            </span>
            <button
              type="button"
              style={styles.small}
              disabled={busy || position >= reviewList.length - 1}
              onClick={() => go(1)}
            >
              Next →
            </button>
          </div>
          <div style={{ ...styles.cardTop, justifyContent: 'flex-start', marginTop: 6 }}>
            {current.status === 'approved' && <span style={{ ...styles.tag, background: '#065F46' }}>Entered</span>}
            {current.status === 'skipped' && <span style={{ ...styles.tag, background: '#374151' }}>Skipped</span>}
            {current.bucket === 'earlier' && <span style={styles.tag}>Before the last entry in your books</span>}
            {current.balance_ok === false && <span style={{ ...styles.tag, background: '#991B1B' }}>Balance mismatch</span>}
          </div>

          {!isPending ? (
            <div style={{ marginTop: 10 }}>
              <div style={styles.date}>{current.date}</div>
              <div style={styles.desc}>{current.description || '(no description)'}</div>
              <div style={{ ...styles.amount, color: current.deposit > 0 ? '#6EE7B7' : '#FCA5A5' }}>
                {current.deposit > 0 ? '+ ' : '− '}
                {money(current.deposit > 0 ? current.deposit : current.withdrawal)}
              </div>
              {current.status === 'approved' ? (
                <p style={styles.hint}>
                  Already entered in your books. To change it, edit the transaction on the Transactions page.
                </p>
              ) : (
                <button type="button" style={styles.primary} disabled={busy} onClick={() => act(current, 'reopen')}>
                  Review again
                </button>
              )}
              {reviewList.some((l) => l.status === 'pending') && (
                <div style={{ marginTop: 10 }}>
                  <button type="button" style={styles.link} onClick={() => setViewId(null)}>
                    Go to the next entry waiting for review
                  </button>
                </div>
              )}
            </div>
          ) : (
          <>
          {Object.keys(flags).length > 0 && (
            <div style={styles.notice}>
              <strong>Please check before approving:</strong>
              <ul style={{ margin: '6px 0 0 18px', padding: 0 }}>
                {Object.entries(flags).map(([field, reason]) => (
                  <li key={field}>
                    <strong>{FLAG_LABELS[field] || field}</strong>: {reason}
                  </li>
                ))}
              </ul>
              {current.suggestion?.possible_match?.reason === 'date' && (
                <button type="button" style={styles.samePayment} disabled={busy} onClick={() => act(current, 'link')}>
                  Same payment, don't add it again
                </button>
              )}
            </div>
          )}

          {current.suggestion?.learned && !Object.values(flags).some((r) => r.startsWith(current.suggestion.learned.reason)) && (
            <div style={styles.hint}>{current.suggestion.learned.reason}</div>
          )}

          <div style={{ ...styles.amount, color: edit.direction === 'in' ? '#6EE7B7' : edit.direction === 'out' ? '#FCA5A5' : '#fff' }}>
            {edit.direction === 'in' ? '+ ' : edit.direction === 'out' ? '− ' : ''}
            {Number(String(edit.amount || '').replace(/,/g, '')) > 0
              ? money(String(edit.amount).replace(/,/g, ''))
              : 'Amount needed'}
          </div>

          <div style={styles.formGrid}>
            <label style={styles.label}>
              Date
              <input
                type="date"
                value={edit.date || ''}
                min={current.suggestion?.date_min || undefined}
                max={current.suggestion?.date_max || undefined}
                onChange={(e) => setEdit({ ...edit, date: e.target.value })}
                style={flagged(styles.input, flags.date)}
              />
            </label>
            <label style={styles.label}>
              Amount (PKR)
              <input
                inputMode="decimal"
                value={edit.amount || ''}
                placeholder="e.g. 25000"
                onChange={(e) => setEdit({ ...edit, amount: e.target.value })}
                style={flagged(styles.input, flags.amount)}
              />
            </label>
            <label style={styles.label}>
              Money
              <select
                value={edit.direction || ''}
                onChange={(e) => setDirection(e.target.value)}
                style={flagged(styles.input, flags.amount && !edit.direction)}
              >
                <option value="">Choose…</option>
                <option value="in">Came in (deposit)</option>
                <option value="out">Went out (withdrawal)</option>
              </select>
            </label>
          </div>
          {current.balance != null && (
            <p style={styles.hint}>Statement running balance after this row: {signedMoney(current.balance)}</p>
          )}
          {current.balance != null && booksBalance && booksBalance.date === current.date && (() => {
            const gap = Number(current.balance) - Number(booksBalance.books_balance);
            const agree = Math.abs(gap) < 0.01;
            return (
              <p style={{ ...styles.hint, color: agree ? '#6EE7B7' : '#FCD34D' }}>
                Your books at the end of {current.date}: {signedMoney(booksBalance.books_balance)}{' '}
                {agree
                  ? '✓ agrees with the statement'
                  : `⚠ ${gap > 0 ? 'short' : 'over'} by ${money(gap)} (other rows on the same day can cause a temporary gap)`}
              </p>
            );
          })()}

          <label style={styles.label}>
            Description
            <input
              value={edit.notes || ''}
              placeholder="What was this payment for?"
              onChange={(e) => setEdit({ ...edit, notes: e.target.value })}
              style={flagged(styles.input, flags.description)}
            />
          </label>

          <div style={styles.formGrid}>
            <div style={styles.label}>
              Type
              <div role="group" aria-label="Type" style={{ display: 'flex', gap: 6 }}>
                {['Income', 'Expense', 'Transfer'].map((t) => (
                  <button
                    key={t}
                    type="button"
                    aria-pressed={edit.transaction_type === t}
                    onClick={() => chooseType(t)}
                    style={typeButton(edit.transaction_type === t)}
                  >
                    {t}
                  </button>
                ))}
              </div>
            </div>
            {edit.transaction_type === 'Transfer' ? (
              <div style={styles.label}>
                {edit.direction === 'in' ? 'Received from account' : 'Sent to account'}
                <AccountSelect
                  label={edit.direction === 'in' ? 'Received from account' : 'Sent to account'}
                  accounts={otherAccounts}
                  value={edit.counter_account_id || ''}
                  onChange={(id) => setEdit({ ...edit, counter_account_id: id })}
                  style={flagged({ marginTop: 4 }, flags.counter_account || !edit.counter_account_id)}
                />
              </div>
            ) : (
              <label style={styles.label}>
                Category
                <select
                  value={categoryOptions.includes(edit.category) ? edit.category : ''}
                  disabled={!edit.transaction_type}
                  onChange={(e) => setEdit({ ...edit, category: e.target.value })}
                  style={flagged(styles.input, !categoryOptions.includes(edit.category))}
                >
                  <option value="">Choose a category…</option>
                  {categoryOptions.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {edit.transaction_type !== 'Transfer' && LOANS.includes(edit.category) && (
              <div style={styles.label}>
                {edit.category === 'Loan Received' ? 'Received from (lender)' : 'Paid to (lender, optional)'}
                <AccountSelect
                  label="Lender"
                  accounts={otherAccounts}
                  value={edit.counter_account_id || ''}
                  onChange={(id) => setEdit({ ...edit, counter_account_id: id })}
                  placeholder={edit.category === 'Loan Received' ? 'Select lender…' : 'None'}
                  style={flagged({ marginTop: 4 }, edit.category === 'Loan Received' && !edit.counter_account_id)}
                />
              </div>
            )}
            {edit.transaction_type === 'Income' && (
              <label style={styles.label}>
                School
                <select
                  value={edit.school || ''}
                  onChange={(e) => setEdit({ ...edit, school: e.target.value })}
                  style={flagged(styles.input, !edit.school)}
                >
                  <option value="">Choose a school…</option>
                  <option value="none">No school</option>
                  {schools.map((sc) => (
                    <option key={sc.id} value={String(sc.id)}>
                      {sc.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          {edit.transaction_type === 'Transfer' && (
            <p style={styles.hint}>
              {(() => {
                const here = session.account.name;
                const other = otherAccounts.find((a) => String(a.id) === String(edit.counter_account_id));
                const there = other ? other.account_name : 'the other account';
                const [from, to] = edit.direction === 'in' ? [there, here] : [here, there];
                return `Moves ${money(edit.amount ? String(edit.amount).replace(/,/g, '') : 0)} from ${from} to ${to}: money out of ${from}, money into ${to}. One entry updates both balances.`;
              })()}
            </p>
          )}
          {edit.transaction_type && edit.transaction_type !== 'Transfer' && categoryOptions.length === 0 && (
            <p style={styles.hint}>
              No {edit.transaction_type.toLowerCase()} categories exist yet. Add them on the Transactions page first.
            </p>
          )}

          <label style={{ ...styles.hint, display: 'flex', gap: 6, alignItems: 'center', marginTop: 8 }}>
            <input type="checkbox" checked={applySimilar} onChange={(e) => setApplySimilar(e.target.checked)} />
            Also approve rows with a very similar description the same way (rows with open questions are left for you)
          </label>
          <div style={styles.actions}>
            <button type="button" style={styles.approve} disabled={busy} onClick={approve}>
              ✓ Approve <kbd style={styles.kbd}>A</kbd>
            </button>
            <button type="button" style={styles.skip} disabled={busy} onClick={skip}>
              Skip <kbd style={styles.kbd}>S</kbd>
            </button>
          </div>
          </>
          )}
        </div>
      ) : (
        <div style={styles.card}>
          <h3 style={styles.h3}>All entries reviewed</h3>
          {b.matches ? (
            <div style={styles.success}>✓ The system balance matches the statement closing balance.</div>
          ) : diff == null ? (
            <div style={styles.notice}>This statement has no closing balance to compare with.</div>
          ) : (
            <div style={styles.notice}>
              The system is <strong>{money(diff)}</strong> {diff > 0 ? 'lower' : 'higher'} than the statement.
              <ul style={{ margin: '8px 0 0 18px' }}>
                {b.explanations.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </div>
          )}

          {b.needs_adjustment && !session.adjustment_transaction_id && (
            <div style={styles.danger}>
              <div style={styles.dangerTitle}>⚠ Balance adjustment — normally this should not be needed</div>
              <p style={{ margin: '6px 0' }}>
                This creates a <strong>{diff > 0 ? 'Income' : 'Expense'}</strong> entry of <strong>{money(diff)}</strong>{' '}
                in {session.account.name}, labelled “Reconciliation Adjustment”. It hides the cause of the difference
                instead of fixing it. Try reviewing the skipped lines or checking the statement first.
              </p>
              <label style={{ display: 'flex', gap: 8, alignItems: 'center', margin: '8px 0' }}>
                <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
                <span>I understand this changes the account balance by {money(diff)}.</span>
              </label>
              <input
                value={confirmText}
                onChange={(e) => setConfirmText(e.target.value)}
                placeholder="Type ADJUST to confirm"
                style={styles.input}
              />
              <button
                type="button"
                style={{ ...styles.dangerBtn, opacity: confirmed && confirmText === 'ADJUST' ? 1 : 0.5 }}
                disabled={!confirmed || confirmText !== 'ADJUST' || busy}
                onClick={handleAdjust}
              >
                Create adjustment entry
              </button>
            </div>
          )}
          {session.adjustment_transaction_id && (
            <div style={styles.notice}>An adjustment entry was created for this reconciliation.</div>
          )}

          <div style={styles.actions}>
            <button type="button" style={styles.primary} disabled={busy} onClick={handleFinish}>
              Finish reconciliation
            </button>
          </div>
        </div>
      )}

      {/* Skipped lines can be reopened */}
      {skipped.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <button type="button" style={styles.link} onClick={() => setShowSkipped(!showSkipped)}>
            {showSkipped ? 'Hide' : 'Show'} {skipped.length} skipped entr{skipped.length === 1 ? 'y' : 'ies'}
          </button>
          {showSkipped &&
            skipped.map((l) => (
              <div key={l.id} style={styles.skippedRow}>
                <span>
                  {l.date} · {l.description}
                  <br />
                  <strong>
                    {l.deposit > 0 ? '+ ' : '− '}
                    {money(l.deposit > 0 ? l.deposit : l.withdrawal)}
                  </strong>
                </span>
                <button type="button" style={styles.small} disabled={busy} onClick={() => act(l, 'reopen')}>
                  Review again
                </button>
              </div>
            ))}
        </div>
      )}
    </div>
  );
};

// Highlight a field the user must check.
const typeButton = (on) => ({
  flex: 1, marginTop: 4, padding: '8px 6px', borderRadius: 8, cursor: 'pointer', fontWeight: 700,
  border: on ? '2px solid #fff' : '1px solid rgba(255,255,255,0.35)',
  background: on ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.08)', color: '#fff',
});
const flagged = (style, on) => (on ? { ...style, border: '2px solid #FBBF24', background: 'rgba(251,191,36,0.15)' } : style);

const styles = {
  wrap: { color: '#fff', fontSize: '0.95rem' },
  h3: { margin: '0 0 12px', fontSize: '1.1rem' },
  label: { display: 'block', marginBottom: 10, fontWeight: 600, fontSize: '0.85rem' },
  input: {
    display: 'block', width: '100%', marginTop: 4, padding: '8px 10px', borderRadius: 8,
    border: '1px solid rgba(255,255,255,0.35)', background: 'rgba(255,255,255,0.12)', color: '#fff',
    boxSizing: 'border-box',
  },
  drop: {
    margin: '12px 0', padding: '28px 12px', textAlign: 'center', borderRadius: 12, cursor: 'pointer',
    border: '2px dashed rgba(255,255,255,0.3)', background: 'rgba(255,255,255,0.06)',
  },
  primary: {
    padding: '10px 18px', borderRadius: 8, border: 'none', background: '#3B82F6', color: '#fff',
    fontWeight: 700, cursor: 'pointer',
  },
  hint: { color: 'rgba(255,255,255,0.8)', fontSize: '0.85rem' },
  muted: { color: 'rgba(255,255,255,0.75)', fontSize: '0.85rem' },
  error: { margin: '10px 0', padding: 10, borderRadius: 8, background: '#7F1D1D', border: '1px solid #FCA5A5' },
  discard: {
    marginLeft: 8, padding: '10px 16px', borderRadius: 8, border: '1px solid #F87171', background: 'transparent',
    color: '#FCA5A5', fontWeight: 700, cursor: 'pointer',
  },
  samePayment: {
    marginTop: 8, padding: '7px 14px', borderRadius: 8, border: 'none', background: '#047857', color: '#fff',
    fontWeight: 600, cursor: 'pointer',
  },
  notice: { margin: '10px 0', padding: '10px 12px', borderRadius: 8, background: 'rgba(251,191,36,0.14)', border: '1px solid rgba(251,191,36,0.5)' },
  success: { margin: '10px 0', padding: 10, borderRadius: 8, background: '#065F46', border: '1px solid #6EE7B7' },
  stickyBar: {
    position: 'sticky', top: 0, zIndex: 3, padding: '14px 20px', margin: '0 -20px 12px',
    background: '#312E81', borderBottom: '1px solid rgba(255,255,255,0.15)',
  },
  tiles: {
    display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 10, margin: '10px 0 8px',
    fontVariantNumeric: 'tabular-nums',
  },
  barRow: { display: 'flex', flexWrap: 'wrap', gap: 12, justifyContent: 'space-between', alignItems: 'center', margin: '2px 0' },
  card: { padding: 16, borderRadius: 12, background: 'rgba(255,255,255,0.07)', border: '1px solid rgba(255,255,255,0.15)' },
  cardTop: { display: 'flex', gap: 8, alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap' },
  tag: { padding: '2px 8px', borderRadius: 999, background: '#92400E', fontSize: '0.75rem', fontWeight: 700 },
  date: { marginTop: 8, color: 'rgba(255,255,255,0.8)' },
  desc: { fontSize: '1.1rem', fontWeight: 600, margin: '2px 0 6px', wordBreak: 'break-word' },
  amount: { fontSize: '1.75rem', fontWeight: 800, fontVariantNumeric: 'tabular-nums', margin: '4px 0 12px' },
  formGrid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 },
  actions: { display: 'flex', gap: 10, marginTop: 14, flexWrap: 'wrap' },
  approve: {
    flex: 1, padding: '12px 16px', borderRadius: 10, border: 'none', background: '#059669', color: '#fff',
    fontWeight: 800, fontSize: '1rem', cursor: 'pointer',
  },
  skip: {
    flex: 1, padding: '12px 16px', borderRadius: 10, border: '1px solid rgba(255,255,255,0.4)',
    background: 'transparent', color: '#fff', fontWeight: 700, fontSize: '1rem', cursor: 'pointer',
  },
  kbd: { marginLeft: 6, padding: '0 6px', borderRadius: 4, background: 'rgba(0,0,0,0.3)', fontSize: '0.75rem' },
  danger: { margin: '14px 0', padding: 14, borderRadius: 10, background: '#7F1D1D', border: '1px solid #F87171' },
  dangerTitle: { fontSize: '1.15rem', fontWeight: 800, color: '#FECACA' },
  dangerBtn: {
    marginTop: 10, padding: '10px 16px', borderRadius: 8, border: 'none', background: '#DC2626', color: '#fff',
    fontWeight: 800, cursor: 'pointer',
  },
  link: { background: 'none', border: 'none', color: '#93C5FD', cursor: 'pointer', textDecoration: 'underline', padding: 0 },
  skippedRow: {
    display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'center', padding: 10, marginTop: 8,
    borderRadius: 8, background: 'rgba(255,255,255,0.08)',
  },
  small: { padding: '6px 10px', borderRadius: 6, border: '1px solid rgba(255,255,255,0.5)', background: 'transparent', color: '#fff', cursor: 'pointer' },
};

export default ReconciliationWizard;
