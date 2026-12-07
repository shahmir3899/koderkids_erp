import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { ColumnPicker } from './ColumnPicker';

const preview = (headerRow = 0) => ({
  header_row: headerRow,
  row_count: 1,
  columns: [
    { index: 0, name: 'Voucher Type', values: ['Transfer'] },
    { index: 1, name: 'Voucher Date' },
    { index: 2, name: 'Voucher Amount' },
    { index: 3, name: 'Balance' },
  ],
  sample: [['Transfer', '23/09/2024', '500', '500']],
  guess: { layout: 'debit_credit', date: 1, description: [], balance: 3, positive: 'auto' },
});
const accounts = [{ id: 5, account_name: 'Koder Kids' }];

beforeEach(() => localStorage.clear());

test('choices are remembered for the next file with the same columns, and can be forgotten', () => {
  const onStart = jest.fn();
  const { unmount } = render(<ColumnPicker preview={preview()} accounts={accounts} onStart={onStart} />);
  expect(screen.queryByText(/Filled in with the columns you chose last time/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /2 columns/ }));
  fireEvent.change(screen.getByLabelText('+/− Amount'), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'From a column of the file' }));
  fireEvent.change(screen.getByLabelText('Type column'), { target: { value: '0' } });
  fireEvent.change(screen.getByLabelText('"Transfer" means'), { target: { value: 'Transfer' } });
  fireEvent.change(screen.getByLabelText('"Transfer" other account'), { target: { value: '5' } });
  fireEvent.click(screen.getByText('Read with these columns'));
  const first = onStart.mock.calls[0][0];
  unmount();

  // Same column names, header one row lower: everything comes back filled in.
  const again = jest.fn();
  render(<ColumnPicker preview={preview(1)} accounts={accounts} onStart={again} />);
  expect(screen.getByText(/Filled in with the columns you chose last time/)).toBeInTheDocument();
  expect(screen.getByLabelText('+/− Amount')).toHaveValue('2');
  fireEvent.click(screen.getByText('Read with these columns'));
  expect(again.mock.calls[0][0]).toEqual({ ...first, header_row: 1 });

  fireEvent.click(screen.getByText('Forget these'));
  expect(screen.queryByText(/Filled in with the columns you chose last time/)).toBeNull();
  expect(JSON.parse(localStorage.getItem('reconcile.columnPresets'))).toEqual({});
});
