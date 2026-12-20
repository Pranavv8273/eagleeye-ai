"""Market-state transition research. Causal-at-close features; research only, never signals."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from math import comb, isfinite
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

from historical_intraday_data import fetch_historical_intraday_candles

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "market-state-transition-research.json"
BAR = timedelta(minutes=5)
HORIZONS = (1, 2, 3, 6)


def _ema(values: list[float], period: int) -> float:
    alpha = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result
    return result


def _sign_p(values: list[float]) -> float | None:
    signs = [1 if x > 0 else -1 for x in values if x != 0]
    n, k = len(signs), sum(x > 0 for x in signs)
    if n < 2 or k in (0, n):
        return 1.0 if n else None
    tail = sum(comb(n, i) for i in range(min(k, n-k) + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def _valid_candles(candles: list[dict]) -> dict:
    sessions = defaultdict(list)
    for row in candles:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                continue
            stamp = stamp.astimezone(IST)
            bar = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(isfinite(v) for v in bar.values()):
                continue
            if min(bar["open"], bar["high"], bar["low"], bar["close"]) <= 0 or bar["volume"] < 0:
                continue
            if bar["high"] < max(bar["open"], bar["close"], bar["low"]):
                continue
            if bar["low"] > min(bar["open"], bar["close"]):
                continue
            if stamp.weekday() < 5 and (stamp.hour, stamp.minute) >= (9, 15) and (stamp.hour, stamp.minute) <= (15, 25):
                sessions[stamp.date()].append({"timestamp": stamp, **bar})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    for day in sessions:
        sessions[day].sort(key=lambda x: x["timestamp"])
    return dict(sessions)


def classify_market_state(bars: list[dict], index: int) -> str | None:
    """Classify only from bars through index; needs 20 prior bars."""
    if index < 20:
        return None
    window = bars[:index + 1]
    closes = [float(x["close"]) for x in window]
    ranges = [float(x["high"]) - float(x["low"]) for x in window]
    prior_ranges = ranges[index - 20:index]
    prior_volumes = [float(x["volume"]) for x in window[index - 20:index]]
    if len(prior_ranges) != 20 or len(prior_volumes) != 20:
        return None
    baseline_range, baseline_volume = median(prior_ranges), mean(prior_volumes)
    if baseline_range <= 0 or baseline_volume <= 0:
        return None
    trend = "trend_up" if _ema(closes, 9) > _ema(closes, 20) else "trend_down"
    total_volume = sum(float(x["volume"]) for x in window)
    vwap = (sum(((x["high"] + x["low"] + x["close"]) / 3) * x["volume"] for x in window) / total_volume
            if total_volume > 0 else closes[-1])
    vwap_side = "above_vwap" if closes[-1] >= vwap else "below_vwap"
    range_ratio = ranges[index] / baseline_range
    volatility = "vol_expansion" if range_ratio >= 1.5 else "vol_compression" if range_ratio <= 0.7 else "vol_normal"
    volume_ratio = float(window[-1]["volume"]) / baseline_volume
    volume = "volume_high" if volume_ratio >= 1.5 else "volume_low" if volume_ratio < 0.8 else "volume_normal"
    return "|".join((trend, vwap_side, volatility, volume))


def build_transition_observations(candles: list[dict], symbol: str) -> list[dict]:
    """One event per state change; forward returns start at next bar OPEN."""
    output = []
    for day, bars in sorted(_valid_candles(candles).items()):
        states = [classify_market_state(bars, i) for i in range(len(bars))]
        for i in range(21, len(bars) - max(HORIZONS)):
            if bars[i]["timestamp"] - bars[i-1]["timestamp"] != BAR:
                continue
            if states[i] is None or states[i-1] is None or states[i] == states[i-1]:
                continue
            if any(bars[j+1]["timestamp"] - bars[j]["timestamp"] != BAR
                   for j in range(i, i + max(HORIZONS))):
                continue
            entry = float(bars[i+1]["open"])
            if entry <= 0:
                continue
            minute = bars[i]["timestamp"].hour * 60 + bars[i]["timestamp"].minute
            bucket = f"{(minute - 555) // 30:02d}"
            row = {
                "symbol": symbol, "date": day.isoformat(),
                "timestamp": bars[i]["timestamp"].isoformat(),
                "time_bucket": bucket, "from_state": states[i-1],
                "to_state": states[i], "transition": states[i-1] + " -> " + states[i],
                "current_state": states[i],
                "is_transition": True,
            }
            for h in HORIZONS:
                row[f"forward_{h}bar_return_pct"] = (float(bars[i+h]["close"]) / entry - 1) * 100
            output.append(row)
        # Stable-state controls use the same next-open entry convention.
        for i in range(21, len(bars) - max(HORIZONS)):
            if bars[i]["timestamp"] - bars[i-1]["timestamp"] != BAR:
                continue
            if states[i] is None or states[i-1] != states[i]:
                continue
            if any(bars[j+1]["timestamp"] - bars[j]["timestamp"] != BAR
                   for j in range(i, i + max(HORIZONS))):
                continue
            entry = float(bars[i+1]["open"])
            if entry <= 0:
                continue
            minute = bars[i]["timestamp"].hour * 60 + bars[i]["timestamp"].minute
            bucket = f"{(minute - 555) // 30:02d}"
            row = {"symbol": symbol, "date": day.isoformat(),
                   "timestamp": bars[i]["timestamp"].isoformat(), "time_bucket": bucket,
                   "current_state": states[i], "is_transition": False}
            for h in HORIZONS:
                row[f"forward_{h}bar_return_pct"] = (float(bars[i+h]["close"]) / entry - 1) * 100
            output.append(row)
    return output


def _paired_holdout(events: list[dict], controls: list[dict], return_key: str, cutoff: str) -> dict:
    control_map = defaultdict(list)
    for row in controls:
        if row["date"] >= cutoff:
            control_map[(row["date"], row["time_bucket"], row["current_state"])].append(row)
    by_day = defaultdict(list)
    matched = 0
    for event in events:
        if event["date"] < cutoff:
            continue
        key = (event["date"], event["time_bucket"], event["current_state"])
        candidates = [x for x in control_map.get(key, []) if x["timestamp"] != event["timestamp"]]
        if not candidates:
            continue
        by_day[event["date"]].append(float(event[return_key]) - mean(float(x[return_key]) for x in candidates))
        matched += 1
    session_means = [mean(v) for _, v in sorted(by_day.items()) if v]
    p = _sign_p(session_means)
    return {"matched_events": matched, "holdout_sessions": len(session_means),
            "paired_excess_mean_pct": round(mean(session_means), 6) if session_means else None,
            "positive_sessions": sum(x > 0 for x in session_means),
            "negative_sessions": sum(x < 0 for x in session_means),
            "sign_p_value": round(p, 8) if p is not None and len(session_means) >= 10 and matched >= 20 else None}


def apply_global_bh(rows: list[dict]) -> None:
    eligible = sorted((x for x in rows if x.get("sign_p_value") is not None), key=lambda x: x["sign_p_value"])
    total, running = len(eligible), 1.0
    for rank in range(total, 0, -1):
        row = eligible[rank-1]
        running = min(running, row["sign_p_value"] * total / rank)
        row["fdr_q_value"] = round(min(1.0, running), 8)
    for row in rows:
        row.setdefault("fdr_q_value", None)


def summarize_symbol(rows: list[dict], symbol: str) -> list[dict]:
    days = sorted({x["date"] for x in rows})
    if len(days) < 10:
        return []
    cutoff = days[max(1, min(len(days)-1, int(len(days)*0.7)))]
    events = [x for x in rows if x.get("is_transition")]
    controls = [x for x in rows if not x.get("is_transition")]
    result = []
    for transition in sorted({x["transition"] for x in events}):
        selected = [x for x in events if x["transition"] == transition]
        state_controls = [x for x in controls if x["current_state"] == selected[0]["current_state"]]
        for h in HORIZONS:
            key = f"forward_{h}bar_return_pct"
            paired = _paired_holdout(selected, state_controls, key, cutoff)
            result.append({"symbol": symbol, "transition": transition,
                           "current_state": selected[0]["current_state"],
                           "horizon_minutes": h*5, "holdout_from": cutoff,
                           "total_events": len(selected), **paired,
                           "sample_adequate_for_screen": paired["sign_p_value"] is not None})
    return result


def main() -> None:
    config = json.loads(WATCHLIST.read_text())
    symbols = [x["symbol"] if isinstance(x, dict) else x for x in config.get("symbols", [])]
    results, errors, fetched = [], [], 0
    for symbol in symbols:
        try:
            observations = build_transition_observations(fetch_historical_intraday_candles(symbol), symbol)
            results.extend(summarize_symbol(observations, symbol))
            fetched += 1
        except Exception as exc:
            errors.append({"symbol": symbol, "error": type(exc).__name__})
    apply_global_bh(results)
    screened = [x for x in results if x.get("fdr_q_value") is not None and x["fdr_q_value"] < 0.05]
    screened.sort(key=lambda x: (x["fdr_q_value"], -abs(x.get("paired_excess_mean_pct") or 0)))
    OUTPUT.write_text(json.dumps({
        "generated_at": datetime.now(IST).isoformat(),
        "mode": "MARKET_STATE_TRANSITION_RESEARCH_ONLY",
        "provider": "Yahoo Finance 5-minute history (unofficial; not exchange-licensed)",
        "symbols_configured": len(symbols), "symbols_fetched": fetched,
        "cohorts_reported": len(results),
        "hypotheses_tested": sum(x.get("sign_p_value") is not None for x in results),
        "fdr_q_threshold": 0.05, "significant_cohorts": len(screened),
        "top_screened_cohorts": screened[:30], "results": results, "errors": errors,
        "method": "State uses only bars through the event close: EMA9/EMA20 trend, session VWAP side, current range versus prior 20-bar median, and current volume versus prior 20-bar mean. A transition is a change from the previous bar's state. Entry reference is next bar OPEN; returns are measured to the horizon bar CLOSE. Stable-state controls match symbol, date, time bucket and destination state. Final 30% of dates is holdout; session means are inference units; one global Benjamini-Hochberg correction.",
        "warning": "Exploratory research only, not a trading signal or probability. OHLCV cannot prove order flow. Yahoo data is unofficial. The holdout is historical and small; overlapping horizons and correlated symbols remain; reported returns are before fees, spread, slippage and market impact. No strategy should be deployed from this report alone."
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
