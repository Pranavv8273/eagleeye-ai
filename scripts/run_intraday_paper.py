"""Scheduled market-wide paper monitor. Provider is unofficial Yahoo Finance data."""
from __future__ import annotations
import json
import csv
import io
from urllib.request import Request, urlopen
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from intraday_data import fetch_intraday_candles
from intraday_engine import evaluate_intraday, evaluate_market_regime
from market_intelligence import analyze_candle_intelligence, analyze_orderflow_proxy, summarize_market_regimes

ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "intraday-state.json"
CANDLES_OUTPUT = ROOT / "intraday-candles.json"
PROVIDER = "Yahoo Finance chart API (unofficial; not licensed live data)"
IST = ZoneInfo("Asia/Kolkata")
BAR_INTERVAL = timedelta(minutes=5)


NIFTY50_CSV_URL = "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv"


def timestamp_integrity(candles: list[dict], now: datetime | None = None) -> dict:
    """Expose interval continuity diagnostics without weakening the fail-closed gate."""
    stamps = []
    for row in candles:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                stamps.append(stamp.astimezone(timezone.utc))
        except (KeyError, TypeError, ValueError):
            continue
    stamps.sort()
    deltas = [(stamps[i] - stamps[i-1]) for i in range(1, len(stamps))]
    non_five = [delta for delta in deltas if delta != BAR_INTERVAL]
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    age = (current.astimezone(timezone.utc) - (stamps[-1] + BAR_INTERVAL)).total_seconds() if stamps else None
    return {
        "valid_timestamp_count": len(stamps),
        "duplicate_intervals": sum(delta == timedelta(0) for delta in deltas),
        "five_minute_intervals": sum(delta == BAR_INTERVAL for delta in deltas),
        "non_five_minute_intervals": len(non_five),
        "non_five_minute_interval_examples_minutes": [round(delta.total_seconds() / 60, 3) for delta in non_five[:8]],
        "largest_gap_minutes": round(max((delta.total_seconds() / 60 for delta in deltas), default=0), 3),
        "first_candle_at": stamps[0].isoformat() if stamps else None,
        "latest_candle_at": stamps[-1].isoformat() if stamps else None,
        "latest_bar_close_at": (stamps[-1] + BAR_INTERVAL).isoformat() if stamps else None,
        "latest_candle_age_seconds_at_scan": round(age, 1) if age is not None else None,
        "partial_terminal_candle_dropped": any(bool(row.get("partial_terminal_candle_dropped")) for row in candles),
        "strict_five_minute_continuity": bool(stamps) and len(stamps) >= 2 and not non_five,
    }


def fetch_official_nifty50() -> tuple[list[dict], dict]:
    """Load current NIFTY 50 constituents from NSE's published constituent CSV."""
    request = Request(NIFTY50_CSV_URL, headers={
        "User-Agent": "Mozilla/5.0 EagleEye personal research",
        "Accept": "text/csv,*/*"
    })
    with urlopen(request, timeout=12) as response:
        payload = response.read().decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(payload))
    rows = []
    for row in reader:
        symbol = (row.get("Symbol") or row.get("symbol") or "").strip().upper()
        industry = (row.get("Industry") or row.get("industry") or "").strip().lower()
        if not symbol:
            continue
        if any(word in industry for word in ("bank", "financial")):
            sector = "NIFTYBANK"
        elif any(word in industry for word in ("information technology", "software", "it services")):
            sector = "NIFTYIT"
        elif any(word in industry for word in ("pharma", "healthcare", "pharmaceutical")):
            sector = "NIFTYPHARMA"
        elif any(word in industry for word in ("automobile", "auto", "tyre")):
            sector = "NIFTYAUTO"
        elif any(word in industry for word in ("metal", "steel", "mining")):
            sector = "NIFTYMETAL"
        elif any(word in industry for word in ("oil", "gas", "power", "energy")):
            sector = "NIFTYENERGY"
        elif any(word in industry for word in ("fmcg", "consumer goods", "food products")):
            sector = "NIFTYFMCG"
        else:
            sector = "NIFTY50"
        rows.append({"symbol": symbol, "sector_index": sector, "industry": industry})
    if len(rows) < 45:
        raise ValueError(f"NSE constituent file returned only {len(rows)} valid symbols.")
    return rows, {"status": "SUCCESS", "source": NIFTY50_CSV_URL, "constituents": len(rows)}


def resolve_universe(config: dict) -> tuple[list[dict], dict]:
    """Merge official current NIFTY 50 constituents with the curated liquid pilot list."""
    curated = {item["symbol"]: dict(item) for item in config.get("symbols", [])}
    try:
        official, source_status = fetch_official_nifty50()
        merged = {item["symbol"]: item for item in official}
        for symbol, item in curated.items():
            merged.setdefault(symbol, item)
        return sorted(merged.values(), key=lambda item: item["symbol"]), source_status
    except Exception as exc:
        return list(curated.values()), {
            "status": "FALLBACK_CURATED_UNIVERSE",
            "reason": f"{type(exc).__name__}: {str(exc)[:160]}",
            "curated_symbols": len(curated)
        }


def capital_affordability(price: float, capital: float = 1000) -> dict:
    try:
        value = float(price)
    except (TypeError, ValueError):
        value = float("nan")
    if not math.isfinite(value) or value <= 0:
        return {"latest_price": None, "max_quantity_by_capital": 0,
                "capital_affordable_whole_share": False, "capital_note": "Valid latest price unavailable."}
    quantity = max(0, int(capital // value))
    return {"latest_price": round(value, 2), "max_quantity_by_capital": quantity,
            "capital_affordable_whole_share": quantity > 0,
            "capital_note": None if quantity else f"One whole share exceeds the ₹{capital:,.0f} cash-capital limit."}


def extract_raw_setup(result: dict, direction: str) -> dict | None:
    """Return a researchable setup even when the economic gate blocks execution."""
    if isinstance(result.get("raw_setup"), dict):
        return {**result["raw_setup"], "block_status": result.get("setup_block_status", "BLOCKED")}
    if result.get("decision") in {"LONG_CANDIDATE", "SHORT_CANDIDATE"}:
        return {
            "direction": direction,
            "entry_reference": result.get("entry_reference"),
            "stop_loss": result.get("stop_loss"),
            "target_2R": result.get("target_2R"),
            "quantity": result.get("quantity"),
            "planned_risk": result.get("planned_risk"),
            "metrics": result.get("metrics", {}),
            "block_status": "EXECUTION_GATE_PASSED",
        }
    return None


def fetch_universe(symbols: list[str], workers: int = 6) -> tuple[dict, dict]:
    """Fetch each unique index/stock once; isolate provider failures per instrument."""
    data, errors = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_intraday_candles, symbol): symbol for symbol in sorted(set(symbols))}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                data[symbol] = future.result()
            except Exception as exc:
                errors[symbol] = f"{type(exc).__name__}: {str(exc)[:140]}"
    return data, errors


def market_breadth(results: list[dict], now: datetime, expected_universe: int | None = None,
                   minimum_coverage: float = 0.70) -> dict:
    """Calculate breadth only when enough stocks share one valid session date."""
    expected = expected_universe if expected_universe is not None else len(results)
    if expected <= 0 or not 0 < minimum_coverage <= 1:
        return {"status": "UNAVAILABLE", "reason": "Invalid breadth coverage configuration.",
                "stocks_with_return_data": 0, "expected_stocks": max(expected, 0)}
    dated = []
    for item in results:
        value = item.get("session_return_pct")
        try:
            stamp = datetime.fromisoformat(str(item["latest_candle_at"]).replace("Z", "+00:00"))
            if (isinstance(value, (int, float)) and math.isfinite(float(value))
                    and stamp.tzinfo is not None):
                dated.append((stamp.astimezone(IST).date().isoformat(), float(value)))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    if not dated:
        return {"status": "UNAVAILABLE", "reason": "No valid timestamped stock returns.",
                "stocks_with_return_data": 0, "expected_stocks": expected}
    # Use one session only; never mix stale and current-session constituents.
    as_of = max(date for date, _ in dated)
    returns = [value for date, value in dated if date == as_of]
    total = len(returns)
    coverage = total / expected
    today = now.astimezone(IST).date().isoformat()
    status = "CURRENT_SESSION" if as_of == today else "LAST_AVAILABLE_SESSION"
    if coverage < minimum_coverage:
        return {"status": "UNAVAILABLE", "as_of_session": as_of,
                "stocks_with_return_data": total, "expected_stocks": expected,
                "coverage_pct": round(coverage * 100, 1),
                "minimum_coverage_pct": round(minimum_coverage * 100, 1),
                "reason": "Insufficient same-session stock coverage; breadth is suppressed to avoid a misleading market-wide reading."}
    up = sum(value > 0 for value in returns)
    down = sum(value < 0 for value in returns)
    flat = sum(value == 0 for value in returns)
    return {"status": status, "as_of_session": as_of, "stocks_with_return_data": total,
            "expected_stocks": expected, "coverage_pct": round(coverage * 100, 1),
            "advancing": up, "declining": down, "unchanged": flat,
            "advance_decline_ratio": round(up / down, 2) if down else (None if not up else "INF"),
            "advance_pct": round(up / total * 100, 1),
            "warning": "Breadth uses one session only and requires minimum universe coverage. It is not live exchange-wide breadth."}


def main() -> None:
    now = datetime.now(timezone.utc)
    config = json.loads(WATCHLIST.read_text())
    entries, universe_source = resolve_universe(config)
    index_symbols = config.get("indices", ["NIFTY50", "SENSEX", "NIFTYBANK"])
    sector_symbols = sorted({entry.get("sector_index") for entry in entries if entry.get("sector_index")})
    requested = list(index_symbols) + sector_symbols + [entry["symbol"] for entry in entries]
    fetched, errors = fetch_universe(requested)

    index_contexts = {}
    for symbol in index_symbols:
        try:
            index_contexts[symbol] = evaluate_market_regime(fetched[symbol], now) if symbol in fetched else {
                "regime": "UNAVAILABLE", "reason": errors.get(symbol, "Index data unavailable.")}
        except Exception as exc:
            index_contexts[symbol] = {"regime": "UNAVAILABLE", "reason": type(exc).__name__}
    nifty_context = index_contexts.get("NIFTY50", {"regime": "UNAVAILABLE", "reason": "NIFTY 50 context missing."})
    sector_contexts = {}
    for symbol in sector_symbols:
        try:
            sector_contexts[symbol] = evaluate_market_regime(fetched[symbol], now) if symbol in fetched else {
                "regime": "UNAVAILABLE", "reason": errors.get(symbol, "Sector data unavailable.")}
        except Exception as exc:
            sector_contexts[symbol] = {"regime": "UNAVAILABLE", "reason": type(exc).__name__}

    CANDLES_OUTPUT.write_text(json.dumps({
        symbol: rows for symbol, rows in fetched.items()
        if symbol not in index_symbols and symbol not in sector_symbols
    }, separators=(",", ":")) + "\n")

    results = []
    for entry in entries:
        symbol, sector_index = entry["symbol"], entry["sector_index"]
        candles = fetched.get(symbol)
        item = {"symbol": symbol, "decision": "WAIT", "reason": errors.get(symbol, "No verified candle set available."),
                "data_status": "unavailable", "provider": PROVIDER, "candles_received": 0,
                "latest_candle_at": None, "retrieved_at": now.isoformat(), "probability": None}
        if candles:
            item.update({"candles_received": len(candles), "latest_candle_at": candles[-1]["timestamp"],
                         "retrieved_at": candles[-1]["retrieved_at"], "provider": candles[-1]["provider"],
                         "timestamp_integrity": timestamp_integrity(candles, now),
                         "candle_intelligence": analyze_candle_intelligence(candles),
                         "orderflow_proxy": analyze_orderflow_proxy(candles)})
            first_open, last_close = float(candles[0]["open"]), float(candles[-1]["close"])
            if first_open > 0:
                item["session_return_pct"] = round((last_close / first_open - 1) * 100, 3)
            market_context = dict(nifty_context)
            market_context["sector"] = sector_contexts.get(sector_index, {"regime": "UNAVAILABLE"})
            long_result = evaluate_intraday(candles, now, market_context=market_context, direction="LONG")
            short_result = evaluate_intraday(candles, now, market_context=market_context, direction="SHORT")
            result = long_result if long_result.get("decision") == "LONG_CANDIDATE" else (
                short_result if short_result.get("decision") == "SHORT_CANDIDATE" else
                (long_result if nifty_context.get("regime") != "BEARISH" else short_result)
            )
            item.update(result)
            item["raw_setups"] = [
                setup for setup in (
                    extract_raw_setup(long_result, "LONG"),
                    extract_raw_setup(short_result, "SHORT"),
                ) if setup is not None
            ]
            item["long_evaluation"] = {"decision": long_result.get("decision"), "reason": long_result.get("reason")}
            item["short_evaluation"] = {"decision": short_result.get("decision"), "reason": short_result.get("reason")}
            item["symbol"] = symbol
            item.update(capital_affordability(last_close, capital=1000))
            item["candles_received"] = len(candles)
            item["latest_candle_at"] = candles[-1]["timestamp"]
            item["retrieved_at"] = candles[-1]["retrieved_at"]
            item["provider"] = candles[-1]["provider"]
            if result.get("data_status") == "timestamped_intraday_candles":
                item["data_status"] = "unofficial_intraday_candles"
            metrics = result.get("metrics", {})
            if result.get("decision") in {"LONG_CANDIDATE", "SHORT_CANDIDATE"}:
                relvol = min(float(metrics.get("relative_volume", 0)), 3.0) / 3.0
                raw_strength = float(metrics.get("relative_strength_vs_nifty_pct", 0))
                relstrength = min(max(raw_strength if result["decision"] == "LONG_CANDIDATE" else -raw_strength, 0), 2.0) / 2.0
                raw_close = float(item["candle_intelligence"].get("close_location_pct", 50)) / 100
                close_location = raw_close if result["decision"] == "LONG_CANDIDATE" else 1 - raw_close
                item["confluence_score"] = round(25 + 20 * relvol + 15 * relstrength + 10 * close_location, 1)
                item["score_type"] = "rule_confluence_not_probability"
        results.append(item)

    candidates = sorted((x for x in results if x.get("decision") in {"LONG_CANDIDATE", "SHORT_CANDIDATE"}),
                        key=lambda x: x.get("confluence_score", 0), reverse=True)
    breadth = market_breadth(results, now, expected_universe=len(entries))
    benchmark_diagnostics = {
        symbol: timestamp_integrity(fetched[symbol], now)
        for symbol in sorted(set(index_symbols + sector_symbols)) if symbol in fetched
    }
    payload = {
        "generated_at": now.isoformat(), "market_session": "IST 09:15–15:30, weekdays",
        "mode": "PAPER_ONLY",
        "universe_name": "Official NSE NIFTY 50 constituents + curated liquid NSE extensions",
        "universe_note": "NIFTY 50 constituent CSV is refreshed on each scan when NSE access succeeds; curated extensions are merged. This is not the complete NSE cash-market universe.",
        "universe_source": universe_source,
        "universe_configured": len(entries), "universe_fetched": sum(bool(fetched.get(x["symbol"])) for x in entries),
        "index_surveillance": index_contexts, "sector_surveillance": sector_contexts,
        "benchmark_timestamp_integrity": benchmark_diagnostics,
        "market_consensus": summarize_market_regimes(index_contexts), "market_breadth": breadth,
        "ranked_candidates": [{"symbol": x["symbol"], "direction": x.get("direction"),
                               "confluence_score": x.get("confluence_score")} for x in candidates],
        "ranked_long_candidates": [x["symbol"] for x in candidates if x.get("decision") == "LONG_CANDIDATE"],
        "ranked_short_candidates": [x["symbol"] for x in candidates if x.get("decision") == "SHORT_CANDIDATE"],
        "source_warning": "Yahoo Finance chart API is unofficial, may be delayed or rate-limited, and is not an exchange-licensed live feed.",
        "automation_warning": "GitHub scheduled jobs run periodically and can be delayed; this is paper-only analysis, not continuous exchange surveillance. Every candidate requires manual verification and execution in Groww.",
        "capital_model_inr": 1000, "planned_daily_loss_limit_inr": 20,
        "max_planned_risk_per_trade_inr": 10, "max_trades_per_day": 2,
        "risk_controls_enforced": False,
        "risk_control_limitation": "Risk limits are model-side planning rules only; they are not enforced by the broker. Record actual fills and realised P&L in the paper journal.",
        "market_regime": nifty_context, "results": results,
        "fetch_errors": errors
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n")


if __name__ == "__main__":
    main()
