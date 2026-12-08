"""
Tests for the guided reconciliation flow. Run against a throwaway database only:
    python manage.py test ai.tests_reconciliation --settings=<settings with sqlite>
"""

import json
from datetime import date
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from finance.models import Account, Transaction
from students.models import CustomUser

from .models import ReconciliationLine

D = Decimal

STATEMENT = (
    "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
    "01/03/2025,Fee Ali,5000.00,,15000.00\n"
    "02/03/2025,Electricity,,2000.00,13000.00\n"
    "03/03/2025,Fee Sara,1000.00,,14000.00\n"
    "04/03/2025,Rent,,3000.00,11000.00\n"
    "05/03/2025,Sent to Cash Box,,500.00,10500.00\n"
    "06/03/2025,Fee Omar,700.00,,11200.00\n"
)


class ReconciliationFlowTests(TestCase):
    def setUp(self):
        self.admin = CustomUser.objects.create_user(username='boss', password='x', role='Admin')
        self.teacher = CustomUser.objects.create_user(username='teach', password='x', role='Teacher')
        self.bank = Account.objects.create(account_name='Bank Test', account_type='Bank', current_balance=D('10000'))
        self.cash = Account.objects.create(account_name='Cash Box', account_type='Cash', current_balance=D('0'))
        # Entries already in the system (these move the balance via Transaction.save()).
        Transaction.objects.create(date=date(2025, 3, 1), transaction_type='Income', amount=D('5000'),
                                   category='Fee', to_account=self.bank, notes='Fee Ali')
        Transaction.objects.create(date=date(2025, 3, 2), transaction_type='Expense', amount=D('2000'),
                                   category='Utilities', from_account=self.bank, notes='Electricity')
        Transaction.objects.create(date=date(2025, 3, 3), transaction_type='Income', amount=D('1000'),
                                   category='Fee', to_account=self.bank, notes='Fee Sara')
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, D('14000'))  # 10000 + 5000 - 2000 + 1000

        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def _start(self, content=STATEMENT):
        upload = SimpleUploadedFile('statement.csv', content.encode(), content_type='text/csv')
        return self.client.post('/api/ai/reconcile/start/', {'file': upload, 'account_id': self.bank.id},
                                format='multipart')

    def _line(self, data, desc):
        return next(l for l in data['lines'] if l['description'] == desc)

    def _act(self, session_id, line_id, action, body=None):
        return self.client.post(f'/api/ai/reconcile/{session_id}/lines/{line_id}/{action}/', body or {},
                                format='json')

    def test_admin_only(self):
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self._start().status_code, 403)

    def test_start_finds_anchor_and_missing_lines(self):
        res = self._start()
        self.assertEqual(res.status_code, 201, res.data)
        data = res.data
        self.assertEqual(data['counts']['matched'], 3)
        self.assertEqual(data['counts']['pending'], 3)
        self.assertEqual(data['anchor_index'], 2)
        self.assertEqual(data['statement_closing'], 11200.0)
        pending = [l['description'] for l in data['lines'] if l['status'] == 'pending']
        self.assertEqual(pending, ['Rent', 'Sent to Cash Box', 'Fee Omar'])
        # Transfer is suggested because the description names another of our accounts.
        sug = self._line(data, 'Sent to Cash Box')['suggestion']
        self.assertEqual(sug['type'], 'Transfer')
        self.assertEqual(sug['counter_account_id'], self.cash.id)
        # Nothing was written by starting.
        self.assertEqual(Transaction.objects.count(), 3)

    def test_approve_creates_transactions_and_moves_balance_once(self):
        data = self._start().data
        sid = data['id']
        rent = self._line(data, 'Rent')
        res = self._act(sid, rent['id'], 'approve', {'category': 'Rent'})
        self.assertEqual(res.status_code, 200, res.data)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, D('11000'))
        # Approving twice does not create a second transaction or move the balance again.
        self._act(sid, rent['id'], 'approve')
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, D('11000'))
        self.assertEqual(Transaction.objects.filter(category='Rent').count(), 1)

    def test_transfer_hits_both_accounts(self):
        data = self._start().data
        line = self._line(data, 'Sent to Cash Box')
        res = self._act(data['id'], line['id'], 'approve')
        self.assertEqual(res.status_code, 200, res.data)
        self.bank.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.bank.current_balance, D('13500'))
        self.assertEqual(self.cash.current_balance, D('500'))
        t = Transaction.objects.get(transaction_type='Transfer')
        self.assertEqual((t.from_account_id, t.to_account_id), (self.bank.id, self.cash.id))

    def test_skip_and_balance_explanation(self):
        data = self._start().data
        sid = data['id']
        self._act(sid, self._line(data, 'Rent')['id'], 'approve', {'category': 'Rent'})
        self._act(sid, self._line(data, 'Sent to Cash Box')['id'], 'approve')
        res = self._act(sid, self._line(data, 'Fee Omar')['id'], 'skip')
        bal = res.data['balance']
        self.assertFalse(bal['matches'])
        self.assertEqual(bal['difference'], 700.0)
        self.assertIn('skipped', bal['explanations'][0])
        # Reopen and approve: balance now matches.
        self._act(sid, self._line(data, 'Fee Omar')['id'], 'reopen')
        res = self._act(sid, self._line(data, 'Fee Omar')['id'], 'approve', {'category': 'Fees', 'school_id': None})
        self.assertTrue(res.data['balance']['matches'])
        self.assertEqual(res.data['counts']['pending'], 0)

    def test_adjustment_needs_review_done_and_exact_confirmation(self):
        data = self._start().data
        sid = data['id']
        # Pending lines remain: adjustment refused.
        res = self.client.post(f'/api/ai/reconcile/{sid}/adjust/', {'confirm': True, 'expected_difference': '0'},
                               format='json')
        self.assertEqual(res.status_code, 400)
        for desc in ('Rent', 'Sent to Cash Box', 'Fee Omar'):
            self._act(sid, self._line(data, desc)['id'], 'skip')
        state = self.client.get(f'/api/ai/reconcile/{sid}/').data
        diff = state['balance']['difference']
        self.assertEqual(diff, -2800.0)  # 11200 statement vs 14000 system
        self.assertTrue(state['balance']['needs_adjustment'])
        # Missing confirm flag, then a stale number, are both refused.
        self.assertEqual(self.client.post(f'/api/ai/reconcile/{sid}/adjust/', {'expected_difference': str(diff)},
                                          format='json').status_code, 400)
        self.assertEqual(self.client.post(f'/api/ai/reconcile/{sid}/adjust/',
                                          {'confirm': True, 'expected_difference': '5'}, format='json').status_code, 400)
        ok = self.client.post(f'/api/ai/reconcile/{sid}/adjust/', {'confirm': True, 'expected_difference': str(diff)},
                              format='json')
        self.assertEqual(ok.status_code, 200, ok.data)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, D('11200'))
        self.assertTrue(ok.data['balance']['matches'])
        adj = Transaction.objects.get(category='Reconciliation Adjustment')
        self.assertEqual(adj.transaction_type, 'Expense')
        self.assertIn('RECONCILIATION ADJUSTMENT', adj.notes)
        # A second adjustment is refused.
        again = self.client.post(f'/api/ai/reconcile/{sid}/adjust/',
                                 {'confirm': True, 'expected_difference': '0'}, format='json')
        self.assertEqual(again.status_code, 400)

    def test_entries_after_statement_end_do_not_count_as_a_gap(self):
        data = self._start().data
        sid = data['id']
        for desc in ('Rent', 'Sent to Cash Box', 'Fee Omar'):
            self._act(sid, self._line(data, desc)['id'], 'approve', {'category': 'Misc', 'school_id': None})
        Transaction.objects.create(date=date(2025, 3, 20), transaction_type='Expense', amount=D('999'),
                                   category='Later', from_account=self.bank, notes='after statement')
        state = self.client.get(f'/api/ai/reconcile/{sid}/').data
        self.assertTrue(state['balance']['matches'], state['balance'])

    def test_complete_requires_all_reviewed(self):
        data = self._start().data
        sid = data['id']
        self.assertEqual(self.client.post(f'/api/ai/reconcile/{sid}/complete/').status_code, 400)
        for l in ReconciliationLine.objects.filter(session_id=sid, status='pending'):
            self._act(sid, l.id, 'skip')
        self.assertEqual(self.client.post(f'/api/ai/reconcile/{sid}/complete/').status_code, 200)
        # A completed session accepts no more changes.
        line = ReconciliationLine.objects.filter(session_id=sid, status='skipped').first()
        self.assertEqual(self._act(sid, line.id, 'reopen').status_code, 400)

    def test_resume_open_session(self):
        data = self._start().data
        res = self.client.get(f'/api/ai/reconcile/open/?account_id={self.bank.id}')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['id'], data['id'])

    def test_unexpected_matching_error_returns_readable_message(self):
        # An unexpected error after parsing used to surface as a bare HTML 500,
        # so the wizard could only say "Could not read the statement".
        from unittest import mock
        with mock.patch('ai.reconciliation.start_session', side_effect=ValueError('boom')), \
                self.assertLogs('ai.reconcile_views', level='ERROR'):
            res = self._start()
        self.assertEqual(res.status_code, 500)
        self.assertIn('matching it failed', res.data['error'])
        self.assertIn('ValueError: boom', res.data['error'])

    # --- Unclear rows are asked about, not dropped ------------------------------

    UNCLEAR = (
        "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
        "01/03/2025,Stationery bought,4100.00,,14100.00\n"
        "02/03/2025,Smudged row,,,14100.00\n"
        "03/03/2025,,1300.00,,15400.00\n"
    )

    def _flags(self, line):
        return {f['field'] for f in line['suggestion'].get('review', [])}

    def test_unreadable_row_is_pending_with_amount_flag(self):
        res = self._start(self.UNCLEAR)
        self.assertEqual(res.status_code, 201, res.data)
        line = self._line(res.data, 'Smudged row')
        self.assertEqual(line['bucket'], 'unreadable')
        self.assertEqual(line['status'], 'pending')
        self.assertIn('amount', self._flags(line))
        self.assertIn('category', self._flags(line))
        blank = next(l for l in res.data['lines'] if l['description'] == '')
        self.assertIn('description', self._flags(blank))

    def test_unreadable_row_needs_amount_then_enters_it(self):
        data = self._start(self.UNCLEAR).data
        sid, line = data['id'], self._line(data, 'Smudged row')
        missing = self._act(sid, line['id'], 'approve', {'category': 'Fees', 'transaction_type': 'Income'})
        self.assertEqual(missing.status_code, 400)
        self.assertIn('amount', missing.data['error'])
        res = self._act(sid, line['id'], 'approve', {
            'category': 'Fees', 'transaction_type': 'Income', 'direction': 'in', 'amount': '2,500.50',
            'date': '2025-03-02', 'notes': 'Fee Bilal', 'school_id': None,
        })
        self.assertEqual(res.status_code, 200, res.data)
        t = Transaction.objects.get(notes='Fee Bilal')
        self.assertEqual((t.amount, t.category, t.date), (D('2500.50'), 'Fees', date(2025, 3, 2)))
        saved = next(l for l in res.data['lines'] if l['id'] == line['id'])
        self.assertEqual((saved['deposit'], saved['withdrawal'], saved['status']), (2500.5, 0.0, 'approved'))

    def test_flagged_category_must_be_chosen(self):
        data = self._start(self.UNCLEAR).data
        line = self._line(data, 'Stationery bought')
        self.assertIn('category', self._flags(line))
        res = self._act(data['id'], line['id'], 'approve', {'school_id': None})
        self.assertEqual(res.status_code, 400)
        self.assertIn('category', res.data['error'])
        self.assertEqual(self._act(data['id'], line['id'], 'approve',
                                   {'category': 'Fees', 'school_id': None}).status_code, 200)

    def test_bad_edits_are_refused(self):
        data = self._start(self.UNCLEAR).data
        sid, line = data['id'], self._line(data, 'Smudged row')
        for edits in ({'amount': 'abc', 'direction': 'in'}, {'amount': '-5', 'direction': 'in'},
                      {'amount': '5', 'direction': 'sideways'}, {'amount': '5', 'direction': 'in', 'date': '2025-13-40'}):
            res = self._act(sid, line['id'], 'approve', {'category': 'Fees', 'transaction_type': 'Income', **edits})
            self.assertEqual(res.status_code, 400, edits)
        self.assertEqual(Transaction.objects.filter(category='Fees').count(), 0)

    def test_categories_must_come_from_system_list(self):
        from finance.models import CategoryEntry
        CategoryEntry.objects.create(name='Fees', category_type='income')
        CategoryEntry.objects.create(name='Salaries', category_type='expense')
        data = self._start(self.UNCLEAR).data
        line = self._line(data, 'Stationery bought')
        res = self._act(data['id'], line['id'], 'approve', {'category': 'Snacks', 'school_id': None})
        self.assertEqual(res.status_code, 400)
        self.assertIn('not one of the income categories', res.data['error'])
        # An expense category does not fit money in either; the system spelling is used.
        self.assertEqual(self._act(data['id'], line['id'], 'approve',
                                   {'category': 'Salaries', 'school_id': None}).status_code, 400)
        self.assertEqual(self._act(data['id'], line['id'], 'approve',
                                   {'category': 'fees', 'school_id': None}).status_code, 200)
        self.assertEqual(Transaction.objects.get(notes='Stationery bought').category, 'Fees')

    def test_income_asks_for_school_and_saves_it(self):
        from students.models import School
        school = School.objects.create(name='Green Valley School')
        data = self._start(self.UNCLEAR).data
        line = self._line(data, 'Stationery bought')
        self.assertIn('school', self._flags(line))
        res = self._act(data['id'], line['id'], 'approve', {'category': 'Fees'})
        self.assertEqual(res.status_code, 400)
        self.assertIn('school', res.data['error'])
        res = self._act(data['id'], line['id'], 'approve', {'category': 'Fees', 'school_id': school.id})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(Transaction.objects.get(notes='Stationery bought').school, school)

    # --- Categories learned while reviewing --------------------------------------

    CHEQUES = (
        "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
        "05/03/2025,Inward Clearing To 1111 # 2297905 CHQ 0001,,3000.00,11000.00\n"
        "06/03/2025,Inward Clearing To 1111 # 2297906 CHQ 0002,,2500.00,8500.00\n"
        "07/03/2025,Raast PTP From 2222 # 39572809 Raast From parent,1200.00,,9700.00\n"
        "08/03/2025,Inward Clearing To 1111 # 2399537 CHQ 0003,1800.00,,11500.00\n"
    )

    def test_category_is_learned_for_similar_pending_rows(self):
        data = self._start(self.CHEQUES).data
        sid = data['id']
        first = self._line(data, 'Inward Clearing To 1111 # 2297905 CHQ 0001')
        res = self._act(sid, first['id'], 'approve', {'category': 'Salaries'})
        self.assertEqual(res.status_code, 200, res.data)
        by_desc = {l['description']: l for l in res.data['lines']}
        similar = by_desc['Inward Clearing To 1111 # 2297906 CHQ 0002']['suggestion']
        self.assertEqual(similar['category'], 'Salaries')
        self.assertTrue(similar['category_learned'])
        # Still flagged, so the user confirms it, with a reason naming where it came from.
        reason = next(f['reason'] for f in similar['review'] if f['field'] == 'category')
        self.assertIn('similar row you approved', reason)
        # A different kind of entry, and money going the other way, are left alone.
        self.assertFalse(by_desc['Raast PTP From 2222 # 39572809 Raast From parent']['suggestion'].get('category'))
        self.assertFalse(by_desc['Inward Clearing To 1111 # 2399537 CHQ 0003']['suggestion'].get('category'))
        # The screen prefills the learned category, so approving just sends it back.
        nxt = by_desc['Inward Clearing To 1111 # 2297906 CHQ 0002']
        res = self._act(sid, nxt['id'], 'approve', {'category': nxt['suggestion']['category']})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(Transaction.objects.filter(category='Salaries').count(), 2)

    def test_history_suggestion_is_kept_and_closer_match_wins(self):
        from .reconciliation import learn_category
        data = self._start(self.CHEQUES).data
        session = ReconciliationLine.objects.get(pk=data['lines'][0]['id']).session
        lines = {l.description: l for l in session.lines.all()}
        target = lines['Inward Clearing To 1111 # 2297906 CHQ 0002']
        # A category that came from the books' history is not overwritten.
        target.suggestion = {**target.suggestion, 'category': 'Rent'}
        target.save()
        self.assertEqual(learn_category(session, lines['Inward Clearing To 1111 # 2297905 CHQ 0001'],
                                        'out', 'Salaries'), 0)
        # A learned one is replaced only by a closer match.
        target.suggestion = {**target.suggestion, 'category': 'Old', 'category_learned': True,
                             'category_score': 0.99}
        target.save()
        self.assertEqual(learn_category(session, lines['Inward Clearing To 1111 # 2297905 CHQ 0001'],
                                        'out', 'Salaries'), 0)
        target.refresh_from_db()
        self.assertEqual(target.suggestion['category'], 'Old')

    def test_school_comes_from_history_and_is_learned(self):
        from students.models import School
        green = School.objects.create(name='Green Valley School')
        Transaction.objects.create(date=date(2025, 2, 1), transaction_type='Income', amount=D('4000'),
                                   category='Fee', to_account=self.bank, school=green,
                                   notes='Raast PTP From 2222 Green Valley fees')
        statement = (
            "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
            "10/03/2025,Raast PTP From 2222 Green Valley fees,4100.00,,18100.00\n"
            "11/03/2025,IBFT From 1LINK From 3333 # 745528931 ATM W/D,900.00,,19000.00\n"
            "12/03/2025,IBFT From 1LINK From 3333 # 741809752 ATM W/D,700.00,,19700.00\n"
        )
        data = self._start(statement).data
        hist = self._line(data, 'Raast PTP From 2222 Green Valley fees')
        self.assertEqual(hist['suggestion']['school_id'], green.id)
        self.assertNotIn('school', self._flags(hist))
        # Approving one IBFT row with a school pre-fills it on the similar one.
        first = self._line(data, 'IBFT From 1LINK From 3333 # 745528931 ATM W/D')
        res = self._act(data['id'], first['id'], 'approve', {'category': 'Fee', 'school_id': green.id})
        self.assertEqual(res.status_code, 200, res.data)
        other = next(l for l in res.data['lines'] if l['description'].endswith('741809752 ATM W/D'))
        self.assertEqual((other['suggestion']['category'], other['suggestion']['school_id']), ('Fee', green.id))


SIGNED_EXPORT = (
    "Voucher Type,Voucher Date,Voucher Amount,Description,Category Name,Account Name\n"
    "Transfer,10/03/2025,1500,kits,No Category,Petty Wallet\n"
    "Transfer,11/03/2025,-4000,top up,No Category,Petty Wallet\n"
    "Transfer,12/03/2025,700,cake,No Category,Petty Wallet\n"
    "Transfer,13/03/2025,300,bykea,No Category,Cash Box\n"
)


class TransferReconciliationTests(TestCase):
    """Rows entered as transfers between two of our accounts."""

    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    def test_transfer_moves_money_between_both_accounts(self):
        data = self._start().data
        line = self._line(data, 'Sent to Cash Box')
        self.assertEqual(line['suggestion']['type'], 'Transfer')
        res = self._act(data['id'], line['id'], 'approve', {'transaction_type': 'Transfer',
                                                             'counter_account_id': self.cash.id})
        self.assertEqual(res.status_code, 200, res.data)
        txn = Transaction.objects.get(pk=self._line(res.data, 'Sent to Cash Box')['transaction_id'])
        self.assertEqual((txn.transaction_type, txn.from_account, txn.to_account), ('Transfer', self.bank, self.cash))
        self.bank.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.bank.current_balance, D('13500'))
        self.assertEqual(self.cash.current_balance, D('500'))

    def _start_mapped(self, type_values, type_mode='column'):
        mapping = {'header_row': 0, 'layout': 'signed', 'date': 1, 'description': [3], 'amount': 2,
                   'balance': None, 'positive': 'out', 'type_mode': type_mode, 'type_column': 0,
                   'type_values': type_values}
        upload = SimpleUploadedFile('ledger.csv', SIGNED_EXPORT.encode(), content_type='text/csv')
        return self.client.post('/api/ai/reconcile/start/', {'file': upload, 'account_id': self.bank.id,
                                                             'mapping': json.dumps(mapping)}, format='multipart').data

    def test_transfer_type_comes_only_from_the_users_rule(self):
        data = self._start_mapped({'Transfer': {'type': 'Transfer', 'counter_account_id': self.cash.id}})
        kits = self._line(data, 'kits')['suggestion']
        self.assertEqual((kits['type'], kits['counter_account_id']), ('Transfer', self.cash.id))
        # Mapped as "Ask me": no type is assumed, the row asks for one.
        data = self._start_mapped({})
        kits = self._line(data, 'kits')['suggestion']
        self.assertIsNone(kits['type'])
        self.assertIn('type', [f['field'] for f in kits['review']])

    def test_income_rule_on_money_out_asks_instead(self):
        data = self._start_mapped({'Transfer': {'type': 'Income'}})
        kits = self._line(data, 'kits')['suggestion']   # 1500 out
        self.assertIsNone(kits['type'])
        self.assertIn('money went out', ' '.join(f['reason'] for f in kits['review']))
        self.assertEqual(self._line(data, 'top up')['suggestion']['type'], 'Income')

    def test_approved_transfer_is_learned_for_similar_rows(self):
        statement = STATEMENT + "07/03/2025,Sent to Cash Box,,800.00,10400.00\n"
        data = self._start(statement).data
        first, second = [l for l in data['lines'] if l['description'] == 'Sent to Cash Box']
        # Pretend the description had not named the account, then approve it as a transfer.
        ReconciliationLine.objects.filter(pk=second['id']).update(
            suggestion={'type': 'Expense', 'category': 'Misc', 'review': []})
        res = self._act(data['id'], first['id'], 'approve', {'transaction_type': 'Transfer',
                                                              'counter_account_id': self.cash.id})
        learned = next(l for l in res.data['lines'] if l['id'] == second['id'])['suggestion']
        self.assertEqual((learned['type'], learned['counter_account_id']), ('Transfer', self.cash.id))
        self.assertIn('counter_account', [f['field'] for f in learned['review']])


class LoanReconciliationTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    def test_loan_received_comes_from_the_lender(self):
        lender = Account.objects.create(account_name='Uncle', account_type='Person', current_balance=D('0'))
        data = self._start().data
        line = self._line(data, 'Fee Omar')
        body = {'transaction_type': 'Income', 'category': 'Loan Received', 'school_id': None}
        res = self._act(data['id'], line['id'], 'approve', body)
        self.assertEqual(res.status_code, 400)
        self.assertIn('loan was received from', res.data['error'])
        res = self._act(data['id'], line['id'], 'approve', {**body, 'counter_account_id': lender.id})
        self.assertEqual(res.status_code, 200, res.data)
        txn = Transaction.objects.get(pk=self._line(res.data, 'Fee Omar')['transaction_id'])
        self.assertEqual((txn.from_account, txn.to_account, txn.category), (lender, self.bank, 'Loan Received'))

    def test_loan_paid_goes_to_the_lender(self):
        lender = Account.objects.create(account_name='Uncle', account_type='Person', current_balance=D('0'))
        data = self._start().data
        line = self._line(data, 'Rent')
        res = self._act(data['id'], line['id'], 'approve', {'transaction_type': 'Expense', 'category': 'Loan Paid',
                                                             'counter_account_id': lender.id})
        self.assertEqual(res.status_code, 200, res.data)
        txn = Transaction.objects.get(pk=self._line(res.data, 'Rent')['transaction_id'])
        self.assertEqual((txn.from_account, txn.to_account), (self.bank, lender))


class DiscardReconciliationTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    def test_discard_removes_session_but_keeps_approved_entries(self):
        data = self._start().data
        line = self._line(data, 'Rent')
        res = self._act(data['id'], line['id'], 'approve', {'category': 'Rent'})
        txn_id = self._line(res.data, 'Rent')['transaction_id']
        res = self.client.delete(f'/api/ai/reconcile/{data["id"]}/')
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.client.get('/api/ai/reconcile/open/', {'account_id': self.bank.id}).status_code, 204)
        self.assertTrue(Transaction.objects.filter(pk=txn_id).exists())



class LooseMatchTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line

    def test_entry_recorded_the_wrong_way_round_is_pointed_out(self):
        # Books have Rent (3000) as money IN by mistake; the statement shows it going out.
        Transaction.objects.create(date=date(2025, 3, 4), transaction_type='Income', amount=D('3000'),
                                   category='Fee', to_account=self.bank, notes='Rent entered wrongly')
        line = self._line(self._start().data, 'Rent')
        self.assertEqual(line['suggestion']['possible_match']['reason'], 'flipped')
        self.assertIn('wrong way round', ' '.join(f['reason'] for f in line['suggestion']['review']))

    def test_rows_listed_twice_are_flagged(self):
        data = self._start(STATEMENT + "06/03/2025,Fee Omar,700.00,,11900.00\n").data
        first, second = [l for l in data['lines'] if l['description'] == 'Fee Omar']
        self.assertNotIn('duplicate_of', first['suggestion'])
        self.assertEqual(second['suggestion']['duplicate_of'], first['index'] + 1)



class RoundTwoTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    def test_skip_all_rows_before_the_sync_point(self):
        statement = "Date,Description,Amount Received,Amount Deducted,Net Balance\n" \
                    "28/02/2025,Old row,,100.00,9900.00\n" + STATEMENT.split("\n", 1)[1]
        data = self._start(statement).data
        self.assertEqual(self._line(data, 'Old row')['bucket'], 'earlier')
        res = self.client.post(f'/api/ai/reconcile/{data["id"]}/skip-earlier/', {}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['skipped_earlier'], 1)
        self.assertEqual(self._line(res.data, 'Old row')['status'], 'skipped')
        self.assertEqual(self._line(res.data, 'Rent')['status'], 'pending')

    def test_approve_similar_rows_the_same_way(self):
        statement = STATEMENT + "07/03/2025,Rent,,3000.00,8200.00\n" + "08/03/2025,Rent,,3000.00,5200.00\n"
        data = self._start(statement).data
        first = [l for l in data['lines'] if l['description'] == 'Rent'][0]
        res = self._act(data['id'], first['id'], 'approve', {'transaction_type': 'Expense', 'category': 'Rent',
                                                              'apply_to_similar': True})
        self.assertEqual(res.status_code, 200, res.data)
        # Both later Rent rows (different dates) are approved the same way.
        self.assertEqual(res.data['bulk_approved'], 2)
        rents = [l for l in res.data['lines'] if l['description'] == 'Rent']
        self.assertTrue(all(l['status'] == 'approved' for l in rents))
        self.assertEqual(Transaction.objects.filter(category='Rent', amount=D('3000')).count(), 3)
        # Dissimilar rows are left alone.
        self.assertEqual(self._line(res.data, 'Fee Omar')['status'], 'pending')

    def test_books_balance_at_a_date(self):
        data = self._start().data
        res = self.client.get(f'/api/ai/reconcile/{data["id"]}/balance-at/', {'date': '2025-03-02'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['books_balance'], 13000.0)   # 10000 + 5000 - 2000


class FullReconciliationTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    def _report(self, session_id):
        res = self.client.get(f'/api/ai/reconcile/{session_id}/full/')
        self.assertEqual(res.status_code, 200)
        gap = res.data['gap']
        self.assertAlmostEqual(gap['difference'], sum(v for k, v in gap.items() if k != 'difference'))
        detail = self.client.get(f'/api/ai/reconcile/{session_id}/').data
        self.assertEqual(detail['balance']['difference'], gap['difference'])
        return res.data

    def test_both_directions_and_the_gap_add_up(self):
        twice = Transaction.objects.create(date=date(2025, 3, 3), transaction_type='Income', amount=D('1000'),
                                           category='Fee', to_account=self.bank, notes='Fee Sara')
        Transaction.objects.create(date=date(2025, 1, 5), transaction_type='Expense', amount=D('40'),
                                   category='Misc', from_account=self.bank, notes='Before the file')
        Transaction.objects.create(date=date(2025, 5, 5), transaction_type='Expense', amount=D('77'),
                                   category='Misc', from_account=self.bank, notes='After the file')
        session_id = self._start().data['id']
        report = self._report(session_id)
        self.assertEqual((report['matched'], len(report['missing']), report['before_count']), (3, 3, 1))
        self.assertEqual([(e['amount'], e['likely_duplicate']) for e in report['extra']], [(1000.0, True)])
        gap = report['gap']
        self.assertEqual(gap['missing'], -2800.0)        # -3000 -500 +700
        self.assertEqual(gap['extra'], -1000.0)
        self.assertEqual(gap['before'], 10040.0)         # opens at 10000; the books' earlier entries make -40
        self.assertEqual(gap['stored_balance'], -10000.0)  # the account's starting balance has no entry
        self.assertEqual(gap['unexplained'], 0.0)
        # Deleting the duplicate closes that part of the gap.
        self.client.delete(f'/api/income/{twice.id}/')
        self.assertEqual(self._report(session_id)['extra'], [])

    def test_approved_row_stays_paired_and_a_later_edit_shows(self):
        data = self._start().data
        line = self._line(data, 'Rent')
        res = self._act(data['id'], line['id'], 'approve', {'category': 'Rent'})
        txn = Transaction.objects.get(pk=self._line(res.data, 'Rent')['transaction_id'])
        self.assertEqual(self._report(data['id'])['differing'], [])
        txn.amount = D('3100')
        txn.save()
        report = self._report(data['id'])
        self.assertEqual([(d['statement'], d['entry']['effect']) for d in report['differing']], [(-3000.0, -3100.0)])
        self.assertEqual(report['gap']['differing'], 100.0)

    def test_report_is_admin_only(self):
        data = self._start().data
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.get(f'/api/ai/reconcile/{data["id"]}/full/').status_code, 403)


class DuplicateTests(TestCase):
    """An entry made by hand and again by the agent, days apart, as one payment."""
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    FILE = (
        "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
        "01/03/2025,Fee Ali,5000.00,,15000.00\n"
        "02/03/2025,Electricity,,2000.00,13000.00\n"
        "03/03/2025,Fee Sara,1000.00,,14000.00\n"
        "10/03/2025,loan money,500000.00,,514000.00\n"
    )

    def _loan_twice(self):
        self.lender = Account.objects.create(account_name='Lender', account_type='Person', current_balance=D('0'))
        data = self._start(self.FILE).data
        self.copy = Transaction.objects.create(date=date(2025, 3, 10), transaction_type='Income', amount=D('500000'),
                                               category='Loan Received', to_account=self.bank, notes='loan money')
        ReconciliationLine.objects.filter(pk=self._line(data, 'loan money')['id']).update(
            status='approved', transaction=self.copy)
        self.real = Transaction.objects.create(
            date=date(2025, 3, 20), transaction_type='Income', amount=D('500000'), category='Loan Received',
            from_account=self.lender, to_account=self.bank, notes='From the lender')
        return data['id']

    def _report(self, pk):
        return self.client.get(f'/api/ai/reconcile/{pk}/full/').data

    def _merge(self, pk, keep, remove, **body):
        return self.client.post(f'/api/ai/reconcile/{pk}/merge/',
                                {'confirm': True, 'keep_id': keep, 'remove_id': remove, **body}, format='json')

    def test_found_and_merged_into_the_fuller_entry(self):
        pk = self._loan_twice()
        # Make the late entry part of the statement's period.
        from .models import ReconciliationSession
        ReconciliationSession.objects.filter(pk=pk).update(period_to=date(2025, 3, 31))
        pair, = self._report(pk)['duplicates']
        self.assertTrue(pair['likely'])
        self.assertEqual(pair['keep_id'], self.real.id)     # it names the lender
        self.assertEqual(pair['date'], '2025-03-10')
        self.assertEqual(pair['notes'], 'From the lender / loan money')
        self.bank.refresh_from_db()
        before = self.bank.current_balance

        self.assertEqual(self._merge(pk, self.real.id, self.copy.id, confirm=False).status_code, 400)
        res = self._merge(pk, self.real.id, self.copy.id, notes='Loan from the lender')
        self.assertEqual(res.status_code, 200)
        self.assertEqual((res.data['duplicates'], res.data['extra'], res.data['differing']), ([], [], []))
        self.assertFalse(Transaction.objects.filter(pk=self.copy.id).exists())
        self.real.refresh_from_db()
        self.assertEqual((self.real.date, self.real.notes), (date(2025, 3, 10), 'Loan from the lender'))
        self.bank.refresh_from_db()
        self.lender.refresh_from_db()
        self.assertEqual(self.bank.current_balance, before - 500000)
        self.assertEqual(self.lender.current_balance, D('-500000'))
        self.assertEqual(ReconciliationLine.objects.get(description='loan money').transaction_id, self.real.id)
        # Sending it again cannot delete the entry that is left.
        self.assertEqual(self._merge(pk, self.real.id, self.copy.id).status_code, 400)
        self.assertEqual(self._merge(pk, self.copy.id, self.real.id).status_code, 400)
        self.assertTrue(Transaction.objects.filter(pk=self.real.id).exists())

    def test_keeping_the_agents_copy_also_works(self):
        pk = self._loan_twice()
        self.assertEqual(self._merge(pk, self.copy.id, self.real.id).status_code, 200)
        self.lender.refresh_from_db()
        self.assertEqual(self.lender.current_balance, D('0'))
        self.assertEqual(self._report(pk)['extra'], [])

    def test_only_suggested_pairs_can_be_merged(self):
        pk = self._loan_twice()
        other = Transaction.objects.filter(notes='Fee Ali').get()
        self.assertEqual(self._merge(pk, self.real.id, other.id).status_code, 400)
        self.assertEqual(self._merge(pk, self.real.id, self.real.id).status_code, 400)
        self.assertEqual(self._merge(pk, self.real.id, self.copy.id, date='2025-04-20').status_code, 400)
        self.assertEqual(self._merge(pk, self.real.id, self.copy.id, category='Fee').status_code, 400)
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self._merge(pk, self.real.id, self.copy.id).status_code, 403)
        self.assertEqual(Transaction.objects.filter(pk__in=[self.real.id, self.copy.id]).count(), 2)

    def test_months_apart_and_two_statement_rows_are_not_duplicates(self):
        pk = self._loan_twice()
        Transaction.objects.filter(pk=self.real.id).update(date=date(2025, 5, 1))
        self.assertEqual(self._report(pk)['duplicates'], [])
        Transaction.objects.filter(pk=self.real.id).update(date=date(2025, 4, 30))
        self.assertEqual(len(self._report(pk)['duplicates']), 1)
        # One file listed both: two payments.
        ReconciliationLine.objects.filter(description='Fee Sara').update(transaction=self.real)
        self.assertEqual(self._report(pk)['duplicates'], [])

    def test_equal_salaries_both_on_the_statement(self):
        for month in (3, 4):
            Transaction.objects.create(date=date(2025, month, 28), transaction_type='Expense', amount=D('28000'),
                                       category='Salaries', from_account=self.bank, notes='Teacher salary')
        pk = self._start("Date,Description,Amount Received,Amount Deducted,Net Balance\n"
                         "28/03/2025,salary,,28000.00,-28000.00\n"
                         "28/04/2025,salary,,28000.00,-56000.00\n").data['id']
        self.assertEqual(self._report(pk)['duplicates'], [])

    def test_a_row_already_in_the_books_is_not_added_unless_confirmed(self):
        self._entry = Transaction.objects.create(
            date=date(2025, 4, 20), transaction_type='Income', amount=D('500000'), category='Fee',
            to_account=self.bank, notes='Entered late')
        data = self._start(self.FILE).data
        line = self._line(data, 'loan money')
        self.assertEqual(line['suggestion']['possible_match']['transaction_id'], self._entry.id)
        body = {'category': 'Fee', 'school_id': None}
        res = self._act(data['id'], line['id'], 'approve', body)
        self.assertEqual(res.status_code, 400)
        self.assertIn('already be in your books', res.data['error'])
        count = Transaction.objects.count()
        res = self._act(data['id'], line['id'], 'link')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Transaction.objects.count(), count)
        self.assertEqual(self._line(res.data, 'loan money')['transaction_id'], self._entry.id)
        self.assertEqual(self._report(data['id'])['missing'], [])

        second = self._start(self.FILE).data
        line = self._line(second, 'loan money')
        res = self._act(second['id'], line['id'], 'approve', {**body, 'confirm_not_duplicate': True})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Transaction.objects.count(), count + 1)


class SplitAndKeepTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act
    _report = FullReconciliationTests._report   # also checks that the gap adds up

    FILE = (
        "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
        "01/03/2025,Fee Ali,5000.00,,15000.00\n"
        "02/03/2025,Electricity,,2000.00,13000.00\n"
        "03/03/2025,Fee Sara,1000.00,,14000.00\n"
        "10/03/2025,eleven tablets,,6110.00,7890.00\n"
        "12/03/2025,tablet covers,,1325.00,6565.00\n"
        "20/03/2025,closing row,100.00,,6665.00\n"
    )

    def _expense(self, amount, notes, day=11, **kw):
        return Transaction.objects.create(date=date(2025, 3, day), transaction_type='Expense', amount=D(amount),
                                          category=kw.pop('category', 'Setup'), from_account=self.bank, notes=notes, **kw)

    def _split(self, pk, split, keep, **over):
        return self.client.post(f'/api/ai/reconcile/{pk}/split/', {
            'confirm': True, 'keep': keep, 'entry_ids': [e['id'] for e in split['entries']],
            'rows': [{'line_id': r['line_id'], 'notes': r['notes'], 'category': r['category']} for r in split['rows']],
            **over}, format='json')

    def _decide(self, pk, kind, ids, **body):
        return self.client.post(f'/api/ai/reconcile/{pk}/decide/', {'kind': kind, 'ids': ids, **body}, format='json')

    def _entered_twice(self):
        """The rows were entered by the agent, and the whole payment by hand."""
        data = self._start(self.FILE).data
        for desc, amount, day in (('eleven tablets', '6110', 10), ('tablet covers', '1325', 12)):
            t = self._expense(amount, desc, day, category='Other')
            ReconciliationLine.objects.filter(pk=self._line(data, desc)['id']).update(status='approved', transaction=t)
        self.mine = self._expense('7435', 'Tablets with covers')
        return data['id']

    def test_keep_the_rows(self):
        pk = self._entered_twice()
        split, = self._report(pk)['splits']
        self.assertEqual([r['amount'] for r in split['rows']], [-6110.0, -1325.0])
        self.assertEqual(split['rows'][0]['notes'], 'eleven tablets / Tablets with covers')
        self.bank.refresh_from_db()
        before = self.bank.current_balance
        self.assertEqual(self._split(pk, split, 'rows', confirm=False).status_code, 400)
        self.assertEqual(self._split(pk, split, 'neither').status_code, 400)
        split['rows'][0]['category'] = 'Setup'
        self.assertEqual(self._split(pk, split, 'rows').status_code, 200)
        self.assertFalse(Transaction.objects.filter(pk=self.mine.id).exists())
        self.assertEqual(Transaction.objects.get(amount=6110).category, 'Setup')
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, before + 7435)
        report = self._report(pk)
        self.assertEqual((report['splits'], report['extra'], report['differing']), ([], [], []))
        self.assertEqual(self._split(pk, split, 'rows').status_code, 400)   # a second click deletes nothing more

    def test_keep_my_entries_is_remembered_for_the_next_upload(self):
        from students.models import School
        a, b = School.objects.create(name='A', location='x'), School.objects.create(name='B', location='x')
        pk = self._entered_twice()
        self.mine.delete()
        mine = [self._expense('3720', 'Tablets and covers', school=a), self._expense('3715', 'Tablets and covers', school=b)]
        split, = self._report(pk)['splits']
        self.assertEqual(split['keep'], 'entries')     # the rows would lose the schools
        self.assertEqual(self._split(pk, split, 'entries').status_code, 200)
        self.assertFalse(Transaction.objects.filter(amount__in=[6110, 1325]).exists())
        self.assertEqual(Transaction.objects.filter(pk__in=[t.id for t in mine]).count(), 2)
        report = self._report(pk)
        self.assertEqual((report['splits'], report['extra']), ([], []))
        self.assertEqual([m['description'] for m in report['missing']], ['closing row'])

        again = self._start(self.FILE).data
        self.assertEqual(self._line(again, 'eleven tablets')['status'], 'matched')
        self.assertEqual([m['description'] for m in self._report(again['id'])['missing']], ['closing row'])
        # If an entry changes so the group no longer adds up, its rows are open again.
        mine[0].amount = D('3000')
        mine[0].save()
        self.assertEqual(len(self._report(again['id'])['missing']), 3)

    def test_rows_not_entered_yet_are_added(self):
        mine = self._expense('7435', 'Tablets with covers')
        pk = self._start(self.FILE).data['id']
        split, = self._report(pk)['splits']
        self.assertEqual([r['in_books'] for r in split['rows']], [False, False])
        self.assertEqual(self._split(pk, split, 'rows').status_code, 200)
        self.assertFalse(Transaction.objects.filter(pk=mine.id).exists())
        self.assertEqual(sorted(Transaction.objects.filter(category='Setup').values_list('amount', 'date')),
                         [(D('1325.00'), date(2025, 3, 12)), (D('6110.00'), date(2025, 3, 10))])
        self.assertEqual([m['description'] for m in self._report(pk)['missing']], ['closing row'])

    def test_separate_payments_is_remembered(self):
        pk = self._entered_twice()
        split, = self._report(pk)['splits']
        self.assertEqual(self._decide(pk, 'not_duplicate', split['entry_ids']).status_code, 200)
        self.assertEqual(self._report(pk)['splits'], [])
        self.assertEqual(self._split(pk, split, 'rows').status_code, 400)
        self.assertTrue(Transaction.objects.filter(pk=self.mine.id).exists())

    def test_keep_is_saved_counted_apart_and_undone(self):
        t = self._expense('250', 'Paid in cash')
        pk = self._start(self.FILE).data['id']
        difference = self._report(pk)['gap']['difference']
        self.assertEqual(self._decide(pk, 'keep', [t.id], reason='Receipt lost').status_code, 200)
        pk = self._start(self.FILE).data['id']          # a later upload still knows
        report = self._report(pk)
        self.assertEqual([(e['kept'], e['reason']) for e in report['extra']], [(True, 'Receipt lost')])
        self.assertEqual((report['gap']['kept'], report['gap']['extra'], report['gap']['difference']), (250.0, 0.0, difference))
        self._decide(pk, 'keep', [t.id], undo=True)
        self.assertEqual(self._report(pk)['gap']['extra'], 250.0)

    def test_decisions_are_checked(self):
        pk = self._start(self.FILE).data['id']
        elsewhere = Transaction.objects.create(date=date(2025, 3, 1), transaction_type='Income', amount=D('5'),
                                               category='Fee', to_account=self.cash)
        self.assertEqual(self._decide(pk, 'keep', [elsewhere.id]).status_code, 400)
        self.assertEqual(self._decide(pk, 'group', [elsewhere.id]).status_code, 400)
        self.assertEqual(self._decide(pk, 'keep', []).status_code, 400)
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self._decide(pk, 'keep', [elsewhere.id]).status_code, 403)


class TwoAccountSuggestionTests(TestCase):
    """New transfers and loans are suggested from past ones."""
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line

    FILE = (
        "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
        "01/03/2025,Fee Ali,5000.00,,15000.00\n"
        "10/03/2025,weekly cash for office use,,700.00,14300.00\n"
        "11/03/2025,loan from my friend,900.00,,15200.00\n"
        "12/03/2025,,,1234.00,13966.00\n"
    )

    def test_from_wording_and_amount(self):
        from finance.models import CategoryEntry
        CategoryEntry.objects.create(name='Loan Received', category_type='income')
        friend = Account.objects.create(account_name='Friend', account_type='Person')
        Transaction.objects.create(date=date(2025, 1, 5), transaction_type='Transfer', amount=D('300'), category='Transfer',
                                   from_account=self.bank, to_account=self.cash, notes='weekly cash for office')
        Transaction.objects.create(date=date(2025, 1, 6), transaction_type='Income', amount=D('100'), notes='loan from my friend',
                                   category='Loan Received', from_account=friend, to_account=self.bank)
        Transaction.objects.create(date=date(2025, 1, 7), transaction_type='Transfer', amount=D('1234'), category='Transfer',
                                   from_account=self.bank, to_account=self.cash, notes='')
        data = self._start(self.FILE).data
        got = [l['suggestion'] for l in data['lines'][1:]]
        self.assertEqual([(s['type'], s['counter_account_id']) for s in got],
                         [('Transfer', self.cash.id), ('Income', friend.id), ('Transfer', self.cash.id)])
        self.assertEqual(got[1]['category'], 'Loan Received')
        for s in got:
            self.assertIn('counter_account', [f['field'] for f in s['review']])   # the user confirms

    def test_the_files_own_type_wins(self):
        from .statement_matcher import apply_two_account
        like = {'type': 'Transfer', 'category': 'Transfer', 'counter_account_id': 2, 'counter_account_name': 'B', 'date': None}
        suggestion = {'type': 'Expense', 'counter_account_id': None}
        apply_two_account(suggestion, like, {'type': 'Expense'})
        self.assertEqual(suggestion, {'type': 'Expense', 'counter_account_id': None})


class UndoBulkAdjustTests(TestCase):
    setUp = ReconciliationFlowTests.setUp
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _report = FullReconciliationTests._report
    _expense = SplitAndKeepTests._expense
    _split = SplitAndKeepTests._split
    _entered_twice = SplitAndKeepTests._entered_twice
    FILE = SplitAndKeepTests.FILE

    def _post(self, pk, what, **body):
        return self.client.post(f'/api/ai/reconcile/{pk}/{what}/', {'confirm': True, **body}, format='json')

    def _state(self):
        from .models import ReconciliationMemory
        return (list(Transaction.objects.order_by('id').values()),
                list(ReconciliationLine.objects.order_by('id').values()),
                list(ReconciliationMemory.objects.values('kind', 'key', 'data')),
                list(Account.objects.order_by('id').values_list('account_name', 'current_balance')))

    def _undo(self, pk):
        return self._post(pk, 'undo', id=self._report(pk)['history'][0]['id'])

    def _check_undo(self, keep):
        pk = self._entered_twice()
        split, = self._report(pk)['splits']
        before = self._state()
        self.assertEqual(self._split(pk, split, keep).status_code, 200)
        self.assertNotEqual(self._state(), before)
        log = self._report(pk)['history'][0]['id']
        self.assertEqual(self._undo(pk).status_code, 200)
        self.assertEqual(self._state(), before)
        self.assertEqual(self._post(pk, 'undo', id=log).status_code, 400)    # only once
        self.assertEqual(self._state(), before)

    def test_undo_puts_everything_back(self):
        self._check_undo('rows')

    def test_undo_keep_my_entries(self):
        self._check_undo('entries')

    def test_undo_refused_after_a_later_change(self):
        pk = self._entered_twice()
        split, = self._report(pk)['splits']
        self._split(pk, split, 'entries')
        self.mine.refresh_from_db()
        line = ReconciliationLine.objects.filter(session=pk, pk=split['rows'][0]['line_id'])
        line.update(status='skipped')
        before = self._state()
        self.assertEqual(self._undo(pk).status_code, 400)
        self.assertEqual(self._state(), before)

    def test_undo_is_for_this_account_and_admins(self):
        pk = self._entered_twice()
        split, = self._report(pk)['splits']
        self._split(pk, split, 'rows')
        log = self._report(pk)['history'][0]['id']
        from .models import ReconciliationSession
        other = ReconciliationSession.objects.create(user=self.admin, account=self.cash)
        self.assertEqual(self._post(other.pk, 'undo', id=log).status_code, 400)
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self._post(pk, 'undo', id=log).status_code, 403)
        self.assertEqual(self._post(pk, 'bulk', action='keep', items=[1]).status_code, 403)

    def test_bulk_keep_skips_what_fails_and_is_undone_together(self):
        a, b = self._expense('250', 'One', 4), self._expense('333', 'Two', 5)
        pk = self._start(self.FILE).data['id']
        before = self._state()
        on_statement = Transaction.objects.get(notes='Fee Ali').id
        self.assertEqual(self._post(pk, 'bulk', action='keep', items=[a.id], confirm=False).status_code, 400)
        self.assertEqual(self._post(pk, 'bulk', action='delete', items=[a.id]).status_code, 400)
        res = self._post(pk, 'bulk', action='keep', items=[a.id, b.id, on_statement, 'x'], reason='Cash')
        self.assertEqual((res.data['bulk']['done'], len(res.data['bulk']['failed'])), (2, 2))
        self.assertEqual(res.data['history'][0]['label'], 'Kept 2 entries')
        self.assertEqual([e['reason'] for e in res.data['extra'] if e['id'] in (a.id, b.id) and e['kept']], ['Cash'] * 2)
        self._undo(pk)
        self.assertEqual(self._state(), before)

    def test_bulk_merge_splits(self):
        pk = self._entered_twice()
        split, = self._report(pk)['splits']
        before = self._state()
        item = {'keep': 'rows', 'entry_ids': [e['id'] for e in split['entries']], 'rows': split['rows']}
        res = self._post(pk, 'bulk', action='merge_splits', items=[item, item])
        self.assertEqual((res.data['bulk']['done'], len(res.data['bulk']['failed'])), (1, 1))
        self.assertEqual(res.data['splits'], [])
        self._undo(pk)
        self.assertEqual(self._state(), before)

    def test_bulk_add_takes_only_rows_with_nothing_to_check(self):
        data = self._start(self.FILE).data
        pk = data['id']
        rows = [l for l in data['lines'] if l['status'] == 'pending' and float(l['withdrawal'] or 0) > 0]
        ready, unsure = rows[0]['id'], rows[1]['id']
        ReconciliationLine.objects.filter(pk=ready).update(
            suggestion={'type': 'Expense', 'category': 'Other', 'review': []})
        ReconciliationLine.objects.filter(pk=unsure).update(
            suggestion={'type': 'Expense', 'category': 'Other', 'review': [{'field': 'category'}]})
        flags = {m['id']: m['ready'] for m in self._report(pk)['missing']}
        self.assertEqual((flags[ready], flags[unsure]), (True, False))
        count = Transaction.objects.count()
        res = self._post(pk, 'bulk', action='add_rows', items=[ready, unsure])
        self.assertEqual((res.data['bulk']['done'], [f['item'] for f in res.data['bulk']['failed']]), (1, [unsure]))
        self.assertEqual(Transaction.objects.count(), count + 1)
        self.assertEqual(self._undo(pk).status_code, 200)
        self.assertEqual(Transaction.objects.count(), count)

    def test_adjustment_is_known_later_and_can_be_taken_back(self):
        kept = self._expense('250', 'Paid in cash', 4)
        data = self._start(self.FILE).data
        pk = data['id']
        self._post(pk, 'decide', kind='keep', ids=[kept.id])
        ReconciliationLine.objects.filter(session=pk, status='pending').update(status='skipped')
        difference = self._report(pk)['gap']['difference']
        self.assertTrue(difference)
        self.assertEqual(self._post(pk, 'adjust', expected_difference=str(difference), date='2031-01-01').status_code, 400)
        period = self._report(pk)['period']
        res = self._post(pk, 'adjust', expected_difference=str(difference), date=period['from'], reason='Agreed with owner')
        self.assertEqual(res.status_code, 200, res.data)
        t = Transaction.objects.get(category='Reconciliation Adjustment')
        self.assertEqual(t.date.isoformat(), period['from'])
        self.assertTrue(t.notes.startswith('Agreed with owner'))

        report = self._report(pk)
        self.assertEqual((report['gap']['difference'], report['gap']['adjustments']), (0.0, -difference))
        self.assertEqual([e['id'] for e in report['adjustments']], [t.id])
        self.assertNotIn(t.id, [e['id'] for e in report['extra']])
        # A later upload does not list it as extra either.
        self._undo(pk)
        self.assertFalse(Transaction.objects.filter(pk=t.id).exists())
        self.assertFalse(self._report(pk)['has_adjustment'])
        self.assertEqual(self._report(pk)['gap']['difference'], difference)

    def test_adjustments_are_not_income_or_expense(self):
        from django.core.cache import cache
        cache.clear()
        before = self.client.get('/api/finance-summary/')
        self.assertEqual(before.status_code, 200)
        for category in ('Reconciliation Adjustment', 'Balance Adjustment'):
            Transaction.objects.create(date=date(2025, 3, 3), transaction_type='Income', amount=D('77'),
                                       category=category, to_account=self.bank)
            Transaction.objects.create(date=date(2025, 3, 3), transaction_type='Expense', amount=D('33'),
                                       category=category, from_account=self.bank)
        cache.clear()
        after = self.client.get('/api/finance-summary/')
        for key in ('income', 'expenses'):
            self.assertEqual(after.data[key], before.data[key])

    def test_finishing_with_a_difference_is_noted(self):
        from .models import ReconciliationSession
        self._expense('250', 'Paid in cash', 4)
        pk = self._start(self.FILE).data['id']
        ReconciliationLine.objects.filter(session=pk, status='pending').update(status='skipped')
        self.assertEqual(self._post(pk, 'complete').status_code, 200)
        notes = ReconciliationSession.objects.get(pk=pk).parse_notes
        self.assertTrue(notes[-1].startswith('Finished with a difference of PKR'))


class LearningTests(TestCase):
    _start = ReconciliationFlowTests._start
    _line = ReconciliationFlowTests._line
    _act = ReconciliationFlowTests._act

    def setUp(self):
        from finance.models import CategoryEntry
        ReconciliationFlowTests.setUp(self)
        for name, kind in (('Groceries', 'expense'), ('Loan Paid', 'expense'), ('Fee', 'income')):
            CategoryEntry.objects.create(name=name, category_type=kind)

    HEAD = "Date,Description,Amount Received,Amount Deducted,Net Balance\n"
    FIRST = HEAD + "10/04/2025,POS 4411 Al Madina # 8812345,,900.00,13100.00\n"
    NEXT = HEAD + "10/05/2025,POS 4411 Al Madina # 9954321,,750.00,12350.00\n"

    def _learned(self, account=None):
        return self.client.get('/api/ai/reconcile/learned/', {'account': (account or self.bank).id}).data

    def _teach(self, statement=None, **edits):
        """Enter one row, with a description of the user's own so past entries cannot explain the suggestion."""
        data = self._start(statement or self.FIRST).data
        res = self._act(data['id'], data['lines'][0]['id'], 'approve', {'notes': 'zz', **edits})
        self.assertEqual(res.status_code, 200, res.data)
        return data['id']

    def test_one_choice_is_suggested_next_time_with_the_reason(self):
        self._teach(category='Groceries')
        line = self._start(self.NEXT).data['lines'][0]
        self.assertEqual(line['suggestion']['category'], 'Groceries')
        reason = next(f['reason'] for f in line['suggestion']['review'] if f['field'] == 'category')
        self.assertIn('you chose: Groceries', reason)

    def test_numbers_direction_and_account_must_be_the_same(self):
        self._teach(category='Groceries')
        for row in ("10/05/2025,POS 7788 Al Madina # 9954321,,750.00,12350.00\n",
                    "10/05/2025,POS 4411 Al Madina # 9954321,750.00,,13850.00\n"):
            self.assertNotIn('learned', self._start(self.HEAD + row).data['lines'][0]['suggestion'])
        self.assertEqual(self._learned(self.cash), [])

    def test_transfer_and_lender_are_learned(self):
        self._teach(transaction_type='Transfer', counter_account_id=self.cash.id)
        s = self._start(self.NEXT).data['lines'][0]['suggestion']
        self.assertEqual((s['type'], s['counter_account_id']), ('Transfer', self.cash.id))
        self.assertEqual([f['field'] for f in s['review']].count('counter_account'), 1)
        # The newer choice wins, and says what came before.
        self._teach(self.FIRST.replace('900', '901').replace('13100', '13099'), transaction_type='Expense', category='Loan Paid', counter_account_id=self.cash.id)
        s = self._start(self.NEXT).data['lines'][0]['suggestion']
        self.assertEqual((s['type'], s['category'], s['counter_account_id']), ('Expense', 'Loan Paid', self.cash.id))
        self.assertIn('Before that you chose: Transfer with Cash Box', s['learned']['reason'])

    def test_deleted_account_is_not_suggested(self):
        other = Account.objects.create(account_name='Short Lived', account_type='Cash')
        self._teach(transaction_type='Transfer', counter_account_id=other.id)
        Transaction.objects.filter(to_account=other).delete()
        other.delete()
        self.assertEqual(self._start(self.NEXT).data['lines'][0]['suggestion']['type'], 'Expense')

    def test_school_is_learned(self):
        from students.models import School
        school = School.objects.create(name='Green Valley School')
        data = self._start(self.HEAD + "10/04/2025,Raast 2222 parents,900.00,,14900.00\n").data
        self._act(data['id'], data['lines'][0]['id'], 'approve', {'notes': 'zz', 'category': 'Fee', 'school_id': school.id})
        s = self._start(self.HEAD + "10/05/2025,Raast 2222 parents,500.00,,15400.00\n").data['lines'][0]['suggestion']
        self.assertEqual((s['category'], s['school_id']), ('Fee', school.id))

    def test_nothing_new_to_check_when_history_agrees(self):
        data = self._start(self.FIRST).data
        self._act(data['id'], data['lines'][0]['id'], 'approve', {'category': 'Groceries'})   # bank's own wording kept
        s = self._start(self.NEXT).data['lines'][0]['suggestion']
        self.assertIn('learned', s)
        self.assertEqual(s['review'], [])

    def test_view_and_forget(self):
        self._teach(category='Groceries')
        item, = self._learned()
        self.assertEqual((item['kind'], item['detail']), ('rule', 'Money out: Groceries'))
        count = Transaction.objects.count()
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.delete(f'/api/ai/reconcile/learned/{item["id"]}/').status_code, 403)
        self.assertEqual(self.client.get('/api/ai/reconcile/learned/', {'account': self.bank.id}).status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.delete(f'/api/ai/reconcile/learned/{item["id"]}/').status_code, 204)
        self.assertEqual(self.client.delete(f'/api/ai/reconcile/learned/{item["id"]}/').status_code, 404)
        self.assertEqual((self._learned(), Transaction.objects.count()), ([], count))
        self.assertNotIn('learned', self._start(self.NEXT).data['lines'][0]['suggestion'])

    def test_kept_entry_is_listed(self):
        t = Transaction.objects.get(notes='Fee Ali')
        pk = self._start(self.FIRST).data['id']
        self.client.post(f'/api/ai/reconcile/{pk}/decide/', {'kind': 'keep', 'ids': [t.id], 'reason': 'Cash'}, format='json')
        item, = self._learned()
        self.assertEqual((item['kind'], item['detail']), ('keep', 'Cash'))
        self.assertIn('Fee Ali', item['title'])

    def test_undo_forgets_what_it_learned_unless_learned_again(self):
        from .models import ReconciliationSession
        from .reconciliation import approve_line
        from .undo import history, recorded, undo
        pk = self._start(self.FIRST).data['id']
        session = ReconciliationSession.objects.get(pk=pk)
        with recorded(session, self.admin, 'x'):
            approve_line(session, session.lines.get().pk, {'category': 'Groceries'})
        self.assertEqual(len(self._learned()), 1)
        undo(session, self.admin, history(self.bank.id)[0]['id'])
        self.assertEqual(self._learned(), [])

    def test_past_choices_are_learned_once(self):
        from importlib import import_module

        from django.apps import apps

        from .models import ReconciliationMemory
        self._teach(category='Groceries')
        ReconciliationMemory.objects.all().delete()
        for _ in range(2):
            import_module('ai.migrations.0005_learned_rules').learn_from_past(apps, None)
        self.assertEqual([i['detail'] for i in self._learned()], ['Money out: Groceries'])
