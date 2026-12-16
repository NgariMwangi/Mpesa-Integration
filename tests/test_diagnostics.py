import unittest
from unittest.mock import Mock, patch
import requests
from fastapi import HTTPException
from utils import request_json


class RequestDiagnosticsTests(unittest.TestCase):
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

    @patch('utils.requests.request', side_effect=requests.ReadTimeout("secret should not appear"))
    def test_read_timeout_diagnostics_do_not_log_exception_message(self, request):
        with self.assertLogs('uvicorn.error', level='ERROR') as logs:
            with self.assertRaises(HTTPException):
                request_json('GET', 'https://example.com/oauth/v1/generate')
        self.assertIn('phase=response read', logs.output[0])
        self.assertIn('ReadTimeout', logs.output[0])
        self.assertIn('host=example.com', logs.output[0])
        self.assertNotIn('secret should not appear', logs.output[0])

    @patch('utils.requests.request', side_effect=requests.ConnectTimeout())
    def test_connect_timeout_diagnostics(self, request):
        with self.assertLogs('uvicorn.error', level='ERROR') as logs:
            with self.assertRaises(HTTPException):
                request_json('GET', 'https://example.com/oauth/v1/generate')
        self.assertIn('phase=connection', logs.output[0])

    @patch('utils.requests.request', side_effect=requests.Timeout())
    def test_timeout_identifies_stage(self, request):
        with self.assertLogs('uvicorn.error', level='ERROR'):
            with self.assertRaises(HTTPException) as raised:
                request_json('POST', 'https://example.com/mpesa/stkpush/v1/processrequest')
        self.assertIn('STK push timed out', raised.exception.detail)


if __name__ == '__main__':
    unittest.main()
