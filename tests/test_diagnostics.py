import unittest
from unittest.mock import Mock, patch
import requests
from fastapi import HTTPException
from utils import request_json


class RequestDiagnosticsTests(unittest.TestCase):
    @patch.dict("os.environ", {"DEBUG_MPESA_ERRORS": "false"})
    @patch('utils.requests.request')
    def test_http_failure_identifies_stage_and_status_without_body(self, request):
        response = Mock(ok=False, status_code=401)
        response.json.return_value = {'errorCode': '401.002', 'errorMessage': 'sensitive'}
        request.return_value = response
        with self.assertLogs('uvicorn.error', level='ERROR') as logs:
            with self.assertRaises(HTTPException) as raised:
                request_json('GET', 'https://example.com/oauth/v1/generate?grant_type=client_credentials')
        self.assertIn('authentication returned HTTP 401', raised.exception.detail)
        self.assertIn('401.002', logs.output[0])
        self.assertNotIn('sensitive', logs.output[0])

    @patch.dict("os.environ", {"DEBUG_MPESA_ERRORS": "true", "CONSUMER_SECRET": "private-secret"})
    @patch('utils.requests.request')
    def test_debug_response_is_logged(self, request):
        response = Mock(ok=False, status_code=400, text='{"error":"bad credentials", "consumer_secret":"private-secret"}')
        response.json.return_value = {"error": "bad credentials"}
        request.return_value = response
        with self.assertLogs('uvicorn.error', level='WARNING') as logs:
            with self.assertRaises(HTTPException):
                request_json('GET', 'https://example.com/oauth/v1/generate')
        self.assertIn('bad credentials', logs.output[0])
        self.assertIn('private-secret', logs.output[0])

    @patch('utils.requests.request', side_effect=requests.Timeout())
    def test_timeout_identifies_stage(self, request):
        with self.assertLogs('uvicorn.error', level='ERROR'):
            with self.assertRaises(HTTPException) as raised:
                request_json('POST', 'https://example.com/mpesa/stkpush/v1/processrequest')
        self.assertIn('STK push timed out', raised.exception.detail)


if __name__ == '__main__':
    unittest.main()
