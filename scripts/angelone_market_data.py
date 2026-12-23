"""Collect read-only five-minute candles from Angel One SmartAPI.

No order APIs are called. Requires the user's own SmartAPI credentials in
environment variables; snapshots are not published if authentication/data fail.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from angelone_smartapi import AngelOneReadOnlyClient, SmartAPIError

ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "angelone-intraday-candles.json"
STATUS_OUTPUT = ROOT / "angelone-feed-status.json"
IST = ZoneInfo("Asia/Kolkata")
MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
BAR = timedelta(minutes=5)

INDEX_ALIASES = {
    "NIFTY50": {"NIFTY 50", "NIFTY"},
    "SENSEX": {"SENSEX", "BSE SENSEX"},
    "NIFTYBANK": {"NIFTY BANK", "BANKNIFTY", "NIFTYBANK"},
    "NIFTYIT": {"NIFTY IT", "NIFTYIT"},
    "NIFTYENERGY": {"NIFTY ENERGY", "NIFTYENERGY"},
    "NIFTYAUTO": {"NIFTY AUTO", "NIFTYAUTO"},
    "NIFTYPHARMA": {"NIFTY PHARMA", "NIFTYPHARMA"},
    "NIFTYMETAL": {"NIFTY METAL", "NIFTYMETAL"},
    "NIFTYFMCG": {"NIFTY FMCG", "NIFTYFMCG"},
    "NIFTYREALTY": {"NIFTY REALTY", "NIFTYREALTY"},
}


def _norm(value: str) -> str:
    return "".join(ch for ch in str(value).upper() if ch.isalnum())


def resolve_instrument(master: list[dict], symbol: str) -> dict | None:
    """Resolve an NSE equity or index using the official SmartAPI scrip master."""
    if symbol not in INDEX_ALIASES:
        target = _norm(symbol + "-EQ")
        matches = [
            row for row in master
            if str(row.get("exch_seg", "")).upper() == "NSE"
            and str(row.get("instrumenttype", "")).upper() in {"EQ", ""}
            and _norm(row.get("symbol", "")) == target
            and str(row.get("token", "")).strip()
        ]
    else:
        aliases = {_norm(x) for x in INDEX_ALIASES[symbol]}
        exchanges = {"BSE"} if symbol == "SENSEX" else {"NSE"}
        matches = [
            row for row in master
            if str(row.get("exch_seg", "")).upper() in exchanges
            and _norm(row.get("symbol", "")) in aliases | {_norm(x + "-EQ") for x in INDEX_ALIASES[symbol]}
            and str(row.get("token", "")).strip()
        ]
        if not matches:
            matches = [
                row for row in master
                if str(row.get("exch_seg", "")).upper() in exchanges
                and _norm(row.get("name", "")) in aliases
                and str(row.get("token", "")).strip()
            ]
    if not matches:
        return None
    matches.sort(key=lambda row: (str(row.get("instrumenttype", "")).upper() not in {"AMXIDX", "INDEX", ""}, str(row.get("symbol", ""))))
    row = matches[0]
    return {
        "symbol": symbol,
        "token": str(row["token"]),
        "exchange": str(row.get("exch_seg", "NSE")).upper(),
        "master_symbol": str(row.get("symbol", "")),
        "instrument_type": str(row.get("instrumenttype", "")),
    }


def load_instrument_master(opener=urlopen) -> list[dict]:
    request = Request(MASTER_URL, headers={"User-Agent": "EagleEyeAI/1.0", "Accept": "application/json"})
    with opener(request, timeout=25) as response:
        payload = json.loads(response.read(30_000_000).decode("utf-8"))
    if not isinstance(payload, list) or not payload:
        raise SmartAPIError("SmartAPI instrument master returned an invalid payload")
    return payload


def completed_session_candles(rows: list[dict], now: datetime) -> tuple[list[dict], dict]:
    """Keep valid current-session candles only; remove unfinished terminal intervals."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = now.astimezone(IST)
    output = []
    invalid = 0
    for row in rows:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                invalid += 1
                continue
            stamp = stamp.astimezone(IST)
            values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(__import__("math").isfinite(v) for v in values.values()):
                invalid += 1
                continue
            if min(values["open"], values["high"], values["low"], values["close"]) <= 0 or values["volume"] < 0:
                invalid += 1
                continue
            if values["high"] < max(values["open"], values["close"], values["low"]) or values["low"] > min(values["open"], values["close"]):
                invalid += 1
                continue
            if stamp.date() != current.date() or not (clock_time(9, 15) <= stamp.time() <= clock_time(15, 25)):
                continue
            if stamp + BAR > current:
                continue
            output.append({"timestamp": stamp.isoformat(), **values})
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid += 1
    output.sort(key=lambda x: x["timestamp"])
    deduped = []
    seen = set()
    for row in output:
        if row["timestamp"] not in seen:
            seen.add(row["timestamp"])
            deduped.append(row)
        else:
            invalid += 1
    gaps = [
        (datetime.fromisoformat(deduped[i]["timestamp"]) - datetime.fromisoformat(deduped[i-1]["timestamp"])).total_seconds() / 60
        for i in range(1, len(deduped))
    ]
    diagnostics = {
        "valid_completed_candles": len(deduped),
        "invalid_or_duplicate_rows": invalid,
        "interior_gap_count": sum(delta != 5 for delta in gaps),
        "strict_five_minute_continuity": bool(deduped) and len(deduped) >= 2 and all(delta == 5 for delta in gaps),
        "latest_candle_at": deduped[-1]["timestamp"] if deduped else None,
        "latest_bar_close_at": (datetime.fromisoformat(deduped[-1]["timestamp"]) + BAR).isoformat() if deduped else None,
        "age_seconds_at_scan": round((current - (datetime.fromisoformat(deduped[-1]["timestamp"]) + BAR)).total_seconds(), 1) if deduped else None,
    }
    return deduped, diagnostics


def collect(now: datetime | None = None, master: list[dict] | None = None, client=None, sleeper=time.sleep) -> dict:
    current = now or datetime.now(IST)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(IST)
    if current.weekday() >= 5 or current.time() < clock_time(9, 20) or current.time() > clock_time(15, 30):
        return {"status": "OUTSIDE_MARKET_WINDOW", "generated_at": current.isoformat(), "symbols": {}, "errors": {}}

    config = json.loads(WATCHLIST.read_text())
    stock_symbols = [x["symbol"] for x in config.get("symbols", [])]
    index_symbols = list(config.get("indices", []))
    symbols = list(dict.fromkeys(index_symbols + stock_symbols))
    master_rows = master if master is not None else load_instrument_master()
    client = client or AngelOneReadOnlyClient()
    client.login()

    start = current.replace(hour=9, minute=15, second=0, microsecond=0)
    end = current.replace(second=0, microsecond=0)
    collected, errors, instruments = {}, {}, {}
    for symbol in symbols:
        instrument = resolve_instrument(master_rows, symbol)
        if instrument is None:
            errors[symbol] = "Instrument token not found in official SmartAPI scrip master."
            continue
        instruments[symbol] = instrument
        try:
            raw = client.historical_candles(
                instrument["token"], start, end,
                exchange=instrument["exchange"], interval="FIVE_MINUTE"
            )
            candles, diagnostics = completed_session_candles(raw, current)
            if not candles:
                errors[symbol] = "No completed current-session five-minute candles returned."
                continue
            collected[symbol] = {
                "instrument": instrument,
                "candles": candles,
                "diagnostics": diagnostics,
                "provider": "Angel One SmartAPI historical (authenticated; read-only)",
            }
        except Exception as exc:
            errors[symbol] = f"{type(exc).__name__}: {str(exc)[:180]}"
        sleeper(0.55)  # Historical endpoint: documented limit is 2 requests/second.

    if "NIFTY50" not in collected:
        raise SmartAPIError("NIFTY50 benchmark candles are missing; refusing to publish a partial market feed.")
    if not collected:
        raise SmartAPIError("No instruments produced valid completed candles; refusing to publish an empty feed.")

    result = {
        "generated_at": current.isoformat(),
        "mode": "READ_ONLY_AUTHENTICATED_MARKET_DATA",
        "provider": "Angel One SmartAPI historical",
        "market_session_date": current.date().isoformat(),
        "instruments_requested": len(symbols),
        "instruments_collected": len(collected),
        "instruments_failed": len(errors),
        "symbols": collected,
        "errors": errors,
        "warning": "Read-only market-data snapshot. No order APIs are implemented or called. Candles are historical API responses, not a tick-by-tick WebSocket feed. Check latest_bar_close_at and diagnostics before use.",
    }
    return result


def main() -> None:
    now = datetime.now(IST)
    try:
        result = collect(now=now)
    except Exception as exc:
        status = {
            "generated_at": now.isoformat(),
            "status": "FAILED_CLOSED",
            "error_type": type(exc).__name__,
            "error": str(exc)[:240],
            "provider": "Angel One SmartAPI historical",
        }
        STATUS_OUTPUT.write_text(json.dumps(status, indent=2) + "\n")
        raise
    if result["status"] == "OUTSIDE_MARKET_WINDOW":
        STATUS_OUTPUT.write_text(json.dumps(result, indent=2) + "\n")
        return
    OUTPUT.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    STATUS_OUTPUT.write_text(json.dumps({
        "generated_at": result["generated_at"],
        "status": "SUCCESS",
        "instruments_requested": result["instruments_requested"],
        "instruments_collected": result["instruments_collected"],
        "instruments_failed": result["instruments_failed"],
        "provider": result["provider"],
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
