"""Read-only Angel One SmartAPI historical candle adapter.

No order endpoints are implemented. Credentials are read only from environment variables.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
from datetime import datetime
from urllib.request import Request, urlopen


BASE_URL = "https://apiconnect.angelone.in"
LOGIN_PATH = "/rest/auth/angelbroking/user/v1/loginByPassword"
CANDLE_PATH = "/rest/secure/angelbroking/historical/v1/getCandleData"


def totp(secret: str, timestamp: int | None = None, period: int = 30, digits: int = 6) -> str:
    """Generate RFC 6238 TOTP from a Base32 secret."""
    key = base64.b32decode(secret.strip().replace(" ", "").upper(), casefold=True)
    counter = int((time.time() if timestamp is None else timestamp) // period)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


class SmartAPIError(RuntimeError):
    pass


class AngelOneReadOnlyClient:
    def __init__(self, environ=None, opener=urlopen):
        env = os.environ if environ is None else environ
        required = ("ANGELONE_API_KEY", "ANGELONE_CLIENT_CODE", "ANGELONE_PIN",
                    "ANGELONE_TOTP_SECRET", "ANGELONE_LOCAL_IP",
                    "ANGELONE_PUBLIC_IP", "ANGELONE_MAC_ADDRESS")
        missing = [key for key in required if not env.get(key)]
        if missing:
            raise SmartAPIError("Missing required environment configuration: " + ", ".join(missing))
        self.env = env
        self.opener = opener
        self.jwt = None
        self.feed_token = None

    def _headers(self, authenticated=False):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": self.env["ANGELONE_LOCAL_IP"],
            "X-ClientPublicIP": self.env["ANGELONE_PUBLIC_IP"],
            "X-MACAddress": self.env["ANGELONE_MAC_ADDRESS"],
            "X-PrivateKey": self.env["ANGELONE_API_KEY"],
        }
        if authenticated:
            if not self.jwt:
                raise SmartAPIError("Authenticate before requesting market data")
            headers["Authorization"] = "Bearer " + self.jwt
        return headers

    def _post(self, path, payload, authenticated=False):
        request = Request(
            BASE_URL + path,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(authenticated),
            method="POST",
        )
        try:
            with self.opener(request, timeout=20) as response:
                result = json.loads(response.read(8_000_000).decode("utf-8"))
        except Exception as exc:
            raise SmartAPIError("SmartAPI network/request failure: " + type(exc).__name__) from exc
        if not isinstance(result, dict) or result.get("status") is not True:
            code = result.get("errorcode", "UNKNOWN") if isinstance(result, dict) else "INVALID_RESPONSE"
            message = result.get("message", "Invalid API response") if isinstance(result, dict) else "Invalid API response"
            raise SmartAPIError(f"SmartAPI rejected request ({code}): {message}")
        return result.get("data") or {}

    def login(self):
        payload = {
            "clientcode": self.env["ANGELONE_CLIENT_CODE"],
            "password": self.env["ANGELONE_PIN"],
            "totp": totp(self.env["ANGELONE_TOTP_SECRET"]),
            "state": "eagleeye-readonly",
        }
        data = self._post(LOGIN_PATH, payload)
        self.jwt = data.get("jwtToken")
        self.feed_token = data.get("feedToken")
        if not self.jwt or not self.feed_token:
            raise SmartAPIError("Login response did not contain required session tokens")
        return True

    def historical_candles(self, symbol_token: str, start: datetime, end: datetime,
                           exchange: str = "NSE", interval: str = "FIVE_MINUTE") -> list[dict]:
        if not self.jwt:
            raise SmartAPIError("Authenticate before requesting market data")
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("Start/end must be timezone-aware and start before end")
        payload = {
            "exchange": exchange,
            "symboltoken": str(symbol_token),
            "interval": interval,
            "fromdate": start.strftime("%Y-%m-%d %H:%M"),
            "todate": end.strftime("%Y-%m-%d %H:%M"),
        }
        data = self._post(CANDLE_PATH, payload, authenticated=True)
        rows = data if isinstance(data, list) else []
        output = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            output.append({
                "timestamp": row[0], "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]), "volume": float(row[5]),
                "provider": "Angel One SmartAPI historical",
            })
        return output
