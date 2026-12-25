"""FYERS read-only historical 5-minute candle client.

Uses the official FYERS Data History REST endpoint. No order endpoints are
implemented. Requests are paced below the Standard-plan 50/minute ceiling.
"""
from __future__ import annotations

import math
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
HISTORY_URL = "https://api-t1.fyers.in/data/history"
RESOLUTION = "5"
MAX_CALENDAR_DAYS_PER_REQUEST = 100
MIN_REQUEST_INTERVAL_SECONDS = 1.25


class FyersHistoryError(RuntimeError):
    pass


def split_date_range(start: date, end: date, max_days: int = MAX_CALENDAR_DAYS_PER_REQUEST) -> list[tuple[date, date]]:
    """Split an inclusive date range into provider-safe chunks."""
    if not isinstance(start, date) or not isinstance(end, date) or start > end:
        raise ValueError("A valid start/end date range is required")
    if max_days < 1 or max_days > MAX_CALENDAR_DAYS_PER_REQUEST:
        raise ValueError("max_days must be between 1 and 100")
    chunks = []
    cursor = start
    while cursor <= end:
        chunk_end = min(end, cursor + timedelta(days=max_days - 1))
        chunks.append((cursor, chunk_end))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def normalize_history_candles(payload: dict, symbol: str, retrieved_at: datetime) -> list[dict]:
    """Validate provider candles and discard a still-forming terminal 5m bar."""
    if not isinstance(payload, dict):
        raise FyersHistoryError("FYERS history response is not an object")
    if payload.get("s") != "ok":
        code = str(payload.get("code", "unknown"))
        raise FyersHistoryError(f"FYERS history request failed (code {code})")
    raw = payload.get("candles")
    if not isinstance(raw, list):
        raise FyersHistoryError("FYERS history response has no candle array")
    if retrieved_at.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware")
    retrieved_utc = retrieved_at.astimezone(timezone.utc)
    rows_by_epoch = {}
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) < 6:
            continue
        try:
            epoch = int(item[0])
            values = [float(item[i]) for i in range(1, 6)]
            opened, high, low, close, volume = values
            if epoch <= 0 or not all(math.isfinite(v) for v in values):
                continue
            if min(opened, high, low, close) <= 0 or volume < 0:
                continue
            if high < max(opened, low, close) or low > min(opened, high, close):
                continue
            stamp = datetime.fromtimestamp(epoch, timezone.utc).astimezone(IST)
            if stamp.weekday() >= 5 or not (datetime.min.replace(hour=9, minute=15).time() <= stamp.time() < datetime.min.replace(hour=15, minute=30).time()):
                continue
            if stamp + timedelta(minutes=5) > retrieved_utc.astimezone(IST):
                continue
            rows_by_epoch[epoch] = {
                "timestamp": stamp.isoformat(),
                "open": opened,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "symbol": symbol,
                "provider": "FYERS History API (read-only)",
                "bar_status": "COMPLETED",
                "retrieved_at": retrieved_at.astimezone(IST).isoformat(),
            }
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return [rows_by_epoch[key] for key in sorted(rows_by_epoch)]


def history_quality(candles: list[dict]) -> dict:
    """Report duplicates, malformed rows and within-session 5m gaps."""
    sessions: dict[str, list[datetime]] = {}
    for row in candles:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]))
            if stamp.tzinfo is None:
                continue
            sessions.setdefault(stamp.astimezone(IST).date().isoformat(), []).append(stamp.astimezone(IST))
        except (KeyError, TypeError, ValueError):
            continue
    gap_count = 0
    gap_examples = []
    duplicate_count = 0
    for day, stamps in sessions.items():
        stamps.sort()
        unique = sorted(set(stamps))
        duplicate_count += len(stamps) - len(unique)
        for left, right in zip(unique, unique[1:]):
            minutes = (right - left).total_seconds() / 60
            if minutes > 5:
                gap_count += 1
                if len(gap_examples) < 10:
                    gap_examples.append({"session": day, "gap_minutes": round(minutes, 1)})
    return {
        "candle_count": len(candles),
        "session_count": len(sessions),
        "duplicate_timestamps": duplicate_count,
        "interior_gaps": gap_count,
        "gap_examples": gap_examples,
        "strict_continuity": bool(candles) and duplicate_count == 0 and gap_count == 0,
        "warning": "Missing intervals are reported, not imputed. Gaps can reflect illiquidity or provider omissions.",
    }


class FyersHistoryClient:
    """Paced read-only history client with injectable transport and clock."""
    def __init__(self, app_id: str, access_token: str, opener=None,
                 sleep_fn=None, monotonic_fn=None):
        self.app_id = str(app_id or "").strip()
        self.access_token = str(access_token or "").strip()
        if not self.app_id or not self.access_token or ":" in self.app_id or ":" in self.access_token:
            raise FyersHistoryError("FYERS app ID and daily access token are required")
        self.opener = opener or urlopen
        self.sleep_fn = sleep_fn or time.sleep
        self.monotonic_fn = monotonic_fn or time.monotonic
        self._last_request_at = None

    def _request_chunk(self, symbol: str, start: date, end: date) -> dict:
        params = {
            "symbol": symbol,
            "resolution": RESOLUTION,
            "date_format": "1",
            "range_from": start.isoformat(),
            "range_to": end.isoformat(),
            "cont_flag": "1",
        }
        request = Request(
            HISTORY_URL + "?" + urlencode(params),
            headers={
                "Authorization": f"{self.app_id}:{self.access_token}",
                "Accept": "application/json",
                "User-Agent": "EagleEyeAI/1.0 read-only history",
            },
        )
        if self._last_request_at is not None:
            elapsed = self.monotonic_fn() - self._last_request_at
            if elapsed < MIN_REQUEST_INTERVAL_SECONDS:
                self.sleep_fn(MIN_REQUEST_INTERVAL_SECONDS - elapsed)
        self._last_request_at = self.monotonic_fn()
        try:
            with self.opener(request, timeout=25) as response:
                import json
                body = response.read(12_000_000)
            import json
            payload = json.loads(body.decode("utf-8"))
        except Exception as exc:
            raise FyersHistoryError("FYERS history transport or JSON decoding failed") from exc
        if not isinstance(payload, dict) or payload.get("s") != "ok":
            code = payload.get("code", "unknown") if isinstance(payload, dict) else "invalid"
            raise FyersHistoryError(f"FYERS history request failed (code {code})")
        return payload

    def fetch(self, symbol: str, start: date, end: date,
              retrieved_at: datetime | None = None) -> list[dict]:
        """Fetch a date range in <=100-calendar-day chunks and deduplicate bars."""
        import re
        if not re.fullmatch(r"(NSE|BSE):[A-Z0-9&._-]{1,40}", str(symbol or "")):
            raise ValueError("A validated FYERS exchange symbol is required")
        if start > end:
            raise ValueError("start must be on or before end")
        retrieved = retrieved_at or datetime.now(timezone.utc)
        if retrieved.tzinfo is None:
            raise ValueError("retrieved_at must be timezone-aware")
        rows = {}
        for chunk_start, chunk_end in split_date_range(start, end):
            payload = self._request_chunk(symbol, chunk_start, chunk_end)
            for row in normalize_history_candles(payload, symbol, retrieved):
                rows[row["timestamp"]] = row
        return [rows[key] for key in sorted(rows)]
