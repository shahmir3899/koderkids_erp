import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ReconciliationWizard from './ReconciliationWizard';
import * as service from '../../services/reconcileService';

jest.mock('react-toastify', () => ({ toast: { success: jest.fn(), warn: jest.fn() } }));
jest.mock('../../services/reconcileService', () => ({
  startReconciliation: jest.fn(),
  getOpenReconciliation: jest.fn(),
  reconcileLineAction: jest.fn(),
  adjustReconciliation: jest.fn(),
  completeReconciliation: jest.fn(),
}));

const line = (over) => ({
  id: 1, index: 0, date: '2026-03-02', description: 'Smudged row', deposit: 0, withdrawal: 0, balance: 14100,
  balance_ok: null, bucket: 'unreadable', status: 'pending', transaction_id: null,
  suggestion: {
    review: [
      { field: 'amount', reason: 'The amount could not be read.' },
      { field: 'category', reason: 'Choose a category.' },
    ],
  },
  ...over,
});

const session = (lines) => ({
  id: 7, status: 'open', account: { id: 3, name: 'Bank Islami', current_balance: 0 }, file_name: 's.pdf',
  period: { from: '2026-03-01', to: '2026-03-31' }, statement_opening: 0, statement_closing: 14100,
  anchor_index: null, anchor_note: '', parse_notes: [], parse_mismatches: 0,
  counts: { matched: 0, pending: 1, approved: 0, skipped: 0, unreadable: 1 },
  balance: { system_balance: 0, statement_closing: 14100, difference: 14100, matches: false, explanations: [], needs_adjustment: false },
  adjustment_transaction_id: null,
  categories: { Income: ['Fees', 'Donations'], Expense: ['Rent'] },
  lines,
});

const start = async (lines) => {
  service.getOpenReconciliation.mockResolvedValue({ ok: true, data: null });
  service.startReconciliation.mockResolvedValue({ ok: true, data: session(lines) });
  service.reconcileLineAction.mockResolvedValue({ ok: true, data: session(lines) });
  const { container } = render(<ReconciliationWizard accounts={[{ id: 3, account_name: 'Bank Islami' }]} />);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '3' } });
  const file = new File(['x'], 's.pdf', { type: 'application/pdf' });
  fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } });
  fireEvent.click(screen.getByText('Read statement'));
  await screen.findByText('Please check before approving:');
  return container;
};

test('an unreadable row is shown with reasons and can be completed by hand', async () => {
  const container = await start([line()]);
  expect(screen.getByText(/The amount could not be read/)).toBeInTheDocument();
  expect(screen.getByText('Amount needed')).toBeInTheDocument();

  // Approving straight away asks for the missing pieces instead of failing.
  fireEvent.click(screen.getByText(/Approve/));
  expect(await screen.findByText('Choose whether the money came in or went out.')).toBeInTheDocument();
  expect(service.reconcileLineAction).not.toHaveBeenCalled();

  fireEvent.change(screen.getByDisplayValue('Choose…'), { target: { value: 'in' } });
  fireEvent.change(screen.getByPlaceholderText('e.g. 25000'), { target: { value: '2,500.50' } });
  fireEvent.click(screen.getByText(/Approve/));
  expect(await screen.findByText('Choose a category for this entry.')).toBeInTheDocument();

  // Known categories for the chosen type are offered.
  const options = [...container.querySelectorAll('#reconcile-categories option')].map((o) => o.value);
  expect(options).toEqual(['Fees', 'Donations']);

  fireEvent.change(screen.getByPlaceholderText('Choose a category…'), { target: { value: 'Fees' } });
  fireEvent.change(screen.getByPlaceholderText('What was this payment for?'), { target: { value: 'Fee Bilal' } });
  fireEvent.click(screen.getByText(/Approve/));
  await waitFor(() => expect(service.reconcileLineAction).toHaveBeenCalled());
  expect(service.reconcileLineAction).toHaveBeenCalledWith(7, 1, 'approve', expect.objectContaining({
    direction: 'in', amount: '2500.5', transaction_type: 'Income', category: 'Fees', notes: 'Fee Bilal',
    date: '2026-03-02',
  }));
});

test('a clear row is prefilled and approves without extra input', async () => {
  await start([line({
    description: 'Fee Ali', deposit: 5000, bucket: 'new',
    suggestion: { type: 'Income', category: 'Fees', review: [{ field: 'date', reason: 'Confirm the date.' }] },
  })]);
  expect(screen.getByDisplayValue('5000')).toBeInTheDocument();
  expect(screen.getByDisplayValue('Fees')).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Approve/));
  await waitFor(() => expect(service.reconcileLineAction).toHaveBeenCalledWith(
    7, 1, 'approve', expect.objectContaining({ direction: 'in', amount: '5000', category: 'Fees' })
  ));
});
