import base64
import os
import logging
import re
import time
from datetime import datetime
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from fastapi import HTTPException
from requests.auth import HTTPBasicAuth

load_dotenv()
logger = logging.getLogger("uvicorn.error")
base_url = os.getenv("BASE_URL", "https://sandbox.safaricom.co.ke").rstrip("/") + "/"
business_short_code = os.getenv("BUSINESS_SHORTCODE", "")


def required_setting(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise HTTPException(status_code=503, detail=f"Missing configuration: {name}")
    return value


def callback_url(name):
    value = required_setting(name)
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise HTTPException(status_code=503, detail=f"{name} must be a public HTTPS URL")
    return value


def request_json(method, url, **kwargs):
    path = urlparse(url).path
    stages = {"/oauth/v1/generate": "authentication", "/mpesa/stkpush/v1/processrequest": "STK push",
              "/mpesa/c2b/v2/registerurl": "C2B URL registration",
              "/mpesa/transactionstatus/v1/query": "transaction status query",
              "/mpesa/b2c/v3/paymentrequest": "B2C payout",
              "/mpesa/accountbalance/v1/query": "account balance",
              "/pulltransactions/v1/query": "pull transactions"}
    stage = stages.get(path, "M-Pesa request")
    host = urlparse(url).hostname or "unknown"
    started = time.monotonic()
    try:
        response = requests.request(method, url, timeout=15, **kwargs)
    except requests.Timeout as exc:
        if isinstance(exc, requests.ConnectTimeout):
            phase = "connection"
        elif isinstance(exc, requests.ReadTimeout):
            phase = "response read"
        else:
            phase = "unknown"
        logger.error("M-Pesa %s timeout: phase=%s exception=%s method=%s host=%s elapsed=%.2fs timeout=15s",
                     stage, phase, type(exc).__name__, method, host, time.monotonic() - started)
        raise HTTPException(status_code=502, detail=f"M-Pesa {stage} timed out; check server connectivity") from exc
    except requests.ConnectionError as exc:
        category = "TLS" if isinstance(exc, requests.exceptions.SSLError) else (
            "proxy" if isinstance(exc, requests.exceptions.ProxyError) else "network/DNS")
        logger.error("M-Pesa %s connection failed: category=%s exception=%s method=%s host=%s elapsed=%.2fs",
                     stage, category, type(exc).__name__, method, host, time.monotonic() - started)
        raise HTTPException(status_code=502, detail=f"M-Pesa {stage} connection failed; check server connectivity") from exc
    except requests.RequestException as exc:
        logger.error("M-Pesa %s request failed (%s)", stage, type(exc).__name__)
        raise HTTPException(status_code=502, detail=f"M-Pesa {stage} request failed") from exc

    if not response.ok:
        # Only accept a short, restricted error code. Never log response bodies or request data.
        code = None
        try:
            payload = response.json()
            if isinstance(payload, dict):
                value = payload.get("errorCode") or payload.get("error_code")
                if value is not None and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", str(value)):
                    code = str(value)
        except ValueError:
            pass
        logger.error("M-Pesa %s rejected by %s: HTTP %s, error code %s", stage, host, response.status_code, code or "unavailable")
        detail = f"M-Pesa {stage} returned HTTP {response.status_code}"
        if code:
            detail += f" (error code {code})"
        raise HTTPException(status_code=502, detail=detail)
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
    except ValueError as exc:
        logger.error("M-Pesa %s returned an invalid JSON response (HTTP %s)", stage, response.status_code)
        raise HTTPException(status_code=502, detail=f"M-Pesa {stage} returned an invalid response") from exc
    return data


def authenticator():
    data = request_json("GET", base_url + "oauth/v1/generate?grant_type=client_credentials",
                        auth=HTTPBasicAuth(required_setting("CONSUMER_KEY"), required_setting("CONSUMER_SECRET")))
    if not data.get("access_token"):
        logger.error("M-Pesa authentication response did not contain an access token")
        raise HTTPException(status_code=502, detail="M-Pesa returned no access token")
    return data["access_token"]


def get_timestamp():
    import pytz
    return datetime.now(pytz.timezone("Africa/Nairobi")).strftime("%Y%m%d%H%M%S")


def generate_password(timestamp=None):
    value = required_setting("BUSINESS_SHORTCODE") + required_setting("PASS_KEY") + (timestamp or get_timestamp())
    return base64.b64encode(value.encode()).decode()
