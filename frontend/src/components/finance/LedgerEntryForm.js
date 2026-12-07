// Quick add / edit of one ledger entry (Income, Expense or Transfer), shown as a small dialog.
import React, { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { accountLabel } from '../common/ui/AccountSelect';
import { API_URL, getAuthHeaders } from '../../api';

// Endpoint per type; the Transaction model moves the account balances on save/delete.
export const ENDPOINT = { Income: 'income', Expense: 'expense', Transfer: 'transfers' };

const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};

const s = {
  overlay: {
    position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.6)', display: 'flex',
    alignItems: 'center', justifyContent: 'center', zIndex: 1000, padding: 16,
  },
  box: {
    width: '100%', maxWidth: 460, maxHeight: '90vh', overflow: 'auto', borderRadius: 14, padding: 20,
    background: 'rgba(30,20,60,0.98)', border: '1px solid rgba(255,255,255,0.2)', color: '#fff',
  },
  label: { display: 'block', fontSize: 12, color: 'rgba(255,255,255,0.75)', marginBottom: 10 },
  input: {
    display: 'block', width: '100%', marginTop: 4, padding: '8px 10px', borderRadius: 8, boxSizing: 'border-box',
    border: '1px solid rgba(255,255,255,0.3)', background: 'rgba(255,255,255,0.1)', color: '#fff',
  },
  typeBtn: (on) => ({
    flex: 1, padding: '8px 6px', borderRadius: 8, cursor: 'pointer', fontWeight: 700, color: '#fff',
    border: on ? '2px solid #fff' : '1px solid rgba(255,255,255,0.3)',
    background: on ? 'rgba(255,255,255,0.28)' : 'rgba(255,255,255,0.06)',
  }),
  row: { display: 'flex', gap: 8 },
  save: {
    flex: 1, padding: '10px 14px', borderRadius: 8, border: 'none', background: '#059669', color: '#fff',
    fontWeight: 700, cursor: 'pointer',
  },
  cancel: {
    flex: 1, padding: '10px 14px', borderRadius: 8, border: '1px solid rgba(255,255,255,0.5)',
    background: 'transparent', color: '#fff', fontWeight: 600, cursor: 'pointer',
  },
};
const opt = { color: '#000' };

/**
 * @param entry    ledger row to edit, or null to add a new entry
 * @param accounts [{id, account_name, account_type}]
 * @param defaultAccountId account to preselect when adding
 * @param onClose  () => void
 * @param onSaved  () => void, called after a successful save
 */
export function LedgerEntryForm({ entry, accounts = [], defaultAccountId, onClose, onSaved }) {
  const editing = Boolean(entry);
  const [form, setForm] = useState(() => (entry
    ? {
      type: entry.type,
      date: entry.date || today(),
      amount: String(entry.amount ?? ''),
      category: entry.category || '',
      from_account: entry.from_account_id ? String(entry.from_account_id) : '',
      to_account: entry.to_account_id ? String(entry.to_account_id) : '',
      school: entry.school_id ? String(entry.school_id) : '',
      notes: entry.notes || '',
    }
    : {
      type: 'Expense', date: today(), amount: '', category: '', school: '', notes: '',
      from_account: defaultAccountId ? String(defaultAccountId) : '',
      to_account: '',
    }));
  const [categories, setCategories] = useState({ Income: [], Expense: [] });
  const [schools, setSchools] = useState([]);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const headers = getAuthHeaders();
    const names = (res) => (res.data || []).map((c) => c.name);
    Promise.all([
      axios.get(`${API_URL}/api/categories/`, { headers, params: { type: 'income' } }),
      axios.get(`${API_URL}/api/categories/`, { headers, params: { type: 'expense' } }),
    ]).then(([inc, exp]) => setCategories({ Income: names(inc), Expense: names(exp) }))
      .catch(() => setError('Could not load categories.'));
    axios.get(`${API_URL}/api/schools/`, { headers })
      .then((res) => setSchools(Array.isArray(res.data) ? res.data : res.data?.results || []))
      .catch(() => {});
  }, []);

  const set = (field) => (e) => setForm({ ...form, [field]: e.target.value });

  // Moving an account between sides keeps the user's choice when the type changes.
  const chooseType = (type) => {
    if (type === form.type) return;
    const account = form.type === 'Income' ? form.to_account : form.from_account;
    setForm({
      ...form,
      type,
      category: '',
      from_account: type === 'Income' ? '' : account,
      to_account: type === 'Income' ? account : '',
    });
  };

  const categoryOptions = useMemo(() => {
    const list = categories[form.type] || [];
    // Keep an existing entry's category even if it is not in the list any more.
    return form.category && !list.includes(form.category) ? [form.category, ...list] : list;
  }, [categories, form.type, form.category]);

  const ownAccounts = accounts.filter((a) => a.id);
  const loanIn = form.type === 'Income' && form.category === 'Loan Received';
  const loanOut = form.type === 'Expense' && form.category === 'Loan Paid';

  const accountSelect = (field, label, optional = false) => (
    <label style={s.label}>
      {label}
      <select aria-label={label} style={s.input} value={form[field]} onChange={set(field)}>
        <option style={opt} value="">{optional ? 'None' : 'Select account…'}</option>
        {ownAccounts.map((a) => (
          <option style={opt} key={a.id} value={a.id}>{accountLabel(a)}</option>
        ))}
      </select>
    </label>
  );

  const save = async (e) => {
    e.preventDefault();
    const amount = Number(String(form.amount).replace(/,/g, ''));
    if (!form.date) return setError('Enter the date.');
    if (!(amount > 0)) return setError('Enter an amount above 0.');
    if (form.type !== 'Transfer' && !form.category) return setError('Choose a category.');
    let from = null;
    let to = null;
    if (form.type === 'Income') {
      to = form.to_account;
      from = loanIn ? form.from_account : null;
      if (!to) return setError('Choose the account the money went into.');
      if (loanIn && !from) return setError('Choose who the loan was received from.');
    } else if (form.type === 'Expense') {
      from = form.from_account;
      to = loanOut ? form.to_account || null : null;
      if (!from) return setError('Choose the account the money came out of.');
    } else {
      from = form.from_account;
      to = form.to_account;
      if (!from || !to) return setError('Choose both accounts for the transfer.');
      if (from === to) return setError('A transfer needs two different accounts.');
    }
    const payload = {
      date: form.date,
      transaction_type: form.type,
      amount: amount.toFixed(2),
      category: form.type === 'Transfer' ? 'Transfer' : form.category,
      notes: form.notes || '',
      school: form.type === 'Income' && form.school ? Number(form.school) : null,
      from_account: from ? Number(from) : null,
      to_account: to ? Number(to) : null,
    };
    setSaving(true);
    setError('');
    try {
      const headers = getAuthHeaders();
      if (editing) {
        // The original type's endpoint finds the entry; the payload may change its type.
        await axios.put(`${API_URL}/api/${ENDPOINT[entry.type]}/${entry.id}/`, payload, { headers });
      } else {
        await axios.post(`${API_URL}/api/${ENDPOINT[form.type]}/`, payload, { headers });
      }
      onSaved && onSaved();
    } catch (err) {
      const data = err.response?.data;
      setError(data?.message || data?.error || (data && typeof data === 'object'
        ? Object.entries(data).map(([k, v]) => `${k}: ${v}`).join(', ')
        : 'Could not save the entry.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="kk-panel" style={s.overlay} onClick={onClose}>
      <form style={s.box} onClick={(e) => e.stopPropagation()} onSubmit={save} aria-label="Ledger entry">
        <h3 style={{ marginTop: 0 }}>{editing ? 'Edit entry' : 'Add entry'}</h3>

        <div role="group" aria-label="Type" style={{ ...s.row, marginBottom: 12 }}>
          {['Income', 'Expense', 'Transfer'].map((t) => (
            <button key={t} type="button" aria-pressed={form.type === t} style={s.typeBtn(form.type === t)}
              onClick={() => chooseType(t)}>
              {t}
            </button>
          ))}
        </div>

        <div style={s.row}>
          <label style={{ ...s.label, flex: 1 }}>
            Date
            <input aria-label="Date" type="date" style={s.input} value={form.date} onChange={set('date')} />
          </label>
          <label style={{ ...s.label, flex: 1 }}>
            Amount
            <input aria-label="Amount" inputMode="decimal" placeholder="e.g. 25000" style={s.input}
              value={form.amount} onChange={set('amount')} />
          </label>
        </div>

        {form.type !== 'Transfer' && (
          <label style={s.label}>
            Category
            <select aria-label="Category" style={s.input} value={form.category} onChange={set('category')}>
              <option style={opt} value="">Choose a category…</option>
              {categoryOptions.map((c) => <option style={opt} key={c} value={c}>{c}</option>)}
            </select>
          </label>
        )}

        {form.type === 'Income' && (
          <>
            {loanIn && accountSelect('from_account', 'Received from')}
            {accountSelect('to_account', 'Into account')}
            <label style={s.label}>
              School
              <select aria-label="School" style={s.input} value={form.school} onChange={set('school')}>
                <option style={opt} value="">No school</option>
                {schools.map((sc) => <option style={opt} key={sc.id} value={sc.id}>{sc.name}</option>)}
              </select>
            </label>
          </>
        )}
        {form.type === 'Expense' && (
          <>
            {accountSelect('from_account', 'From account')}
            {loanOut && accountSelect('to_account', 'Paid to', true)}
          </>
        )}
        {form.type === 'Transfer' && (
          <>
            {accountSelect('from_account', 'From account')}
            {accountSelect('to_account', 'To account')}
          </>
        )}

        <label style={s.label}>
          Description
          <input aria-label="Description" style={s.input} value={form.notes} onChange={set('notes')}
            placeholder="What was this for?" />
        </label>

        {error && <p role="alert" style={{ color: '#F87171', fontSize: 13 }}>{error}</p>}
        <div style={s.row}>
          <button type="submit" style={s.save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
          <button type="button" style={s.cancel} onClick={onClose} disabled={saving}>Cancel</button>
        </div>
      </form>
    </div>
  );
}

export default LedgerEntryForm;
