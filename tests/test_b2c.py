import os
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from test_root_app import AppTests
from database import B2CPayout

CONFIG = {"B2C_ENABLED": "true", "B2C_API_KEY": "b2c-test", "B2C_MAX_AMOUNT": "500", "INITIATOR_NAME": "testapi", "SECURITY_CREDENTIAL": "credential", "B2C_RESULT_URL": "https://example.com/b2c/result", "B2C_TIMEOUT_URL": "https://example.com/b2c/timeout"}


@patch.dict(os.environ, CONFIG)
class B2CTests(AppTests):
    def setUp(self):
        super().setUp()
        self.b2c_headers = {"X-B2C-API-Key": "b2c-test", "Idempotency-Key": "order-1"}
        self.body = {"phone_number": "254712345678", "amount": 100, "remarks": "Test"}

    @patch('main.authenticator', return_value='token')
    @patch('main.request_json', return_value={"ResponseCode": "0", "ConversationID": "conv-1"})
    def test_payout_idempotency_and_result(self, request, auth):
        response = self.client.post('/b2c', headers=self.b2c_headers, json=self.body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'PENDING')
        origin = response.json()['originator_conversation_id']
        self.assertEqual(request.call_args.kwargs['json']['OriginatorConversationID'], origin)
        self.assertEqual(self.client.post('/b2c', headers=self.b2c_headers, json=self.body).status_code, 200)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(self.client.post('/b2c', headers=self.b2c_headers, json={**self.body, 'amount': 101}).status_code, 409)
        callback = {"Result": {"OriginatorConversationID": origin, "ConversationID": "conv-1", "ResultCode": 0, "ResultDesc": "Success", "TransactionID": "receipt"}}
        self.assertEqual(self.client.post('/b2c/result', json=callback).status_code, 200)
        self.assertEqual(self.client.post('/b2c/result', json=callback).status_code, 200)
        self.assertEqual(self.client.post('/b2c/timeout', json=callback).status_code, 200)
        self.assertEqual(self.client.get('/b2c/order-1', headers=self.b2c_headers).json()['status'], 'SUCCESS')

    @patch('main.authenticator', return_value='token')
    @patch('main.request_json', side_effect=HTTPException(status_code=502, detail='timeout'))
    def test_unknown_outcome_is_not_resent(self, request, auth):
        self.assertEqual(self.client.post('/b2c', headers=self.b2c_headers, json=self.body).status_code, 502)
        self.assertEqual(self.client.post('/b2c', headers=self.b2c_headers, json=self.body).json()['status'], 'UNKNOWN')
        self.assertEqual(request.call_count, 1)

    def test_auth_limit_and_disabled(self):
        self.assertEqual(self.client.post('/b2c', json=self.body, headers={'Idempotency-Key': 'x'}).status_code, 401)
        self.assertEqual(self.client.post('/b2c', json={**self.body, 'amount': 501}, headers=self.b2c_headers).status_code, 400)
        with patch.dict(os.environ, {'B2C_ENABLED': 'false'}):
            self.assertEqual(self.client.post('/b2c', json=self.body, headers=self.b2c_headers).status_code, 503)

    @patch('main.authenticator', side_effect=HTTPException(status_code=502, detail='auth'))
    def test_auth_failure_not_submitted(self, auth):
        self.assertEqual(self.client.post('/b2c', headers=self.b2c_headers, json=self.body).status_code, 502)
        self.assertEqual(self.session.query(B2CPayout).one().status, 'NOT_SUBMITTED')


if __name__ == '__main__':
    unittest.main()
