"""Leakage-controlled descriptive research on verified FYERS 5-minute OHLCV.

No trading signals or calibrated probabilities are produced. Features use only
bars available at the observation close; outcomes use later consecutive bars.
"""
from __future__ import annotations

import gzip
import json
from collections import defaultdict
from datetime import datetime, timedelta
from math import comb, isfinite
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
HORIZONS = (1, 2, 3, 6)
BAR = timedelta(minutes=5)
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "fyers-history.json.gz"
DEFAULT_OUTPUT = ROOT / "fyers-history-research.json"


def load_history(path: Path) -> list[dict]:
    rows = []
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _valid_sessions(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    sessions = defaultdict(dict)
    for row in rows:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                continue
            stamp = stamp.astimezone(IST)
            values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(isfinite(value) for value in values.values()):
                continue
            o, h, low, close, volume = (values[k] for k in ("open", "high", "low", "close", "volume"))
            if min(o, h, low, close) <= 0 or volume < 0 or h < max(o, close, low) or low > min(o, close):
                continue
            if stamp.weekday() >= 5 or not (9 * 60 + 15 <= stamp.hour * 60 + stamp.minute <= 15 * 60 + 25):
                continue
            symbol = str(row.get("symbol", "")).strip()
            if not symbol:
                continue
            sessions[(symbol, stamp.date().isoformat())][stamp] = {"timestamp": stamp, **values}
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return {key: [bars[stamp] for stamp in sorted(bars)] for key, bars in sessions.items()}


def build_observations(rows: list[dict]) -> list[dict]:
    """Build current-bar features plus aligned benchmark and market-breadth context."""
    observations = []
    sessions = _valid_sessions(rows)
    by_symbol = defaultdict(list)
    for (symbol, day), bars in sessions.items():
        by_symbol[symbol].append((day, bars))

    # Calculate trailing 3-bar returns from each instrument, never future bars.
    returns_by_key = {}
    stock_symbols = set()
    for symbol, symbol_sessions in by_symbol.items():
        if not symbol.endswith("-INDEX"):
            stock_symbols.add(symbol)
        for day, bars in symbol_sessions:
            for index in range(3, len(bars)):
                window = bars[index - 3:index + 1]
                if any(window[j + 1]["timestamp"] - window[j]["timestamp"] != BAR
                       for j in range(len(window) - 1)):
                    continue
                base, current = window[0]["close"], window[-1]["close"]
                if base > 0:
                    returns_by_key[(symbol, day, window[-1]["timestamp"])] = (current / base - 1) * 100

    benchmark_symbol = "NSE:NIFTY50-INDEX"
    market_context = {}
    all_keys = {(day, bars[index]["timestamp"])
                for sessions_for_symbol in by_symbol.values()
                for day, bars in sessions_for_symbol
                for index in range(len(bars))}
    for day, stamp in all_keys:
        benchmark_return = returns_by_key.get((benchmark_symbol, day, stamp))
        stock_returns = [returns_by_key[(symbol, day, stamp)]
                         for symbol in stock_symbols
                         if (symbol, day, stamp) in returns_by_key]
        breadth_coverage = len(stock_returns) / len(stock_symbols) if stock_symbols else 0.0
        # Do not label the whole market from a thin or incomplete cross-section.
        breadth = (sum(value > 0 for value in stock_returns) / len(stock_returns)
                   if stock_returns and breadth_coverage >= 0.70 else None)
        market_context[(day, stamp)] = (benchmark_return, breadth, breadth_coverage)

    for symbol, symbol_sessions in sorted(by_symbol.items()):
        prior_slot_volumes = defaultdict(list)
        for day, bars in sorted(symbol_sessions, key=lambda item: item[0]):
            cumulative_pv = 0.0
            cumulative_volume = 0.0
            ema9 = ema20 = None
            opening_high = opening_low = None

            for index, bar in enumerate(bars):
                stamp = bar["timestamp"]
                close, volume = bar["close"], bar["volume"]
                alpha9, alpha20 = 2 / 10, 2 / 21
                ema9 = close if ema9 is None else alpha9 * close + (1 - alpha9) * ema9
                ema20 = close if ema20 is None else alpha20 * close + (1 - alpha20) * ema20

                typical = (bar["high"] + bar["low"] + close) / 3
                cumulative_pv += typical * volume
                cumulative_volume += volume
                vwap = cumulative_pv / cumulative_volume if cumulative_volume else close

                slot = stamp.hour * 60 + stamp.minute - (9 * 60 + 15)
                historical_slot = prior_slot_volumes.get(slot, [])
                slot_baseline = median(historical_slot) if len(historical_slot) >= 5 else None
                relative_volume = volume / slot_baseline if slot_baseline and slot_baseline > 0 else None

                if index == 2:
                    opening_high = max(x["high"] for x in bars[:3])
                    opening_low = min(x["low"] for x in bars[:3])

                span = max(bar["high"] - bar["low"], 1e-9)
                body_ratio = abs(close - bar["open"]) / span
                if body_ratio <= 0.2:
                    candle = "SMALL_BODY"
                elif close > bar["open"] and body_ratio >= 0.5 and (close - bar["low"]) / span >= 0.75:
                    candle = "BULL_CONTROL_CLOSE"
                elif close < bar["open"] and body_ratio >= 0.5 and (close - bar["low"]) / span <= 0.25:
                    candle = "BEAR_CONTROL_CLOSE"
                else:
                    candle = "MIXED"

                if index >= 20:
                    trend = "EMA_BULL" if ema9 > ema20 else "EMA_BEAR" if ema9 < ema20 else "EMA_FLAT"
                    vwap_side = "ABOVE_VWAP" if close > vwap else "BELOW_VWAP" if close < vwap else "AT_VWAP"
                    vol_band = ("INSUFFICIENT_HISTORY" if relative_volume is None else
                                "LOW" if relative_volume < 0.8 else
                                "NORMAL" if relative_volume < 1.5 else "HIGH")
                    breakout = ("ABOVE_OR" if opening_high is not None and close > opening_high else
                                "BELOW_OR" if opening_low is not None and close < opening_low else "INSIDE_OR")
                    benchmark_return, breadth, breadth_coverage = market_context.get((day, stamp), (None, None, 0.0))
                    own_return = returns_by_key.get((symbol, day, stamp))
                    relative_strength = (own_return - benchmark_return
                                         if own_return is not None and benchmark_return is not None else None)
                    benchmark_direction = ("UP" if benchmark_return > 0 else "DOWN" if benchmark_return < 0 else "FLAT") if benchmark_return is not None else "UNAVAILABLE"
                    breadth_state = ("BROAD_UP" if breadth >= 0.6 else "BROAD_DOWN" if breadth <= 0.4 else "MIXED") if breadth is not None else "UNAVAILABLE"
                    relative_strength_state = ("OUTPERFORMING" if relative_strength > 0 else "UNDERPERFORMING" if relative_strength < 0 else "INLINE") if relative_strength is not None else "UNAVAILABLE"

                    future = {}
                    for horizon in HORIZONS:
                        target_index = index + horizon
                        if target_index >= len(bars):
                            continue
                        window = bars[index:target_index + 1]
                        if any(window[j + 1]["timestamp"] - window[j]["timestamp"] != BAR
                               for j in range(len(window) - 1)):
                            continue
                        future[f"forward_{horizon}bar_return_pct"] = round(
                            (bars[target_index]["close"] / close - 1) * 100, 6
                        )
                    if future:
                        observations.append({
                            "symbol": symbol, "date": day, "timestamp": stamp.isoformat(),
                            "trend": trend, "vwap_side": vwap_side,
                            "relative_volume": vol_band,
                            "relative_volume_ratio": round(relative_volume, 4) if relative_volume is not None else None,
                            "candle_structure": candle,
                            "opening_range_position": breakout,
                            "benchmark_direction_3bar": benchmark_direction,
                            "benchmark_return_3bar_pct": round(benchmark_return, 5) if benchmark_return is not None else None,
                            "relative_strength_3bar": relative_strength_state,
                            "relative_strength_3bar_pct": round(relative_strength, 5) if relative_strength is not None else None,
                            "market_breadth_3bar": breadth_state,
                            "market_breadth_positive_pct": round(breadth * 100, 2) if breadth is not None else None,
                            "market_breadth_coverage_pct": round(breadth_coverage * 100, 2),
                            **future,
                        })

            # Only completed prior sessions enter the next session's volume baseline.
            for completed_bar in bars:
                completed_stamp = completed_bar["timestamp"]
                completed_slot = completed_stamp.hour * 60 + completed_stamp.minute - (9 * 60 + 15)
                prior_slot_volumes[completed_slot].append(completed_bar["volume"])

    return observations
def sign_test_p_value(values: list[float]) -> float | None:
    nonzero = [x for x in values if abs(x) > 1e-12]
    n = len(nonzero)
    if not n:
        return None
    positive = sum(x > 0 for x in nonzero)
    tail = min(positive, n - positive)
    return min(1.0, 2 * sum(comb(n, k) for k in range(tail + 1)) / (2 ** n))


def _bh_adjust(rows: list[dict]) -> None:
    tested = [(row["test_sign_p_value"], row) for row in rows if row.get("test_sign_p_value") is not None]
    tested.sort(key=lambda item: item[0])
    total, running = len(tested), 1.0
    for rank in range(total, 0, -1):
        p, row = tested[rank - 1]
        running = min(running, p * total / rank)
        row["test_fdr_q_value"] = round(min(1.0, running), 6)


def summarize_observations(observations: list[dict]) -> dict:
    days = sorted({row["date"] for row in observations})
    if len(days) < 10:
        return {
            "status": "INSUFFICIENT_HISTORY", "sessions": len(days),
            "observations": len(observations),
            "reason": "At least 10 distinct sessions are required for a chronological train/test split.",
        }
    split = max(1, min(len(days) - 1, int(len(days) * 0.7)))
    cutoff = days[split]
    groups = ("trend", "vwap_side", "relative_volume", "candle_structure", "opening_range_position", "benchmark_direction_3bar", "relative_strength_3bar", "market_breadth_3bar")
    output = []
    for group in groups:
        values = sorted({row[group] for row in observations})
        for value in values:
            members = [row for row in observations if row[group] == value]
            for horizon in HORIZONS:
                key = f"forward_{horizon}bar_return_pct"
                eligible = [row for row in members if key in row]
                train = [row for row in eligible if row["date"] < cutoff]
                test = [row for row in eligible if row["date"] >= cutoff]
                if not test:
                    continue
                by_session = defaultdict(list)
                for row in test:
                    by_session[row["date"]].append(row[key])
                session_means = [mean(v) for v in by_session.values()]
                p = sign_test_p_value(session_means)
                output.append({
                    "feature": group, "cohort": value,
                    "horizon_bars": horizon, "horizon_minutes": horizon * 5,
                    "train_observations": len(train), "test_observations": len(test),
                    "test_sessions": len(session_means),
                    "test_mean_return_pct": round(mean(row[key] for row in test), 5),
                    "test_median_return_pct": round(median(row[key] for row in test), 5),
                    "test_positive_rate_pct": round(sum(row[key] > 0 for row in test) / len(test) * 100, 2),
                    "test_session_mean_return_pct": round(mean(session_means), 5),
                    "test_sign_p_value": round(p, 6) if p is not None else None,
                    "sample_quality": "LOW" if len(test) < 100 or len(session_means) < 10 else "INITIAL",
                })
    _bh_adjust(output)
    return {
        "status": "RESEARCH_ONLY",
        "sessions": len(days),
        "observations": len(observations),
        "train_through": days[split - 1],
        "test_from": cutoff,
        "split": "Chronological 70% train / 30% holdout by distinct market session",
        "horizons_minutes": [h * 5 for h in HORIZONS],
        "cohorts_tested": len(output),
        "fdr_significant_cohorts": sum(
            row.get("test_fdr_q_value", 1) < 0.05 for row in output
        ),
        "cohorts": output,
        "limitations": [
            "Cohorts are descriptive associations, not executable strategies.",
            "Returns are close-to-close and exclude brokerage, taxes, spread and slippage.",
            "Observations across symbols and sessions are not fully independent.",
            "Significance uses session-level sign tests and Benjamini-Hochberg correction; it is exploratory.",
            "No calibrated probability, prediction or trading signal is produced.",
            "Market breadth is labelled only when at least 70% of tracked non-index stocks have aligned three-bar returns; otherwise it is unavailable.",
            "Benchmark and breadth context are included only when aligned three-bar data exists; unavailable context is labelled rather than imputed.",
        ],
    }


def run_research(input_path: Path = DEFAULT_INPUT, output_path: Path = DEFAULT_OUTPUT) -> dict:
    rows = load_history(input_path)
    observations = build_observations(rows)
    report = summarize_observations(observations)
    report["provider"] = "FYERS History API (read-only)"
    report["generated_at"] = datetime.now(IST).isoformat()
    report["input_file"] = input_path.name
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    result = run_research()
    print(json.dumps({
        "status": result["status"], "sessions": result["sessions"],
        "observations": result["observations"],
        "cohorts_tested": result.get("cohorts_tested", 0),
        "fdr_significant_cohorts": result.get("fdr_significant_cohorts", 0),
    }, indent=2))
