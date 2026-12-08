"""
Undo for reconciliation actions (merges, bulk actions, adjustments).

``recorded`` compares the account's entries, statement rows and remembered decisions before
and after an action and saves what changed in the audit log. ``undo`` puts it back, but only
if none of it was changed since.
"""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List

from django.db import transaction as db_transaction
from django.db.models import Q

from finance.models import Account, Transaction

from .models import AIAuditLog, ReconciliationLine, ReconciliationMemory, ReconciliationSession

AGENT = 'reconcile'
HISTORY = 5


def _entries(ids) -> Dict[str, Any]:
    return {str(t.id): {
        'date': t.date.isoformat() if t.date else None, 'transaction_type': t.transaction_type,
        'amount': str(t.amount), 'category': t.category, 'from_account_id': t.from_account_id,
        'to_account_id': t.to_account_id, 'school_id': t.school_id, 'notes': t.notes,
    } for t in Transaction.objects.filter(pk__in=list(ids))}


def _account_entry_ids(account_id: int) -> set:
    return set(Transaction.objects.filter(Q(from_account_id=account_id) | Q(to_account_id=account_id))
               .values_list('id', flat=True))


def _lines(ids) -> Dict[str, Any]:
    return {str(r.id): {
        'transaction_id': r.transaction_id, 'status': r.status, 'bucket': r.bucket,
        'deposit': str(r.deposit), 'withdrawal': str(r.withdrawal),
        'date': r.date.isoformat() if r.date else None, 'description': r.description, 'suggestion': r.suggestion,
    } for r in ReconciliationLine.objects.filter(pk__in=list(ids))}


def _memory(account_id: int) -> Dict[str, Any]:
    return {f'{m.kind}:{m.key}': m.data for m in ReconciliationMemory.objects.filter(account_id=account_id)}


def _changes(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    return {k: [before.get(k), after.get(k)] for k in {*before, *after} if before.get(k) != after.get(k)}


@contextmanager
def recorded(session: ReconciliationSession, user, label: str):
    """
    Run an action so that it can be undone. Locks the account, so actions on it run one at a time.
    Yields a dict whose 'label' the action may rewrite.
    """
    with db_transaction.atomic():
        Account.objects.select_for_update().get(pk=session.account_id)
        ids = _account_entry_ids(session.account_id)
        entries, memory = _entries(ids), _memory(session.account_id)
        line_ids = set(ReconciliationLine.objects.filter(
            Q(session_id=session.pk) | Q(transaction_id__in=list(ids))).values_list('id', flat=True))
        lines = _lines(line_ids)
        info = {'label': label}
        yield info
        # Ids from both sides: an entry may have left the account, or joined it.
        now = _entries(ids | _account_entry_ids(session.account_id))
        changes = {'entries': _changes(entries, now), 'lines': _changes(lines, _lines(line_ids)),
                   'memory': _changes(memory, _memory(session.account_id))}
        if any(changes.values()):
            AIAuditLog.objects.create(
                user=user, agent=AGENT, user_message=info['label'], action_name='undoable', status='success',
                action_params={'session': session.pk, 'account': session.account_id, 'undo': changes})


def history(account_id: int) -> List[Dict[str, Any]]:
    """The account's latest actions that can be undone, newest first."""
    logs = AIAuditLog.objects.filter(agent=AGENT, action_name='undoable', status='success',
                                     action_params__account=account_id).order_by('-id')[:HISTORY]
    return [{'id': log.id, 'label': log.user_message, 'when': log.created_at.isoformat()} for log in logs]


@db_transaction.atomic
def undo(session: ReconciliationSession, user, log_id: int) -> None:
    from .reconciliation import ReconciliationError

    Account.objects.select_for_update().get(pk=session.account_id)
    log = AIAuditLog.objects.select_for_update().filter(
        pk=log_id, agent=AGENT, action_name='undoable', status='success',
        action_params__account=session.account_id).first()
    if not log:
        raise ReconciliationError('That action was already undone.')
    changes = log.action_params['undo']

    stale = ReconciliationError('Something this action touched was changed since, so it cannot be undone. '
                                'Undo newer actions first, or correct the entries by hand.')
    entry_ids = [int(i) for i in changes['entries']]
    list(Transaction.objects.select_for_update().filter(pk__in=entry_ids).order_by('pk').values_list('pk'))
    current = _entries(entry_ids)
    if any(current.get(i) != after for i, (_b, after) in changes['entries'].items()):
        raise stale
    memory = _memory(session.account_id)
    if any(memory.get(k) != after for k, (_b, after) in changes['memory'].items() if not k.startswith('rule:')):
        raise stale
    # A discarded reconciliation has no rows left to put back.
    lines = _lines([int(i) for i in changes['lines']])
    if any(i in lines and lines[i] != after for i, (_b, after) in changes['lines'].items()):
        raise stale

    used = {a for b, _after in changes['entries'].values() if b
            for a in (b['from_account_id'], b['to_account_id']) if a}
    if Account.objects.filter(pk__in=used).count() != len(used):
        raise ReconciliationError('An account these entries used was deleted, so this cannot be undone.')

    # save() and delete() move the account balances, as for any entry.
    for i, (before, _after) in changes['entries'].items():
        if before is None:
            Transaction.objects.get(pk=int(i)).delete()
        else:
            Transaction(pk=int(i), **{**before, 'amount': Decimal(before['amount']),
                                      'date': date.fromisoformat(before['date']) if before['date'] else None}).save()
    for i, (before, _after) in changes['lines'].items():
        if i in lines and before:
            ReconciliationLine.objects.filter(pk=int(i)).update(**{
                **before, 'deposit': Decimal(before['deposit']), 'withdrawal': Decimal(before['withdrawal'])})
    for k, (before, _after) in changes['memory'].items():
        if memory.get(k) != _after:
            continue    # learned again since: the newer choice stays
        kind, key = k.split(':', 1)
        where = {'account_id': session.account_id, 'kind': kind, 'key': key}
        if before is None:
            ReconciliationMemory.objects.filter(**where).delete()
        else:
            ReconciliationMemory.objects.update_or_create(**where, defaults={'data': before, 'user': user})
    log.status = 'cancelled'
    log.save(update_fields=['status'])
