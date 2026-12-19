"""Historical intraday candle adapter for research; unofficial Yahoo source."""
from __future__ import annotations
import json
from datetime import datetime, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen
from intraday_data import parse_intraday_payload, INDEX_TICKERS, UA

def fetch_historical_intraday_candles(symbol: str) -> list[dict]:
    """Fetch Yahoo's available 5-minute history (typically up to ~60 days)."""
    if symbol in INDEX_TICKERS:
        ticker = INDEX_TICKERS[symbol]
    else:
        import re
        if not re.fullmatch(r"[A-Z0-9&.-]{1,30}", symbol):
            raise ValueError("Invalid NSE symbol")
        ticker = symbol + ".NS"
    url = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range=60d&interval=5m".format(quote(ticker, safe=""))
    request = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(request, timeout=25) as response:
        payload = json.loads(response.read(12_000_000).decode("utf-8"))
    return parse_intraday_payload(payload, symbol, datetime.now(timezone.utc).isoformat())
