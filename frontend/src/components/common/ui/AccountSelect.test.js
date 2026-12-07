import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { AccountSelect, accountLabel } from './AccountSelect';

const accounts = [
  { id: 1, account_name: 'Bank Islami', account_type: 'Bank', current_balance: '296230.00' },
  { id: 2, account_name: 'Cash Box', account_type: 'Cash', current_balance: '500.00' },
  { id: 3, account_name: 'Shah Mir', account_type: 'Person', current_balance: '-45306.00' },
];

test('lists every account by type with its balance, and picks one by mouse', () => {
  const onChange = jest.fn();
  render(<AccountSelect label="Account" accounts={accounts} value="" onChange={onChange} placeholder="All accounts" />);
  fireEvent.click(screen.getByRole('button', { name: 'Account: All accounts' }));
  expect(screen.getByText('Cash accounts')).toBeInTheDocument();
  expect(screen.getByText('−PKR 45,306')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('option', { name: 'Cash Box' }));
  expect(onChange).toHaveBeenCalledWith('2');
  expect(screen.queryByRole('listbox')).toBeNull();
});

test('works from the keyboard without triggering page shortcuts', () => {
  const onChange = jest.fn();
  const shortcut = jest.fn();
  window.addEventListener('keydown', shortcut);
  render(<AccountSelect label="Account" accounts={accounts} value="1" onChange={onChange} />);
  const button = screen.getByRole('button', { name: 'Account: Bank Islami' });
  fireEvent.keyDown(button, { key: 'ArrowDown' });
  fireEvent.keyDown(button, { key: 's' });
  fireEvent.keyDown(button, { key: 'Enter' });
  expect(onChange).toHaveBeenCalledWith('3');
  expect(shortcut).not.toHaveBeenCalled();
  window.removeEventListener('keydown', shortcut);
});

test('a plain option still names the type and balance', () => {
  expect(accountLabel(accounts[2])).toBe('👤 Shah Mir  ·  Person  ·  −PKR 45,306');
});
