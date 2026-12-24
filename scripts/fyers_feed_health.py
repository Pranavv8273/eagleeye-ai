"""Bounded FYERS read-only Data Socket health probe.

Requires a user-generated daily FYERS access token. Does not automate login,
store PIN/TOTP, or call any trading endpoint.
"""
from __future__ import annotations

import json
import os
import threading
import time as time_module
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.request import Request, urlopen

from run_intraday_paper import resolve_universe
from fyers_readonly import (
    FiveMinuteCandleBuilder, resolve_fyers_symbols,
    normalize_fyers_tick, validate_access_token, classify_stream_health,
)

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")
STATUS_PATH = ROOT / "fyers-feed-status.json"


def _write_report(report: dict) -> None:
    STATUS_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def _market_open(now: datetime) -> bool:
    local = now.astimezone(IST)
    return local.weekday() < 5 and time(9, 15) <= local.time() < time(15, 30)


def fetch_symbol_master(exchange: str) -> dict:
    if exchange not in {"NSE_CM", "BSE_CM"}:
        raise ValueError("Unsupported FYERS symbol-master segment")
    url = f"https://public.fyers.in/sym_details/{exchange}_sym_master.json"
    request = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; EagleEyeAI/1.0; read-only market data)",
        "Accept": "application/json",
    })
    with urlopen(request, timeout=20) as response:
        payload = json.loads(response.read(12_000_000).decode("utf-8"))
    if not isinstance(payload, dict) or not payload:
        raise ValueError("FYERS symbol master is empty or malformed")
    return payload


def main() -> int:
    now = datetime.now(IST)
    app_id = os.environ.get("FYERS_APP_ID", "").strip()
    access_token = os.environ.get("FYERS_ACCESS_TOKEN", "").strip()
    duration = int(os.environ.get("FYERS_FEED_TEST_SECONDS", "60"))
    if duration < 30 or duration > 300:
        raise ValueError("FYERS_FEED_TEST_SECONDS must be between 30 and 300")
    base = {
        "generated_at": now.isoformat(),
        "provider": "FYERS Data Socket",
        "read_only": True,
        "trading_permissions_requested": False,
    }
    if not _market_open(now):
        report = {**base, "status": "MARKET_CLOSED",
                  "reason": "FYERS live socket test only runs during NSE cash-market hours."}
        _write_report(report)
        print(json.dumps(report, indent=2))
        return 0
    if not app_id or not access_token:
        report = {**base, "status": "BLOCKED_MISSING_CONFIGURATION",
                  "reason": "FYERS_APP_ID and FYERS_ACCESS_TOKEN are required. Complete daily FYERS login and 2FA first."}
        _write_report(report)
        print(json.dumps(report, indent=2))
        return 0
    try:
        auth_string = validate_access_token(app_id, access_token)
    except Exception as exc:
        report = {**base, "status": "BLOCKED_INVALID_CONFIGURATION",
                  "reason": type(exc).__name__}
        _write_report(report)
        print(json.dumps(report, indent=2))
        return 0

    config = json.loads((ROOT / "config" / "intraday_watchlist.json").read_text(encoding="utf-8"))
    universe, universe_source_status = resolve_universe(config)
    stocks = [item["symbol"] for item in universe]
    try:
        nse_master = fetch_symbol_master("NSE_CM")
        bse_master = fetch_symbol_master("BSE_CM")
        symbols, missing_symbols = resolve_fyers_symbols(stocks, config["indices"], nse_master, bse_master)
    except Exception as exc:
        report = {**base, "status": "BLOCKED_SYMBOL_MASTER_UNAVAILABLE",
                  "reason": type(exc).__name__}
        _write_report(report)
        print(json.dumps(report, indent=2))
        return 0
    if len(symbols) < 5:
        report = {**base, "status": "BLOCKED_INSUFFICIENT_VALID_SYMBOLS",
                  "symbols_requested": len(symbols),
                  "symbols_missing_from_master": missing_symbols,
                  "reason": "Fewer than five requested instruments were found in the current official symbol masters."}
        _write_report(report)
        print(json.dumps(report, indent=2))
        return 0
    builder = FiveMinuteCandleBuilder()
    connected = threading.Event()
    closed = threading.Event()
    counters = {"ticks": 0, "messages": 0, "errors": 0, "completed_bars": 0}
    latest_tick = {"at": None}
    socket_holder = {"socket": None}

    def on_message(message):
        counters["messages"] += 1
        try:
            tick = normalize_fyers_tick(message)
            if tick is None:
                return
            counters["ticks"] += 1
            latest_tick["at"] = tick["timestamp"]
            counters["completed_bars"] += len(builder.update(tick))
        except Exception:
            counters["errors"] += 1

    def on_error(_message):
        counters["errors"] += 1

    def on_close(_message):
        closed.set()

    def on_connect():
        try:
            socket_holder["socket"].subscribe(symbols=symbols, data_type="SymbolUpdate")
            connected.set()
            socket_holder["socket"].keep_running()
        except Exception:
            counters["errors"] += 1
            closed.set()

    try:
        from fyers_apiv3.FyersWebsocket import data_ws
        socket_holder["socket"] = data_ws.FyersDataSocket(
            access_token=auth_string,
            log_path="",
            litemode=False,
            write_to_file=False,
            reconnect=True,
            on_connect=on_connect,
            on_close=on_close,
            on_error=on_error,
            on_message=on_message,
            reconnect_retry=10,
        )
    except Exception as exc:
        report = {**base, "status": "BLOCKED_SDK_UNAVAILABLE",
                  "reason": type(exc).__name__}
        _write_report(report)
        print(json.dumps(report, indent=2))
        return 0

    thread = threading.Thread(target=socket_holder["socket"].connect, daemon=True)
    thread.start()
    deadline = time_module.monotonic() + duration
    while time_module.monotonic() < deadline:
        builder.finalize_due(datetime.now(IST))
        if closed.is_set() and not connected.is_set():
            break
        time_module.sleep(0.5)
    try:
        socket_holder["socket"].close_connection()
    except Exception:
        counters["errors"] += 1
    thread.join(timeout=5)

    latest = datetime.fromisoformat(latest_tick["at"]) if latest_tick["at"] else None
    age = (datetime.now(IST) - latest).total_seconds() if latest else None
    status, reason = classify_stream_health(
        connected.is_set(), counters["ticks"], len(builder.last_tick_at),
        age, counters["errors"], minimum_symbols=min(5, len(symbols)),
    )
    report = {
        **base,
        "status": status,
        "reason": reason,
        "connection_established": connected.is_set(),
        "connection_closed": closed.is_set(),
        "symbols_requested": len(symbols),
        "symbols_missing_from_master": missing_symbols,
        "universe_source_status": universe_source_status,
        "unique_symbols_seen": len(builder.last_tick_at),
        "messages_received": counters["messages"],
        "usable_ticks_received": counters["ticks"],
        "completed_five_minute_bars": sum(
            len(builder.candles(symbol)) for symbol in builder.completed
        ),
        "callback_errors": counters["errors"],
        "latest_exchange_tick_at": latest.isoformat() if latest else None,
        "latest_exchange_tick_age_seconds": round(age, 1) if age is not None else None,
        "symbol_limit": 100,
        "duration_seconds": duration,
    }
    _write_report(report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
