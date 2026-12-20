"""Unofficial Yahoo Finance intraday candle adapter for paper testing only.

Not exchange-licensed, not guaranteed real-time, may be delayed/rate-limited,
and must never be represented as a licensed live trading feed.
"""
from __future__ import annotations
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=1d&interval=5m"
INDEX_TICKERS = {"NIFTY50": "^NSEI", "SENSEX": "^BSESN", "NIFTYBANK": "^NSEBANK", "NIFTYIT": "^CNXIT", "NIFTYENERGY": "^CNXENERGY", "NIFTYAUTO": "^CNXAUTO", "NIFTYPHARMA": "^CNXPHARMA", "NIFTYMETAL": "^CNXMETAL", "NIFTYFMCG": "^CNXFMCG", "NIFTYREALTY": "^CNXREALTY", "NIFTYFINANCIAL": "^CNXFINANCE"}
UA = "Mozilla/5.0 (compatible; EagleEyeAI/1.0; personal research)"


def parse_intraday_payload(payload: dict, symbol: str, retrieved_at: str) -> list[dict]:
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise ValueError("Provider returned an error")
    results = chart.get("result") or []
    if not results:
        raise ValueError("No intraday chart data returned")
    result = results[0]
    timestamps = result.get("timestamp") or []
    quote_data = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    rows = []
    for i, epoch in enumerate(timestamps):
        try:
            stamp = datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()
            values = {}
            for key in ("open", "high", "low", "close", "volume"):
                series = quote_data.get(key) or []
                value = series[i] if i < len(series) else None
                if value is None:
                    raise ValueError("Missing OHLCV field")
                values[key] = float(value)
            if values["close"] <= 0 or values["volume"] < 0:
                continue
            if values["high"] < max(values["open"], values["close"], values["low"]):
                continue
            if values["low"] > min(values["open"], values["close"]):
                continue
            rows.append({"timestamp": stamp, **values})
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    rows.sort(key=lambda x: x["timestamp"])
    if not rows:
        raise ValueError("No valid intraday candles")
    return [{
        **row, "symbol": symbol,
        "provider": "Yahoo Finance chart API (unofficial; not licensed live data)",
        "retrieved_at": retrieved_at
    } for row in rows]


def fetch_intraday_candles(symbol: str) -> list[dict]:
    if symbol in INDEX_TICKERS:
        ticker = INDEX_TICKERS[symbol]
    else:
        if not re.fullmatch(r"[A-Z0-9&.-]{1,30}", symbol):
            raise ValueError("Invalid NSE symbol")
        ticker = symbol + ".NS"
    url = BASE.format(ticker=quote(ticker, safe=""))
    request = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(request, timeout=15) as response:
        payload = json.loads(response.read(3_000_000).decode("utf-8"))
    return parse_intraday_payload(payload, symbol, datetime.now(timezone.utc).isoformat())
