"""
Duplicate finder for the full reconciliation, and the merge the user confirms.

A duplicate is one payment entered twice: an entry that is NOT on the statement and an
entry that IS, with the same amount and effect, at most one calendar month apart. Two
entries that are both on the statement are never a pair, so equal monthly salaries are
left alone. Nothing is merged until the user confirms it.
"""

import re
from collections import Counter
from typing import Any, Dict, List, Optional

from django.db import transaction as db_transaction

from finance.models import Account, Transaction

from .models import AIAuditLog, ReconciliationLine, ReconciliationSession
from .statement_matcher import DATE_WINDOW_DAYS, _similarity, _words, neighbouring_months

CLOSE_DAYS = 30          # pairs this close rank higher
LIKELY_SCORE = 4
LARGE_AMOUNT = 100000


def memory_key(ids) -> str:
    return '-'.join(str(i) for i in sorted(ids))


def entry_links(by_id):
    """({entry id: sessions whose rows point at it}, entries a reconciliation created)."""
    links: Dict[int, set] = {}
    added = set()
    for txn_id, session_id, status in ReconciliationLine.objects.filter(
            transaction_id__in=list(by_id)).values_list('transaction_id', 'session_id', 'status'):
        links.setdefault(txn_id, set()).add(session_id)
        if status == 'approved':
            added.add(txn_id)
    return links, added


def account_changes(txn: Transaction) -> Dict[int, Any]:
    """What the entry does to each account's balance: {account id: amount}."""
    from finance.views import _ledger_delta
    ids = {i for i in (txn.from_account_id, txn.to_account_id) if i}
    return {i: d for i, d in ((i, _ledger_delta(txn, {i})) for i in ids) if d}


def merge_notes(a: Optional[str], b: Optional[str]) -> str:
    """Both descriptions as one, without repeating what they share."""
    a, b = (' '.join((t or '').split()) for t in (a, b))
    if not a or not b:
        return a or b
    short, long = sorted((a, b), key=len)
    if f' {_words(short)} ' in f' {_words(long)} ' or _similarity(a, b) >= 0.9:
        return long
    return f'{a} / {b}'


def _tokens(text: Optional[str]) -> set:
    return {w for w in re.split(r'\s+', _words(text)) if len(w) >= 4 and not w.isdigit()}


def _detail(txn: Transaction, added_here: bool):
    """Sort key: how much the entry records. The fuller one is suggested as the one to keep."""
    return (bool(txn.from_account_id and txn.to_account_id), bool(txn.school_id), not added_here, len(txn.notes or ''))


def merge_categories(keep: Transaction, remove: Transaction) -> List[str]:
    """Categories the merged entry may take: those that leave the kept entry's balances as they are."""
    options = [keep.category]
    if remove.category != keep.category and remove.transaction_type == keep.transaction_type:
        trial = Transaction(transaction_type=keep.transaction_type, category=remove.category, amount=keep.amount,
                            from_account_id=keep.from_account_id, to_account_id=keep.to_account_id)
        if account_changes(trial) == account_changes(keep):
            options.append(remove.category)
    return options


def find_duplicates(txns, effect, lines, pairs, extra_ids, rejected=frozenset()) -> List[Dict[str, Any]]:
    """
    Likely pairs, best first; each entry appears at most once.
    ``pairs`` is {line id: entry id}; ``extra_ids`` are the entries not on the statement.
    Returns [{extra, matched, line, days, likely, reasons}].
    """
    by_id = {t.id: t for t in txns}
    links, agent_added = entry_links(by_id)

    # A shared word means something only if few entries use it ("salary" does not).
    tokens = {t.id: _tokens(t.notes) for t in txns}
    usage = Counter(w for words in tokens.values() for w in words)
    rare = max(5, len(txns) // 50)

    on_statement: Dict[Any, list] = {}
    for line in lines:
        t = by_id.get(pairs.get(line.id))
        if t is not None and line.date:
            on_statement.setdefault(effect[t.id], []).append((line, t))

    found = []
    for extra_id in extra_ids:
        e = by_id[extra_id]
        if not e.date or not effect[e.id]:
            continue
        for line, m in on_statement.get(effect[e.id], []):
            if memory_key((e.id, m.id)) in rejected:
                continue
            if m.id == e.id or m.amount != e.amount or not neighbouring_months(e.date, line.date):
                continue
            if e.school_id and m.school_id and e.school_id != m.school_id:
                continue
            if links.get(e.id, set()) & links.get(m.id, set()):
                continue   # one file listed both, so they are two payments
            days = abs((e.date - line.date).days)
            added = m.id in agent_added
            shared = {w for w in tokens[e.id] & (tokens[m.id] | _tokens(line.description)) if usage[w] <= rare}
            alike = bool(shared) or _similarity(e.notes, m.notes) >= 0.6
            unusual = e.amount % 500 != 0 or e.amount >= LARGE_AMOUNT
            if not (added or alike or unusual):
                continue   # a round amount alone proves nothing
            score = 2 * added + 2 * alike + unusual + (days <= 7) + (days <= CLOSE_DAYS)
            reasons = ['Same amount', 'same date' if days == 0 else f'{days} day{"" if days == 1 else "s"} apart']
            if added:
                reasons.append('one was added by a reconciliation')
            if alike:
                reasons.append('similar description')
            found.append({'extra': e, 'matched': m, 'line': line, 'days': days, 'score': score,
                          'likely': score >= LIKELY_SCORE and (alike or unusual), 'reasons': reasons,
                          'added': {i for i in (e.id, m.id) if i in agent_added}})

    found.sort(key=lambda d: (not d['likely'], -d['score'], d['days'], d['extra'].id, d['matched'].id))
    used, result = set(), []
    for d in found:
        if d['extra'].id in used or d['matched'].id in used:
            continue
        used.update((d['extra'].id, d['matched'].id))
        result.append(d)
    return result


def serialize_duplicate(dup: Dict[str, Any], names: Dict[int, str], entry) -> Dict[str, Any]:
    e, m, line = dup['extra'], dup['matched'], dup['line']

    def side(txn, other):
        return {**entry(txn), 'on_statement': txn is m, 'categories': merge_categories(txn, other),
                'changes': [{'account': names.get(i, '?'), 'amount': float(d)}
                            for i, d in sorted(account_changes(txn).items())]}
    keep = max((m, e), key=lambda t: _detail(t, t.id in dup['added']))
    return {
        'entries': [side(e, m), side(m, e)],
        'keep_id': keep.id,
        'date': line.date.isoformat(),
        'statement_description': line.description,
        'notes': merge_notes(keep.notes, (m if keep is e else e).notes),
        'days': dup['days'], 'likely': dup['likely'], 'reasons': dup['reasons'],
    }


def _snapshot(txn: Transaction) -> Dict[str, Any]:
    return {'id': txn.id, 'date': txn.date.isoformat() if txn.date else None, 'type': txn.transaction_type,
            'amount': str(txn.amount), 'category': txn.category, 'from_account': txn.from_account_id,
            'to_account': txn.to_account_id, 'school': txn.school_id, 'notes': txn.notes}


@db_transaction.atomic
def merge_duplicate(session: ReconciliationSession, user, keep_id: int, remove_id: int,
                    edits: Dict[str, Any]) -> Transaction:
    """
    Keep one entry, delete the other. The kept one takes the statement's date (or ``edits['date']``),
    the chosen category and description, and the other's school if it had none.
    Refused unless the two are still a suggested pair, so a stale screen cannot delete the wrong entry.
    """
    from .full_reconciliation import compare
    from .reconciliation import ReconciliationError, _parse_edit_date, _require_open

    # Lock the account first: two merges on it cannot run at the same time.
    Account.objects.select_for_update().get(pk=session.account_id)
    session = ReconciliationSession.objects.select_for_update().get(pk=session.pk)
    _require_open(session)
    list(Transaction.objects.select_for_update().filter(pk__in=[keep_id, remove_id]).order_by('pk'))

    c = compare(session)
    dup = next((d for d in c['duplicates'] if {d['extra'].id, d['matched'].id} == {keep_id, remove_id}), None)
    if dup is None:
        raise ReconciliationError('These entries changed and no longer look like a duplicate. Reload and check again.')
    keep, remove = Transaction.objects.get(pk=keep_id), Transaction.objects.get(pk=remove_id)
    before = {'kept': _snapshot(keep), 'removed': _snapshot(remove)}

    day = _parse_edit_date(edits['date']) if edits.get('date') else dup['line'].date
    if abs((day - dup['line'].date).days) > DATE_WINDOW_DAYS:
        raise ReconciliationError(f'Use a date within {DATE_WINDOW_DAYS} days of the statement '
                                  f'({dup["line"].date.isoformat()}), or the entry will not match it.')
    category = edits.get('category') or keep.category
    if category not in merge_categories(keep, remove):
        raise ReconciliationError('Choose the category of one of the two entries.')
    notes = edits.get('notes')
    keep.notes = merge_notes(keep.notes, remove.notes) if notes is None else str(notes).strip()
    keep.date, keep.category = day, category
    if not keep.school_id:
        keep.school_id = remove.school_id
    keep.save()
    # Statement rows that created the removed entry now point at the kept one; pin this row to it too.
    ReconciliationLine.objects.filter(transaction_id=remove.id).update(transaction_id=keep.id)
    ReconciliationLine.objects.filter(pk=dup['line'].pk).update(transaction_id=keep.id)
    remove.delete()
    AIAuditLog.objects.create(
        user=user, agent='reconcile', user_message='Merged a duplicate entry', action_name='merge_duplicate',
        action_params={'session': session.pk, **before}, execution_result={'kept': _snapshot(keep)}, status='success')
    return keep
