"""Scheduled paper-only intraday monitor. Yahoo data is unofficial, not licensed live."""
from __future__ import annotations
import json
from datetime import datetime, timezone
import math
from pathlib import Path
from intraday_data import fetch_intraday_candles
from intraday_engine import evaluate_intraday, evaluate_market_regime

ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "intraday-state.json"


def capital_affordability(price: float, capital: float = 1000) -> dict:
    """Whole-share cash affordability; excludes broker charges and slippage."""
    try:
        value = float(price)
    except (TypeError, ValueError):
        value = float("nan")
    if not math.isfinite(value) or value <= 0:
        return {
            "latest_price": None,
            "max_quantity_by_capital": 0,
            "capital_affordable_whole_share": False,
            "capital_note": "Valid latest price unavailable.",
        }
    quantity = max(0, int(capital // value))
    return {
        "latest_price": round(value, 2),
        "max_quantity_by_capital": quantity,
        "capital_affordable_whole_share": quantity > 0,
        "capital_note": None if quantity > 0 else f"One whole share exceeds the ₹{capital:,.0f} cash-capital limit.",
    }


def main() -> None:
    now = datetime.now(timezone.utc)
    config = json.loads(WATCHLIST.read_text())
    symbols = config.get("symbols", [])
    results = []
    try:
        nifty_context = evaluate_market_regime(fetch_intraday_candles("NIFTY50"), now)
    except Exception as exc:
        nifty_context = {"regime": "UNAVAILABLE", "reason": f"Benchmark unavailable: {type(exc).__name__}"}
    sector_indices = sorted({entry.get("sector_index") for entry in symbols
                             if isinstance(entry, dict) and entry.get("sector_index")})
    sector_contexts = {}
    for sector_index in sector_indices:
        try:
            sector_contexts[sector_index] = evaluate_market_regime(fetch_intraday_candles(sector_index), now)
        except Exception as exc:
            sector_contexts[sector_index] = {"regime": "UNAVAILABLE",
                                             "reason": f"Sector benchmark unavailable: {type(exc).__name__}"}
    for entry in symbols:
        symbol = entry["symbol"] if isinstance(entry, dict) else entry
        sector_index = entry.get("sector_index") if isinstance(entry, dict) else None
        sector_context = sector_contexts.get(
            sector_index, {"regime": "UNAVAILABLE", "reason": "No sector index configured."}
        )
        market_context = dict(nifty_context)
        market_context["sector"] = sector_context
        item = {
            "symbol": symbol,
            "decision": "WAIT",
            "reason": "No verified candle set available.",
            "data_status": "unavailable",
            "provider": "Yahoo Finance chart API (unofficial; not licensed live data)",
            "candles_received": 0,
            "latest_candle_at": None,
            "retrieved_at": now.isoformat(),
            "probability": None,
        }
        try:
            candles = fetch_intraday_candles(symbol)
            item["candles_received"] = len(candles)
            item["latest_candle_at"] = candles[-1]["timestamp"]
            item["retrieved_at"] = candles[-1]["retrieved_at"]
            item["provider"] = candles[-1]["provider"]
            result = evaluate_intraday(candles, now, market_context=market_context)
            item.update(result)
            item["symbol"] = symbol
            item.update(capital_affordability(candles[-1]["close"], capital=1000))
            item["candles_received"] = len(candles)
            item["latest_candle_at"] = candles[-1]["timestamp"]
            item["retrieved_at"] = candles[-1]["retrieved_at"]
            item["provider"] = candles[-1]["provider"]
            if result.get("data_status") == "timestamped_intraday_candles":
                item["data_status"] = "unofficial_intraday_candles"
        except Exception as exc:
            item["reason"] = f"Data unavailable: {type(exc).__name__}"
            item["error_detail"] = str(exc)[:180]
        results.append(item)

    payload = {
        "generated_at": now.isoformat(),
        "market_session": "IST 09:15–15:30, weekdays",
        "mode": "PAPER_ONLY",
        "source_warning": "Yahoo Finance chart API is unofficial, may be delayed or rate-limited, and is not an exchange-licensed live feed.",
        "automation_warning": "GitHub scheduled jobs can be delayed. This is not continuous surveillance or a real-time trading signal. Groww executions and realised P&L are not connected, so daily trade/loss limits are not enforced by this monitor.",
        "capital_model_inr": 1000,
        "planned_daily_loss_limit_inr": 20,
        "max_planned_risk_per_trade_inr": 10,
        "max_trades_per_day": 2,
        "risk_controls_enforced": False,
        "risk_control_limitation": "No Groww order or realised-P&L connection; the limits above are model defaults, not broker-enforced controls.",
        "market_regime": nifty_context,
        "results": results,
    }
    OUTPUT.write_text(json.dumps(payload, indent=2) + "\n")


if __name__ == "__main__":
    main()
