"""Download FYERS 5-minute history for EagleEye's validated surveillance universe.

Output is compressed NDJSON plus a sanitized coverage report. Access tokens are
read only from the current process environment and are never written to output.
"""
from __future__ import annotations

import gzip
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fyers_feed_health import fetch_symbol_master
from fyers_history import FyersHistoryClient, history_quality
from fyers_readonly import resolve_fyers_symbols
from run_intraday_paper import resolve_universe

ROOT = Path(__file__).resolve().parents[1]
IST = ZoneInfo("Asia/Kolkata")
DATA_PATH = ROOT / "fyers-history.json.gz"
STATUS_PATH = ROOT / "fyers-history-status.json"


def run_backfill(days: int, app_id: str, access_token: str,
                 today: date | None = None, output_path: Path = DATA_PATH,
                 status_path: Path = STATUS_PATH, client=None) -> dict:
    if days not in {30, 90, 180, 365}:
        raise ValueError("History days must be one of 30, 90, 180 or 365")
    if not app_id or not access_token:
        raise ValueError("FYERS app ID and daily access token are required")
    config = json.loads((ROOT / "config" / "intraday_watchlist.json").read_text(encoding="utf-8"))
    universe, universe_status = resolve_universe(config)
    stocks = [item["symbol"] for item in universe]
    nse_master = fetch_symbol_master("NSE_CM")
    bse_master = fetch_symbol_master("BSE_CM")
    symbols, missing = resolve_fyers_symbols(stocks, config["indices"], nse_master, bse_master)
    if len(symbols) < 5:
        raise RuntimeError("Fewer than five valid FYERS instruments resolved from official symbol masters")
    end = today or datetime.now(IST).date()
    start = end - timedelta(days=days - 1)
    history_client = client or FyersHistoryClient(app_id, access_token)
    retrieved_at = datetime.now(IST)
    per_symbol = {}
    errors = {}
    total = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(output_path, "wt", encoding="utf-8") as stream:
        for symbol in symbols:
            try:
                candles = history_client.fetch(symbol, start, end, retrieved_at)
                for candle in candles:
                    stream.write(json.dumps(candle, separators=(",", ":")) + "\n")
                quality = history_quality(candles)
                per_symbol[symbol] = {
                    "candles": len(candles),
                    "sessions": quality["session_count"],
                    "interior_gaps": quality["interior_gaps"],
                    "duplicate_timestamps": quality["duplicate_timestamps"],
                    "strict_continuity": quality["strict_continuity"],
                }
                total += len(candles)
            except Exception as exc:
                errors[symbol] = type(exc).__name__
    success_count = len(per_symbol)
    symbols_with_data = sum(item["candles"] > 0 for item in per_symbol.values())
    status = "SUCCESS" if symbols_with_data == len(symbols) and not missing and not errors else (
        "PARTIAL" if symbols_with_data else "FAILED"
    )
    report = {
        "generated_at": retrieved_at.isoformat(),
        "provider": "FYERS History API (read-only)",
        "status": status,
        "date_range": {"from": start.isoformat(), "to": end.isoformat()},
        "requested_days": days,
        "symbols_requested": len(symbols) + len(missing),
        "symbols_resolved": len(symbols),
        "symbols_with_data": symbols_with_data,
        "symbols_missing_from_master": missing,
        "universe_source": universe_status,
        "total_completed_candles": total,
        "symbols": per_symbol,
        "errors_by_symbol": errors,
        "data_file": output_path.name,
        "warning": "Historical OHLCV is for research and paper validation. Missing intervals are not imputed; historical results do not establish future profitability.",
    }
    status_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    days = int(os.environ.get("FYERS_HISTORY_DAYS", "0"))
    if days == 0:
        print("FYERS history backfill skipped (FYERS_HISTORY_DAYS=0).")
        return 0
    report = run_backfill(
        days,
        os.environ.get("FYERS_APP_ID", ""),
        os.environ.get("FYERS_ACCESS_TOKEN", ""),
    )
    research_summary = {"status": "SKIPPED"}
    if report["symbols_with_data"]:
        from fyers_history_research import run_research
        research = run_research(DATA_PATH, ROOT / "fyers-history-research.json")
        research_summary = {
            "status": research["status"],
            "sessions": research["sessions"],
            "observations": research["observations"],
            "cohorts_tested": research.get("cohorts_tested", 0),
            "fdr_significant_cohorts": research.get("fdr_significant_cohorts", 0),
        }
    report["research"] = research_summary
    STATUS_PATH.write_text(json.dumps(report, indent=2) + "\\n", encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "symbols_resolved": report["symbols_resolved"],
        "symbols_with_data": report["symbols_with_data"],
        "total_completed_candles": report["total_completed_candles"],
        "errors": len(report["errors_by_symbol"]),
        "research": research_summary,
    }, indent=2))
    return 0 if report["status"] in {"SUCCESS", "PARTIAL"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
