"""Research volume-effort versus price-result states; research only, never signals."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from math import comb
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from candle_research import HORIZONS, build_observations, sign_test_p_value
from historical_intraday_data import fetch_historical_intraday_candles

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "effort-result-research.json"


def effort_result_state(volume_band: str, volatility: str) -> str:
    """OHLCV proxy for participation (volume) versus price response (range)."""
    if volume_band == "volume_high" and volatility == "range_compression":
        return "high_effort_low_result"
    if volume_band == "volume_high" and volatility == "range_expansion":
        return "high_effort_high_result"
    if volume_band == "volume_low" and volatility == "range_expansion":
        return "low_effort_high_result"
    if volume_band == "volume_low" and volatility == "range_compression":
        return "low_effort_low_result"
    if volume_band in {"volume_unknown", "volume_insufficient"} or volatility == "range_unknown":
        return "insufficient_history"
    return "balanced_or_mixed"


def add_effort_result_state(observations: list[dict]) -> list[dict]:
    """Attach a joint state without using any future candle information."""
    output = []
    for item in observations:
        state = effort_result_state(
            item.get("relative_volume_band", "volume_unknown"),
            item.get("volatility_context", "range_unknown"),
        )
        output.append({**item, "effort_result_state": state})
    return output


def _paired_session_differences(events: list[dict], controls: list[dict],
                                return_key: str, cutoff: str) -> dict:
    """Match event returns to same-state, same-session, same-time controls.

    The event candle is explicitly excluded. No fallback to unmatched controls.
    Session means, not individual candles, are the inferential unit.
    """
    controls_by_bucket = defaultdict(list)
    for row in controls:
        if row.get("date", "") >= cutoff:
            controls_by_bucket[(row.get("date"), row.get("time_bucket"))].append(row)

    by_session = defaultdict(list)
    matched_events = 0
    for event in events:
        if event.get("date", "") < cutoff:
            continue
        bucket = (event.get("date"), event.get("time_bucket"))
        matches = [
            row for row in controls_by_bucket.get(bucket, [])
            if row.get("timestamp") != event.get("timestamp")
        ]
        if not matches:
            continue
        control_mean = mean(float(row[return_key]) for row in matches)
        by_session[event["date"]].append(float(event[return_key]) - control_mean)
        matched_events += 1

    session_differences = [mean(values) for _, values in sorted(by_session.items()) if values]
    return {
        "matched_events": matched_events,
        "sessions": len(session_differences),
        "session_differences": session_differences,
        "mean_paired_excess_pct": round(mean(session_differences), 5) if session_differences else None,
        "positive_sessions": sum(value > 0 for value in session_differences),
        "negative_sessions": sum(value < 0 for value in session_differences),
        "sign_p_value": sign_test_p_value(session_differences),
    }


def summarize_symbol(observations: list[dict], symbol: str) -> list[dict]:
    baseline = [row for row in observations if row.get("pattern") == "__baseline__"]
    patterns = [row for row in observations if row.get("pattern") != "__baseline__"]
    days = sorted({row["date"] for row in baseline})
    if len(days) < 5:
        return []
    cutoff = days[max(1, min(len(days) - 1, int(len(days) * 0.7)))]
    results = []

    for pattern in sorted({row["pattern"] for row in patterns}):
        for state in sorted({row["effort_result_state"] for row in observations}):
            if state in {"insufficient_history", "balanced_or_mixed"}:
                continue
            event_rows = [row for row in patterns
                          if row["pattern"] == pattern and row["effort_result_state"] == state]
            if not event_rows:
                continue
            state_controls = [row for row in baseline if row["effort_result_state"] == state]
            for horizon in HORIZONS:
                return_key = f"forward_{horizon}bar_return_pct"
                if not all(return_key in row for row in event_rows):
                    continue
                paired = _paired_session_differences(event_rows, state_controls, return_key, cutoff)
                # Keep low-sample results visible, but do not assign inferential p-values to them.
                adequate = paired["matched_events"] >= 20 and paired["sessions"] >= 10
                p_value = paired["sign_p_value"] if adequate else None
                results.append({
                    "symbol": symbol,
                    "pattern": pattern,
                    "effort_result_state": state,
                    "horizon_minutes": horizon * 5,
                    "holdout_from": cutoff,
                    "matched_events": paired["matched_events"],
                    "holdout_sessions": paired["sessions"],
                    "paired_excess_mean_pct": paired["mean_paired_excess_pct"],
                    "positive_sessions": paired["positive_sessions"],
                    "negative_sessions": paired["negative_sessions"],
                    "sign_p_value": round(p_value, 8) if p_value is not None else None,
                    "sample_adequate_for_screen": adequate,
                })
    return results


def apply_global_bh(rows: list[dict]) -> None:
    """One global Benjamini-Hochberg family across all screened interactions."""
    eligible = sorted(
        (row for row in rows if row.get("sign_p_value") is not None),
        key=lambda row: row["sign_p_value"],
    )
    total = len(eligible)
    running = 1.0
    for rank in range(total, 0, -1):
        row = eligible[rank - 1]
        running = min(running, row["sign_p_value"] * total / rank)
        row["fdr_q_value"] = round(min(1.0, running), 8)
    for row in rows:
        row.setdefault("fdr_q_value", None)


def main() -> None:
    config = json.loads(WATCHLIST.read_text())
    symbols = [item["symbol"] if isinstance(item, dict) else item
               for item in config.get("symbols", [])]
    all_rows = []
    errors = []
    fetched = 0
    for symbol in symbols:
        try:
            candles = fetch_historical_intraday_candles(symbol)
            observations = add_effort_result_state(build_observations(candles, symbol))
            all_rows.extend(summarize_symbol(observations, symbol))
            fetched += 1
        except Exception as exc:
            errors.append({"symbol": symbol, "error": type(exc).__name__})

    apply_global_bh(all_rows)
    significant = [row for row in all_rows
                   if row.get("fdr_q_value") is not None and row["fdr_q_value"] < 0.05]
    significant.sort(key=lambda row: (row["fdr_q_value"], -abs(row.get("paired_excess_mean_pct") or 0)))
    OUTPUT.write_text(json.dumps({
        "generated_at": datetime.now(IST).isoformat(),
        "mode": "EFFORT_RESULT_STATE_INTERACTION_RESEARCH",
        "provider": "Yahoo Finance 5-minute history (unofficial; not exchange-licensed)",
        "symbols_configured": len(symbols),
        "symbols_fetched": fetched,
        "hypotheses_tested": sum(row.get("sign_p_value") is not None for row in all_rows),
        "cohorts_reported": len(all_rows),
        "fdr_q_threshold": 0.05,
        "significant_cohorts": len(significant),
        "top_screened_cohorts": significant[:30],
        "results": all_rows,
        "errors": errors,
        "state_definitions": {
            "high_effort_low_result": "Relative volume >=1.5x prior 20 bars while current range <=0.7x prior 20-bar median.",
            "high_effort_high_result": "Relative volume >=1.5x and current range >=1.5x prior 20-bar median.",
            "low_effort_high_result": "Relative volume <0.8x and current range >=1.5x prior 20-bar median.",
            "low_effort_low_result": "Relative volume <0.8x and current range <=0.7x prior 20-bar median.",
        },
        "method": "Pattern events are compared with baseline candles in the same symbol, same state, same session and same 30-minute time bucket; the event candle is excluded. Holdout is the final 30% of chronological sessions per symbol. Inference uses session-mean paired differences and one global Benjamini-Hochberg correction. Cohorts require at least 20 matched events and 10 holdout sessions for p-values.",
        "warning": "This is an exploratory OHLCV effort/result proxy, not actual order flow, bid/ask absorption, liquidity, or a predictive probability. It is not a trading signal. Volume and range states are correlated; horizons overlap; symbols are correlated; holdout windows are short; results exclude fees, spread, slippage and market impact. Yahoo data is unofficial.",
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
