// Combined ledger: every transaction in date order with Withdrawal / Deposit / running Balance.
import React, { useEffect, useState, useCallback } from 'react';
import { createPortal } from 'react-dom';
import axios from 'axios';
import { accountLabel } from '../common/ui/AccountSelect';
import { API_URL, getAuthHeaders } from '../../api';
import { LedgerEntryForm, ENDPOINT } from './LedgerEntryForm';

const fmt = (v) => (v ? Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 }) : '');

const s = {
  bar: { display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12, alignItems: 'center' },
  input: {
    padding: '8px 10px', borderRadius: 8, border: '1px solid rgba(255,255,255,0.25)',
    background: 'rgba(255,255,255,0.08)', color: '#fff', maxWidth: 320,
  },
  table: { width: '100%', borderCollapse: 'collapse', color: '#fff', fontSize: 13 },
  th: {
    textAlign: 'left', padding: 8, borderBottom: '1px solid rgba(255,255,255,0.2)',
    position: 'sticky', top: 0, background: 'rgba(30,20,60,0.95)',
  },
  td: { padding: 8, borderBottom: '1px solid rgba(255,255,255,0.08)', verticalAlign: 'top' },
  num: { textAlign: 'right', whiteSpace: 'nowrap' },
  muted: { color: 'rgba(255,255,255,0.6)', fontSize: 12 },
  add: {
    marginLeft: 'auto', padding: '8px 14px', borderRadius: 8, border: 'none', background: '#059669',
    color: '#fff', fontWeight: 700, cursor: 'pointer',
  },
  act: (danger) => ({
    padding: '4px 8px', marginLeft: 4, borderRadius: 6, cursor: 'pointer', fontSize: 12, fontWeight: 600,
    background: 'transparent', color: danger ? '#F87171' : '#fff',
    border: `1px solid ${danger ? 'rgba(248,113,113,0.6)' : 'rgba(255,255,255,0.4)'}`,
  }),
};

export function LedgerView({ accounts = [], onChange }) {
  const [account, setAccount] = useState('all');
  const [start, setStart] = useState('');
  const [end, setEnd] = useState('');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // null = closed, 'new' = add, or the ledger row being edited.
  const [editing, setEditing] = useState(null);
  const [deletingId, setDeletingId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = { account };
      if (start) params.start_date = start;
      if (end) params.end_date = end;
      const res = await axios.get(`${API_URL}/api/ledger/`, { headers: getAuthHeaders(), params });
      setData(res.data);
    } catch (err) {
      setError(err.response?.data?.error || 'Could not load ledger');
    } finally {
      setLoading(false);
    }
  }, [account, start, end]);

  useEffect(() => { load(); }, [load]);

  const changed = () => {
    setEditing(null);
    load();
    if (onChange) onChange();   // refresh balances shown elsewhere on the page
  };

  const remove = async (r) => {
    const what = `${r.type} of ${fmt(r.amount)} on ${r.date || 'no date'}${r.notes ? ` (${r.notes})` : ''}`;
    if (!window.confirm(`Delete this ${what}? Account balances will be updated. This cannot be undone.`)) return;
    setDeletingId(r.id);
    setError(null);
    try {
      await axios.delete(`${API_URL}/api/${ENDPOINT[r.type]}/${r.id}/`, { headers: getAuthHeaders() });
      changed();
    } catch (err) {
      setError(err.response?.data?.message || err.response?.data?.error || 'Could not delete the entry');
    } finally {
      setDeletingId(null);
    }
  };

  const describe = (r) => {
    if (r.type === 'Transfer') return `Transfer ${r.from_account || ''} → ${r.to_account || ''}`;
    return r.category;
  };

  return (
    <div>
      <div style={s.bar}>
        <select style={s.input} value={account} onChange={(e) => setAccount(e.target.value)}>
          <option style={{ color: '#000' }} value="all">All Cash + Bank accounts (combined)</option>
          {accounts.filter((a) => a.id).map((a) => (
            <option style={{ color: '#000' }} key={a.id} value={a.id}>{accountLabel(a)}</option>
          ))}
        </select>
        <label style={s.muted}>From</label>
        <input type="date" style={s.input} value={start} onChange={(e) => setStart(e.target.value)} />
        <label style={s.muted}>To</label>
        <input type="date" style={s.input} value={end} onChange={(e) => setEnd(e.target.value)} />
        <button type="button" style={s.add} onClick={() => setEditing('new')}>+ Add entry</button>
      </div>

      {error && <p style={{ color: '#F87171' }}>{error}</p>}
      {loading && <p style={s.muted}>Loading ledger…</p>}

      {data && !loading && (
        <div style={{ maxHeight: 520, overflow: 'auto' }}>
          <table style={s.table}>
            <thead>
              <tr>
                <th style={s.th}>Date</th>
                <th style={s.th}>Description</th>
                <th style={{ ...s.th, ...s.num }}>Withdrawal</th>
                <th style={{ ...s.th, ...s.num }}>Deposit</th>
                <th style={{ ...s.th, ...s.num }}>Balance</th>
                <th style={{ ...s.th, ...s.num }}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {start && (
                <tr>
                  <td style={s.td}>{start}</td>
                  <td style={{ ...s.td, fontStyle: 'italic' }}>Opening balance</td>
                  <td style={s.td}></td>
                  <td style={s.td}></td>
                  <td style={{ ...s.td, ...s.num, fontWeight: 600 }}>{fmt(data.opening_balance) || '0'}</td>
                  <td style={s.td}></td>
                </tr>
              )}
              {data.rows.map((r) => (
                <tr key={r.id}>
                  <td style={{ ...s.td, whiteSpace: 'nowrap' }}>{r.date || '—'}</td>
                  <td style={s.td}>
                    {describe(r)}
                    <div style={s.muted}>
                      {[r.type !== 'Transfer' && (r.to_account || r.from_account), r.school, r.notes]
                        .filter(Boolean).join(' · ')}
                    </div>
                  </td>
                  <td style={{ ...s.td, ...s.num, color: '#F87171' }}>{fmt(r.withdrawal)}</td>
                  <td style={{ ...s.td, ...s.num, color: '#34D399' }}>{fmt(r.deposit)}</td>
                  <td style={{ ...s.td, ...s.num, fontWeight: 600 }}>{fmt(r.balance) || '0'}</td>
                  <td style={{ ...s.td, ...s.num }}>
                    <button type="button" style={s.act(false)} aria-label={`Edit entry ${r.id}`}
                      onClick={() => setEditing(r)}>Edit</button>
                    <button type="button" style={s.act(true)} aria-label={`Delete entry ${r.id}`}
                      disabled={deletingId === r.id} onClick={() => remove(r)}>
                      {deletingId === r.id ? '…' : 'Delete'}
                    </button>
                  </td>
                </tr>
              ))}
              {data.rows.length === 0 && (
                <tr><td style={s.td} colSpan={6}>No transactions in this range</td></tr>
              )}
            </tbody>
            <tfoot>
              <tr>
                <td style={{ ...s.td, fontWeight: 700 }} colSpan={2}>Totals / Closing balance</td>
                <td style={{ ...s.td, ...s.num, fontWeight: 700, color: '#F87171' }}>{fmt(data.total_withdrawal) || '0'}</td>
                <td style={{ ...s.td, ...s.num, fontWeight: 700, color: '#34D399' }}>{fmt(data.total_deposit) || '0'}</td>
                <td style={{ ...s.td, ...s.num, fontWeight: 700 }}>{fmt(data.closing_balance) || '0'}</td>
                <td style={s.td}></td>
              </tr>
            </tfoot>
          </table>
        </div>
      )}
      <p style={{ ...s.muted, marginTop: 8 }}>
        Combined view skips transfers between your own Cash/Bank accounts (they don't change the total).
      </p>
      {editing && createPortal(
        <LedgerEntryForm
          entry={editing === 'new' ? null : editing}
          accounts={accounts}
          defaultAccountId={account !== 'all' ? account : undefined}
          onClose={() => setEditing(null)}
          onSaved={changed}
        />,
        document.body
      )}
    </div>
  );
}

export default LedgerView;
