import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ReconciliationWizard from './ReconciliationWizard';
import axios from 'axios';
import * as service from '../../services/reconcileService';

jest.mock('react-toastify', () => ({ toast: { success: jest.fn(), warn: jest.fn() } }));
jest.mock('axios', () => ({ get: jest.fn(), delete: jest.fn() }));
jest.mock('../../api', () => ({ API_URL: 'http://api', getAuthHeaders: () => ({}) }));
jest.mock('../../services/reconcileService', () => ({
  getFullReport: jest.fn(),
  getReconciliation: jest.fn(),
  getStatementColumns: jest.fn(),
  skipEarlierRows: jest.fn(),
  getBooksBalanceAt: jest.fn(() => Promise.resolve({ ok: true, data: { date: '2026-03-02', books_balance: 14100 } })),
  startReconciliation: jest.fn(),
  getOpenReconciliation: jest.fn(),
  reconcileLineAction: jest.fn(),
  adjustReconciliation: jest.fn(),
  completeReconciliation: jest.fn(),
}));

beforeEach(() => {
  service.getBooksBalanceAt.mockResolvedValue({ ok: true, data: { date: '2026-03-02', books_balance: 14100 } });
});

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
  lines,
});

const start = async (lines, response = null) => {
  service.getOpenReconciliation.mockResolvedValue({ ok: true, data: null });
  service.startReconciliation.mockResolvedValue({ ok: true, data: session(lines) });
  service.reconcileLineAction.mockReset();
  service.reconcileLineAction.mockResolvedValue({ ok: true, data: session(response || lines) });
  const { container } = render(
    <ReconciliationWizard
      accounts={[{ id: 3, account_name: 'Bank Islami' }, { id: 4, account_name: 'Cash in Hand' }]}
      schools={[{ id: 11, name: 'Green Valley School' }]}
      incomeCategories={['Fees', 'Donations']}
      expenseCategories={['Salaries', 'Rent']}
    />
  );
  pickAccount('Account', 'Bank Islami');
  const file = new File(['x'], 's.pdf', { type: 'application/pdf' });
  fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } });
  fireEvent.click(screen.getByText('Read statement'));
  await screen.findByText(/Entry \d+ of \d+/);
  return container;
};

const pickAccount = (label, name) => {
  fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${label}:`) }));
  fireEvent.click(screen.getByRole('option', { name }));
};

const select = (label) => screen.getByLabelText(label);

test('an unreadable row is shown with reasons and can be completed by hand', async () => {
  await start([line()]);
  expect(screen.getByText(/The amount could not be read/)).toBeInTheDocument();
  expect(screen.getByText('Amount needed')).toBeInTheDocument();

  // Approving straight away asks for the missing pieces instead of failing.
  fireEvent.click(screen.getByText(/Approve/));
  expect(await screen.findByText('Choose whether the money came in or went out.')).toBeInTheDocument();
  expect(service.reconcileLineAction).not.toHaveBeenCalled();

  fireEvent.change(select('Money'), { target: { value: 'in' } });
  fireEvent.change(screen.getByPlaceholderText('e.g. 25000'), { target: { value: '2,500.50' } });
  fireEvent.click(screen.getByText(/Approve/));
  expect(await screen.findByText('Choose a category for this entry.')).toBeInTheDocument();

  // Only the system's income categories are offered for money in.
  const options = [...select('Category').querySelectorAll('option')].map((o) => o.value);
  expect(options).toEqual(['', 'Fees', 'Donations']);
  fireEvent.change(select('Category'), { target: { value: 'Fees' } });

  // Money in needs a school (or an explicit "No school").
  fireEvent.click(screen.getByText(/Approve/));
  expect(await screen.findByText('Choose the school this money came from, or "No school".')).toBeInTheDocument();
  fireEvent.change(select('School'), { target: { value: '11' } });

  fireEvent.change(screen.getByPlaceholderText('What was this payment for?'), { target: { value: 'Fee Bilal' } });
  fireEvent.click(screen.getByText(/Approve/));
  await waitFor(() => expect(service.reconcileLineAction).toHaveBeenCalled());
  expect(service.reconcileLineAction).toHaveBeenCalledWith(7, 1, 'approve', expect.objectContaining({
    direction: 'in', amount: '2500.5', transaction_type: 'Income', category: 'Fees', notes: 'Fee Bilal',
    date: '2026-03-02', school_id: 11,
  }));
});

test('a clear expense row is prefilled and approves without extra input', async () => {
  await start([line({
    description: 'Inward Clearing CHQ', withdrawal: 30000, bucket: 'new',
    suggestion: { type: 'Expense', category: 'Salaries', review: [] },
  })]);
  expect(screen.getByDisplayValue('30000')).toBeInTheDocument();
  expect(select('Category').value).toBe('Salaries');
  expect(screen.queryByLabelText('School')).toBeNull();
  fireEvent.click(screen.getByText(/Approve/));
  await waitFor(() => expect(service.reconcileLineAction).toHaveBeenCalled());
  const body = service.reconcileLineAction.mock.calls[0][3];
  expect(body).toMatchObject({ direction: 'out', amount: '30000', category: 'Salaries' });
  expect(body).not.toHaveProperty('school_id');
});

test('rows after the last entry in the books come first, and Back/Next move between entries', async () => {
  const earlier = line({ id: 1, index: 0, description: 'Before sync', deposit: 500, bucket: 'earlier',
    suggestion: { type: 'Income', category: 'Fees', school_id: 11, review: [] } });
  const entered = line({ id: 2, index: 1, description: 'Already entered', withdrawal: 900, bucket: 'new',
    status: 'approved', suggestion: { review: [] } });
  const next = line({ id: 3, index: 2, description: 'Waiting row', withdrawal: 700, bucket: 'new',
    suggestion: { type: 'Expense', category: 'Rent', review: [] } });
  await start([earlier, entered, next]);

  // Opens on the first row after the sync point that still needs review.
  expect(screen.getByText('Entry 2 of 3')).toBeInTheDocument();
  expect(screen.getByDisplayValue('Waiting row')).toBeInTheDocument();

  // Back shows the row that was already entered, read-only.
  fireEvent.click(screen.getByText('← Back'));
  expect(screen.getByText('Entry 1 of 3')).toBeInTheDocument();
  expect(screen.getByText('Already entered')).toBeInTheDocument();
  expect(screen.getByText(/Already entered in your books/)).toBeInTheDocument();
  expect(screen.queryByText(/Approve/)).toBeNull();
  expect(screen.getByText('← Back')).toBeDisabled();

  // Next twice reaches the row from before the sync point, which comes last.
  fireEvent.click(screen.getByText('Next →'));
  fireEvent.click(screen.getByText('Next →'));
  expect(screen.getByText('Entry 3 of 3')).toBeInTheDocument();
  expect(screen.getByText('Before the last entry in your books')).toBeInTheDocument();
  expect(select('School').value).toBe('11');
});

test('a row can be entered as a transfer to another account', async () => {
  await start([line({
    description: 'IBFT own account', withdrawal: 5000, bucket: 'new',
    suggestion: { type: 'Expense', category: 'Rent', review: [] },
  })]);
  fireEvent.click(screen.getByRole('button', { name: 'Transfer' }));
  expect(screen.queryByLabelText('Category')).toBeNull();

  fireEvent.click(screen.getByText(/Approve/));
  expect(await screen.findByText('Choose the other account for this transfer.')).toBeInTheDocument();
  expect(service.reconcileLineAction).not.toHaveBeenCalled();

  pickAccount('Sent to account', 'Cash in Hand');
  expect(screen.getByText(/from Bank Islami to Cash in Hand/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/Approve/));
  await waitFor(() => expect(service.reconcileLineAction).toHaveBeenCalled());
  expect(service.reconcileLineAction.mock.calls[0][3]).toMatchObject({
    direction: 'out', amount: '5000', transaction_type: 'Transfer', counter_account_id: 4,
  });
});

test('choosing Income or Expense sets money in or out', async () => {
  await start([line({ description: 'Unknown', withdrawal: 800, bucket: 'new', suggestion: { type: 'Expense', review: [] } })]);
  fireEvent.click(screen.getByRole('button', { name: 'Income' }));
  expect(select('Money').value).toBe('in');
  expect(screen.getByLabelText('School')).toBeInTheDocument();
});

test('a spreadsheet asks which columns to use and sends that mapping', async () => {
  service.getOpenReconciliation.mockResolvedValue({ ok: true, data: null });
  service.getStatementColumns.mockResolvedValue({ ok: true, data: {
    header_row: 0, row_count: 2,
    columns: [{ index: 0, name: 'Voucher Type', values: ['Transfer'] }, { index: 1, name: 'Voucher Date' }, { index: 2, name: 'Voucher Amount' },
      { index: 3, name: 'Description' }, { index: 4, name: 'Balance' }],
    sample: [['Transfer', '23/09/2024', '500', 'sim', '500']],
    guess: { layout: 'signed', date: 1, description: [3], amount: 2, balance: 4, positive: 'auto' },
  } });
  service.startReconciliation.mockResolvedValue({ ok: true, data: session([line({ bucket: 'new', deposit: 500,
    suggestion: { type: 'Income', review: [] } })]) });
  const { container } = render(<ReconciliationWizard accounts={[{ id: 3, account_name: 'Bank Islami' },
    { id: 5, account_name: 'Koder Kids' }]} />);
  pickAccount('Account', 'Bank Islami');
  const file = new File(['x'], 'ledger.xlsx');
  fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } });
  fireEvent.click(screen.getByText('Read statement'));

  // The guess is prefilled; switching layout asks for Debit and Credit.
  expect(await screen.findByLabelText('+/− Amount')).toHaveValue('2');
  fireEvent.click(screen.getByRole('button', { name: /3 columns/ }));
  fireEvent.click(screen.getByText('Read with these columns'));
  expect(await screen.findByText('Choose the Debit column.')).toBeInTheDocument();
  expect(service.startReconciliation).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: /2 columns/ }));
  fireEvent.change(screen.getByLabelText('What + and − mean'), { target: { value: 'in' } });

  // The type rule must be chosen; nothing is assumed.
  fireEvent.click(screen.getByText('Read with these columns'));
  expect(await screen.findByText('Choose how the type of each row is decided.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'From a column of the file' }));
  fireEvent.change(screen.getByLabelText('Type column'), { target: { value: '0' } });
  fireEvent.change(screen.getByLabelText('"Transfer" means'), { target: { value: 'Transfer' } });
  fireEvent.click(screen.getByText('Read with these columns'));
  expect(await screen.findByText('Choose the other account for "Transfer" transfers.')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('"Transfer" other account'), { target: { value: '5' } });
  fireEvent.click(screen.getByText('Read with these columns'));
  await screen.findByText(/Entry \d+ of \d+/);
  expect(service.startReconciliation).toHaveBeenCalledWith(file, '3', {
    header_row: 0, layout: 'signed', date: 1, description: [3], balance: 4, amount: 2, positive: 'in',
    type_mode: 'column', type_column: 0, type_values: { Transfer: { type: 'Transfer', counter_account_id: 5 } },
  });
});

test('approve can also apply to similar rows, and the books balance is shown', async () => {
  await start([line({ description: 'Rent', withdrawal: 900, bucket: 'new', suggestion: { type: 'Expense', category: 'Rent', review: [] } })]);
  expect(await screen.findByText(/agrees with the statement/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText(/Also approve rows with a very similar description/));
  fireEvent.click(screen.getByText(/Approve/));
  await waitFor(() => expect(service.reconcileLineAction).toHaveBeenCalled());
  expect(service.reconcileLineAction.mock.calls[0][3]).toMatchObject({ apply_to_similar: true });
});

test('rows from before the sync point can all be skipped at once', async () => {
  const earlier = line({ id: 4, description: 'Old', withdrawal: 50, bucket: 'earlier', suggestion: { type: 'Expense', category: 'Rent', review: [] } });
  await start([earlier]);
  service.skipEarlierRows.mockResolvedValue({ ok: true, data: { ...session([{ ...earlier, status: 'skipped' }]), skipped_earlier: 1 } });
  fireEvent.click(screen.getByText('Skip all 1'));
  await waitFor(() => expect(service.skipEarlierRows).toHaveBeenCalledWith(7));
});

test('full reconciliation lists extra entries, explains the gap and deletes only after confirming', async () => {
  const pending = line({ bucket: 'new', withdrawal: 900, suggestion: { type: 'Expense', category: 'Rent', review: [] } });
  await start([pending]);
  service.getReconciliation.mockResolvedValue({ ok: true, data: session([pending]) });
  axios.delete.mockResolvedValue({});
  const entry = { id: 41, date: '2026-03-05', type: 'Income', category: 'Fees', notes: 'Twice', amount: 200, effect: 200 };
  service.getFullReport.mockResolvedValue({ ok: true, data: {
    matched: 5, rows: 6, period: { from: '2026-03-01', to: '2026-03-31' }, before_count: 0, differing: [],
    missing: [{ id: 1, date: '2026-03-02', description: 'Smudged row', deposit: 0, withdrawal: 900, status: 'pending' }],
    extra: [{ ...entry, likely_duplicate: true }, { ...entry, id: 42, notes: 'Cash fee', likely_duplicate: false }],
    books_balance: 1300, statement_closing: 0,
    gap: { difference: -1300, missing: -900, extra: -400, differing: 0, before: 0, stored_balance: 0, unexplained: 0 },
  } });
  fireEvent.click(screen.getByText('Full reconciliation'));
  expect(await screen.findByText('In your books, not on the statement (2)')).toBeInTheDocument();
  expect(screen.getByText('Likely duplicate')).toBeInTheDocument();
  expect(screen.getByText('−PKR 1,300.00')).toBeInTheDocument();

  // The A shortcut must not approve a row hidden behind the report.
  fireEvent.keyDown(window, { key: 'a' });
  expect(service.reconcileLineAction).not.toHaveBeenCalled();

  fireEvent.click(screen.getByLabelText('Keep entry 42'));
  expect(screen.getByText('In your books, not on the statement (1)')).toBeInTheDocument();
  const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  fireEvent.click(screen.getByLabelText('Delete entry 41'));
  expect(axios.delete).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText('Delete entry 41'));
  await waitFor(() => expect(service.getReconciliation).toHaveBeenCalledWith(7));
  expect(axios.delete.mock.calls[0][0]).toBe('http://api/api/income/41/');
  confirm.mockRestore();

  fireEvent.click(screen.getByText('Review'));
  expect(await screen.findByText(/Entry 1 of 1/)).toBeInTheDocument();
});
