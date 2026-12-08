"""
Bulk actions in the full reconciliation. Each item passes the same checks as when it is done
alone; one that fails is skipped and reported. The whole batch can be undone together.
"""

from typing import Any, Dict, List

from django.db import transaction as db_transaction

from finance.models import Transaction

from .duplicates import memory_key, merge_duplicate
from .full_reconciliation import compare
from .models import ReconciliationMemory, ReconciliationSession
from .splits import merge_split
from .undo import recorded

MAX_ITEMS = 200
LABELS = {
    'merge_duplicates': ('Merged {n} duplicate', 'Merged {n} duplicates'),
    'merge_splits': ('Merged {n} split payment', 'Merged {n} split payments'),
    'add_rows': ('Added {n} statement row', 'Added {n} statement rows'),
    'keep': ('Kept {n} entry', 'Kept {n} entries'),
}


def ready_to_add(line) -> bool:
    """A row with nothing left for the user to check."""
    s = line.suggestion or {}
    return (line.status == 'pending' and line.bucket in ('new', 'earlier') and bool(s.get('type'))
            and not s.get('review') and not s.get('possible_match'))


def run_bulk(session: ReconciliationSession, user, action: str, items: List[Any], reason: str = '') -> Dict[str, Any]:
    """Returns {done, failed: [{item, error}]}."""
    from .reconciliation import ReconciliationError, _require_open, approve_line

    _require_open(session)
    failed: List[Dict[str, Any]] = []
    with recorded(session, user, action) as info:
        # One comparison, made under the account lock, is good for the whole batch:
        # an entry that an earlier item removed makes the later item fail.
        found = compare(session)

        def one(item):
            if action == 'merge_duplicates':
                merge_duplicate(session, user, int(item['keep_id']), int(item['remove_id']), {}, found)
            elif action == 'merge_splits':
                merge_split(session, user, [int(i) for i in item['entry_ids']], item['rows'], item['keep'], found)
            elif action == 'add_rows':
                line = session.lines.filter(pk=int(item)).first()
                if not line or not ready_to_add(line) or line.pk in found['pairs']:
                    raise ReconciliationError('This row needs a look first. Use Review.')
                s = line.suggestion
                approve_line(session, line.pk, {
                    'transaction_type': s['type'], 'category': s.get('category'), 'notes': line.description,
                    'counter_account_id': s.get('counter_account_id')})
            else:
                txn_id = int(item)
                if txn_id not in found['extra_ids']:
                    raise ReconciliationError('This entry is on the statement now.')
                ReconciliationMemory.objects.update_or_create(
                    account=session.account, kind='keep', key=memory_key([txn_id]),
                    defaults={'data': {'reason': reason}, 'user': user})

        for item in items:
            try:
                with db_transaction.atomic():
                    one(item)
            except ReconciliationError as e:
                failed.append({'item': item, 'error': str(e)})
            except (KeyError, TypeError, ValueError, Transaction.DoesNotExist):
                failed.append({'item': item, 'error': 'This item changed. Reload and check again.'})
        done = len(items) - len(failed)
        info['label'] = LABELS[action][done != 1].format(n=done)
    return {'done': done, 'failed': failed}
