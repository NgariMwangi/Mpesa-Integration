import os
from unittest.mock import patch
from test_root_app import AppTests
from database import Transaction

@patch.dict(os.environ, {'ADMIN_API_KEY':'admin-test'})
class TenantTests(AppTests):
    def test_tenant_isolation_fees_and_reconciliation(self):
        admin={'X-Admin-Key':'admin-test'}
        first=self.client.post('/v1/organizations', headers=admin, json={'name':'One','prefix':'ONE'}).json()
        second=self.client.post('/v1/organizations', headers=admin, json={'name':'Two','prefix':'TWO'}).json()
        self.assertNotEqual(first['c2b_api_key'], first['b2c_api_key'])
        self.session.add(Transaction(transaction_number='receipt', trans_amount=100.0, first_name='', trans_time='2026', account_reference='ONE-INV'))
        self.session.commit()
        self.assertEqual(self.client.post('/v1/organizations/2/reconcile-deposit',headers=admin,json={'receipt':'receipt'}).status_code,409)
        self.assertEqual(self.client.post('/v1/organizations/1/reconcile-deposit',headers=admin,json={'receipt':'receipt'}).status_code,200)
        self.assertEqual(self.client.post('/v1/organizations/1/reconcile-deposit',headers=admin,json={'receipt':'receipt'}).status_code,200)
        one={'X-API-Key':first['c2b_api_key']}; two={'X-API-Key':second['c2b_api_key']}
        self.assertEqual(self.client.get('/v1/balance',headers=one).json()['available_cents'],10000)
        self.assertEqual(self.client.get('/v1/balance',headers=two).json()['available_cents'],0)
        self.assertEqual(len(self.client.get('/v1/deposits',headers=one).json()),1)
        self.assertEqual(self.client.get('/v1/deposits',headers={'X-API-Key':first['b2c_api_key']}).status_code,403)
        bands=[{'min_cents':1000,'max_cents':100000,'fee_cents':500}]
        self.assertEqual(self.client.put('/v1/fees/safaricom',headers=admin,json=bands).status_code,200)
        self.assertEqual(self.client.put('/v1/fees/1',headers=admin,json=[{**bands[0],'fee_cents':1000}]).status_code,200)
        quote=self.client.get('/v1/payout-quote?amount_cents=5000',headers={'X-API-Key':first['b2c_api_key']}).json()
        self.assertEqual(quote['total_cents'],6500)
        self.assertEqual(self.client.post('/v1/payout-reservations',headers={'X-API-Key':first['b2c_api_key']},json={'phone_number':'254712345678','amount_cents':5000,'idempotency_key':'1'}).status_code,503)

    def test_fee_ranges_cannot_overlap(self):
        headers={'X-Admin-Key':'admin-test'}
        bands=[{'min_cents':100,'max_cents':500,'fee_cents':0},{'min_cents':500,'max_cents':900,'fee_cents':0}]
        self.assertEqual(self.client.put('/v1/fees/safaricom',headers=headers,json=bands).status_code,422)

    def test_safaricom_preset_boundaries_and_no_automatic_overwrite(self):
        admin = {'X-Admin-Key': 'admin-test'}
        old = [{'min_cents': 1000, 'max_cents': 10000, 'fee_cents': 123}]
        self.assertEqual(self.client.put('/v1/fees/safaricom', headers=admin, json=old).status_code, 200)
        self.assertEqual(self.client.get('/v1/fees/presets/safaricom-b2c').status_code, 401)
        response = self.client.get('/v1/fees/presets/safaricom-b2c', headers=admin)
        self.assertEqual(response.status_code, 200)
        bands = response.json()['bands']
        self.assertEqual(self.client.get('/v1/fees/safaricom', headers=admin).json(), old)
        self.assertEqual(self.client.put('/v1/fees/safaricom', headers=admin, json=bands).status_code, 200)
        def charge(kes):
            matching = [b['fee_cents'] for b in bands if b['min_cents'] <= kes * 100 <= b['max_cents']]
            self.assertEqual(len(matching), 1)
            return matching[0]
        self.assertEqual([charge(x) for x in (10, 49, 50, 100, 101, 500, 1500, 1501, 250000)],
                         [0, 0, 0, 0, 500, 500, 500, 900, 1300])

    def test_admin_statement_is_scoped_and_requires_admin_key(self):
        admin = {'X-Admin-Key': 'admin-test'}
        first = self.client.post('/v1/organizations', headers=admin, json={'name': 'One', 'prefix': 'ONE'}).json()
        second = self.client.post('/v1/organizations', headers=admin, json={'name': 'Two', 'prefix': 'TWO'}).json()
        self.session.add(Transaction(transaction_number='statement-receipt', trans_amount=100.0, first_name='', trans_time='2026', account_reference='ONE-INV'))
        self.session.commit()
        self.assertEqual(self.client.post('/v1/organizations/1/reconcile-deposit', headers=admin, json={'receipt': 'statement-receipt'}).status_code, 200)
        self.assertEqual(self.client.get('/v1/organizations/1/statement').status_code, 401)
        self.assertEqual(self.client.get('/v1/organizations/1/statement', headers={'X-API-Key': second['c2b_api_key']}).status_code, 401)
        statement = self.client.get('/v1/organizations/1/statement', headers=admin).json()
        self.assertEqual(statement['available_cents'], 10000)
        self.assertEqual(statement['entries'][0]['reference'], 'statement-receipt')
        self.assertEqual(self.client.get('/v1/organizations/2/statement', headers=admin).json()['entries'], [])
        self.assertEqual(self.client.get('/v1/organizations/1/statement?limit=101', headers=admin).status_code, 422)

    def test_unseparated_reference_can_be_reconciled_once(self):
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'CSC', 'prefix': 'CSC'}).json()
        self.session.add(Transaction(transaction_number='CSC-RECEIPT', trans_amount=5.0, first_name='', trans_time='2026', account_reference='csc1002'))
        self.session.commit()
        url = f"/v1/organizations/{org['id']}/reconcile-deposit"
        self.assertEqual(self.client.post(url, headers=admin, json={'receipt': 'CSC-RECEIPT'}).status_code, 200)
        self.assertEqual(self.client.post(url, headers=admin, json={'receipt': 'CSC-RECEIPT'}).status_code, 200)
        statement = self.client.get(f"/v1/organizations/{org['id']}/statement", headers=admin).json()
        self.assertEqual(statement['available_cents'], 500)
        self.assertEqual(len(statement['entries']), 1)

    def test_ambiguous_unseparated_reference_is_not_credited(self):
        admin = {'X-Admin-Key': 'admin-test'}
        first = self.client.post('/v1/organizations', headers=admin, json={'name': 'First', 'prefix': 'CSC'}).json()
        second = self.client.post('/v1/organizations', headers=admin, json={'name': 'Second', 'prefix': 'CSC1'}).json()
        self.session.add(Transaction(transaction_number='AMBIGUOUS', trans_amount=5.0, first_name='', trans_time='2026', account_reference='csc1002'))
        self.session.commit()
        for org in (first, second):
            response = self.client.post(f"/v1/organizations/{org['id']}/reconcile-deposit", headers=admin, json={'receipt': 'AMBIGUOUS'})
            self.assertEqual(response.status_code, 409)
            self.assertEqual(self.client.get(f"/v1/organizations/{org['id']}/statement", headers=admin).json()['available_cents'], 0)

    @patch.dict(os.environ, {"QUERY_C2B_STATUS": "false"})
    def test_notification_stays_pending_and_never_credits_without_verification(self):
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'CSC', 'prefix': 'CSC'}).json()
        body = {'TransID': 'PULLTEST1', 'TransAmount': '5.00', 'TransTime': '20261223000000', 'BillRefNumber': 'csc1002', 'FirstName': 'Test'}
        self.assertEqual(self.client.post('/confirmationurl', json=body).status_code, 200)
        self.assertEqual(self.client.post('/confirmationurl', json=body).status_code, 200)
        self.assertEqual(self.client.get('/v1/balance', headers={'X-API-Key': org['c2b_api_key']}).json()['available_cents'], 0)
        pending = self.client.get('/v1/deposit-review', headers=admin).json()
        self.assertEqual(len(pending), 1)
        self.assertEqual((pending[0]['status'], pending[0]['amount_cents'], pending[0]['organization_id']), ('PENDING', 500, org['id']))
        self.assertEqual(self.client.get('/v1/deposit-review').status_code, 401)
        body['TransAmount'] = '6.00'
        self.assertEqual(self.client.post('/confirmationurl', json=body).status_code, 200)
        self.assertEqual(self.client.get('/v1/deposit-review', headers=admin).json()[0]['status'], 'REVIEW')
        self.assertEqual(self.client.get('/v1/balance', headers={'X-API-Key': org['c2b_api_key']}).json()['available_cents'], 0)

    @patch.dict(os.environ, {"QUERY_C2B_STATUS": "true", "TEST_UNAUTHENTICATED_AUTO_CREDIT": "true"})
    @patch('main.query_transaction_status')
    def test_test_status_credits_once_and_failed_result_does_not_credit(self, query):
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'CSC', 'prefix': 'CSC'}).json()
        confirmation = {'TransID': 'TEST123', 'TransAmount': '5.00', 'TransTime': '20261223000000', 'BillRefNumber': 'CSC1002'}
        self.assertEqual(self.client.post('/confirmationurl', json=confirmation).status_code, 200)
        result = {'Result': {'ResultCode': 0, 'ResultParameters': {'ResultParameter': [{'Key': 'ReceiptNo', 'Value': 'TEST123'}]}}}
        self.assertEqual(self.client.post('/resulturl', json={'Result': {'ResultCode': 1}}).status_code, 200)
        self.assertEqual(self.client.get('/v1/balance', headers={'X-API-Key': org['c2b_api_key']}).json()['available_cents'], 0)
        self.assertEqual(self.client.post('/resulturl', json=result).status_code, 200)
        self.assertEqual(self.client.post('/resulturl', json=result).status_code, 200)
        statement = self.client.get(f"/v1/organizations/{org['id']}/statement", headers=admin).json()
        self.assertEqual(statement['available_cents'], 500)
        self.assertEqual(len(statement['entries']), 1)
        self.assertEqual(statement['entries'][0]['reference'], 'TEST123')

    @patch.dict(os.environ, {"QUERY_C2B_STATUS": "false", "TEST_UNAUTHENTICATED_AUTO_CREDIT": "false"})
    def test_auto_credit_disabled_by_default(self):
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'CSC', 'prefix': 'CSC'}).json()
        self.client.post('/confirmationurl', json={'TransID': 'TEST456', 'TransAmount': '5', 'TransTime': '2026', 'BillRefNumber': 'CSC1002'})
        result = {'Result': {'ResultCode': 0, 'ResultParameters': {'ResultParameter': [{'Key': 'ReceiptNo', 'Value': 'TEST456'}]}}}
        self.client.post('/resulturl', json=result)
        self.assertEqual(self.client.get('/v1/balance', headers={'X-API-Key': org['c2b_api_key']}).json()['available_cents'], 0)

    def test_statement_running_balances_paginate_and_show_provider_time(self):
        from database import TenantEntry
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'One', 'prefix': 'ONE'}).json()
        self.session.add(Transaction(transaction_number='TIME123', trans_amount=5, first_name='Jane', full_name='Jane Doe', phone_number='254700000000', trans_time='20261224111719', account_reference='ONE100'))
        self.session.add_all([TenantEntry(organization_id=org['id'], kind='DEPOSIT', reference='TIME123', amount_cents=500), TenantEntry(organization_id=org['id'], kind='PAYOUT_RESERVATION', reference='1', amount_cents=-200), TenantEntry(organization_id=org['id'], kind='DEPOSIT', reference='MISSING', amount_cents=100)])
        self.session.commit()
        url = f"/v1/organizations/{org['id']}/statement"
        first = self.client.get(url + '?limit=1', headers=admin).json()['entries'][0]
        second = self.client.get(url + '?limit=1&offset=1', headers=admin).json()['entries'][0]
        third = self.client.get(url + '?limit=1&offset=2', headers=admin).json()['entries'][0]
        self.assertEqual([first['balance_cents'], second['balance_cents'], third['balance_cents']], [400, 300, 500])
        self.assertIsNone(first['transaction_at'])
        self.assertEqual(third['transaction_at'], '2026-12-24T11:17:19+03:00')
        self.assertEqual((third['full_name'], third['phone_number']), ('Jane Doe', '254700000000'))
        self.assertIsNone(first['full_name'])
        self.assertIsNone(first['phone_number'])
        tenant = self.client.get('/v1/ledger?limit=1&offset=2', headers={'X-API-Key': org['c2b_api_key']}).json()[0]
        self.assertEqual((tenant['full_name'], tenant['phone_number']), ('Jane Doe', '254700000000'))
        self.assertEqual(tenant['balance_cents'], 500)
        self.assertEqual(tenant['transaction_at'], third['transaction_at'])

    def test_statement_orders_by_payment_time_across_pages(self):
        from database import TenantEntry
        from datetime import datetime
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'One', 'prefix': 'ONE'}).json()
        self.session.add_all([Transaction(transaction_number='NEW', trans_amount=5, first_name='', trans_time='20261224120000', account_reference='ONE100'), Transaction(transaction_number='OLD', trans_amount=2, first_name='', trans_time='20261223120000', account_reference='ONE100')])
        self.session.add_all([TenantEntry(organization_id=org['id'], kind='DEPOSIT', reference='NEW', amount_cents=500, created_at=datetime(2026,12,24,10)), TenantEntry(organization_id=org['id'], kind='DEPOSIT', reference='OLD', amount_cents=200, created_at=datetime(2026,12,24,11))])
        self.session.commit()
        url = f"/v1/organizations/{org['id']}/statement"
        first = self.client.get(url+'?limit=1', headers=admin).json()['entries'][0]
        second = self.client.get(url+'?limit=1&offset=1', headers=admin).json()['entries'][0]
        self.assertEqual((first['reference'], second['reference']), ('NEW', 'OLD'))
        self.assertEqual((first['balance_cents'], second['balance_cents']), (500, 700))

    def test_statement_date_filter_uses_eat_and_preserves_running_balance(self):
        from database import TenantEntry
        from datetime import datetime
        admin = {'X-Admin-Key': 'admin-test'}
        org = self.client.post('/v1/organizations', headers=admin, json={'name': 'One', 'prefix': 'ONE'}).json()
        self.session.add(Transaction(transaction_number='DATE1', trans_amount=5, first_name='', trans_time='20261224000000', account_reference='ONE100'))
        self.session.add_all([TenantEntry(organization_id=org['id'], kind='PAYOUT_RELEASE', reference='old', amount_cents=100, created_at=datetime(2026,12,22,12)), TenantEntry(organization_id=org['id'], kind='DEPOSIT', reference='DATE1', amount_cents=500, created_at=datetime(2026,12,25,12)), TenantEntry(organization_id=org['id'], kind='PAYOUT_RELEASE', reference='late', amount_cents=200, created_at=datetime(2026,12,24,20,59,59)), TenantEntry(organization_id=org['id'], kind='PAYOUT_RELEASE', reference='next', amount_cents=300, created_at=datetime(2026,12,24,21,0,0))])
        self.session.commit()
        url = f"/v1/organizations/{org['id']}/statement?start_date=2026-12-24&end_date=2026-12-24"
        result = self.client.get(url, headers=admin).json()
        self.assertEqual([x['reference'] for x in result['entries']], ['late', 'DATE1'])
        self.assertEqual([x['balance_cents'] for x in result['entries']], [800, 600])
        self.assertEqual(result['available_cents'], 1100)
        tenant = self.client.get('/v1/ledger?start_date=2026-12-24&end_date=2026-12-24', headers={'X-API-Key': org['c2b_api_key']}).json()
        self.assertEqual([x['reference'] for x in tenant], ['late', 'DATE1'])
        self.assertEqual(self.client.get(f"/v1/organizations/{org['id']}/statement?start_date=2026-12-25&end_date=2026-12-24", headers=admin).status_code, 422)
        self.assertEqual(self.client.get(f"/v1/organizations/{org['id']}/statement?start_date=invalid", headers=admin).status_code, 422)
