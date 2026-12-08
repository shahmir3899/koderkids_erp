// What the reconciliation agent remembers for an account. The user can make it forget any of it.
import React, { useEffect, useState } from 'react';
import { forgetLearned, getLearned } from '../../services/reconcileService';
import { mergeStyles as s } from './DuplicateMerge';

const SECTIONS = [
  ['rule', 'What you chose for a payment', 'Suggested again when a statement row has the same wording.'],
  ['keep', 'Entries you kept', 'Kept in your books although they are not on the statement.'],
  ['not_duplicate', 'Separate payments', 'Not suggested as duplicates or splits again.'],
  ['group', 'Entries that make up several rows', 'Matched together with the statement.'],
];

/** @param account {id, account_name} */
export function LearnedPanel({ account, onBack }) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState(null);
  const [search, setSearch] = useState('');

  useEffect(() => {
    let cancelled = false;
    getLearned(account.id).then((res) => {
      if (cancelled) return;
      if (res.ok) setItems(res.data);
      else setError(res.error);
    });
    return () => { cancelled = true; };
  }, [account.id]);

  const forget = async (item) => {
    if (!window.confirm(`Forget "${item.title}"? Your entries stay as they are.`)) return;
    setBusyId(item.id);
    setError('');
    const res = await forgetLearned(item.id);
    setBusyId(null);
    if (!res.ok) return setError(res.error);
    setItems((all) => all.filter((i) => i.id !== item.id));
  };

  const wanted = search.trim().toLowerCase();
  const shown = (items || []).filter((i) => `${i.title} ${i.detail}`.toLowerCase().includes(wanted));
  return (
    <div style={{ paddingTop: 16 }}>
      <button type="button" style={s.btn(false)} onClick={onBack}>← Back</button>
      <h3 style={{ margin: '12px 0 4px' }}>Learned for {account.account_name}</h3>
      <div style={s.muted}>
        Nothing here changes your books. After you delete one, a suggestion can still come from your past entries.
      </div>
      {error && <div role="alert" style={{ color: '#FCA5A5', margin: '8px 0' }}>{error}</div>}
      {!items && !error && <p>Loading…</p>}
      {items && items.length === 0 && <p>Nothing learned yet. It learns each time you approve a row or keep an entry.</p>}
      {items && items.length > 8 && (
        <input aria-label="Search learned" placeholder="Search" style={s.input} value={search}
          onChange={(e) => setSearch(e.target.value)} />
      )}
      {items && items.length > 0 && shown.length === 0 && <p>Nothing matches your search.</p>}
      {SECTIONS.map(([kind, title, about]) => {
        const list = shown.filter((i) => i.kind === kind);
        return list.length > 0 && (
          <div key={kind} style={{ marginTop: 16 }}>
            <strong>{title} ({list.length})</strong>
            <div style={s.muted}>{about}</div>
            {list.map((i) => (
              <div key={i.id} style={{ ...s.wrap, ...s.head, flexWrap: 'nowrap' }}>
                <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                  {i.title}
                  {i.detail && <div><strong>{i.detail}</strong></div>}
                  <div style={s.muted}>{i.when}</div>
                </span>
                <button type="button" style={{ ...s.btn(false), flexShrink: 0 }} aria-label={`Forget ${i.title}`}
                  disabled={busyId === i.id} onClick={() => forget(i)}>Delete</button>
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}

export default LearnedPanel;
