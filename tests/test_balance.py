import os
import unittest
from unittest.mock import patch
from test_root_app import AppTests
from database import BalanceQuery

CONFIG = {"B2C_API_KEY": "b2c-test", "INITIATOR_NAME": "testapi", "SECURITY_CREDENTIAL": "credential", "BALANCE_RESULT_URL": "https://example.com/balance/result", "BALANCE_TIMEOUT_URL": "https://example.com/balance/timeout"}


@patch.dict(os.environ, CONFIG)
class BalanceTests(AppTests):
    def setUp(self):
        super().setUp()
        self.balance_headers = {"X-B2C-API-Key": "b2c-test"}

    @patch('main.authenticator', return_value='token')
    @patch('main.request_json', return_value={'ResponseCode': '0', 'ConversationID': 'conv-1', 'OriginatorConversationID': 'origin-1'})
    def test_query_and_success_callback(self, request, auth):
        response = self.client.post('/balance', headers=self.balance_headers)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()['status'], 'PENDING')
        query_id = response.json()['query_id']
        body = request.call_args.kwargs['json']
        self.assertEqual(body['ResultURL'], 'https://example.com/balance/result/' + query_id)
        self.assertEqual(body['PartyA'], os.environ['BUSINESS_SHORTCODE'])
        payload = {'Result': {'ConversationID': 'conv-1', 'ResultCode': 0, 'ResultDesc': 'Success', 'ResultParameters': {'ResultParameter': [{'Key': 'AccountBalance', 'Value': 'Working Account|KES|100.00|0.00|100.00'}]}}}
        self.assertEqual(self.client.post('/balance/result/' + query_id, json=payload).status_code, 200)
        self.assertEqual(self.client.post('/balance/result/' + query_id, json=payload).status_code, 200)
        result = self.client.get('/balance/' + query_id, headers=self.balance_headers).json()
        self.assertEqual(result['status'], 'SUCCESS')
        self.assertIn('100.00', result['account_balance'])
        self.assertEqual(self.client.get('/balance/' + query_id).status_code, 401)

    @patch('main.authenticator', return_value='token')
    @patch('main.request_json', return_value={'ResponseCode': '0', 'ConversationID': 'conv-1'})
    def test_failed_missing_balance_and_timeout(self, request, auth):
        query_id = self.client.post('/balance', headers=self.balance_headers).json()['query_id']
        self.assertEqual(self.client.post('/balance/result/' + query_id, json={'Result': {'ConversationID': 'wrong', 'ResultCode': 0}}).status_code, 409)
        self.assertEqual(self.client.post('/balance/result/' + query_id, json={'Result': {'ConversationID': 'conv-1', 'ResultCode': 0}}).status_code, 200)
        self.assertEqual(self.client.get('/balance/' + query_id, headers=self.balance_headers).json()['status'], 'INCOMPLETE')
        second = self.client.post('/balance', headers=self.balance_headers).json()['query_id']
        self.assertEqual(self.client.post('/balance/timeout/' + second, json={'Result': {}}).status_code, 200)
        self.assertEqual(self.client.get('/balance/' + second, headers=self.balance_headers).json()['status'], 'UNKNOWN')
        third = self.client.post('/balance', headers=self.balance_headers).json()['query_id']
        self.assertEqual(self.client.post('/balance/result/' + third, json={'Result': {'ResultCode': 2001, 'ResultDesc': 'Invalid initiator'}}).status_code, 200)
        self.assertEqual(self.client.get('/balance/' + third, headers=self.balance_headers).json()['status'], 'FAILED')


if __name__ == '__main__':
    unittest.main()
