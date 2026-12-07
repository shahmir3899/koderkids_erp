"""User-chosen columns for spreadsheet statements (see ai/column_mapping.py)."""

import json
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from finance.models import Account
from students.models import CustomUser

from .column_mapping import MappingError, parse_mapped, preview

D = Decimal

# One signed amount column where a positive amount RAISES the balance, plus Hysab-style extras.
SIGNED = [
    ['Voucher Type', 'Voucher Date', 'Voucher Amount', 'Description', 'Balance', 'Account Name',
     'Travel Currency Amount'],
    ['Transfer', '23/09/2024', 500, 'sim', 500, 'Petty Wallet', 0],
    ['Expense', '01/10/2024', -200, 'tea', 300, None, 0],
    ['Income', '07/10/2024', 1000, 'fee', 1300, None, 0],
]
DEBIT_CREDIT = [
    ['Statement of account', None, None, None, None],
    ['Txn Date', 'Particulars', 'Debit', 'Credit', 'Balance'],
    ['01/03/2025', 'Opening', None, None, '1,000.00'],
    ['02/03/2025', 'Rent', '300.00', None, '700.00'],
    ['03/03/2025', 'Fee', None, '500.00', '1,200.00'],
]


class ColumnMappingTests(SimpleTestCase):
    def test_preview_finds_header_and_guesses_signed_layout(self):
        p = preview(SIGNED)
        self.assertEqual(p['header_row'], 0)
        self.assertEqual(p['row_count'], 3)
        self.assertEqual({k: p['guess'][k] for k in ('layout', 'date', 'amount', 'balance')},
                         {'layout': 'signed', 'date': 1, 'amount': 2, 'balance': 4})

    def test_preview_guesses_debit_credit_below_a_title_row(self):
        g = preview(DEBIT_CREDIT)['guess']
        self.assertEqual((g['header_row'], g['layout'], g['debit'], g['credit'], g['balance']),
                         (1, 'debit_credit', 2, 3, 4))

    def test_signed_with_balance_works_out_the_sign(self):
        mapping = {'header_row': 0, 'layout': 'signed', 'type_mode': 'direction', 'date': 1, 'description': [3], 'amount': 2,
                   'balance': 4, 'positive': 'auto'}
        result = parse_mapped(SIGNED, mapping)
        txns = result['transactions']
        self.assertEqual([(t['deposit'], t['withdrawal']) for t in txns],
                         [(D('500'), D('0')), (D('0'), D('200')), (D('1000'), D('0'))])
        self.assertTrue(all(t['balance_ok'] is not False for t in txns))
        self.assertEqual(result['closing_balance'], D('1300'))
        self.assertIn('money in', result['parse_notes'][0])
        self.assertEqual([t['type_rule']['type'] for t in txns], ['Income', 'Expense', 'Income'])
        self.assertFalse(txns[0].get('direction_from_sign'))

    def test_signed_sign_can_be_set_by_the_user(self):
        mapping = {'header_row': 0, 'layout': 'signed', 'type_mode': 'direction', 'date': 1, 'description': [3], 'amount': 2,
                   'balance': None, 'positive': 'out'}
        txns = parse_mapped(SIGNED, mapping)['transactions']
        self.assertEqual(txns[0]['withdrawal'], D('500'))
        self.assertTrue(all(t['direction_from_sign'] for t in txns))

    def test_debit_credit_balance(self):
        mapping = {'header_row': 1, 'layout': 'debit_credit', 'type_mode': 'direction', 'date': 0, 'description': [1], 'debit': 2,
                   'credit': 3, 'balance': 4}
        txns = parse_mapped(DEBIT_CREDIT, mapping)['transactions']
        self.assertEqual([(t['description'], t['deposit'], t['withdrawal']) for t in txns],
                         [('Rent', D('0'), D('300.00')), ('Fee', D('500.00'), D('0'))])
        self.assertTrue(all(t['balance_ok'] for t in txns))

    def test_missing_column_is_a_clear_error(self):
        with self.assertRaisesMessage(MappingError, 'Choose the debit column.'):
            parse_mapped(DEBIT_CREDIT, {'header_row': 1, 'layout': 'debit_credit', 'type_mode': 'direction', 'date': 0, 'credit': 3})


class ColumnMappingApiTests(TestCase):
    CSV = ('Voucher Type,Voucher Date,Voucher Amount,Description,Balance\n'
           'Transfer,23/09/2024,500,sim,500\n'
           'Expense,01/10/2024,-200,tea,300\n')

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(CustomUser.objects.create_user(username='boss', password='x', role='Admin'))
        self.account = Account.objects.create(account_name='Wallet', account_type='Cash', current_balance=D('0'))

    def _file(self, name='ledger.csv'):
        return SimpleUploadedFile(name, self.CSV.encode(), content_type='text/csv')

    def test_columns_then_start_with_mapping(self):
        res = self.client.post('/api/ai/reconcile/columns/', {'file': self._file()}, format='multipart')
        self.assertEqual(res.status_code, 200, res.data)
        mapping = {**res.data['guess'], 'type_mode': 'direction'}
        self.assertEqual(mapping['amount'], 2)
        self.assertEqual(res.data['columns'][0]['values'], ['Expense', 'Transfer'])
        res = self.client.post('/api/ai/reconcile/start/', {
            'file': self._file(), 'account_id': self.account.id, 'mapping': json.dumps(mapping),
        }, format='multipart')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual([(l['deposit'], l['withdrawal']) for l in res.data['lines']], [(500.0, 0.0), (0.0, 200.0)])

    def test_bad_mapping_is_a_400(self):
        res = self.client.post('/api/ai/reconcile/start/', {
            'file': self._file(), 'account_id': self.account.id, 'mapping': json.dumps({'layout': 'signed', 'header_row': 0}),
        }, format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertIn('Choose the date column', res.data['error'])

    def test_columns_rejects_pdf(self):
        res = self.client.post('/api/ai/reconcile/columns/', {'file': self._file('s.pdf')}, format='multipart')
        self.assertEqual(res.status_code, 400)


class InverseSignTests(SimpleTestCase):
    MAPPING = {'header_row': 0, 'layout': 'signed', 'type_mode': 'direction', 'date': 1, 'description': [3],
               'amount': 2, 'balance': 4}

    def test_the_users_sign_wins_over_the_balance_column(self):
        result = parse_mapped(SIGNED, {**self.MAPPING, 'positive': 'out'})
        txns = result['transactions']
        self.assertEqual([(t['deposit'], t['withdrawal']) for t in txns],
                         [(D('0'), D('500')), (D('200'), D('0')), (D('0'), D('1000'))])
        self.assertEqual([t['type_rule']['type'] for t in txns], ['Expense', 'Income', 'Expense'])
        self.assertEqual(result['closing_balance'], D('-1300'))
        self.assertFalse(any(t['balance_ok'] is False for t in txns))

    def test_a_sign_that_agrees_leaves_the_balance_alone(self):
        self.assertEqual(parse_mapped(SIGNED, {**self.MAPPING, 'positive': 'in'})['closing_balance'], D('1300'))


class TypeRuleTests(SimpleTestCase):
    BASE = {'header_row': 0, 'layout': 'signed', 'date': 1, 'description': [3], 'amount': 2, 'balance': 4,
            'positive': 'auto'}

    def test_type_rule_is_required(self):
        with self.assertRaisesMessage(MappingError, 'Choose how the type'):
            parse_mapped(SIGNED, self.BASE)

    def test_ask_leaves_the_type_open(self):
        txns = parse_mapped(SIGNED, {**self.BASE, 'type_mode': 'ask'})['transactions']
        self.assertTrue(all(t['type_rule'] == {'type': None} for t in txns))

    def test_column_values_are_mapped_by_the_user(self):
        mapping = {**self.BASE, 'type_mode': 'column', 'type_column': 0, 'type_values': {
            'Transfer': {'type': 'Transfer', 'counter_account_id': 7}, 'Expense': {'type': 'Expense'}}}
        rules = [t['type_rule'] for t in parse_mapped(SIGNED, mapping)['transactions']]
        self.assertEqual(rules[0], {'type': 'Transfer', 'counter_account_id': 7, 'source': 'Transfer'})
        self.assertEqual(rules[1]['type'], 'Expense')
        self.assertIsNone(rules[2]['type'])   # "Income" was left as "Ask me"
