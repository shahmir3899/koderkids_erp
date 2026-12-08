from django.db import migrations, models


def learn_from_past(apps, schema_editor):
    """Learn from the statement rows the user already entered."""
    from ai.learned import rule_data, rule_key

    Line = apps.get_model('ai', 'ReconciliationLine')
    Memory = apps.get_model('ai', 'ReconciliationMemory')
    lines = Line.objects.filter(status='approved', transaction__isnull=False).select_related(
        'session', 'transaction', 'transaction__school', 'transaction__from_account', 'transaction__to_account')
    rules = {}
    for line in lines.order_by('id'):
        txn, session = line.transaction, line.session
        direction = 'in' if line.deposit > 0 and not line.withdrawal else 'out' if line.withdrawal > 0 and not line.deposit else ''
        key = rule_key(direction, line.description)
        side = txn.to_account_id if direction == 'in' else txn.from_account_id
        if not key or txn.category == 'Reconciliation' or side != session.account_id:
            continue
        where = (session.account_id, key)
        before = rules.get(where)
        when = (txn.date or session.created_at.date()).isoformat()
        rules[where] = (rule_data(txn, session.account_id, line.description, when, before and before[0]), session.user_id)
    Memory.objects.bulk_create([
        Memory(account_id=account_id, kind='rule', key=key, data=data, user_id=user_id)
        for (account_id, key), (data, user_id) in rules.items()], ignore_conflicts=True)


def forget(apps, schema_editor):
    apps.get_model('ai', 'ReconciliationMemory').objects.filter(kind='rule').delete()


class Migration(migrations.Migration):

    dependencies = [('ai', '0004_reconciliation_memory')]

    operations = [
        migrations.AlterField(
            model_name='reconciliationmemory',
            name='kind',
            field=models.CharField(choices=[('keep', 'Entry kept although it is not on the statement'), ('not_duplicate', 'Entries that are separate payments'), ('group', 'Entries that together are several statement rows'), ('rule', 'What the user chose for a wording')], max_length=20),
        ),
        migrations.RunPython(learn_from_past, forget),
    ]
