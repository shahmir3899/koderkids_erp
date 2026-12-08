"""
Guided bank-statement reconciliation: start a session, review lines, check the balance.

Parsing lives in ``statement_parser``, matching in ``statement_matcher``. This
module saves the result as a ``ReconciliationSession`` and performs the writes.
Balances are never overwritten: approving a line creates an ordinary Transaction
(whose ``save()`` moves the account balance), and the balance check only reads.
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from django.db import transaction as db_transaction
from django.db.models import Q

from finance.models import Account, Transaction

from .models import ReconciliationLine, ReconciliationSession
from .statement_matcher import (
    CATEGORY_MIN_SIMILARITY, TOLERANCE, _similarity, analyse, check_balance, system_entries_for_account,
)
from .statement_parser import MAX_AMOUNT

ZERO = Decimal('0')
DEFAULT_CATEGORY = 'Reconciliation'
ADJUSTMENT_CATEGORY = 'Reconciliation Adjustment'
# Statement rows the user decides on. 'unreadable' rows (no clear amount) are asked
# about too, never dropped: the user enters the amount themselves.
LOAN_CATEGORIES = ('Loan Received', 'Loan Paid')
REVIEWABLE = ('new', 'earlier', 'unreadable')
HISTORY_DAYS = 365


class ReconciliationError(Exception):
    """A user-facing problem (bad request, stale confirmation, wrong state)."""


# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------

def _statement_rows(parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        {
            'date': t['date'],
            'description': t.get('description') or '',
            'deposit': t.get('deposit') or ZERO,
            'withdrawal': t.get('withdrawal') or ZERO,
            'balance': t.get('balance'),
            'balance_ok': t.get('balance_ok'),
            'row_no': t.get('row_no'),
            'date_inferred': t.get('date_inferred', False),
            'date_range': t.get('date_range'),
            'amount_from_balance': t.get('amount_from_balance', False),
            'direction_from_sign': t.get('direction_from_sign', False),
            'type_rule': t.get('type_rule'),
        }
        for t in parsed.get('transactions', [])
    ]


@db_transaction.atomic
def start_session(user, account: Account, parsed: Dict[str, Any], file_name: str = '') -> ReconciliationSession:
    """Save a parsed statement for ``account`` and sort its rows into matched / new / earlier."""
    rows = _statement_rows(parsed)
    if not rows:
        raise ReconciliationError('No transactions could be read from this statement.')

    period = parsed.get('statement_period') or {}
    date_from = period.get('from') or rows[0]['date']
    date_to = period.get('to') or rows[-1]['date']

    system = system_entries_for_account(account, date_from, date_to)
    # Categories and schools are suggested from a year of this account's entries, not just the period.
    history = system_entries_for_account(account, date_from - timedelta(days=HISTORY_DAYS), date_to)
    accounts = [{'id': a.id, 'name': a.account_name} for a in Account.objects.all()]
    # Rows the user already matched with a group of entries (see splits).
    from .full_reconciliation import entry_effect
    from .models import ReconciliationMemory
    from .splits import find_groups
    settled = frozenset()
    groups = list(ReconciliationMemory.objects.filter(account=account, kind='group'))
    if groups:
        ids = [i for g in groups for i in g.data.get('entries') or []]
        settled, grouped = find_groups(
            groups, {t.id: entry_effect(t, account.id) for t in Transaction.objects.filter(pk__in=ids)},
            [(i, r['date'], r['deposit'] - r['withdrawal']) for i, r in enumerate(rows)])
        system = [e for e in system if e['id'] not in grouped]
    result = analyse(rows, system, accounts, account.id, history=history, settled=settled,
                     nearby=[e for e in system_entries_for_account(account, date_from, date_to, pad_days=62)
                             if not groups or e['id'] not in grouped])

    mismatches = sum(1 for r in rows if r['balance_ok'] is False)
    session = ReconciliationSession.objects.create(
        user=user, account=account, file_name=file_name[:255],
        statement_opening=parsed.get('opening_balance'), statement_closing=parsed.get('closing_balance'),
        period_from=date_from, period_to=date_to,
        anchor_index=result['anchor_index'], anchor_note=result['anchor_note'][:255],
        parse_notes=list(parsed.get('parse_notes') or []), parse_mismatches=mismatches,
    )

    by_index = {e['statement_index']: ('new', e) for e in result['new_entries']}
    by_index.update({e['statement_index']: ('earlier', e) for e in result['earlier_unmatched']})
    by_index.update({e['statement_index']: ('unreadable', e) for e in result['unreadable']})

    from .learned import apply_rule, find_rule
    from students.models import School
    rules = list(ReconciliationMemory.objects.filter(account=account, kind='rule').order_by('-id'))
    account_names = {a['id']: a['name'] for a in accounts}
    school_names = dict(School.objects.values_list('id', 'name')) if rules else {}

    categories = system_categories()
    lines = []
    seen = {}
    for i, row in enumerate(rows):
        bucket, entry = by_index.get(i, ('matched', None))
        key = (row['date'], row['deposit'], row['withdrawal'], ' '.join((row['description'] or '').lower().split()))
        first = seen.setdefault(key, i)
        suggestion = {}
        if entry:
            suggestion = dict(entry.get('suggestion') or {})
            rule = find_rule(rules, entry.get('direction'), row['description'])
            if rule:
                apply_rule(suggestion, rule, row.get('type_rule'), account_names, school_names)
            if first != i:
                suggestion['duplicate_of'] = first + 1
            # Only suggest a category that exists in the system's category list.
            suggestion['category'] = _system_spelling(suggestion.get('category'), suggestion.get('type'), categories)
            suggestion['review'] = review_flags(row, bucket, suggestion)
        lines.append(ReconciliationLine(
            session=session, index=i, date=row['date'], description=row['description'][:300],
            deposit=row['deposit'], withdrawal=row['withdrawal'], balance=row['balance'],
            balance_ok=row['balance_ok'], bucket=bucket,
            status='matched' if bucket == 'matched' else 'pending',
            suggestion=_json_safe(suggestion),
        ))
    ReconciliationLine.objects.bulk_create(lines)
    return session


def review_flags(row: Dict[str, Any], bucket: str, suggestion: Dict[str, Any]) -> List[Dict[str, str]]:
    """Fields of a statement row the user must check before it is entered."""
    flags = []
    if bucket == 'unreadable':
        flags.append({'field': 'amount', 'reason': 'The amount, or whether money came in or went out, '
                                                   'could not be read. Enter it from the statement.'})
    elif row.get('amount_from_balance'):
        flags.append({'field': 'amount', 'reason': 'The amount could not be read, so it was worked out from '
                                                   'the change in the running balance. Check it.'})
    elif row.get('direction_from_sign'):
        flags.append({'field': 'amount', 'reason': 'This file has no running balance, so money in/out was taken '
                                                   'from the sign of the amount (positive = went out). Check it.'})
    elif row.get('balance_ok') is False:
        flags.append({'field': 'amount', 'reason': 'This row does not follow the running balance, so the '
                                                   'amount may be misread. Check it against the statement.'})
    if not row.get('date'):
        flags.append({'field': 'date', 'reason': 'No date was read for this row. Enter it.'})
    elif row.get('date_inferred'):
        flags.append({'field': 'date', 'reason': 'The date is not printed on this row; it was taken '
                                                 'from the row above. Confirm it.'})
    if suggestion.get('type') != 'Transfer' and not suggestion.get('category'):
        flags.append({'field': 'category', 'reason': 'No past entry looks like this one. Choose a category.'})
    if bucket != 'unreadable' and 'type' in suggestion and not suggestion.get('type'):
        flags.append({'field': 'type', 'reason': suggestion.get('type_conflict')
                      or 'Choose whether this is Income, Expense or a Transfer.'})
    near = suggestion.get('possible_match')
    if near:
        money = f'PKR {near["amount"]:,.2f}'
        if near['reason'] == 'flipped':
            text = (f'Your books have {money} on {near["date"]} recorded as money {near["direction"]}, but the '
                    f'statement shows it the other way. It may be entered the wrong way round: fix that entry '
                    f'in the ledger and skip this row, instead of adding it again.')
        else:
            text = (f'Your books have {money} recorded on {near["date"]} ("{near["notes"]}"). If it is this '
                    f'payment with a different date, do not add it again.')
        flags.append({'field': 'match', 'reason': text})
    if suggestion.get('duplicate_of'):
        flags.append({'field': 'duplicate', 'reason': f'Row {suggestion["duplicate_of"]} of this file has the same '
                      'date, amount and description. The file may list it twice; skip it if so.'})
    like = suggestion.get('counter_from_history')
    if like:
        what = f'"{like["notes"]}"' if like.get('notes') else f'an entry on {like.get("date")}'
        flags.append({'field': 'counter_account', 'reason': (
            f'Suggested "{suggestion.get("counter_account_name")}" because it looks like {what}. Check it.')})
    if suggestion.get('type') == 'Transfer' and not suggestion.get('counter_account_id'):
        named = suggestion.get('file_account_name')
        flags.append({'field': 'counter_account', 'reason': (
            f'The file marks this as a transfer with "{named}", which is not one of your accounts. '
            if named else 'This looks like a transfer. ') + 'Choose the other account.'})
    if suggestion.get('type') == 'Income' and not suggestion.get('school_id'):
        flags.append({'field': 'school', 'reason': 'Choose the school this money came from, or "No school".'})
    learned = suggestion.get('learned')
    if learned and learned['check']:
        field = 'counter_account' if suggestion.get('type') == 'Transfer' else 'category'
        flags = [f for f in flags if f['field'] != field or (field == 'category' and not suggestion.get('category'))]
        if not any(f['field'] == field for f in flags):
            flags.append({'field': field, 'reason': f'{learned["reason"]} Check it fits this entry.'})
    if not (row.get('description') or '').strip():
        flags.append({'field': 'description', 'reason': 'No description was read. Add one.'})
    return flags


def system_categories() -> Dict[str, List[str]]:
    """The system's category lists (Transactions page > categories), by transaction type."""
    from finance.models import CategoryEntry
    out: Dict[str, List[str]] = {'Income': [], 'Expense': []}
    for name, kind in CategoryEntry.objects.order_by('name').values_list('name', 'category_type'):
        key = 'Income' if kind == 'income' else 'Expense'
        if name and name not in out[key]:
            out[key].append(name)
    return out


def _system_spelling(category: Optional[str], txn_type: Optional[str],
                     categories: Dict[str, List[str]]) -> Optional[str]:
    """``category`` as spelled in the system list for ``txn_type``, or None when it is not in it."""
    if not category or txn_type not in categories:
        return None
    wanted = category.strip().lower()
    return next((c for c in categories[txn_type] if c.lower() == wanted), None)


def _parse_edit_amount(value) -> Decimal:
    try:
        amount = Decimal(str(value).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        raise ReconciliationError('Enter the amount as a number, for example 25000 or 25000.50.')
    if not amount.is_finite() or amount <= 0:
        raise ReconciliationError('The amount must be more than zero.')
    if amount >= MAX_AMOUNT:
        raise ReconciliationError('That amount is too large.')
    return amount.quantize(Decimal('0.01'))


def _parse_edit_date(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise ReconciliationError('Enter the date as YYYY-MM-DD.')


def _json_safe(value):
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return str(value)
    return value


# ---------------------------------------------------------------------------
# Review actions
# ---------------------------------------------------------------------------

def _line_for_update(session: ReconciliationSession, line_id: int) -> ReconciliationLine:
    try:
        line = ReconciliationLine.objects.select_for_update().get(pk=line_id, session=session)
    except ReconciliationLine.DoesNotExist:
        raise ReconciliationError('That statement line does not belong to this reconciliation.')
    return line


@db_transaction.atomic
def approve_line(session: ReconciliationSession, line_id: int, edits: Optional[Dict[str, Any]] = None) -> ReconciliationLine:
    """
    Create the transaction for a pending line. Safe to call twice: an already
    approved line is returned unchanged, so a double click cannot duplicate it.
    ``edits`` may set transaction_type, category, notes (the description), counter_account_id,
    date, and amount + direction ('in' / 'out') to correct a misread or unreadable amount.
    """
    _require_open(session)
    line = _line_for_update(session, line_id)
    if line.status == 'approved':
        return line
    if line.bucket not in REVIEWABLE or line.status not in ('pending', 'skipped'):
        raise ReconciliationError('This line cannot be approved.')

    edits = edits or {}
    suggestion = line.suggestion or {}
    near = suggestion.get('possible_match')
    if near and edits.get('confirm_not_duplicate') is not True \
            and Transaction.objects.filter(pk=near.get('transaction_id')).exists():
        raise ReconciliationError('This payment may already be in your books. Check it, then confirm it is a new one.')
    flagged = {f.get('field') for f in suggestion.get('review') or []}

    direction = edits.get('direction')
    if direction not in (None, '', 'in', 'out'):
        raise ReconciliationError('Choose whether the money came in or went out.')
    if not direction:
        if line.deposit > 0 and line.withdrawal == 0:
            direction = 'in'
        elif line.withdrawal > 0 and line.deposit == 0:
            direction = 'out'
    if edits.get('amount') not in (None, ''):
        amount = _parse_edit_amount(edits['amount'])
    elif direction:
        amount = line.deposit if line.deposit > 0 and line.withdrawal == 0 else line.withdrawal
        amount = amount if amount > 0 else None
    else:
        amount = None
    if not direction or not amount:
        raise ReconciliationError('Enter the amount and whether the money came in or went out.')
    into, out = direction == 'in', direction == 'out'
    # Keep the line in step with what was entered, so the balance check uses the corrected amount.
    line.deposit, line.withdrawal = (amount, ZERO) if into else (ZERO, amount)

    txn_type = edits.get('transaction_type') or suggestion.get('type') or ('Income' if into else 'Expense')
    if txn_type not in ('Income', 'Expense', 'Transfer'):
        raise ReconciliationError('Transaction type must be Income, Expense or Transfer.')
    if txn_type == 'Income' and not into or txn_type == 'Expense' and not out:
        raise ReconciliationError(f'{txn_type} does not fit a line with money {"out" if out else "in"}.')

    chosen_category = (edits.get('category') or '').strip()
    if txn_type != 'Transfer' and 'category' in flagged and not chosen_category:
        raise ReconciliationError('Choose a category for this entry.')
    category = chosen_category or (suggestion.get('category') or '').strip() or DEFAULT_CATEGORY
    if txn_type != 'Transfer':
        categories = system_categories()
        if categories[txn_type]:
            matched_name = _system_spelling(category, txn_type, categories)
            if not matched_name:
                raise ReconciliationError(f'"{category}" is not one of the {txn_type.lower()} categories. '
                                          'Choose one from the list, or add it on the Transactions page first.')
            category = matched_name

    school = None
    if txn_type == 'Income':
        if 'school_id' in edits:
            school_id = edits.get('school_id')
        elif suggestion.get('school_id'):
            school_id = suggestion['school_id']
        else:
            raise ReconciliationError('Choose the school this money came from, or "No school".')
        if school_id not in (None, '', 'none'):
            from students.models import School
            try:
                school = School.objects.get(pk=int(school_id))
            except (School.DoesNotExist, ValueError, TypeError):
                raise ReconciliationError('That school was not found.')
    notes = (edits.get('notes') if edits.get('notes') is not None else line.description) or ''
    txn_date = _parse_edit_date(edits['date']) if edits.get('date') else line.date
    if not txn_date:
        raise ReconciliationError('Enter the date of this entry.')

    fields = dict(date=txn_date, transaction_type=txn_type, amount=amount, category=category, notes=notes,
                  school=school)
    if txn_type in ('Income', 'Expense'):
        fields['to_account' if into else 'from_account'] = session.account
        # Loans (as on the Transactions page): Loan Received comes FROM the lender's account,
        # Loan Paid goes TO it (optional).
        if category in LOAN_CATEGORIES:
            lender_id = edits.get('counter_account_id')
            if lender_id in (None, '') and category == 'Loan Received':
                raise ReconciliationError('Choose who the loan was received from.')
            if lender_id not in (None, ''):
                try:
                    lender = Account.objects.get(pk=lender_id)
                except (Account.DoesNotExist, ValueError, TypeError):
                    raise ReconciliationError('The lender account was not found.')
                if lender.pk == session.account_id:
                    raise ReconciliationError('The lender must be a different account.')
                fields['from_account' if into else 'to_account'] = lender
    else:
        counter_id = edits.get('counter_account_id') or suggestion.get('counter_account_id')
        if not counter_id:
            raise ReconciliationError('Choose the other account for this transfer.')
        if int(counter_id) == session.account_id:
            raise ReconciliationError('A transfer needs a different account on the other side.')
        try:
            counter = Account.objects.get(pk=counter_id)
        except Account.DoesNotExist:
            raise ReconciliationError('The other account for this transfer was not found.')
        fields['category'] = 'Transfer'
        if into:
            fields['from_account'], fields['to_account'] = counter, session.account
        else:
            fields['from_account'], fields['to_account'] = session.account, counter

    from .learned import remember
    created = Transaction.objects.create(**fields)  # save() moves the balance
    line.transaction = created
    line.status = 'approved'
    line.date = txn_date
    line.save(update_fields=['transaction', 'status', 'deposit', 'withdrawal', 'date'])
    if txn_type != 'Transfer':
        learn_category(session, line, 'in' if into else 'out', category, school,
                       fields.get('from_account' if into else 'to_account'))
    else:
        learn_transfer(session, line, 'in' if into else 'out', fields['to_account'] if out else fields['from_account'])
    remember(session, line, 'in' if into else 'out', created)
    return line


def _line_direction(line: ReconciliationLine) -> Optional[str]:
    if line.deposit > 0 and line.withdrawal == 0:
        return 'in'
    if line.withdrawal > 0 and line.deposit == 0:
        return 'out'
    return None


def learn_category(session: ReconciliationSession, approved: ReconciliationLine, direction: str,
                   category: str, school=None, lender: Optional[Account] = None) -> int:
    """
    Suggest ``category`` for pending lines that look like the one just approved, so
    the user picks a category once per kind of entry, not once per row. A suggestion
    from the books' own history is kept; a learned one is replaced only by a closer
    match. The line stays flagged, so the user still confirms it. Returns lines updated.
    """
    if not category or category == DEFAULT_CATEGORY:
        return 0
    updated = []
    for other in session.lines.filter(status='pending').exclude(pk=approved.pk):
        suggestion = dict(other.suggestion or {})
        if suggestion.get('type') == 'Transfer' or _line_direction(other) != direction:
            continue
        if suggestion.get('category') and not suggestion.get('category_learned'):
            continue
        score = _similarity(approved.description, other.description)
        if score < CATEGORY_MIN_SIMILARITY or score <= suggestion.get('category_score', 0):
            continue
        suggestion.update(category=category, category_learned=True, category_score=round(score, 3))
        reason = (f'Suggested from a similar row you approved ("{approved.description[:60]}"). '
                  'Check it fits this entry.')
        learned = ['category']
        if direction == 'in' and school is not None and not suggestion.get('school_id'):
            suggestion.update(school_id=school.id, school_name=school.name)
            learned.append('school')
        if category in LOAN_CATEGORIES and lender is not None and not suggestion.get('counter_account_id'):
            suggestion.update(counter_account_id=lender.id, counter_account_name=lender.account_name)
        review = [f for f in suggestion.get('review') or [] if f.get('field') not in learned]
        suggestion['review'] = review + [{'field': f, 'reason': reason} for f in learned]
        other.suggestion = suggestion
        updated.append(other)
    ReconciliationLine.objects.bulk_update(updated, ['suggestion'])
    return len(updated)


def learn_transfer(session: ReconciliationSession, approved: ReconciliationLine, direction: str,
                   counter: Account) -> int:
    """
    After a row is entered as a transfer, suggest the same transfer (same other
    account) for pending rows that look like it, e.g. repeated "IBFT to Cash" rows.
    The user still confirms each one. Returns the number of lines updated.
    """
    named = (approved.suggestion or {}).get('file_account_name')
    updated = []
    for other in session.lines.filter(status='pending').exclude(pk=approved.pk):
        suggestion = dict(other.suggestion or {})
        if _line_direction(other) != direction and not (named and suggestion.get('file_account_name') == named):
            continue
        if suggestion.get('type') == 'Transfer' and suggestion.get('counter_account_id'):
            continue
        same_file_account = bool(named) and suggestion.get('file_account_name') == named
        if not same_file_account and _similarity(approved.description, other.description) < CATEGORY_MIN_SIMILARITY:
            continue
        suggestion.update(type='Transfer', counter_account_id=counter.id, counter_account_name=counter.account_name)
        review = [f for f in suggestion.get('review') or [] if f.get('field') not in ('category', 'school', 'counter_account')]
        if same_file_account:
            # The file names the other account; the user mapped that name once, so no need to ask again.
            suggestion['review'] = review
        else:
            suggestion['review'] = review + [{'field': 'counter_account', 'reason': (
                f'Suggested as a transfer from a similar row you approved ("{approved.description[:60]}"). '
                'Check it fits this entry.')}]
        other.suggestion = suggestion
        updated.append(other)
    ReconciliationLine.objects.bulk_update(updated, ['suggestion'])
    return len(updated)


@db_transaction.atomic
def skip_line(session: ReconciliationSession, line_id: int) -> ReconciliationLine:
    _require_open(session)
    line = _line_for_update(session, line_id)
    if line.status == 'approved':
        raise ReconciliationError('This line was already approved and entered.')
    if line.bucket not in REVIEWABLE:
        raise ReconciliationError('This line cannot be skipped.')
    line.status = 'skipped'
    line.save(update_fields=['status'])
    return line


@db_transaction.atomic
def link_line(session: ReconciliationSession, line_id: int) -> ReconciliationLine:
    """The user says this row is the entry suggested as its possible match. Nothing changes in the books."""
    _require_open(session)
    line = _line_for_update(session, line_id)
    near = (line.suggestion or {}).get('possible_match') or {}
    if line.status not in ('pending', 'skipped') or near.get('reason') != 'date':
        raise ReconciliationError('This line has no entry to match it with.')
    txn = Transaction.objects.filter(pk=near.get('transaction_id')).first()
    direction = _line_direction(line)
    amount = line.deposit if direction == 'in' else line.withdrawal
    side = txn and (txn.to_account_id if direction == 'in' else txn.from_account_id)
    if not txn or side != session.account_id or txn.amount != amount:
        raise ReconciliationError('That entry was changed or deleted since the statement was read.')
    if session.lines.filter(transaction=txn).exists():
        raise ReconciliationError('That entry is already matched with another row.')
    line.transaction, line.status, line.bucket = txn, 'matched', 'matched'
    line.save(update_fields=['transaction', 'status', 'bucket'])
    return line


@db_transaction.atomic
def reopen_line(session: ReconciliationSession, line_id: int) -> ReconciliationLine:
    """Put a skipped line back to pending (an approved line is never undone here)."""
    _require_open(session)
    line = _line_for_update(session, line_id)
    if line.status != 'skipped' or line.bucket not in REVIEWABLE:
        raise ReconciliationError('Only a skipped line can be reopened.')
    line.status = 'pending'
    line.save(update_fields=['status'])
    return line


@db_transaction.atomic
def skip_earlier(session: ReconciliationSession) -> int:
    """Skip every pending row dated before the sync point (the 'earlier' bucket). Returns how many."""
    _require_open(session)
    return session.lines.filter(status='pending', bucket='earlier').update(status='skipped')


SIMILAR_BULK = 0.8
# Rows with these open questions are never approved in bulk; the user looks at each one.
BULK_BLOCKERS = {'amount', 'date', 'duplicate', 'match', 'type'}


def approve_similar(session: ReconciliationSession, approved_id: int, edits: Dict[str, Any]) -> int:
    """
    After a row is approved, approve the pending rows that look like it (same money
    direction, very similar description) with the same type, category, school and other
    account. Each keeps its own date, amount and description. Returns how many.
    """
    approved = session.lines.get(pk=approved_id)
    if approved.status != 'approved':
        return 0
    direction = _line_direction(approved)
    keep = {k: edits[k] for k in ('transaction_type', 'category', 'school_id', 'counter_account_id') if k in edits}
    count = 0
    for other in session.lines.filter(status='pending', bucket__in=('new', 'earlier')).exclude(pk=approved.pk):
        flags = {f.get('field') for f in (other.suggestion or {}).get('review') or []}
        if flags & BULK_BLOCKERS or _line_direction(other) != direction:
            continue
        if _similarity(approved.description, other.description) < SIMILAR_BULK:
            continue
        try:
            approve_line(session, other.pk, {**keep, 'notes': other.description})
            count += 1
        except ReconciliationError:
            continue   # e.g. a category that does not fit: leave it for the user
    return count


def _require_open(session: ReconciliationSession) -> None:
    if session.status != 'open':
        raise ReconciliationError('This reconciliation is already completed.')


# ---------------------------------------------------------------------------
# Balance check and adjustment
# ---------------------------------------------------------------------------

def system_balance_as_of(account: Account, as_of) -> Decimal:
    """
    The account's balance at the end of ``as_of``: today's balance with later
    entries taken back out, so entries made after the statement date don't show as a gap.
    """
    account.refresh_from_db(fields=['current_balance'])
    balance = account.current_balance
    if not as_of:
        return balance
    from .full_reconciliation import entry_effect
    later = Transaction.objects.filter(Q(from_account=account) | Q(to_account=account), date__gt=as_of)
    return balance - sum((entry_effect(t, account.id) for t in later), ZERO)


def _rows(lines) -> List[Dict[str, Any]]:
    return [{'date': l.date, 'description': l.description, 'deposit': l.deposit, 'withdrawal': l.withdrawal}
            for l in lines]


def balance_status(session: ReconciliationSession) -> Dict[str, Any]:
    """Compare the statement's closing balance with the system (approved entries are already in it)."""
    lines = list(session.lines.all())
    skipped = [l for l in lines if l.status == 'skipped' and l.bucket in REVIEWABLE]
    earlier_open = [l for l in lines if l.bucket == 'earlier' and l.status != 'approved']
    system_balance = system_balance_as_of(session.account, session.period_to)
    result = check_balance(system_balance, session.statement_closing, [], _rows(skipped), _rows(earlier_open))
    pending = sum(1 for l in lines if l.status == 'pending')
    return {
        'system_balance': system_balance,
        'statement_closing': session.statement_closing,
        'difference': result['difference'],
        'matches': result['matches'],
        'explanations': result['explanations'],
        'pending_lines': pending,
        'needs_adjustment': result['matches'] is False and pending == 0,
    }


@db_transaction.atomic
def create_adjustment(session: ReconciliationSession, expected_difference: Decimal, day=None,
                      reason: str = '') -> Transaction:
    """
    Last resort when the balance still differs after every line is decided.
    ``expected_difference`` must equal the current difference, so a stale
    confirmation (the numbers moved since the user looked) is refused.
    Reports leave this category out: it corrects the balance, it is not income or expense.
    """
    _require_open(session)
    day = _parse_edit_date(day) if day else session.period_to
    if day and session.period_to and not (session.period_from or day) <= day <= session.period_to:
        raise ReconciliationError('Use a date inside the statement period, or the balance will not match.')
    if session.adjustment_transaction_id:
        raise ReconciliationError('An adjustment was already made for this reconciliation.')
    status = balance_status(session)
    if status['pending_lines']:
        raise ReconciliationError('Review every line before adjusting the balance.')
    difference = status['difference']
    if difference is None:
        raise ReconciliationError('The statement has no closing balance to adjust to.')
    if abs(difference) <= TOLERANCE:
        raise ReconciliationError('The balances already match; no adjustment is needed.')
    if abs(difference - expected_difference) > TOLERANCE:
        raise ReconciliationError('The difference changed since you confirmed. Please review it again.')

    note = (f'RECONCILIATION ADJUSTMENT: balance corrected by {difference:,.2f} to match the statement '
            f'closing balance (session #{session.pk}).')
    if reason.strip():
        note = f'{reason.strip()[:300]} ({note})'
    if difference > 0:
        txn = Transaction.objects.create(date=day, transaction_type='Income', amount=difference,
                                         category=ADJUSTMENT_CATEGORY, to_account=session.account, notes=note)
    else:
        txn = Transaction.objects.create(date=day, transaction_type='Expense', amount=-difference,
                                         category=ADJUSTMENT_CATEGORY, from_account=session.account, notes=note)
    session.adjustment_transaction = txn
    session.save(update_fields=['adjustment_transaction', 'updated_at'])
    return txn


def complete_session(session: ReconciliationSession) -> ReconciliationSession:
    _require_open(session)
    if session.lines.filter(status='pending').exists():
        raise ReconciliationError('Some lines are still waiting for review.')
    difference = balance_status(session)['difference']
    if difference and abs(difference) > TOLERANCE:
        session.parse_notes = [*(session.parse_notes or []), f'Finished with a difference of PKR {difference:,.2f}.']
    session.status = 'completed'
    session.save(update_fields=['status', 'parse_notes', 'updated_at'])
    return session


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------

def _num(value) -> Optional[float]:
    return None if value is None else float(value)


def serialize_line(line: ReconciliationLine) -> Dict[str, Any]:
    return {
        'id': line.id, 'index': line.index,
        'date': line.date.isoformat() if line.date else None,
        'description': line.description,
        'deposit': _num(line.deposit), 'withdrawal': _num(line.withdrawal), 'balance': _num(line.balance),
        'balance_ok': line.balance_ok, 'bucket': line.bucket, 'status': line.status,
        'suggestion': line.suggestion or {}, 'transaction_id': line.transaction_id,
    }


def serialize_session(session: ReconciliationSession) -> Dict[str, Any]:
    lines = list(session.lines.all())
    status = balance_status(session)
    counts = {
        'matched': sum(1 for l in lines if l.bucket == 'matched'),
        'pending': sum(1 for l in lines if l.status == 'pending'),
        'approved': sum(1 for l in lines if l.status == 'approved'),
        'skipped': sum(1 for l in lines if l.status == 'skipped' and l.bucket in REVIEWABLE),
        'unreadable': sum(1 for l in lines if l.bucket == 'unreadable'),
    }
    return {
        'id': session.id,
        'status': session.status,
        'account': {'id': session.account_id, 'name': session.account.account_name,
                    'current_balance': _num(session.account.current_balance)},
        'file_name': session.file_name,
        'period': {'from': session.period_from.isoformat() if session.period_from else None,
                   'to': session.period_to.isoformat() if session.period_to else None},
        'statement_opening': _num(session.statement_opening),
        'statement_closing': _num(session.statement_closing),
        'anchor_index': session.anchor_index, 'anchor_note': session.anchor_note,
        'parse_notes': session.parse_notes, 'parse_mismatches': session.parse_mismatches,
        'counts': counts,
        'balance': {
            'system_balance': _num(status['system_balance']), 'statement_closing': _num(status['statement_closing']),
            'difference': _num(status['difference']), 'matches': status['matches'],
            'explanations': status['explanations'], 'needs_adjustment': status['needs_adjustment'],
        },
        'adjustment_transaction_id': session.adjustment_transaction_id,
        'lines': [serialize_line(l) for l in lines],
    }

