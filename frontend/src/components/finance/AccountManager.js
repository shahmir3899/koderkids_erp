// Add / delete finance accounts. Accounts always start at zero balance (backend enforces it).
import React, { useState } from 'react';
import axios from 'axios';
import { toast } from 'react-toastify';
import { API_URL, getAuthHeaders } from '../../api';

const fmt = (v) => `PKR ${Number(v || 0).toLocaleString()}`;

const s = {
  form: { display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  input: {
    padding: '8px 10px', borderRadius: 8, border: '1px solid rgba(255,255,255,0.25)',
    background: 'rgba(255,255,255,0.08)', color: '#fff', minWidth: 160, maxWidth: 320,
  },
  btn: (bg) => ({
    padding: '8px 14px', borderRadius: 8, border: 'none', cursor: 'pointer',
    background: bg, color: '#fff', fontWeight: 600,
  }),
  table: { width: '100%', borderCollapse: 'collapse', color: '#fff', fontSize: 14 },
  th: { textAlign: 'left', padding: 8, borderBottom: '1px solid rgba(255,255,255,0.2)' },
  td: { padding: 8, borderBottom: '1px solid rgba(255,255,255,0.08)' },
};

export function AccountManager({ accounts = [], onChange }) {
  const [name, setName] = useState('');
  const [type, setType] = useState('Bank');
  const [busy, setBusy] = useState(false);

  const total = accounts.reduce((a, acc) => a + Number(acc.current_balance || 0), 0);

  const add = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      await axios.post(`${API_URL}/api/accounts/`,
        { account_name: name.trim(), account_type: type, current_balance: 0 },
        { headers: getAuthHeaders() });
      toast.success('Account added');
      setName('');
      onChange && (await onChange());
    } catch (err) {
      const d = err.response?.data;
      toast.error(d?.account_name?.[0] || d?.error || 'Could not add account');
    } finally {
      setBusy(false);
    }
  };

  const remove = async (acc) => {
    if (!window.confirm(`Delete account "${acc.account_name}"? This cannot be undone.`)) return;
    setBusy(true);
    try {
      await axios.delete(`${API_URL}/api/accounts/${acc.id}/`, { headers: getAuthHeaders() });
      toast.success('Account deleted');
      onChange && (await onChange());
    } catch (err) {
      toast.error(err.response?.data?.error || 'Could not delete account');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <form onSubmit={add} style={s.form}>
        <input style={s.input} placeholder="New account name" value={name}
          onChange={(e) => setName(e.target.value)} />
        <select style={s.input} value={type} onChange={(e) => setType(e.target.value)}>
          <option style={{ color: '#000' }} value="Bank">Bank</option>
          <option style={{ color: '#000' }} value="Cash">Cash</option>
          <option style={{ color: '#000' }} value="Person">Person</option>
        </select>
        <button type="submit" style={s.btn('#7C3AED')} disabled={busy}>+ Add Account</button>
      </form>
      <div style={{ overflowX: 'auto' }}>
        <table style={s.table}>
          <thead>
            <tr>
              <th style={s.th}>Account</th>
              <th style={s.th}>Type</th>
              <th style={{ ...s.th, textAlign: 'right' }}>Balance</th>
              <th style={s.th}></th>
            </tr>
          </thead>
          <tbody>
            {accounts.map((acc) => (
              <tr key={acc.id ?? acc.account_name}>
                <td style={s.td}>{acc.account_name}</td>
                <td style={s.td}>{acc.account_type}</td>
                <td style={{ ...s.td, textAlign: 'right', color: acc.current_balance < 0 ? '#F87171' : '#34D399' }}>
                  {fmt(acc.current_balance)}
                </td>
                <td style={{ ...s.td, textAlign: 'right' }}>
                  {acc.id && (
                    <button style={s.btn('#DC2626')} disabled={busy} onClick={() => remove(acc)}>Delete</button>
                  )}
                </td>
              </tr>
            ))}
            {accounts.length === 0 && (
              <tr><td style={s.td} colSpan={4}>No accounts yet</td></tr>
            )}
          </tbody>
          {accounts.length > 0 && (
            <tfoot>
              <tr>
                <td style={{ ...s.td, fontWeight: 700 }} colSpan={2}>Total</td>
                <td style={{ ...s.td, textAlign: 'right', fontWeight: 700 }}>{fmt(total)}</td>
                <td style={s.td}></td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      <p style={{ color: 'rgba(255,255,255,0.6)', fontSize: 12, marginTop: 8 }}>
        New accounts start at zero. An account that has transactions can't be deleted.
      </p>
    </div>
  );
}

export default AccountManager;
