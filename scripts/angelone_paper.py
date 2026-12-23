"""Evaluate Angel One authenticated candles in advisory/paper mode only."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from intraday_engine import evaluate_intraday, evaluate_market_regime
from run_intraday_paper import extract_raw_setup, market_breadth

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "angelone-intraday-candles.json"
OUTPUT = ROOT / "angelone-paper-state.json"
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
IST = ZoneInfo("Asia/Kolkata")


def build_paper_state(snapshot: dict, config: dict, now: datetime | None = None) -> dict:
    generated = datetime.fromisoformat(str(snapshot["generated_at"]).replace("Z", "+00:00"))
    current = now or generated
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(IST)
    symbols = snapshot.get("symbols") or {}
    if not isinstance(symbols, dict) or not symbols:
        raise ValueError("Authenticated candle snapshot is empty")

    def candles_for(name: str) -> list[dict]:
        item = symbols.get(name) or {}
        return item.get("candles") or []

    index_names = config.get("indices", [])
    index_contexts = {}
    for name in index_names:
        bars = candles_for(name)
        index_contexts[name] = evaluate_market_regime(bars, current) if bars else {
            "regime": "UNAVAILABLE", "reason": "Authenticated benchmark candles missing."
        }
    nifty = index_contexts.get("NIFTY50", {"regime": "UNAVAILABLE", "reason": "NIFTY50 benchmark missing."})

    results = []
    raw_setups = []
    for entry in config.get("symbols", []):
        symbol = entry["symbol"]
        sector_name = entry.get("sector_index", "NIFTY50")
        bars = candles_for(symbol)
        sector = index_contexts.get(sector_name, {"regime": "UNAVAILABLE", "reason": "Sector benchmark missing."})
        market_context = {
            "regime": nifty.get("regime", "UNAVAILABLE"),
            "timestamp": nifty.get("timestamp"),
            "metrics": nifty.get("metrics", {}),
            "sector": {
                "regime": sector.get("regime", "UNAVAILABLE"),
                "timestamp": sector.get("timestamp"),
            },
        }
        item = {
            "symbol": symbol,
            "decision": "WAIT",
            "direction": None,
            "reason": "Authenticated Angel One candles unavailable.",
            "provider": "Angel One SmartAPI historical (authenticated; read-only)",
            "data_status": "unavailable",
            "candles_received": len(bars),
            "probability": None,
            "retrieved_at": snapshot.get("generated_at"),
        }
        if bars:
            latest = bars[-1]["timestamp"]
            item.update({
                "latest_candle_at": latest,
                "timestamp_integrity": (symbols[symbol].get("diagnostics") or {}),
                "data_status": "authenticated_historical_completed_bars",
            })
            first_open, last_close = float(bars[0]["open"]), float(bars[-1]["close"])
            item["session_return_pct"] = round((last_close / first_open - 1) * 100, 3) if first_open > 0 else None
            long_result = evaluate_intraday(bars, current, market_context=market_context, direction="LONG")
            short_result = evaluate_intraday(bars, current, market_context=market_context, direction="SHORT")
            chosen = long_result if long_result.get("decision") == "LONG_CANDIDATE" else short_result
            item["long_decision"] = long_result.get("decision")
            item["long_reason"] = long_result.get("reason")
            item["short_decision"] = short_result.get("decision")
            item["short_reason"] = short_result.get("reason")
            item["decision"] = chosen.get("decision", "WAIT")
            item["direction"] = chosen.get("direction")
            item["reason"] = chosen.get("reason")
            item["metrics"] = chosen.get("metrics")
            raw = extract_raw_setup(chosen, chosen.get("direction") or "WAIT")
            if raw:
                item["raw_setup"] = raw
                raw_setups.append({"symbol": symbol, **raw})
            if chosen.get("signal_valid"):
                item["candidate"] = {key: chosen.get(key) for key in (
                    "direction", "entry_reference", "stop_loss", "target_2R", "quantity",
                    "planned_risk", "capital_required", "expected_net_target_profit",
                    "worst_case_stop_net_loss", "estimated_round_trip_costs",
                )}
        results.append(item)

    candidates = [row for row in results if row.get("candidate")]
    candidates.sort(key=lambda row: (row["candidate"].get("expected_net_target_profit") or -1e9), reverse=True)
    return {
        "generated_at": current.isoformat(),
        "mode": "ANGELONE_READ_ONLY_PAPER_ONLY",
        "provider": "Angel One SmartAPI historical (authenticated; read-only)",
        "market_session": current.date().isoformat(),
        "market_regime": nifty,
        "index_surveillance": index_contexts,
        "universe_configured": len(config.get("symbols", [])),
        "universe_with_candles": sum(bool(candles_for(x["symbol"])) for x in config.get("symbols", [])),
        "ranked_candidates": candidates,
        "raw_research_setups": raw_setups,
        "market_breadth": market_breadth(results, current),
        "results": results,
        "risk_controls_enforced": False,
        "automation_warning": "Advisory/paper output only. No order endpoint is called. Signals are not validated probabilities, and this historical-candle polling feed is not a tick-level WebSocket stream.",
        "data_warning": snapshot.get("warning"),
    }


def main() -> None:
    snapshot = json.loads(INPUT.read_text())
    config = json.loads(WATCHLIST.read_text())
    state = build_paper_state(snapshot, config)
    OUTPUT.write_text(json.dumps(state, indent=2) + "\n")


if __name__ == "__main__":
    main()
