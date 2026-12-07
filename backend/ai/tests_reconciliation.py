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
