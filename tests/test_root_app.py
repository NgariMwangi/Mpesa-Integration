import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["API_KEY"] = "test-key"
os.environ["BUSINESS_SHORTCODE"] = "174379"
os.environ["PASS_KEY"] = "test-passkey"
os.environ["CALLBACK_URL"] = "https://example.com/callbackurl"

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import main
from database import Base, StkPushTransaction


class AppTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        main.app.dependency_overrides[main.get_db] = lambda: self.session
        self.client = TestClient(main.app)
        self.headers = {"X-API-Key": "test-key"}

    def tearDown(self):
        main.app.dependency_overrides.clear()
        self.session.close()
        self.engine.dispose()

    def test_auth_and_input_validation(self):
        self.assertEqual(self.client.get('/all').status_code, 401)
        response = self.client.post('/stkpush', headers=self.headers, json={"amount": 0, "phoneNumber": "bad", "accountNumber": "ref"})
        self.assertEqual(response.status_code, 422)

    @patch('main.authenticator', return_value='token')
    @patch('main.request_json', return_value={"MerchantRequestID": "m", "CheckoutRequestID": "c"})
    def test_stk_and_failed_callback(self, request_mock, auth_mock):
        response = self.client.post('/stkpush', headers=self.headers, json={"amount": 1, "phoneNumber": "254712345678", "accountNumber": "ref"})
        self.assertEqual(response.status_code, 200)
        body = request_mock.call_args.kwargs['json']
        self.assertEqual(body['Password'], main.generate_password(body['Timestamp']))
        response = self.client.post('/callbackurl', json={"Body": {"stkCallback": {"MerchantRequestID": "m", "CheckoutRequestID": "c", "ResultCode": 1032, "ResultDesc": "Cancelled"}}})
        self.assertEqual(response.status_code, 200)
        result = self.client.get('/transactions/ref', headers=self.headers).json()
        self.assertEqual(result['stk_push_transactions'][0]['status'], 'Failed')

    def test_confirmation_retry(self):
        body = {"TransID": "abc", "TransAmount": "20", "TransTime": "20260101000000", "BillRefNumber": "ref", "FirstName": "Test"}
        self.assertEqual(self.client.post('/confirmationurl', json=body).status_code, 200)
        self.assertEqual(self.client.post('/confirmationurl', json=body).status_code, 200)
        self.assertEqual(len(self.client.get('/transactions/ref', headers=self.headers).json()['transactions']), 1)


if __name__ == '__main__':
    unittest.main()
