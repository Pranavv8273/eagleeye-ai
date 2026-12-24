"""Read-only FYERS Data Socket adapter and five-minute OHLCV builder.

No FYERS order APIs are imported or implemented. A user must complete FYERS
login/2FA daily and provide the resulting access token through a secure runtime
secret. Never automate login with a stored PIN or TOTP secret.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
BAR_INTERVAL = timedelta(minutes=5)
MAX_STANDARD_SYMBOLS = 100
INDEX_TICKERS = {
    "NIFTY50": "NSE:NIFTY50-INDEX",
    "SENSEX": "BSE:SENSEX-INDEX",
    "NIFTYBANK": "NSE:NIFTYBANK-INDEX",
    "NIFTYIT": "NSE:NIFTYIT-INDEX",
    "NIFTYENERGY": "NSE:NIFTYENERGY-INDEX",
    "NIFTYAUTO": "NSE:NIFTYAUTO-INDEX",
    "NIFTYPHARMA": "NSE:NIFTYPHARMA-INDEX",
    "NIFTYMETAL": "NSE:NIFTYMETAL-INDEX",
    "NIFTYFMCG": "NSE:NIFTYFMCG-INDEX",
    "NIFTYREALTY": "NSE:NIFTYREALTY-INDEX",
}


class FyersFeedError(RuntimeError):
    pass


def build_fyers_symbols(stock_symbols: list[str], index_symbols: list[str],
                        max_symbols: int = MAX_STANDARD_SYMBOLS) -> list[str]:
    """Build a unique FYERS Data Socket watchlist within Standard-plan quota."""
    output = []
    seen = set()
    for symbol in stock_symbols:
        raw = str(symbol).strip().upper()
        if not re.fullmatch(r"[A-Z0-9&.-]{1,30}", raw):
            raise ValueError(f"Invalid NSE equity symbol: {raw}")
        ticker = f"NSE:{raw}-EQ"
        if ticker not in seen:
            output.append(ticker)
            seen.add(ticker)
    for name in index_symbols:
        key = str(name).strip().upper()
        if key not in INDEX_TICKERS:
            raise ValueError(f"Unsupported FYERS index mapping: {key}")
        ticker = INDEX_TICKERS[key]
        if ticker not in seen:
            output.append(ticker)
            seen.add(ticker)
    if not output:
        raise ValueError("At least one FYERS symbol is required")
    if len(output) > max_symbols:
        raise ValueError(f"FYERS symbol quota exceeded: {len(output)} > {max_symbols}")
    return output


def resolve_fyers_symbols(stock_symbols: list[str], index_symbols: list[str],
                           nse_master: dict, bse_master: dict | None = None) -> tuple[list[str], list[str]]:
    """Resolve requested symbols only when present in the current official symbol masters."""
    if not isinstance(nse_master, dict) or not isinstance(bse_master or {}, dict):
        raise ValueError("FYERS symbol masters must be JSON objects")
    bse_master = bse_master or {}
    resolved = []
    missing = []
    for symbol in stock_symbols:
        raw = str(symbol).strip().upper()
        if not re.fullmatch(r"[A-Z0-9&.-]{1,30}", raw):
            raise ValueError(f"Invalid NSE equity symbol: {raw}")
        ticker = f"NSE:{raw}-EQ"
        if ticker in nse_master:
            resolved.append(ticker)
        else:
            missing.append(ticker)
    for name in index_symbols:
        key = str(name).strip().upper()
        if key not in INDEX_TICKERS:
            raise ValueError(f"Unsupported FYERS index mapping: {key}")
        ticker = INDEX_TICKERS[key]
        master = bse_master if ticker.startswith("BSE:") else nse_master
        if ticker in master:
            resolved.append(ticker)
        else:
            missing.append(ticker)
    resolved = list(dict.fromkeys(resolved))
    missing = list(dict.fromkeys(missing))
    if "NSE:NIFTY50-INDEX" not in resolved:
        raise FyersFeedError("Official FYERS symbol master does not contain the NIFTY50 benchmark symbol")
    if len(resolved) > MAX_STANDARD_SYMBOLS:
        raise ValueError(f"FYERS symbol quota exceeded: {len(resolved)} > {MAX_STANDARD_SYMBOLS}")
    return resolved, missing


def validate_access_token(app_id: str, access_token: str) -> str:
    """Return the SDK auth string without logging or modifying the token."""
    app = str(app_id or "").strip()
    token = str(access_token or "").strip()
    if not app or not token or ":" in app or ":" in token:
        raise FyersFeedError("FYERS app ID and daily access token are required")
    return f"{app}:{token}"


def normalize_fyers_tick(message: dict) -> dict | None:
    """Normalize an FYERS SymbolUpdate message; ignore control/depth messages."""
    if not isinstance(message, dict):
        raise ValueError("FYERS socket message must be an object")
    kind = str(message.get("type", "")).lower()
    if kind in {"cn", "sub", "unsub"}:
        return None
    if kind not in {"sf", "if"}:
        return None
    symbol = str(message.get("symbol", "")).strip().upper()
    if not symbol or not (symbol.startswith("NSE:") or symbol.startswith("BSE:")):
        raise ValueError("FYERS tick has an invalid exchange symbol")
    try:
        price = float(message["ltp"])
        epoch = int(message.get("exch_feed_time") or message.get("last_traded_time"))
        volume_raw = message.get("vol_traded_today", 0)
        volume = float(volume_raw or 0)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("FYERS tick is missing a valid price, exchange time or volume") from exc
    if not math.isfinite(price) or price <= 0 or not math.isfinite(volume) or volume < 0 or epoch <= 0:
        raise ValueError("FYERS tick contains invalid price, time or volume")
    stamp = datetime.fromtimestamp(epoch, tz=ZoneInfo("UTC")).astimezone(IST)
    return {
        "symbol": symbol,
        "timestamp": stamp.isoformat(),
        "last_traded_price": price,
        "volume_traded_today": volume,
        "bid_price": _finite_optional(message.get("bid_price")),
        "ask_price": _finite_optional(message.get("ask_price")),
        "bid_size": _finite_optional(message.get("bid_size")),
        "ask_size": _finite_optional(message.get("ask_size")),
        "message_type": kind,
        "provider": "FYERS Data Socket (read-only)",
    }


def classify_stream_health(connected: bool, usable_ticks: int, unique_symbols: int,
                            latest_tick_age_seconds: float | None,
                            callback_errors: int, minimum_symbols: int = 5) -> tuple[str, str]:
    """Classify a bounded feed test conservatively; a socket-open event alone is insufficient."""
    if not connected:
        return "CONNECTION_FAILED", "Data Socket did not establish a subscription."
    if usable_ticks <= 0 or unique_symbols <= 0:
        return "CONNECTED_NO_TICKS", "Socket connected but no usable market-data ticks arrived."
    if latest_tick_age_seconds is None or not math.isfinite(latest_tick_age_seconds) or not (0 <= latest_tick_age_seconds <= 30):
        return "STALE_STREAM", "Latest exchange timestamp is missing, future-dated or more than 30 seconds old."
    if callback_errors > 0 or unique_symbols < minimum_symbols:
        return "PARTIAL_COVERAGE", "Ticks arrived, but callback errors or low symbol coverage prevent a healthy classification."
    return "HEALTHY", "Authenticated read-only Data Socket delivered fresh ticks across the minimum symbol coverage."


def _finite_optional(value):
    if value is None:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


class FiveMinuteCandleBuilder:
    """Build completed five-minute bars from exchange-timestamped live ticks.

    The first cumulative-volume observation is used only when it belongs to
    the opening 09:15 bar. If streaming begins later, that first bar is marked
    partial and receives zero volume rather than fabricated volume.
    """
    def __init__(self):
        self.active: dict[str, dict] = {}
        self.completed: dict[str, list[dict]] = {}
        self.last_tick_at: dict[str, datetime] = {}
        self.last_day_volume: dict[str, float] = {}
        self.last_session_date: dict[str, object] = {}
        self.out_of_order_ticks: dict[str, int] = {}
        self.volume_resets: dict[str, int] = {}
        self.interior_gaps: dict[str, int] = {}

    def _close(self, symbol: str) -> dict | None:
        candle = self.active.pop(symbol, None)
        if candle is None:
            return None
        row = {
            "timestamp": candle["start"].isoformat(),
            "open": round(candle["open"], 6),
            "high": round(candle["high"], 6),
            "low": round(candle["low"], 6),
            "close": round(candle["close"], 6),
            "volume": round(candle["volume"], 4),
            "symbol": symbol,
            "provider": "FYERS Data Socket (read-only)",
            "bar_status": "COMPLETED",
            "volume_baseline_partial": candle["volume_baseline_partial"],
            "volume_counter_reset": candle["volume_counter_reset"],
        }
        self.completed.setdefault(symbol, []).append(row)
        return row

    def update(self, tick: dict) -> list[dict]:
        if not isinstance(tick, dict):
            raise ValueError("Normalized FYERS tick is required")
        symbol = str(tick.get("symbol", "")).upper()
        if not symbol:
            raise ValueError("Tick symbol is missing")
        stamp = datetime.fromisoformat(str(tick["timestamp"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("Tick timestamp must include a timezone")
        stamp = stamp.astimezone(IST)
        price = float(tick["last_traded_price"])
        cumulative = float(tick.get("volume_traded_today", 0) or 0)
        if not math.isfinite(price) or price <= 0 or not math.isfinite(cumulative) or cumulative < 0:
            raise ValueError("Tick price or cumulative volume is invalid")
        if stamp.weekday() >= 5 or not (time(9, 15) <= stamp.time() < time(15, 30)):
            return []

        previous_stamp = self.last_tick_at.get(symbol)
        if previous_stamp is not None and stamp < previous_stamp:
            self.out_of_order_ticks[symbol] = self.out_of_order_ticks.get(symbol, 0) + 1
            return []
        self.last_tick_at[symbol] = stamp

        session_date = stamp.date()
        if self.last_session_date.get(symbol) != session_date:
            self.last_session_date[symbol] = session_date
            self.last_day_volume.pop(symbol, None)
            self.active.pop(symbol, None)

        bucket = stamp.replace(minute=(stamp.minute // 5) * 5, second=0, microsecond=0)
        active = self.active.get(symbol)
        completed = []
        if active is not None and bucket > active["start"]:
            previous_start = active["start"]
            if bucket - previous_start > BAR_INTERVAL:
                self.interior_gaps[symbol] = self.interior_gaps.get(symbol, 0) + 1
            closed = self._close(symbol)
            if closed:
                completed.append(closed)
        elif active is not None and bucket < active["start"]:
            self.out_of_order_ticks[symbol] = self.out_of_order_ticks.get(symbol, 0) + 1
            return []

        previous_volume = self.last_day_volume.get(symbol)
        volume_partial = False
        volume_reset = False
        if previous_volume is None:
            if bucket.time() == time(9, 15):
                delta = cumulative
            else:
                delta = 0.0
                volume_partial = True
        elif cumulative >= previous_volume:
            delta = cumulative - previous_volume
        else:
            delta = 0.0
            volume_reset = True
            self.volume_resets[symbol] = self.volume_resets.get(symbol, 0) + 1
        self.last_day_volume[symbol] = cumulative

        active = self.active.get(symbol)
        if active is None:
            self.active[symbol] = {
                "start": bucket, "open": price, "high": price, "low": price,
                "close": price, "volume": delta,
                "volume_baseline_partial": volume_partial,
                "volume_counter_reset": volume_reset,
            }
        else:
            active["high"] = max(active["high"], price)
            active["low"] = min(active["low"], price)
            active["close"] = price
            active["volume"] += delta
            active["volume_baseline_partial"] = active["volume_baseline_partial"] or volume_partial
            active["volume_counter_reset"] = active["volume_counter_reset"] or volume_reset
        return completed

    def finalize_due(self, now: datetime) -> list[dict]:
        """Close only bars whose five-minute interval has ended; never flush a partial bar."""
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        current = now.astimezone(IST)
        closed = []
        for symbol, candle in list(self.active.items()):
            if candle["start"] + BAR_INTERVAL <= current:
                row = self._close(symbol)
                if row:
                    closed.append(row)
        return closed

    def candles(self, symbol: str) -> list[dict]:
        return list(self.completed.get(symbol, []))

    def diagnostics(self, symbol: str) -> dict:
        return {
            "completed_candles": len(self.completed.get(symbol, [])),
            "active_candle": self.active.get(symbol, {}).get("start").isoformat()
                if self.active.get(symbol) else None,
            "out_of_order_ticks_dropped": self.out_of_order_ticks.get(symbol, 0),
            "volume_counter_resets": self.volume_resets.get(symbol, 0),
            "interior_gaps_observed": self.interior_gaps.get(symbol, 0),
        }
