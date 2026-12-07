"""
Full (two-way) reconciliation report. Read-only.

The guided flow asks "is each statement row in the books?". This also asks "is each
entry in the books on the statement?" and breaks the balance difference into parts
that always add up to it.
"""

from collections import Counter
from decimal import Decimal
from typing import Any, Dict

from django.db.models import Q

from finance.models import Transaction

from .models import ReconciliationSession
from .statement_matcher import match_rows

ZERO = Decimal('0')


def entry_effect(txn: Transaction, account_id: int) -> Decimal:
    """What an entry really does to the account's stored balance (same rule as the ledger)."""
    from finance.views import _ledger_delta
    return _ledger_delta(txn, {account_id})


def _entry(txn: Transaction, effect: Decimal) -> Dict[str, Any]:
    """An entry in the shape the ledger's edit form takes."""
    return {
        'id': txn.id,
        'date': txn.date.isoformat() if txn.date else None,
        'type': txn.transaction_type,
        'category': txn.category,
        'notes': txn.notes or '',
        'amount': float(txn.amount),
        'effect': float(effect),
        'from_account_id': txn.from_account_id,
        'to_account_id': txn.to_account_id,
        'from_account': txn.from_account.account_name if txn.from_account else None,
        'to_account': txn.to_account.account_name if txn.to_account else None,
        'school_id': txn.school_id,
    }


def full_report(session: ReconciliationSession) -> Dict[str, Any]:
    account = session.account
    account.refresh_from_db(fields=['current_balance'])
    txns = list(Transaction.objects.filter(Q(from_account=account) | Q(to_account=account))
                .select_related('from_account', 'to_account').order_by('date', 'id'))
    effect = {t.id: entry_effect(t, account.id) for t in txns}
    by_id = {t.id: t for t in txns}
    lines = list(session.lines.all())

    # 1. Pair rows with entries: rows approved here keep their own entry, the rest are matched afresh.
    pairs = {l.id: l.transaction_id for l in lines if l.transaction_id in by_id}
    taken = set(pairs.values())
    open_lines = [l for l in lines if l.id not in pairs]
    open_txns = [t for t in txns if t.id not in taken]
    found = match_rows(
        [{'date': l.date, 'description': l.description, 'deposit': l.deposit, 'withdrawal': l.withdrawal}
         for l in open_lines],
        [{'date': t.date, 'amount': t.amount, 'notes': t.notes,
          'direction': 'in' if t.to_account_id == account.id else 'out'} for t in open_txns])
    pairs.update({open_lines[si].id: open_txns[yi].id for si, yi in found.items()})
    taken = set(pairs.values())

    start, end = session.period_from, session.period_to

    def counted(t):
        """Is the entry part of the books' balance at the statement's end?"""
        return not (end and t.date and t.date > end)

    # 2. Sort what is left over.
    missing, differing = [], []
    missing_net = differing_net = statement_net = ZERO
    for l in lines:
        net = l.deposit - l.withdrawal
        statement_net += net
        if l.id not in pairs:
            missing.append(l)
            missing_net += net
            continue
        t = by_id[pairs[l.id]]
        in_books = effect[t.id] if counted(t) else ZERO
        if in_books != net:
            differing_net += net - in_books
            differing.append({'line_id': l.id, 'statement': float(net), 'entry': _entry(t, in_books)})

    same = Counter((t.date, t.amount, t.to_account_id == account.id) for t in txns)
    extra, before_count = [], 0
    extra_net = before_net = ZERO
    for t in txns:
        if t.id in taken or not counted(t):
            continue
        if t.date and start and t.date < start:
            before_count += 1
            before_net += effect[t.id]
            continue
        extra_net += effect[t.id]
        extra.append({**_entry(t, effect[t.id]),
                      'likely_duplicate': same[(t.date, t.amount, t.to_account_id == account.id)] > 1})

    # 3. Where the difference comes from. Each part is how far it puts the statement above the books.
    stored_error = account.current_balance - sum(effect.values(), ZERO)
    books = account.current_balance - sum((effect[t.id] for t in txns if not counted(t)), ZERO)
    opening = session.statement_opening or ZERO
    gap = None
    if session.statement_closing is not None:
        gap = {
            'difference': session.statement_closing - books,
            'missing': missing_net,
            'extra': -extra_net,
            'differing': differing_net,
            'before': opening - before_net,
            'stored_balance': -stored_error,
            'unexplained': session.statement_closing - opening - statement_net,
        }
        gap = {k: float(v) for k, v in gap.items()}

    return {
        'matched': len(pairs),
        'rows': len(lines),
        'period': {'from': start.isoformat() if start else None, 'to': end.isoformat() if end else None},
        'missing': [{
            'id': l.id, 'date': l.date.isoformat() if l.date else None, 'description': l.description,
            'deposit': float(l.deposit), 'withdrawal': float(l.withdrawal), 'status': l.status,
        } for l in missing],
        'extra': extra,
        'differing': differing,
        'before_count': before_count,
        'books_balance': float(books),
        'statement_closing': None if session.statement_closing is None else float(session.statement_closing),
        'gap': gap,
    }
