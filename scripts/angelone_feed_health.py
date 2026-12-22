"""Bounded, read-only Angel One live-feed health probe; never stores or prints prices."""
from __future__ import annotations

import json
import os
import socket
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from angelone_smartapi import AngelOneReadOnlyClient
from angelone_instruments import fetch_instrument_master, build_nse_subscription_groups
from angelone_live_feed import run_read_only_stream, MODE_QUOTE

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")


def market_session_status(now: datetime | None = None) -> dict:
    current = now or datetime.now(IST)
    current = current.astimezone(IST)
    open_now = current.weekday() < 5 and time(9, 15) <= current.time() < time(15, 30)
    return {"is_open": open_now, "local_time": current.isoformat(),
            "session": "NSE_CASH" if open_now else "CLOSED"}


def main() -> int:
    session = market_session_status()
    if not session["is_open"]:
        print(json.dumps({"status": "MARKET_CLOSED", "session": session,
                          "note": "No live market-feed test was attempted outside NSE cash-market hours."}))
        return 0

    required = ("ANGELONE_API_KEY", "ANGELONE_CLIENT_CODE", "ANGELONE_PIN",
                "ANGELONE_TOTP_SECRET", "ANGELONE_LOCAL_IP",
                "ANGELONE_PUBLIC_IP", "ANGELONE_MAC_ADDRESS")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        print(json.dumps({"status": "BLOCKED_MISSING_CONFIGURATION", "missing": missing}))
        return 2

    duration = int(os.environ.get("EAGLEEYE_FEED_TEST_SECONDS", "180"))
    config = json.loads((ROOT / "config" / "intraday_watchlist.json").read_text())
    symbols = [item["symbol"] for item in config.get("symbols", [])]
    master = fetch_instrument_master()
    groups, misses = build_nse_subscription_groups(symbols, master)
    expected = sum(len(group["tokens"]) for group in groups)
    if expected == 0:
        print(json.dumps({"status": "BLOCKED_NO_INSTRUMENT_TOKENS", "missing_symbols": misses}))
        return 3

    client = AngelOneReadOnlyClient()
    try:
        client.login()
        seen_tokens = set()
        latest_exchange_ms = None
        malformed = 0

        def on_tick(tick: dict) -> None:
            nonlocal latest_exchange_ms, malformed
            if tick.get("mode") != MODE_QUOTE or not tick.get("token"):
                malformed += 1
                return
            seen_tokens.add(str(tick["token"]))
            stamp = int(tick["exchange_timestamp_ms"])
            latest_exchange_ms = stamp if latest_exchange_ms is None else max(latest_exchange_ms, stamp)

        stream = run_read_only_stream(client, groups, duration_seconds=duration,
                                      on_tick=on_tick, mode=MODE_QUOTE)
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        age = (now_ms - latest_exchange_ms) / 1000 if latest_exchange_ms is not None else None
        coverage = len(seen_tokens) / expected if expected else 0.0
        status = ("HEALTHY" if stream["ticks_received"] > 0 and coverage >= 0.8 and age is not None and -5 <= age <= 30
                  else "PARTIAL_TICKS" if stream["ticks_received"] > 0
                  else "CONNECTED_NO_TICKS" if stream["status"] == "CONNECTED_NO_TICKS"
                  else "FEED_UNHEALTHY")
        report = {
            "status": status, "session": session,
            "provider": "Angel One SmartAPI WebSocket 2.0",
            "read_only": True, "duration_seconds": stream["duration_seconds"],
            "ticks_received": stream["ticks_received"],
            "expected_instruments": expected, "instruments_seen": len(seen_tokens),
            "instrument_coverage_pct": round(coverage * 100, 1),
            "latest_exchange_tick_age_seconds": round(age, 1) if age is not None else None,
            "malformed_ticks": malformed, "instrument_mapping_misses": misses,
            "stream_errors": stream["errors"],
            "prices_or_raw_ticks_persisted": False,
        }
        print(json.dumps(report, indent=2))
        return 0 if status in {"HEALTHY", "PARTIAL_TICKS"} else 4
    finally:
        # No order methods are available in this integration.
        client.jwt = None
        client.feed_token = None


if __name__ == "__main__":
    raise SystemExit(main())
