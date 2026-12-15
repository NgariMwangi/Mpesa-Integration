import base64
import os
from datetime import datetime
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from fastapi import HTTPException
from requests.auth import HTTPBasicAuth

load_dotenv()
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
    try:
        response = requests.request(method, url, timeout=15, **kwargs)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data
    except (requests.RequestException, ValueError) as exc:
        raise HTTPException(status_code=502, detail="M-Pesa request failed") from exc


def authenticator():
    data = request_json("GET", base_url + "oauth/v1/generate?grant_type=client_credentials",
                        auth=HTTPBasicAuth(required_setting("CONSUMER_KEY"), required_setting("CONSUMER_SECRET")))
    if not data.get("access_token"):
        raise HTTPException(status_code=502, detail="M-Pesa returned no access token")
    return data["access_token"]


def get_timestamp():
    import pytz
    return datetime.now(pytz.timezone("Africa/Nairobi")).strftime("%Y%m%d%H%M%S")


def generate_password(timestamp=None):
    value = required_setting("BUSINESS_SHORTCODE") + required_setting("PASS_KEY") + (timestamp or get_timestamp())
    return base64.b64encode(value.encode()).decode()
