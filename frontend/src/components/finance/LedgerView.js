// Combined ledger: every transaction in date order with Withdrawal / Deposit / running Balance.
import React, { useEffect, useState, useCallback } from 'react';
import { createPortal } from 'react-dom';
import axios from 'axios';
import { accountLabel } from '../common/ui/AccountSelect';
import { API_URL, getAuthHeaders } from '../../api';
import { LedgerEntryForm, ENDPOINT } from './LedgerEntryForm';
import { DATE_PRESETS, presetRange, matchPreset, rangeLabel } from '../../utils/datePresets';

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
  chips: { display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 10, alignItems: 'center' },
  chip: (on) => ({
    padding: '5px 12px', borderRadius: 999, cursor: 'pointer', fontSize: 12, fontWeight: 600,
    border: `1px solid ${on ? '#fff' : 'rgba(255,255,255,0.3)'}`,
    background: on ? 'rgba(255,255,255,0.95)' : 'rgba(255,255,255,0.08)',
    color: on ? '#3B2A7A' : '#fff',
  }),
  menuWrap: { position: 'relative' },
  menu: {
    position: 'absolute', right: 0, top: 'calc(100% + 4px)', zIndex: 20, minWidth: 190, padding: 4,
    borderRadius: 8, background: '#fff', boxShadow: '0 8px 24px rgba(0,0,0,0.25)',
  },
  menuItem: {
    display: 'block', width: '100%', textAlign: 'left', padding: '8px 12px', border: 'none', borderRadius: 6,
    background: 'transparent', color: '#1F2937', fontSize: 13, cursor: 'pointer',
  },
  download: {
    padding: '8px 14px', borderRadius: 8, border: '1px solid rgba(255,255,255,0.5)',
    background: 'rgba(255,255,255,0.12)', color: '#fff', fontWeight: 700, cursor: 'pointer',
  },
  add: {
    padding: '8px 14px', borderRadius: 8, border: 'none', background: '#059669',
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
  const [menuOpen, setMenuOpen] = useState(false);
  const [exporting, setExporting] = useState(null);   // 'xlsx' | 'pdf' | null
  // Remember the clicked preset: some ranges overlap (Last 3 Months = This Quarter in Oct-Dec).
  const [preset, setPreset] = useState('all');

  const applyPreset = (key) => {
    const r = presetRange(key);
    setPreset(key);
    setStart(r.start);
    setEnd(r.end);
  };

  const typeDate = (which, value) => {
    const ns = which === 'start' ? value : start;
    const ne = which === 'end' ? value : end;
    setPreset(matchPreset(ns, ne));
    (which === 'start' ? setStart : setEnd)(value);
  };

  const accountName = () => {
    if (account === 'all') return 'All Cash + Bank accounts (combined)';
    const a = accounts.find((x) => String(x.id) === String(account));
    return a ? a.account_name : `Account ${account}`;
  };

  const fileBase = () => {
    const name = accountName().split(' (')[0].replace(/[^A-Za-z0-9]+/g, '-').replace(/^-|-$/g, '');
    const period = start || end ? `${start || 'start'}_to_${end || 'today'}` : 'All-Time';
    return `Ledger_${name}_${period}`;
  };

  const downloadExcel = async () => {
    setMenuOpen(false);
    setExporting('xlsx');
    setError(null);
    try {
      const params = { account };
      if (start) params.start_date = start;
      if (end) params.end_date = end;
      const res = await axios.get(`${API_URL}/api/ledger/export/`, {
        headers: getAuthHeaders(), params, responseType: 'blob',
      });
      const url = URL.createObjectURL(new Blob([res.data], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      }));
      const a = document.createElement('a');
      a.href = url;
      a.download = `${fileBase()}.xlsx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      console.error('Ledger Excel export failed', err);
      setError('Could not download the Excel file');
    } finally {
      setExporting(null);
    }
  };

  const downloadPdf = async () => {
    setMenuOpen(false);
    if (!data) return;
    setExporting('pdf');
    setError(null);
    try {
      const [{ jsPDF }, { default: autoTable }] = await Promise.all([import('jspdf'), import('jspdf-autotable')]);
      const doc = new jsPDF({ orientation: 'landscape', unit: 'pt', format: 'a4' });
      const money = (v) => fmt(v) || '';
      doc.setFontSize(15);
      doc.text('Ledger - Withdrawal / Deposit / Balance', 40, 40);
      doc.setFontSize(10);
      doc.text(`Account: ${accountName()}`, 40, 58);
      doc.text(`Period: ${rangeLabel(start, end)}`, 40, 72);
      doc.text(`Generated: ${new Date().toLocaleString()}`, 40, 86);

      const body = [];
      if (start) body.push([start, 'Opening balance', '', '', '', money(data.opening_balance) || '0']);
      data.rows.forEach((r) => {
        const sub = [r.type !== 'Transfer' && (r.to_account || r.from_account), r.school, r.notes]
          .filter(Boolean).join(' · ');
        body.push([r.date || '—', describe(r), sub, money(r.withdrawal), money(r.deposit), money(r.balance) || '0']);
      });
      autoTable(doc, {
        startY: 100,
        head: [['Date', 'Description', 'Details', 'Withdrawal', 'Deposit', 'Balance']],
        body,
        foot: [['', 'Totals / Closing balance', '', money(data.total_withdrawal) || '0',
          money(data.total_deposit) || '0', money(data.closing_balance) || '0']],
        styles: { fontSize: 8, cellPadding: 4 },
        headStyles: { fillColor: [30, 20, 60] },
        footStyles: { fillColor: [235, 235, 245], textColor: 20, fontStyle: 'bold' },
        columnStyles: {
          0: { cellWidth: 62 }, 1: { cellWidth: 170 },
          3: { halign: 'right', cellWidth: 75 }, 4: { halign: 'right', cellWidth: 75 },
          5: { halign: 'right', cellWidth: 80 },
        },
        didDrawPage: () => {
          const h = doc.internal.pageSize.getHeight();
          doc.setFontSize(8);
          doc.text(`Page ${doc.internal.getNumberOfPages()}`, doc.internal.pageSize.getWidth() - 70, h - 20);
        },
      });
      if (account === 'all') {
        doc.setFontSize(8);
        doc.text("Combined view skips transfers between your own Cash/Bank accounts (they don't change the total).",
          40, doc.lastAutoTable.finalY + 16);
      }
      doc.save(`${fileBase()}.pdf`);
    } catch (err) {
      console.error('Ledger PDF export failed', err);
      setError('Could not create the PDF');
    } finally {
      setExporting(null);
    }
  };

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
        <input type="date" style={s.input} value={start} onChange={(e) => typeDate('start', e.target.value)} />
        <label style={s.muted}>To</label>
        <input type="date" style={s.input} value={end} onChange={(e) => typeDate('end', e.target.value)} />
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
          <div style={s.menuWrap}>
            <button type="button" style={{ ...s.download, opacity: !data || loading || exporting ? 0.6 : 1 }}
              disabled={!data || loading || !!exporting} aria-haspopup="menu" aria-expanded={menuOpen}
              onClick={() => setMenuOpen((o) => !o)}>
              {exporting ? 'Preparing…' : 'Download ▾'}
            </button>
            {menuOpen && (
              <div style={s.menu} role="menu" onMouseLeave={() => setMenuOpen(false)}>
                <button type="button" role="menuitem" style={s.menuItem} onClick={downloadExcel}>Excel (.xlsx)</button>
                <button type="button" role="menuitem" style={s.menuItem} onClick={downloadPdf}>PDF</button>
              </div>
            )}
          </div>
          <button type="button" style={s.add} onClick={() => setEditing('new')}>+ Add entry</button>
        </div>
      </div>

      <div style={s.chips} role="group" aria-label="Date range presets">
        {DATE_PRESETS.map((p) => (
          <button key={p.key} type="button" style={s.chip(preset === p.key)} aria-pressed={preset === p.key}
            onClick={() => applyPreset(p.key)}>{p.label}</button>
        ))}
        <span style={{ ...s.chip(preset === 'custom'), cursor: 'default' }}>Custom</span>
        <span style={{ ...s.muted, marginLeft: 6 }}>{rangeLabel(start, end)}</span>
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
