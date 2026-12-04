import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import axios from 'axios';
import { LedgerView } from './LedgerView';

jest.mock('axios', () => ({ get: jest.fn(), put: jest.fn(), post: jest.fn(), delete: jest.fn() }));
jest.mock('../../api', () => ({ API_URL: 'http://api', getAuthHeaders: () => ({}) }));

const accounts = [
  { id: 1, account_name: 'Bank Test', account_type: 'Bank' },
  { id: 2, account_name: 'Cash Box', account_type: 'Cash' },
];
const row = {
  id: 9, date: '2026-03-02', type: 'Expense', category: 'Rent', from_account: 'Bank Test', to_account: null,
  from_account_id: 1, to_account_id: null, school: null, school_id: null, amount: 3000, notes: 'March rent',
  withdrawal: 3000, deposit: 0, balance: 7000,
};
const ledger = {
  opening_balance: 0, closing_balance: 7000, total_deposit: 0, total_withdrawal: 3000, rows: [row],
};

beforeEach(() => {
  jest.resetAllMocks();
  axios.get.mockImplementation((url, { params } = {}) => {
    if (url.endsWith('/api/ledger/')) return Promise.resolve({ data: ledger });
    if (url.endsWith('/api/categories/')) {
      return Promise.resolve({ data: params.type === 'income' ? [{ name: 'Fees' }] : [{ name: 'Rent' }, { name: 'Salaries' }] });
    }
    return Promise.resolve({ data: [] });
  });
  axios.put.mockResolvedValue({ data: {} });
  axios.post.mockResolvedValue({ data: {} });
  axios.delete.mockResolvedValue({ data: {} });
});

test('edit opens the entry prefilled and saves it to its endpoint', async () => {
  const onChange = jest.fn();
  render(<LedgerView accounts={accounts} onChange={onChange} />);
  fireEvent.click(await screen.findByLabelText('Edit entry 9'));

  expect(screen.getByLabelText('Amount').value).toBe('3000');
  expect(screen.getByLabelText('From account').value).toBe('1');
  await waitFor(() => expect(screen.getByLabelText('Category').value).toBe('Rent'));

  fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '3,500' } });
  fireEvent.click(screen.getByText('Save'));
  await waitFor(() => expect(axios.put).toHaveBeenCalled());
  expect(axios.put.mock.calls[0][0]).toBe('http://api/api/expense/9/');
  expect(axios.put.mock.calls[0][1]).toMatchObject({
    transaction_type: 'Expense', amount: '3500.00', category: 'Rent', from_account: 1, to_account: null,
  });
  await waitFor(() => expect(onChange).toHaveBeenCalled());
});

test('an expense can be turned into a transfer while editing', async () => {
  render(<LedgerView accounts={accounts} />);
  fireEvent.click(await screen.findByLabelText('Edit entry 9'));
  fireEvent.click(screen.getByRole('button', { name: 'Transfer' }));
  expect(screen.queryByLabelText('Category')).toBeNull();
  fireEvent.click(screen.getByText('Save'));
  expect(await screen.findByText('Choose both accounts for the transfer.')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('To account'), { target: { value: '2' } });
  fireEvent.click(screen.getByText('Save'));
  await waitFor(() => expect(axios.put).toHaveBeenCalled());
  expect(axios.put.mock.calls[0][0]).toBe('http://api/api/expense/9/');
  expect(axios.put.mock.calls[0][1]).toMatchObject({
    transaction_type: 'Transfer', category: 'Transfer', from_account: 1, to_account: 2,
  });
});

test('add creates a new income entry', async () => {
  render(<LedgerView accounts={accounts} />);
  fireEvent.click(await screen.findByText('+ Add entry'));
  fireEvent.click(screen.getByRole('button', { name: 'Income' }));
  fireEvent.change(screen.getByLabelText('Amount'), { target: { value: '1200' } });
  await waitFor(() => expect(screen.getAllByRole('option', { name: 'Fees' }).length).toBe(1));
  fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'Fees' } });
  fireEvent.change(screen.getByLabelText('Into account'), { target: { value: '2' } });
  fireEvent.click(screen.getByText('Save'));
  await waitFor(() => expect(axios.post).toHaveBeenCalled());
  expect(axios.post.mock.calls[0][0]).toBe('http://api/api/income/');
  expect(axios.post.mock.calls[0][1]).toMatchObject({
    transaction_type: 'Income', amount: '1200.00', category: 'Fees', to_account: 2, from_account: null,
  });
});

test('delete asks first and only then removes the entry', async () => {
  const confirm = jest.spyOn(window, 'confirm');
  render(<LedgerView accounts={accounts} />);
  confirm.mockReturnValueOnce(false);
  fireEvent.click(await screen.findByLabelText('Delete entry 9'));
  expect(axios.delete).not.toHaveBeenCalled();

  confirm.mockReturnValueOnce(true);
  fireEvent.click(screen.getByLabelText('Delete entry 9'));
  await waitFor(() => expect(axios.delete).toHaveBeenCalledWith('http://api/api/expense/9/', expect.anything()));
  confirm.mockRestore();
});
