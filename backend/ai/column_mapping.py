"""
User-chosen columns for spreadsheet statements (xlsx / xls / csv).

Instead of guessing the layout, the wizard shows the file's columns and the user
picks them for one of two layouts:

  debit_credit   Money out (Debit) / Money in (Credit) columns, plus Balance
  signed         one Amount column whose sign says in or out, plus Balance

mapping = {
  'header_row': int,                 # row index of the column names
  'layout': 'debit_credit' | 'signed',
  'date': int, 'description': [int, ...],
  'debit': int, 'credit': int,       # debit_credit
  'amount': int, 'positive': 'auto' | 'in' | 'out',   # signed; auto = decide from Balance
  'balance': int | None,
}
"""

import io
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional

from .statement_parser import classify_header_cell, parse_amount, parse_date, parse_table

ZERO = Decimal('0')
SPREADSHEETS = ('xlsx', 'xls', 'csv')


class MappingError(ValueError):
    pass


def read_grid(file, ext: str) -> List[List[Any]]:
    """The sheet as a list of rows (cells as read; blanks are None)."""
    import pandas as pd
    content = file.read()
    if hasattr(file, 'seek'):
        file.seek(0)
    if ext == 'csv':
        text = content.decode('utf-8-sig', errors='replace') if isinstance(content, bytes) else content
        raw = pd.read_csv(io.StringIO(text), header=None, dtype=object, skip_blank_lines=True,
                          on_bad_lines='skip', engine='python')
    else:
        raw = pd.read_excel(io.BytesIO(content), header=None, dtype=object)
    grid = raw.astype(object).where(pd.notna(raw), None).values.tolist()
    # Some exports (e.g. Hysab Kytab .xls) put a NUL after every character.
    return [[c.replace('\x00', '') if isinstance(c, str) else c for c in row] for row in grid]


def _text(value) -> str:
    if value is None:
        return ''
    text = str(value).strip()
    return '' if text.lower() in ('nan', 'none') else text


def _header_row(grid: List[List[Any]], scan: int = 30) -> int:
    """The row with the column names: first one naming a date column, else the fullest text row."""
    best, best_count = 0, -1
    for i, row in enumerate(grid[:scan]):
        cells = [_text(c) for c in row]
        if any(classify_header_cell(c) == 'date' for c in cells if c):
            return i
        count = sum(1 for c in cells if c and parse_amount(c) is None and parse_date(c) is None)
        if count > best_count:
            best, best_count = i, count
    return best


def _find(names: List[str], pattern: str, exclude: str = r'^$') -> Optional[int]:
    for i, name in enumerate(names):
        low = name.lower()
        if re.search(pattern, low) and not re.search(exclude, low):
            return i
    return None


def guess_mapping(names: List[str], header_row: int) -> Dict[str, Any]:
    """A starting point for the picker; the user confirms or changes it."""
    kinds = [classify_header_cell(n) for n in names]
    pick = lambda kind: kinds.index(kind) if kind in kinds else None  # noqa: E731
    debit, credit = pick('withdrawal'), pick('deposit')
    mapping = {
        'header_row': header_row,
        'date': pick('date'),
        'description': [i for i in (pick('description'),) if i is not None],
        'balance': pick('balance'),
        'debit': debit, 'credit': credit,
        'amount': None, 'positive': 'auto',
    }
    if debit is not None and credit is not None:
        mapping['layout'] = 'debit_credit'
    else:
        mapping['layout'] = 'signed'
        mapping['amount'] = _find(names, r'\bamount\b', r'currency|travel|rate|foreign|converted')
    return mapping


def preview(grid: List[List[Any]], rows: int = 6) -> Dict[str, Any]:
    header_row = _header_row(grid)
    width = max((len(r) for r in grid), default=0)
    names = [_text(grid[header_row][i]) if i < len(grid[header_row]) else '' for i in range(width)]
    columns = [{'index': i, 'name': n or f'Column {i + 1}'} for i, n in enumerate(names)]
    # Hide columns that are empty in the whole file.
    body = grid[header_row + 1:]
    used = [c for c in columns if c['name'] != f'Column {c["index"] + 1}'
            or any(_text(r[c['index']]) for r in body if c['index'] < len(r))]
    sample = [[_text(r[c['index']]) if c['index'] < len(r) else '' for c in used]
              for r in body if any(_text(x) for x in r)][:rows]
    # Distinct values of text-like columns, so the user can map e.g. Voucher Type values to types.
    for c in used:
        values = {_text(r[c['index']]) for r in body if c['index'] < len(r)} - {''}
        if 0 < len(values) <= 15 and all(parse_amount(v) is None and parse_date(v) is None for v in values):
            c['values'] = sorted(values)
    return {
        'header_row': header_row,
        'columns': used,
        'sample': sample,
        'row_count': sum(1 for r in body if any(_text(x) for x in r)),
        'guess': guess_mapping(names, header_row),
    }


def _col(mapping: Dict[str, Any], key: str, required: bool = True) -> Optional[int]:
    value = mapping.get(key)
    if value in (None, ''):
        if required:
            raise MappingError(f'Choose the {key} column.')
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise MappingError(f'The {key} column is not valid.')


def _cell(row: List[Any], col: Optional[int]):
    return row[col] if col is not None and col < len(row) else None


def _positive_is_in(rows, amount_col, balance_col) -> Optional[bool]:
    """Does a positive amount raise the balance? None when the balance cannot tell."""
    up = down = 0
    prev = None
    for r in rows:
        amount, balance = parse_amount(_cell(r, amount_col)), parse_amount(_cell(r, balance_col))
        if amount is None or balance is None:
            continue
        if prev is not None and amount:
            move = balance - prev
            up += abs(move - amount) < Decimal('0.01')
            down += abs(move + amount) < Decimal('0.01')
        prev = balance
    if up == down:
        return None
    return up > down


def parse_mapped(grid: List[List[Any]], mapping: Dict[str, Any]) -> Dict[str, Any]:
    """Parse with the user's columns; same result shape as BankStatementParser."""
    layout = mapping.get('layout')
    if layout not in ('debit_credit', 'signed'):
        raise MappingError('Choose the layout: Debit / Credit / Balance, or one +/- amount column with Balance.')
    header_row = _col(mapping, 'header_row')
    date_col = _col(mapping, 'date')
    desc_cols = [int(c) for c in (mapping.get('description') or []) if c not in (None, '')]
    balance_col = _col(mapping, 'balance', required=False)
    names = [_text(c) for c in grid[header_row]] if header_row < len(grid) else []
    # How each row's type is decided is the user's choice, never assumed:
    #   'column'    a column of the file, each of its values mapped by the user
    #   'direction' money in = Income, money out = Expense
    #   'ask'       no type; the user picks it on every row
    type_mode = mapping.get('type_mode')
    if type_mode not in ('column', 'direction', 'ask'):
        raise MappingError('Choose how the type of each row (Income, Expense, Transfer) is decided.')
    type_col = _col(mapping, 'type_column') if type_mode == 'column' else None
    type_values = mapping.get('type_values') or {}
    body = grid[header_row + 1:]
    notes = []
    flip_balance = False

    if layout == 'debit_credit':
        debit_col, credit_col = _col(mapping, 'debit'), _col(mapping, 'credit')

        def split(r):
            out, into = parse_amount(_cell(r, debit_col)), parse_amount(_cell(r, credit_col))
            return abs(into) if into else None, abs(out) if out else None
    else:
        amount_col = _col(mapping, 'amount')
        positive = mapping.get('positive') or 'auto'
        rising = _positive_is_in(body, amount_col, balance_col) if balance_col is not None else None
        if positive in ('in', 'out'):
            # The user's choice wins. A Balance that moves the other way is kept from the opposite
            # side (what was spent, not what is left), so its sign is reversed too; otherwise
            # parse_table would "correct" every row back to match it.
            flip_balance = rising is not None and rising != (positive == 'in')
            if flip_balance:
                notes.append(f'A positive amount was read as money {positive}, as you chose. The Balance column '
                             'moves the other way, so its sign was reversed to match.')
        else:
            if rising is None:
                positive = 'out'
                notes.append(('No Balance column was chosen, so ' if balance_col is None else
                              'The Balance column did not show which way the sign goes, so ')
                             + 'a positive amount was taken as money out. Check the first rows.')
            else:
                positive = 'in' if rising else 'out'
                notes.append(f'A positive amount was read as money {positive} (it matches the Balance column).')

        def split(r):
            value = parse_amount(_cell(r, amount_col))
            if not value:
                return None, None
            into = (value > 0) == (positive == 'in')
            return (abs(value), None) if into else (None, abs(value))

    def balance_of(r):
        value = parse_amount(_cell(r, balance_col))
        return -value if flip_balance and value is not None else value

    std = [['Date', 'Description', 'Deposit', 'Withdrawal', 'Balance']]
    hints = {}
    for r in body:
        into, out = split(r)
        if not into and not out:
            # A balance-only row (e.g. the opening balance) still anchors the balance check.
            if parse_amount(_cell(r, balance_col)) is not None and parse_date(_cell(r, date_col)):
                std.append([_cell(r, date_col), _text(_cell(r, desc_cols[0])) if desc_cols else '', None, None,
                            balance_of(r)])
            continue
        desc = ' - '.join(t for t in (_text(_cell(r, c)) for c in desc_cols) if t and t.lower() != 'no category')
        std.append([_cell(r, date_col), desc, into, out, balance_of(r)])
        key = (parse_date(_cell(r, date_col)), into or ZERO, out or ZERO)
        hints.setdefault(key, []).append(_text(_cell(r, type_col)))

    parsed = parse_table(std)
    txns = parsed['transactions']
    # Balance-only rows did their job (anchoring the balance check); they are not entries.
    blanks = [t for t in txns if not t['deposit'] and not t['withdrawal']]
    if blanks and txns and txns[0] is blanks[0] and blanks[0].get('balance') is not None:
        parsed['opening_balance'] = blanks[0]['balance']
    txns = [t for t in txns if t['deposit'] or t['withdrawal']]
    if not txns:
        raise MappingError('No rows with a date and an amount were found in the chosen columns.')
    for t in txns:
        t['columns_chosen'] = True
        found = hints.get((t['date'], t['deposit'] or ZERO, t['withdrawal'] or ZERO))
        value = found.pop(0) if found else ''
        if type_mode == 'direction':
            t['type_rule'] = {'type': 'Income' if t['deposit'] else 'Expense'}
        elif type_mode == 'column':
            rule = type_values.get(value) or {}
            t['type_rule'] = {'type': rule.get('type') or None, 'counter_account_id': rule.get('counter_account_id'),
                              'source': value}
        else:
            t['type_rule'] = {'type': None}
        if layout == 'signed' and balance_col is None:
            t['direction_from_sign'] = True
    return {
        'success': True,
        'account_name': None,
        'account_number': None,
        'opening_balance': parsed['opening_balance'],
        'closing_balance': parsed['closing_balance'],
        'statement_period': {'from': txns[0]['date'], 'to': txns[-1]['date']},
        'transactions': txns,
        'summary': {
            'total_withdrawals': sum(t['withdrawal'] for t in txns),
            'total_deposits': sum(t['deposit'] for t in txns),
            'transaction_count': len(txns),
        },
        'parse_notes': notes + parsed['notes'],
    }
