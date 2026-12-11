from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from finance.models import Account, Transaction
from students.models import CustomUser

D = Decimal


class LedgerEditDeleteTests(TestCase):
    """The ledger's Edit / Delete buttons use the per-type endpoints; balances must follow."""

    def setUp(self):
        self.user = CustomUser.objects.create_user(username='boss', password='x', role='Admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.bank = Account.objects.create(account_name='Bank Test', account_type='Bank', current_balance=D('10000'))
        self.cash = Account.objects.create(account_name='Cash Box', account_type='Cash', current_balance=D('0'))
        self.rent = Transaction.objects.create(date=date(2026, 3, 2), transaction_type='Expense', amount=D('3000'),
                                               category='Rent', from_account=self.bank, notes='March rent')

    def _balances(self):
        self.bank.refresh_from_db()
        self.cash.refresh_from_db()
        return self.bank.current_balance, self.cash.current_balance

    def test_ledger_rows_carry_what_the_edit_form_needs(self):
        res = self.client.get('/api/ledger/', {'account': self.bank.id})
        self.assertEqual(res.status_code, 200)
        row = res.data['rows'][0]
        self.assertEqual((row['id'], row['from_account_id'], row['to_account_id'], row['amount']),
                         (self.rent.id, self.bank.id, None, 3000.0))

    def test_edit_amount_and_turn_expense_into_transfer(self):
        self.assertEqual(self._balances(), (D('7000'), D('0')))
        payload = {'date': '2026-03-02', 'transaction_type': 'Transfer', 'amount': '3500.00', 'category': 'Transfer',
                   'notes': 'to cash', 'school': None, 'from_account': self.bank.id, 'to_account': self.cash.id}
        res = self.client.put(f'/api/expense/{self.rent.id}/', payload, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self._balances(), (D('6500'), D('3500')))

    def test_delete_restores_the_balance(self):
        res = self.client.delete(f'/api/expense/{self.rent.id}/')
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Transaction.objects.filter(pk=self.rent.id).exists())
        self.assertEqual(self._balances(), (D('10000'), D('0')))


class LedgerExportTests(TestCase):
    """The Excel export must carry exactly the numbers the ledger screen shows."""

    def setUp(self):
        self.user = CustomUser.objects.create_user(username='boss2', password='x', role='Admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.bank = Account.objects.create(account_name='Bank Test', account_type='Bank', current_balance=D('0'))
        Transaction.objects.create(date=date(2026, 1, 5), transaction_type='Income', amount=D('5000'),
                                   category='School Invoice', to_account=self.bank)
        Transaction.objects.create(date=date(2026, 2, 10), transaction_type='Expense', amount=D('1200'),
                                   category='Rent', from_account=self.bank, notes='Feb rent')
        Transaction.objects.create(date=date(2026, 3, 1), transaction_type='Income', amount=D('800'),
                                   category='School Invoice', to_account=self.bank)

    def _sheet(self, params):
        from io import BytesIO
        from openpyxl import load_workbook
        res = self.client.get('/api/ledger/export/', params)
        self.assertEqual(res.status_code, 200)
        self.assertIn('attachment; filename="Ledger_', res['Content-Disposition'])
        return load_workbook(BytesIO(res.content)).active

    def test_export_matches_ledger_for_a_range(self):
        params = {'account': self.bank.id, 'start_date': '2026-02-01', 'end_date': '2026-02-28'}
        data = self.client.get('/api/ledger/', params).data
        ws = self._sheet(params)
        rows = [r for r in ws.iter_rows(values_only=True)]
        opening = next(r for r in rows if r[2] == 'Opening balance')
        totals = next(r for r in rows if r[2] == 'Totals / Closing balance')
        self.assertEqual(opening[8], data['opening_balance'])      # 5000 carried in
        self.assertEqual(totals[6:9], (data['total_withdrawal'], data['total_deposit'], data['closing_balance']))
        self.assertEqual(totals[6:9], (1200, 0, 3800))
        body = [r for r in rows if r[1] == 'Expense']
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0][5], 'Feb rent')

    def test_all_time_export_and_filename(self):
        res = self.client.get('/api/ledger/export/', {'account': 'all'})
        self.assertIn('All-Time.xlsx', res['Content-Disposition'])
        ws = self._sheet({'account': 'all'})
        totals = next(r for r in ws.iter_rows(values_only=True) if r[2] == 'Totals / Closing balance')
        self.assertEqual(totals[8], 4600)

    def test_bad_params_are_400_not_500(self):
        self.assertEqual(self.client.get('/api/ledger/export/', {'account': 'abc'}).status_code, 400)
        self.assertEqual(self.client.get('/api/ledger/', {'start_date': '03/01/2026'}).status_code, 400)
