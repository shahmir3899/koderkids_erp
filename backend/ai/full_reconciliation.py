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

from finance.models import ADJUSTMENT_CATEGORIES, Transaction

from .duplicates import find_duplicates, serialize_duplicate
from .models import ReconciliationMemory, ReconciliationSession
from .splits import find_groups, find_splits, serialize_split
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


def compare(session: ReconciliationSession) -> Dict[str, Any]:
    """Pair the statement with the books, and find likely duplicates among what is left over."""
    account = session.account
    account.refresh_from_db(fields=['current_balance'])
    txns = list(Transaction.objects.filter(Q(from_account=account) | Q(to_account=account))
                .select_related('from_account', 'to_account').order_by('date', 'id'))
    effect = {t.id: entry_effect(t, account.id) for t in txns}
    by_id = {t.id: t for t in txns}
    lines = list(session.lines.all())

    memory = list(ReconciliationMemory.objects.filter(account=account))
    # 0. Several entries the user said are together several rows.
    grouped_lines, grouped_txns = find_groups(
        [m for m in memory if m.kind == 'group'], {t.id: effect[t.id] for t in txns if _counted(session, t)},
        [(l.id, l.date, l.deposit - l.withdrawal) for l in lines if l.transaction_id is None])

    # 1. Pair rows with entries: rows approved here keep their own entry, the rest are matched afresh.
    pairs = {l.id: l.transaction_id for l in lines if l.transaction_id in by_id and l.transaction_id not in grouped_txns}
    taken = set(pairs.values()) | grouped_txns
    open_lines = [l for l in lines if l.id not in pairs and l.id not in grouped_lines]
    # A balance adjustment is never a payment on a statement.
    open_txns = [t for t in txns if t.id not in taken and t.category not in ADJUSTMENT_CATEGORIES]
    found = match_rows(
        [{'date': l.date, 'description': l.description, 'deposit': l.deposit, 'withdrawal': l.withdrawal}
         for l in open_lines],
        [{'date': t.date, 'amount': t.amount, 'notes': t.notes,
          'direction': 'in' if t.to_account_id == account.id else 'out'} for t in open_txns])
    pairs.update({open_lines[si].id: open_txns[yi].id for si, yi in found.items()})
    taken = set(pairs.values()) | grouped_txns

    extra_ids = [t.id for t in txns if t.id not in taken and _counted(session, t)
                 and t.category not in ADJUSTMENT_CATEGORIES
                 and not (t.date and session.period_from and t.date < session.period_from)]
    # What the user decided before: entries to keep, and entries that are separate payments.
    kept, rejected = {}, set()
    for m in memory:
        if m.kind == 'keep':
            kept[int(m.key)] = m.data.get('reason', '')
        elif m.kind == 'not_duplicate':
            rejected.add(m.key)
    # An entry dated just outside the file can still be a second copy of a row in it.
    near_ids = [t.id for t in txns if t.id not in taken and t.id not in kept
                and t.category not in ADJUSTMENT_CATEGORIES]
    duplicates = find_duplicates(txns, effect, lines, pairs, near_ids, rejected)
    busy = {t.id for d in duplicates if d['likely'] for t in (d['extra'], d['matched'])}
    splits = find_splits(txns, effect, [l for l in lines if l.id not in grouped_lines], pairs, near_ids, busy, rejected)
    # A split that adds up explains more than a possible duplicate.
    in_split = {t.id for s in splits for t in s['extras'] + [t for _l, t in s['rows'] if t]}
    duplicates = [d for d in duplicates if not {d['extra'].id, d['matched'].id} & in_split]
    return {'account': account, 'txns': txns, 'effect': effect, 'by_id': by_id, 'lines': lines, 'pairs': pairs,
            'taken': taken, 'extra_ids': extra_ids,
            'duplicates': duplicates, 'splits': splits, 'kept': kept, 'grouped_lines': grouped_lines}


def _counted(session: ReconciliationSession, txn: Transaction) -> bool:
    """Is the entry part of the books' balance at the statement's end?"""
    return not (session.period_to and txn.date and txn.date > session.period_to)


def full_report(session: ReconciliationSession) -> Dict[str, Any]:
    from .bulk import ready_to_add
    from .undo import history

    c = compare(session)
    account, txns, effect, by_id = c['account'], c['txns'], c['effect'], c['by_id']
    lines, pairs, taken, extra_ids = c['lines'], c['pairs'], c['taken'], set(c['extra_ids'])
    start, end = session.period_from, session.period_to

    def counted(t):
        return _counted(session, t)

    # 2. Sort what is left over.
    missing, differing = [], []
    missing_net = differing_net = statement_net = ZERO
    for l in lines:
        net = l.deposit - l.withdrawal
        statement_net += net
        if l.id in c['grouped_lines']:
            continue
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
    extra, adjustments, before_count = [], [], 0
    extra_net = kept_net = before_net = adjust_net = ZERO
    for t in txns:
        if t.id in taken or not counted(t):
            continue
        if t.category in ADJUSTMENT_CATEGORIES and not (t.date and start and t.date < start):
            adjust_net += effect[t.id]
            adjustments.append(_entry(t, effect[t.id]))
            continue
        if t.id not in extra_ids:   # dated before the file starts
            before_count += 1
            before_net += effect[t.id]
            continue
        if t.id in c['kept']:
            kept_net += effect[t.id]
        else:
            extra_net += effect[t.id]
        extra.append({**_entry(t, effect[t.id]), 'kept': t.id in c['kept'], 'reason': c['kept'].get(t.id, ''),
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
            'kept': -kept_net,
            'adjustments': -adjust_net,
            'differing': differing_net,
            'before': opening - before_net,
            'stored_balance': -stored_error,
            'unexplained': session.statement_closing - opening - statement_net,
        }
        gap = {k: float(v) for k, v in gap.items()}

    return {
        'matched': len(pairs) + len(c['grouped_lines']),
        'rows': len(lines),
        'period': {'from': start.isoformat() if start else None, 'to': end.isoformat() if end else None},
        'missing': [{
            'id': l.id, 'date': l.date.isoformat() if l.date else None, 'description': l.description,
            'deposit': float(l.deposit), 'withdrawal': float(l.withdrawal), 'status': l.status,
            'ready': ready_to_add(l), 'type': (l.suggestion or {}).get('type'),
            'category': (l.suggestion or {}).get('category'),
        } for l in missing],
        'extra': extra,
        'differing': differing,
        'duplicates': [serialize_duplicate(d, {a.id: a.account_name for t in (d['extra'], d['matched'])
                                                        for a in (t.from_account, t.to_account) if a},
                                           lambda t: _entry(t, effect[t.id])) for d in c['duplicates']],
        'splits': [serialize_split(s, lambda t: _entry(t, effect[t.id])) for s in c['splits']],
        'before_count': before_count,
        'adjustments': adjustments,
        'pending': sum(1 for l in lines if l.status == 'pending'),
        'status': session.status,
        'has_adjustment': session.adjustment_transaction_id is not None,
        'history': history(account.id),
        'books_balance': float(books),
        'statement_closing': None if session.statement_closing is None else float(session.statement_closing),
        'gap': gap,
    }
