"""Fetch free daily NSE price history from Yahoo Finance's unofficial chart endpoint.

This is not an exchange-licensed feed. It may be delayed, incomplete, or rate-limited.
Only daily bars are collected; this module does not provide live/intraday prices.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

API_BASE = "https://eagleeye-api.pranavkangude07.workers.dev"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=6mo&interval=1d&events=div%2Csplits"
USER_AGENT = "Mozilla/5.0 (compatible; EagleEyeAI/1.0; personal research)"
MAX_COMPANY_SYMBOLS = 30
BATCH_SIZE = 100
MAX_UPSERTS_PER_RUN = 400
TIMEOUT = 20

# Used when the private news GET route is unavailable. This is a collection
# universe, not a recommendation or a live constituent list.
FALLBACK_COMPANY_SYMBOLS = [
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY",
    "BHARTIARTL", "SBIN", "ITC", "LT", "AXISBANK",
    "KOTAKBANK", "BAJFINANCE", "MARUTI", "TATAMOTORS", "SUNPHARMA",
    "ONGC", "NTPC", "POWERGRID", "WIPRO", "HINDUNILVR",
    "M&M", "ADANIENT", "ADANIPORTS", "ULTRACEMCO", "TITAN",
    "ASIANPAINT", "JSWSTEEL", "TATASTEEL", "COALINDIA", "EICHERMOT",
]
log = logging.getLogger("eagleeye.market_data")


def parse_chart_payload(payload: dict, symbol: str, retrieved_at: str) -> list[dict]:
    """Convert Yahoo chart JSON into validated daily bars, using adjusted close when present."""
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise ValueError(f"Yahoo chart error for {symbol}: {chart['error']}")
    results = chart.get("result") or []
    if not results:
        raise ValueError(f"No chart data returned for {symbol}")
    result = results[0]
    timestamps = result.get("timestamp") or []
    indicators = result.get("indicators") or {}
    quotes = (indicators.get("quote") or [{}])[0]
    adjusted = (indicators.get("adjclose") or [{}])[0].get("adjclose") or []
    from datetime import datetime
    from zoneinfo import ZoneInfo
    bars = []
    seen = set()
    for index, timestamp in enumerate(timestamps):
        try:
            day = datetime.fromtimestamp(int(timestamp), timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if day in seen:
            continue
        seen.add(day)
        def at(name):
            values = quotes.get(name) or []
            value = values[index] if index < len(values) else None
            return float(value) if value is not None else None
        close = at("close")
        if close is None or close <= 0:
            continue
        adj = adjusted[index] if index < len(adjusted) else None
        try:
            adj = float(adj) if adj is not None and float(adj) > 0 else close
        except (TypeError, ValueError):
            adj = close
        open_price, high, low = at("open"), at("high"), at("low")
        volume = at("volume")
        bars.append({
            "symbol": symbol,
            "trading_date": day,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "adjusted_close": adj,
            "volume": int(volume) if volume is not None and volume >= 0 else None,
            "provider": "Yahoo Finance chart API (unofficial)",
            "retrieved_at": retrieved_at,
        })
    bars.sort(key=lambda row: row["trading_date"])
    if len(bars) < 20:
        raise ValueError(f"Insufficient daily history for {symbol}: {len(bars)} bars")
    return bars


def fetch_symbol_history(symbol: str, retrieved_at: str) -> list[dict]:
    if symbol == "NIFTY50":
        ticker = "^NSEI"
    else:
        if not re.fullmatch(r"[A-Z0-9&.-]{1,30}", symbol):
            raise ValueError(f"Invalid NSE symbol: {symbol}")
        ticker = f"{symbol}.NS"
    url = YAHOO_CHART.format(ticker=quote(ticker, safe=""))
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(request, timeout=TIMEOUT) as response:
        payload = json.loads(response.read(5_000_000).decode("utf-8"))
    return parse_chart_payload(payload, symbol, retrieved_at)


def fetch_recent_news_symbols(token: str) -> list[str]:
    request = Request(
        f"{API_BASE}/api/news?limit=500",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": USER_AGENT},
    )
    with urlopen(request, timeout=TIMEOUT) as response:
        payload = json.loads(response.read(5_000_000).decode("utf-8"))
    counts = {}
    for item in payload.get("items", []):
        try:
            symbols = json.loads(item.get("symbols_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            symbols = []
        if not isinstance(symbols, list):
            continue
        for symbol in symbols:
            if isinstance(symbol, str) and re.fullmatch(r"[A-Z0-9&.-]{1,30}", symbol):
                counts[symbol] = counts.get(symbol, 0) + 1
    ranked = sorted(counts, key=lambda symbol: (-counts[symbol], symbol))
    return ["NIFTY50", *ranked[:MAX_COMPANY_SYMBOLS]]



def collection_symbols(token: str) -> list[str]:
    """Prefer recent news mentions; fall back to a defined large-cap universe.

    The news GET endpoint is not required for price collection. Price uploads
    still use the authenticated EAGLEEYE_TOKEN endpoint.
    """
    try:
        symbols = fetch_recent_news_symbols(token)
        if len(symbols) > 1:
            log.info("Using %s symbols selected from recent news", len(symbols))
            return symbols
        raise ValueError("News endpoint returned no company symbols")
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
        log.warning("News-driven symbol selection unavailable (%s); using fallback universe", exc)
        return ["NIFTY50", *FALLBACK_COMPANY_SYMBOLS]

def fetch_existing_price_rows(symbols: list[str], dashboard_token: str) -> dict[tuple[str, str], dict]:
    """Read stored daily bars in small symbol groups to avoid D1 re-upsert writes."""
    existing: dict[tuple[str, str], dict] = {}
    for offset in range(0, len(symbols), 5):
        group = symbols[offset:offset + 5]
        url = f"{API_BASE}/api/prices?symbols={quote(','.join(group), safe=',')}"
        request = Request(url, headers={
            "Authorization": f"Bearer {dashboard_token}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        })
        with urlopen(request, timeout=TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
        rows = payload.get("items")
        if not isinstance(rows, list):
            raise RuntimeError("Price API GET returned no items array; refusing full-history re-upsert")
        for row in rows:
            key = (str(row.get("symbol", "")).upper(), str(row.get("trading_date", "")))
            if all(key):
                existing[key] = row
    return existing


def bars_requiring_upsert(bars: list[dict], existing: dict[tuple[str, str], dict]) -> list[dict]:
    """Keep only new dates or rows whose OHLCV values actually changed."""
    fields = ("open", "high", "low", "close", "adjusted_close", "volume")
    pending = []
    for bar in bars:
        key = (str(bar.get("symbol", "")).upper(), str(bar.get("trading_date", "")))
        prior = existing.get(key)
        if prior is None:
            pending.append(bar)
            continue
        changed = False
        for field in fields:
            old_value, new_value = prior.get(field), bar.get(field)
            if old_value is None or new_value is None:
                if old_value is not new_value:
                    changed = True
                    break
            else:
                try:
                    if not math.isclose(float(old_value), float(new_value), rel_tol=1e-9, abs_tol=1e-6):
                        changed = True
                        break
                except (TypeError, ValueError):
                    if old_value != new_value:
                        changed = True
                        break
        if changed:
            pending.append(bar)
    return pending


def post_price_batch(items: list[dict], token: str) -> dict:
    body = json.dumps({"items": items}, ensure_ascii=False).encode("utf-8")
    request = Request(
        f"{API_BASE}/api/prices",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Price API rejected batch (HTTP {exc.code}): {detail}") from exc
    if "upserted" not in result:
        raise RuntimeError(f"Unexpected price API response: {result}")
    return result


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    token = os.environ.get("EAGLEEYE_TOKEN", "").strip()
    dashboard_token = os.environ.get("EAGLEEYE_DASHBOARD_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing EAGLEEYE_TOKEN GitHub Actions secret")
    if not dashboard_token:
        raise RuntimeError("Missing EAGLEEYE_DASHBOARD_TOKEN; refusing to re-upsert full price history")
    symbols = collection_symbols(token)
    retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    all_bars = []
    successes = []
    for index, symbol in enumerate(symbols):
        try:
            bars = fetch_symbol_history(symbol, retrieved_at)
            all_bars.extend(bars)
            successes.append(symbol)
            log.info("%s: %s daily bars", symbol, len(bars))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            log.warning("%s price history unavailable: %s", symbol, exc)
        if index < len(symbols) - 1:
            time.sleep(0.35)
    if "NIFTY50" not in successes:
        raise RuntimeError("NIFTY 50 benchmark history unavailable; refusing to store an unbenchmarked dataset")
    if len(successes) < 2:
        raise RuntimeError("No company price history could be collected")
    existing = fetch_existing_price_rows(successes, dashboard_token)
    pending_bars = bars_requiring_upsert(all_bars, existing)
    pending_bars.sort(
        key=lambda bar: (bar.get("trading_date", ""), bar.get("symbol", "")),
        reverse=True,
    )
    pending_count = len(pending_bars)
    pending_bars = pending_bars[:MAX_UPSERTS_PER_RUN]
    log.info("D1 comparison: existing=%s fetched=%s new_or_changed=%s selected=%s deferred=%s",
             len(existing), len(all_bars), pending_count, len(pending_bars),
             max(0, pending_count - len(pending_bars)))
    totals = {"received": 0, "upserted": 0}
    quota_exhausted = False
    for offset in range(0, len(pending_bars), BATCH_SIZE):
        try:
            result = post_price_batch(pending_bars[offset:offset + BATCH_SIZE], token)
        except RuntimeError as exc:
            if "exceeded D1's free tier daily row write limit" in str(exc):
                log.warning("Cloudflare D1 free-tier daily write quota reached; remaining price batches deferred.")
                quota_exhausted = True
                break
            raise
        for key in totals:
            totals[key] += int(result.get(key, 0))
    log.info("Price collection complete: symbols=%s bars_received=%s upserted=%s quota_exhausted=%s",
             len(successes), totals["received"], totals["upserted"], quota_exhausted)


if __name__ == "__main__":
    main()
