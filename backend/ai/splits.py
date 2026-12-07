"""
Split payments: entries not on the statement that add up to a few statement rows, e.g.
one "tablets" entry the bank shows as three payments. The user chooses which side stays:

* the statement's rows: each row keeps (or gets) its own entry and the others are deleted;
* their own entries: the rows' entries are deleted and the two sides are remembered as a
  group, so the rows count as matched here and in later uploads.
"""

import re
from collections import Counter
from datetime import timedelta
from itertools import combinations
from typing import Any, Dict, List

from django.db import transaction as db_transaction

from finance.models import Account, Transaction

from .duplicates import LARGE_AMOUNT, _snapshot, entry_links, memory_key, merge_categories, merge_notes
from .models import AIAuditLog, ReconciliationLine, ReconciliationMemory, ReconciliationSession
from .statement_matcher import _words

WINDOW_DAYS = 15      # rows this close to the entry
GROUP_DAYS = 7        # entries this close to each other can be one payment
MAX_ROWS = 4
MAX_ENTRIES = 3
NEAR_ROWS = 16        # nearest rows tried per entry
MAX_GROUPS = 400


def _stems(text) -> set:
    return {w.rstrip('s') for w in re.split(r'\s+', _words(text)) if len(w) >= 4 and not w.isdigit()}


def _numbers(text) -> set:
    return {int(n.replace(',', '')) for n in re.findall(r'\d[\d,]*', text or '') if n.replace(',', '').isdigit()}


def _groups(extras: List[Transaction], effect) -> List[tuple]:
    """Each entry alone, then sets of 2-3 close together with money going the same way."""
    groups = [(e,) for e in extras]
    ordered = sorted(extras, key=lambda t: (t.date, t.id))
    for i, first in enumerate(ordered):
        near = [t for t in ordered[i + 1:] if (t.date - first.date).days <= GROUP_DAYS
                and (effect[t.id] > 0) == (effect[first.id] > 0)
                and t.transaction_type == first.transaction_type]
        for size in range(1, MAX_ENTRIES):
            groups.extend((first, *rest) for rest in combinations(near[:8], size))
    return groups[:MAX_GROUPS]


def find_splits(txns, effect, lines, pairs, extra_ids, busy_ids, rejected) -> List[Dict[str, Any]]:
    """
    Best first; an entry or row appears in one suggestion only.
    ``busy_ids``: entries already in a likely duplicate. ``rejected``: keys the user said are separate.
    Returns [{extras, rows: [(line, entry or None)], reasons}].
    """
    by_id = {t.id: t for t in txns}
    extras = [by_id[i] for i in extra_ids if i not in busy_ids and by_id[i].date and effect[i]
              and not (by_id[i].from_account_id and by_id[i].to_account_id)]
    _links, added = entry_links(by_id)
    rows = []
    for line in lines:
        t = by_id.get(pairs.get(line.id))
        net = line.deposit - line.withdrawal
        if not line.date or not net or (t is not None and (t.id in busy_ids or effect[t.id] != net
                                                                or (t.from_account_id and t.to_account_id))):
            continue
        if t is None and line.status not in ('pending', 'skipped'):
            continue
        # A row with no entry, or one the agent entered, is where a payment gets entered twice.
        rows.append((line, t, int(net * 100), t is None or t.id in added))

    stems = {t.id: _stems(t.notes) for t in txns}
    usage = Counter(w for words in stems.values() for w in words)
    rare = max(8, len(txns) // 30)

    found = []
    for group in _groups(extras, effect):
        total = sum(int(effect[e.id] * 100) for e in group)
        lo, hi = min(e.date for e in group), max(e.date for e in group)
        words = {w for e in group for w in stems[e.id] if usage[w] <= rare}
        schools = {e.school_id for e in group}
        numbers = {n for e in group for n in _numbers(e.notes)}
        near = [r for r in rows if (r[2] > 0) == (total > 0)
                and lo - timedelta(days=WINDOW_DAYS) <= r[0].date <= hi + timedelta(days=WINDOW_DAYS)
                and (r[1] is None or r[1].school_id is None or None in schools or r[1].school_id in schools)]

        def gap(r):
            return max((lo - r[0].date).days, (r[0].date - hi).days, 0)
        near = sorted(near, key=lambda r: (gap(r), r[0].id))[:NEAR_ROWS]
        for size in range(1 if len(group) > 1 else 2, MAX_ROWS + 1):
            for combo in combinations(near, size):
                if sum(r[2] for r in combo) != total:
                    continue
                key = memory_key([e.id for e in group] + [r[1].id for r in combo if r[1]])
                if key in rejected:
                    continue
                new = sum(r[3] for r in combo)
                alike = sum(bool(words & (_stems(r[0].description) | (stems[r[1].id] if r[1] else set())))
                            for r in combo)
                spelled = size > 1 and all(abs(r[2]) // 100 in numbers for r in combo)
                odd = abs(total) % 50000 != 0 or abs(total) >= LARGE_AMOUNT * 100
                same_days = {e.date for e in group} == {r[0].date for r in combo}
                if not (spelled or alike == size or (new == size and (alike or odd or same_days or size == 1))):
                    continue
                reasons = ['Adds up exactly']
                if spelled:
                    reasons.append('your description lists these amounts')
                elif alike:
                    reasons.append('similar description')
                if new:
                    reasons.append('entered by a reconciliation' if all(r[1] for r in combo) else 'not in your books yet')
                found.append({
                    'extras': list(group), 'rows': [(r[0], r[1]) for r in combo], 'reasons': reasons, 'key': key,
                    'rank': (not spelled, -(alike + new) / (2 * size), sum(gap(r) for r in combo),
                             size + len(group), key),
                })

    found.sort(key=lambda s: s['rank'])
    used_entries, used_lines, result = set(), set(), []
    for s in found:
        ids = {e.id for e in s['extras']}
        line_ids = {line.id for line, _t in s['rows']}
        if ids & used_entries or line_ids & used_lines:
            continue
        used_entries |= ids
        used_lines |= line_ids
        result.append(s)
    return result


def find_groups(memory, entries, rows):
    """
    Which remembered groups fit. ``entries`` is {entry id: effect on the account}, ``rows`` a list of
    (key, date, net). A group fits only whole: its entries must all exist and still add up to its rows.
    Returns (keys of the rows covered, ids of the entries covered).
    """
    keys, ids = set(), set()
    for m in memory:
        members = m.data.get('entries') or []
        if not members or any(i not in entries or i in ids for i in members):
            continue
        picked = []
        for day, cents in m.data.get('rows') or []:
            match = next((k for k, d, net in rows if k not in keys and k not in picked
                          and d and d.isoformat() == day and int(net * 100) == cents), None)
            if match is None:
                break
            picked.append(match)
        else:
            if sum(c for _d, c in m.data['rows']) == sum(int(entries[i] * 100) for i in members):
                keys.update(picked)
                ids.update(members)
    return keys, ids


def _joined_notes(extras) -> str:
    text = ''
    for e in extras:
        text = merge_notes(text, e.notes)
    return text


def _row_categories(split, txn) -> List[str]:
    """Categories a row's entry may take: its own, or one of the entries it replaces."""
    if txn is None:
        options = [e.category for e in split['extras']]
    else:
        options = [c for e in split['extras'] for c in merge_categories(txn, e)]
    return list(dict.fromkeys(options))


def _keep_entries(split) -> bool:
    """Suggest keeping the user's own entries when they record schools the rows would lose."""
    schools = {e.school_id for e in split['extras']}
    rows = {t.school_id for _l, t in split['rows'] if t}
    return len(schools) > 1 and not schools - {None} <= rows


def serialize_split(split: Dict[str, Any], entry) -> Dict[str, Any]:
    notes = _joined_notes(split['extras'])
    return {
        'key': split['key'],
        'keep': 'entries' if _keep_entries(split) else 'rows',
        'entries': [entry(e) for e in split['extras']],
        'entry_ids': [e.id for e in split['extras']] + [t.id for _l, t in split['rows'] if t],
        'rows': [{
            'line_id': line.id, 'date': line.date.isoformat(), 'description': line.description,
            'amount': float(line.deposit - line.withdrawal),
            'in_books': t is not None,
            'category': t.category if t else split['extras'][0].category,
            'categories': _row_categories(split, t),
            'notes': merge_notes(t.notes if t else line.description, notes),
        } for line, t in split['rows']],
        'reasons': split['reasons'],
    }


@db_transaction.atomic
def merge_split(session: ReconciliationSession, user, entry_ids: List[int], row_edits: List[Dict[str, Any]],
                keep: str = 'rows') -> None:
    """
    ``keep='rows'``: one entry per statement row; the entries that repeat them are deleted.
    ``keep='entries'``: the user's entries stay as they are; the rows' own entries are deleted.
    Refused unless exactly this split is still suggested, so a stale screen cannot delete anything else.
    """
    from .full_reconciliation import compare
    from .reconciliation import ReconciliationError, _require_open

    account = Account.objects.select_for_update().get(pk=session.account_id)
    session = ReconciliationSession.objects.select_for_update().get(pk=session.pk)
    _require_open(session)
    edits = {int(r['line_id']): r for r in row_edits}
    split = next((s for s in compare(session)['splits']
                  if {e.id for e in s['extras']} == set(entry_ids)
                  and {line.id for line, _t in s['rows']} == set(edits)), None)
    if split is None:
        raise ReconciliationError('These entries changed and no longer add up. Reload and check again.')

    if keep == 'entries':
        removed = [_snapshot(t) for _l, t in split['rows'] if t]
        ReconciliationMemory.objects.create(
            account=account, kind='group', user=user, key=memory_key(entry_ids), data={
                'entries': sorted(entry_ids),
                'rows': [[line.date.isoformat(), int((line.deposit - line.withdrawal) * 100)]
                         for line, _t in split['rows']]})
        for line, txn in split['rows']:
            if txn is not None:
                Transaction.objects.get(pk=txn.pk).delete()
            ReconciliationLine.objects.filter(pk=line.pk).update(transaction=None, status='matched', bucket='matched')
        AIAuditLog.objects.create(
            user=user, agent='reconcile', user_message='Merged a split payment', action_name='merge_split',
            action_params={'session': session.pk, 'account': account.pk, 'kept': sorted(entry_ids), 'removed': removed},
            execution_result={}, status='success')
        return

    template = split['extras'][0]
    schools = {e.school_id for e in split['extras']}
    school_id = schools.pop() if len(schools) == 1 else None
    log = {'removed': [_snapshot(e) for e in split['extras']], 'rows': []}
    for line, txn in split['rows']:
        edit = edits[line.id]
        category = edit.get('category') or (txn or template).category
        if category not in _row_categories(split, txn):
            raise ReconciliationError('Choose the category of one of these entries.')
        notes = str(edit.get('notes') or '').strip()
        if txn is None:
            amount = line.deposit or line.withdrawal
            txn = Transaction(date=line.date, transaction_type=template.transaction_type, amount=amount,
                              from_account_id=template.from_account_id, to_account_id=template.to_account_id)
            txn.school_id = school_id
            log['rows'].append({'created_for_line': line.id})
        else:
            txn = Transaction.objects.select_for_update().get(pk=txn.pk)
            log['rows'].append(_snapshot(txn))
            txn.school_id = txn.school_id or school_id
        txn.category, txn.notes = category, notes
        txn.save()
        # Pin the row to its entry. A row that was waiting is now entered.
        ReconciliationLine.objects.filter(pk=line.pk).update(
            transaction_id=txn.id, **({'status': 'approved'} if line.status in ('pending', 'skipped') else {}))
    for e in split['extras']:
        Transaction.objects.get(pk=e.pk).delete()
    AIAuditLog.objects.create(
        user=user, agent='reconcile', user_message='Merged a split payment', action_name='merge_split',
        action_params={'session': session.pk, 'account': account.pk, **log}, execution_result={}, status='success')
