"""
What the reconciliation agent learned from the user's choices.

Each time the user enters a statement row, its type, category, school and other account are
remembered for that wording (a ``ReconciliationMemory`` of kind 'rule', one account). The next
statement suggests the same, says why, and the user still confirms. No wording, no rule.
"""

import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional

from .statement_matcher import _words

LOANS = ('Loan Received', 'Loan Paid')
SAME_WORDING = 0.85


def wording(description: Optional[str]) -> str:
    """The description without reference numbers, which change on every payment."""
    text = re.sub(r'#\s*\w+', ' ', description or '')
    tokens = [t for t in _words(text).split() if sum(c.isdigit() for c in t) < 6]
    text = ' '.join(tokens)
    return text if sum(c.isalpha() for c in text) >= 3 else ''


def rule_key(direction: str, description: Optional[str]) -> Optional[str]:
    text = wording(description)
    return f'{direction}:{text}'[:200] if text and direction in ('in', 'out') else None


def choice_of(txn, account_id: int) -> Dict[str, Any]:
    """What the user chose, read from the entry itself."""
    other = None
    if txn.transaction_type == 'Transfer' or txn.category in LOANS:
        other = txn.to_account if txn.from_account_id == account_id else txn.from_account
    return {
        'type': txn.transaction_type, 'category': txn.category,
        'school_id': txn.school_id, 'school': txn.school.name if txn.school_id else None,
        'other_id': other.id if other else None, 'other': other.account_name if other else None,
    }


def label(choice: Dict[str, Any]) -> str:
    if choice.get('type') == 'Transfer':
        return f'Transfer with {choice.get("other") or "another account"}'
    return ', '.join(p for p in (choice.get('category'), choice.get('school'), choice.get('other')) if p)


def rule_data(txn, account_id: int, description: str, when: str, before: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The rule to store; ``before`` is the rule it replaces. Remembers a different earlier choice."""
    choice = choice_of(txn, account_id)
    data = {**choice, 'description': description[:300], 'when': when}
    if before:
        same = all(before.get(k) == choice[k] for k in ('type', 'category', 'school_id', 'other_id'))
        previous = before.get('previous') if same else label(before)
        if previous and previous != label(choice):
            data['previous'] = previous
    return data


def remember(session, line, direction: str, txn) -> None:
    """The user entered ``line`` as ``txn``: suggest the same for this wording from now on."""
    from datetime import date

    from .models import ReconciliationMemory
    from .reconciliation import DEFAULT_CATEGORY

    key = rule_key(direction, line.description)
    if not key or txn.category == DEFAULT_CATEGORY:
        return
    where = {'account_id': session.account_id, 'kind': 'rule', 'key': key}
    before = ReconciliationMemory.objects.filter(**where).first()
    ReconciliationMemory.objects.update_or_create(**where, defaults={
        'user_id': session.user_id,
        'data': rule_data(txn, session.account_id, line.description, date.today().isoformat(),
                          before.data if before else None)})


def find_rule(rules: List[Any], direction: Optional[str], description: Optional[str]):
    """The rule whose wording is the same or nearly so. Account or cheque numbers in it must be equal."""
    key = rule_key(direction or '', description)
    if not key:
        return None
    numbers = lambda text: {t for t in text.split() if any(c.isdigit() for c in t)}
    best, best_score = None, SAME_WORDING
    for rule in rules:
        if rule.key == key:
            return rule
        if not rule.key.startswith(f'{direction}:'):
            continue
        a, b = rule.key.split(':', 1)[1], key.split(':', 1)[1]
        if numbers(a) != numbers(b):
            continue
        score = SequenceMatcher(None, a, b).ratio()
        if score > best_score:
            best, best_score = rule, score
    return best


def apply_rule(suggestion: Dict[str, Any], rule, type_rule, account_names: Dict[int, str],
               school_names: Dict[int, str]) -> None:
    """
    Suggest what the user chose last time; their own choice beats a guess from similar entries.
    The type the file states (``type_rule``) still wins, and deleted accounts or schools are ignored.
    """
    d = rule.data
    other, school = d.get('other_id'), d.get('school_id')
    stated = (type_rule or {}).get('type')
    if suggestion.get('type_conflict') or (stated and stated != d['type']) or (other and other not in account_names):
        return
    if d['type'] == 'Transfer' and (type_rule or {}).get('counter_account_id') not in (None, other):
        return
    if d['type'] == 'Transfer':
        agrees = (suggestion.get('type'), suggestion.get('counter_account_id')) == ('Transfer', other)
    else:
        agrees = (suggestion.get('type'), suggestion.get('category'), suggestion.get('counter_account_id')) \
            == (d['type'], d['category'], other) and (not school or suggestion.get('school_id') == school)
    for field in ('counter_from_history', 'school_id', 'school_name'):
        if field != 'counter_from_history' or not agrees:
            suggestion.pop(field, None)
    suggestion.update(type=d['type'], category=None if d['type'] == 'Transfer' else d['category'],
                      counter_account_id=other, counter_account_name=account_names.get(other))
    if d['type'] == 'Income' and school in school_names:
        suggestion.update(school_id=school, school_name=school_names[school])
    reason = f'Last time, for "{d["description"][:60]}", you chose: {label(d)} ({d["when"]}).'
    if d.get('previous'):
        reason += f' Before that you chose: {d["previous"]}.'
    # Nothing new to check when the books' own history says the same and you never chose otherwise.
    suggestion['learned'] = {'reason': reason, 'check': not agrees or bool(d.get('previous'))}


def serialize_memory(account) -> List[Dict[str, Any]]:
    """Everything remembered for an account, newest first, in words."""
    from finance.models import Transaction

    from .models import ReconciliationMemory

    items = list(ReconciliationMemory.objects.filter(account=account).order_by('-id'))

    def ids(m):
        return [] if m.kind == 'rule' else [int(i) for i in m.key.split('-') if i.isdigit()]

    entries = Transaction.objects.in_bulk({i for m in items for i in ids(m)})

    def about(m):
        found = [entries[i] for i in ids(m) if i in entries]
        return ' + '.join(f'{t.date or "No date"} {t.notes or t.category} (PKR {t.amount:,.2f})' for t in found) \
            or 'Entries that were deleted since'

    out = []
    for m in items:
        if m.kind == 'rule':
            arrow = 'Money in' if m.key.startswith('in:') else 'Money out'
            title, detail = m.data.get('description', ''), f'{arrow}: {label(m.data)}'
            if m.data.get('previous'):
                detail += f' (before that: {m.data["previous"]})'
        else:
            title, detail = about(m), (m.data or {}).get('reason', '')
        out.append({'id': m.id, 'kind': m.kind, 'title': title, 'detail': detail,
                    'when': m.data.get('when') if m.kind == 'rule' else m.created_at.date().isoformat()})
    return out
