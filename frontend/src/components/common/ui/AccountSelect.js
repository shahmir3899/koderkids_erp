// Account picker that shows each account's icon, type and balance, grouped by type.
// The list is drawn on top of the page (portal), so drawers and tables cannot clip it.
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

const TYPES = {
  Bank: { icon: '🏦', group: 'Bank accounts', color: '#2563EB' },
  Cash: { icon: '💵', group: 'Cash accounts', color: '#059669' },
  Person: { icon: '👤', group: 'People', color: '#D97706' },
};
const OTHER = { icon: '💼', group: 'Other accounts', color: '#6B7280' };
const typeOf = (account) => TYPES[account?.account_type] || OTHER;

const balanceText = (account) => {
  const n = Number(account.current_balance);
  if (account.current_balance == null || Number.isNaN(n)) return '';
  return `${n < 0 ? '−' : ''}PKR ${Math.abs(n).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
};

/** One-line account text for a plain <option>, which cannot hold styled content. */
export const accountLabel = (account) =>
  [`${typeOf(account).icon} ${account.account_name}`, account.account_type, balanceText(account)].filter(Boolean).join('  ·  ');

const clip = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' };

/** Icon, name, type and balance of one account. */
export function AccountName({ account, dark = false }) {
  const type = typeOf(account);
  const balance = balanceText(account);
  const negative = Number(account.current_balance) < 0;
  return (
    <span style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0, flex: 1 }}>
      <span aria-hidden="true" style={{
        width: 32, height: 32, flexShrink: 0, borderRadius: 8, display: 'grid', placeItems: 'center',
        background: `${type.color}${dark ? '59' : '22'}`, fontSize: 16,
      }}>
        {type.icon}
      </span>
      <span style={{ minWidth: 0, flex: 1, textAlign: 'left', lineHeight: 1.25 }}>
        <span style={{ ...clip, display: 'block', fontWeight: 600 }}>{account.account_name}</span>
        <span style={{ display: 'block', fontSize: 12, fontWeight: 400, opacity: 0.75 }}>{account.account_type}</span>
      </span>
      {balance && (
        <span style={{
          flexShrink: 0, fontSize: 13, fontWeight: 600, fontVariantNumeric: 'tabular-nums',
          color: negative ? (dark ? '#FCA5A5' : '#B91C1C') : 'inherit',
        }}>
          {balance}
        </span>
      )}
    </span>
  );
}

/**
 * @param accounts    [{id, account_name, account_type, current_balance}]
 * @param value       selected id ('' = none)
 * @param onChange    (id as string) => void
 * @param label       accessible name
 * @param placeholder text for "none"; also the first, empty choice
 */
export function AccountSelect({ accounts = [], value, onChange, label, placeholder = 'Select account…', style }) {
  const [box, setBox] = useState(null); // where to draw the open list; null = closed
  const [active, setActive] = useState(0);
  const button = useRef(null);
  const list = useRef(null);

  const order = [...Object.keys(TYPES), undefined];
  const sorted = order.flatMap((key) => accounts
    .filter((a) => (key ? a.account_type === key : !TYPES[a.account_type]))
    .sort((a, b) => a.account_name.localeCompare(b.account_name)));
  const choices = [null, ...sorted];
  const selected = accounts.find((a) => String(a.id) === String(value));

  const open = () => {
    const r = button.current.getBoundingClientRect();
    const width = Math.min(Math.max(r.width, 300), window.innerWidth - 16);
    const below = window.innerHeight - r.bottom - 12;
    const up = below < 220 && r.top > below;
    setActive(Math.max(0, choices.findIndex((a) => a && String(a.id) === String(value))));
    setBox({
      left: Math.max(8, Math.min(r.left, window.innerWidth - width - 8)),
      width,
      maxHeight: Math.min(360, up ? r.top - 12 : below),
      ...(up ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
    });
  };
  const close = () => setBox(null);
  const choose = (account) => {
    onChange(account ? String(account.id) : '');
    close();
  };

  // Close when the user clicks elsewhere, or the page moves under the list.
  const isOpen = Boolean(box);
  useEffect(() => {
    if (!isOpen) return undefined;
    const outside = (e) => {
      if (!list.current?.contains(e.target) && !button.current?.contains(e.target)) setBox(null);
    };
    const moved = (e) => {
      if (!list.current?.contains(e.target)) setBox(null);
    };
    const resized = () => setBox(null);
    document.addEventListener('mousedown', outside);
    document.addEventListener('scroll', moved, true);
    window.addEventListener('resize', resized);
    return () => {
      document.removeEventListener('mousedown', outside);
      document.removeEventListener('scroll', moved, true);
      window.removeEventListener('resize', resized);
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const option = list.current?.querySelector('[data-active="true"]');
    if (option?.scrollIntoView) option.scrollIntoView({ block: 'nearest' });
  }, [isOpen, active]);

  const onKeyDown = (e) => {
    // Keys used here must not reach page shortcuts (e.g. A = approve).
    e.stopPropagation();
    e.nativeEvent.stopImmediatePropagation();
    if (!isOpen) {
      if (['ArrowDown', 'ArrowUp'].includes(e.key)) {
        e.preventDefault();
        open();
      }
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const step = e.key === 'ArrowDown' ? 1 : -1;
      setActive((i) => Math.min(choices.length - 1, Math.max(0, i + step)));
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      choose(choices[active]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      close();
    } else if (e.key === 'Tab') {
      close();
    } else if (e.key.length === 1) {
      const i = choices.findIndex((a) => a && a.account_name.toLowerCase().startsWith(e.key.toLowerCase()));
      if (i >= 0) setActive(i);
    }
  };

  return (
    <>
      <button
        ref={button}
        type="button"
        aria-label={`${label}: ${selected ? selected.account_name : placeholder}`}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        onClick={() => (isOpen ? close() : open())}
        onKeyDown={onKeyDown}
        style={{
          display: 'flex', alignItems: 'center', gap: 8, width: '100%', minHeight: 48, padding: '6px 12px',
          borderRadius: 10, border: '1px solid rgba(255,255,255,0.3)', background: 'rgba(255,255,255,0.1)',
          color: '#fff', cursor: 'pointer', boxSizing: 'border-box', fontSize: 14, ...style,
        }}
      >
        {selected ? <AccountName account={selected} dark /> : <span style={{ flex: 1, textAlign: 'left', opacity: 0.85 }}>{placeholder}</span>}
        <span aria-hidden="true" style={{ opacity: 0.7 }}>▾</span>
      </button>
      {isOpen && createPortal(
        <div ref={list} role="listbox" aria-label={label} style={{
          position: 'fixed', zIndex: 10010, overflowY: 'auto', padding: 6, borderRadius: 12, background: '#fff',
          color: '#1F2937', border: '1px solid #E5E7EB', boxShadow: '0 12px 32px rgba(0,0,0,0.3)', fontSize: 14,
          boxSizing: 'border-box', ...box,
        }}>
          {choices.map((a, i) => {
            const heading = a && (i === 1 || typeOf(choices[i - 1]) !== typeOf(a)) ? typeOf(a).group : null;
            const on = a ? String(a.id) === String(value) : !selected;
            return (
              <React.Fragment key={a ? a.id : 'none'}>
                {heading && (
                  <div role="presentation" style={{ padding: '8px 10px 4px', fontSize: 12, fontWeight: 600, color: '#6B7280' }}>
                    {heading}
                  </div>
                )}
                <div
                  role="option"
                  aria-selected={on}
                  aria-label={a ? a.account_name : placeholder}
                  data-active={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => choose(a)}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 8, padding: a ? '7px 10px' : '10px', borderRadius: 8,
                    cursor: 'pointer', background: i === active ? '#EEF2FF' : 'transparent', color: a ? '#1F2937' : '#6B7280',
                  }}
                >
                  {a ? <AccountName account={a} /> : <span style={{ flex: 1 }}>{placeholder}</span>}
                  <span aria-hidden="true" style={{ width: 14, color: '#4F46E5', fontWeight: 700 }}>{on ? '✓' : ''}</span>
                </div>
              </React.Fragment>
            );
          })}
        </div>,
        document.body
      )}
    </>
  );
}

export default AccountSelect;
