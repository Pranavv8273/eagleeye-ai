"""Rule-based, two-sided intraday setup evaluator for 5-minute OHLCV candles.

This module does not fetch data and does not claim to provide a live feed.
Only call it with timestamped, validated candles from an authorised provider.
It emits candidates, never execution instructions or return probabilities.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from math import floor, isfinite
from zoneinfo import ZoneInfo

from trading_costs import estimate_groww_intraday_charges, estimate_slippage

IST = ZoneInfo("Asia/Kolkata")
CAPITAL = 1000.0
DAILY_LOSS_LIMIT = 20.0
RISK_PER_TRADE = 10.0
MAX_TRADES_PER_DAY = 2
MAX_CANDLE_AGE = timedelta(minutes=7)


def _ema(values: list[float], period: int) -> float:
    if len(values) < period:
        raise ValueError("Insufficient values for EMA")
    alpha = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for item in values[period:]:
        value = alpha * item + (1 - alpha) * value
    return value


def _true_ranges(candles: list[dict]) -> list[float]:
    ranges = []
    previous_close = None
    for candle in candles:
        high, low, close = (float(candle[k]) for k in ("high", "low", "close"))
        ranges.append(high - low if previous_close is None else
                      max(high - low, abs(high - previous_close), abs(low - previous_close)))
        previous_close = close
    return ranges



def evaluate_market_regime(candles: list[dict], now: str | datetime) -> dict:
    """Classify NIFTY regime from fresh current-session 5-minute closes."""
    try:
        current = now if isinstance(now, datetime) else datetime.fromisoformat(now.replace("Z", "+00:00"))
        if current.tzinfo is None:
            return {"regime": "UNAVAILABLE", "reason": "Benchmark clock has no timezone."}
        current = current.astimezone(IST)
        parsed = []
        for row in candles:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                return {"regime": "UNAVAILABLE", "reason": "Benchmark candle timestamp has no timezone."}
            stamp = stamp.astimezone(IST)
            close = float(row["close"])
            open_price = float(row["open"])
            if not isfinite(close) or not isfinite(open_price) or close <= 0 or open_price <= 0:
                return {"regime": "UNAVAILABLE", "reason": "benchmark contains non-finite or non-positive OHLC values."}
            if stamp.date() == current.date() and time(9, 15) <= stamp.time() <= time(15, 30):
                parsed.append((stamp, close, float(row["open"])))
        parsed.sort(key=lambda item: item[0])
        if len(parsed) < 21:
            return {"regime": "UNAVAILABLE", "reason": "Need at least 21 completed current-session benchmark candles."}
        if any(parsed[i][0] == parsed[i-1][0] for i in range(1, len(parsed))):
            return {"regime": "UNAVAILABLE", "reason": "benchmark contains duplicate five-minute timestamps."}
        if any(parsed[i][0] - parsed[i-1][0] != timedelta(minutes=5) for i in range(1, len(parsed))):
            return {"regime": "UNAVAILABLE", "reason": "benchmark has missing five-minute intervals."}
        stamp, last_close, _ = parsed[-1]
        bar_close_time = stamp + timedelta(minutes=5)
        if current - bar_close_time > MAX_CANDLE_AGE or bar_close_time > current:
            return {"regime": "UNAVAILABLE", "reason": "benchmark candles are stale or incomplete."}
        closes = [value for _, value, _ in parsed]
        session_open = parsed[0][2]
        session_return = ((last_close / session_open) - 1) * 100 if session_open else 0.0
        fast, slow = _ema(closes, 9), _ema(closes, 20)
        if fast > slow and last_close > slow:
            regime = "BULLISH"
        elif fast < slow and last_close < slow:
            regime = "BEARISH"
        else:
            regime = "NEUTRAL"
        return {"regime": regime, "timestamp": stamp.isoformat(),
                "metrics": {"nifty_close": round(last_close, 2),
                            "ema9": round(fast, 2), "ema20": round(slow, 2),
                            "session_return_pct": round(session_return, 3)}}
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"regime": "UNAVAILABLE", "reason": "benchmark data is malformed."}

def passes_after_cost_reward_risk(expected_net_target_profit: float, worst_case_stop_net_loss: float) -> bool:
    """Require positive after-cost target reward at least equal to after-cost stop risk."""
    return (isfinite(expected_net_target_profit) and isfinite(worst_case_stop_net_loss)
            and expected_net_target_profit > 0 and worst_case_stop_net_loss > 0
            and expected_net_target_profit >= worst_case_stop_net_loss)


def evaluate_intraday(candles: list[dict], now: str | datetime,
                      realised_pnl: float = 0.0, trades_taken: int = 0,
                      market_context: dict | None = None,
                      enforce_cost_gate: bool = True,
                      direction: str = "LONG") -> dict:
    """Evaluate the latest session using a strict breakout + trend + VWAP filter.

    Candle schema: timestamp (ISO-8601 with offset), open, high, low, close, volume.
    Expected interval: 5 minutes. Timestamps must be in IST session.
    """
    direction = str(direction).upper()
    if direction not in {"LONG", "SHORT"}:
        raise ValueError("direction must be LONG or SHORT")
    expected_regime = "BULLISH" if direction == "LONG" else "BEARISH"
    candidate_name = "LONG_CANDIDATE" if direction == "LONG" else "SHORT_CANDIDATE"

    def wait(reason: str) -> dict:
        return {"decision": "WAIT", "reason": reason, "signal_valid": False,
                "probability": None, "data_status": "unverified_until_validated"}

    if not isinstance(candles, list) or len(candles) < 21:
        return wait("Need at least 21 valid five-minute candles from the current session to calculate EMA20 and a 20-bar volume baseline.")
    try:
        current = now if isinstance(now, datetime) else datetime.fromisoformat(now.replace("Z", "+00:00"))
        if current.tzinfo is None:
            return wait("Current timestamp must include a timezone.")
        current = current.astimezone(IST)
        parsed = []
        for row in candles:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                return wait("Every candle timestamp must include a timezone.")
            stamp = stamp.astimezone(IST)
            values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(isfinite(v) for v in values.values()):
                return wait("Non-finite OHLCV value; refusing to evaluate.")
            if any(v < 0 for v in values.values()) or values["close"] <= 0 or values["open"] <= 0:
                return wait("Invalid negative or zero OHLCV value.")
            if values["high"] < max(values["open"], values["close"], values["low"]) or values["low"] > min(values["open"], values["close"]):
                return wait("Malformed OHLC candle.")
            if values["volume"] < 0:
                return wait("Invalid negative candle volume.")
            parsed.append((stamp, values))
        parsed.sort(key=lambda item: item[0])
    except (KeyError, TypeError, ValueError, OverflowError):
        return wait("Candle data is malformed or timestamps are invalid.")

    session_date = current.date()
    session = [(stamp, values) for stamp, values in parsed
               if stamp.date() == session_date and time(9, 15) <= stamp.time() <= time(15, 30)]
    if len(session) < 21:
        return wait("Need at least 21 completed current-session candles; historical daily bars cannot substitute.")
    if any(session[i][0] == session[i-1][0] for i in range(1, len(session))):
        return wait("Duplicate five-minute candle timestamps; refusing to evaluate.")
    if any(session[i][0] - session[i-1][0] != timedelta(minutes=5) for i in range(1, len(session))):
        return wait("Missing five-minute candle intervals; refusing to evaluate.")
    last_time, last = session[-1]
    bar_close_time = last_time + timedelta(minutes=5)
    if current - bar_close_time > MAX_CANDLE_AGE or bar_close_time > current:
        return wait("Intraday candles are stale or incomplete; no live hint issued.")
    if last["volume"] <= 0:
        return wait("Latest candle has zero volume; refusing to evaluate.")
    if not (time(9, 30) <= current.time() <= time(15, 10)):
        return wait("Outside the permitted signal window (09:30–15:10 IST); new entries stop before Groww's 15:20 square-off threshold.")
    if realised_pnl <= -DAILY_LOSS_LIMIT:
        return wait("Daily loss limit reached; stop for the day.")
    if trades_taken >= MAX_TRADES_PER_DAY:
        return wait("Daily trade limit reached; no further setup.")
    if not isinstance(market_context, dict) or market_context.get("regime") != expected_regime:
        regime = market_context.get("regime", "UNAVAILABLE") if isinstance(market_context, dict) else "UNAVAILABLE"
        return wait(f"NIFTY market regime is {regime}; {direction.lower()} setup blocked.")
    try:
        benchmark_time = datetime.fromisoformat(str(market_context["timestamp"]).replace("Z", "+00:00"))
        if benchmark_time.tzinfo is None or benchmark_time.astimezone(IST).date() != session_date:
            return wait("benchmark timestamp is invalid or from another session.")
        benchmark_time = benchmark_time.astimezone(IST)
        benchmark_close_time = benchmark_time + timedelta(minutes=5)
        if current - benchmark_close_time > MAX_CANDLE_AGE or benchmark_close_time > current:
            return wait(f"benchmark is stale or incomplete; {direction.lower()} setup blocked.")
    except (KeyError, TypeError, ValueError):
        return wait("benchmark timestamp is missing or invalid.")
    sector_context = market_context.get("sector") if isinstance(market_context, dict) else None
    if not isinstance(sector_context, dict) or sector_context.get("regime") != expected_regime:
        sector_regime = sector_context.get("regime", "UNAVAILABLE") if isinstance(sector_context, dict) else "UNAVAILABLE"
        return wait(f"Sector regime is {sector_regime}; {direction.lower()} setup blocked.")
    try:
        sector_time = datetime.fromisoformat(str(sector_context["timestamp"]).replace("Z", "+00:00"))
        if sector_time.tzinfo is None or sector_time.astimezone(IST).date() != session_date:
            return wait("Sector benchmark timestamp is invalid or from another session.")
        sector_time = sector_time.astimezone(IST)
        sector_close_time = sector_time + timedelta(minutes=5)
        if current - sector_close_time > MAX_CANDLE_AGE or sector_close_time > current:
            return wait("Sector benchmark is stale or incomplete; stock setup blocked.")
        nifty_return = float(market_context["metrics"]["session_return_pct"])
    except (KeyError, TypeError, ValueError):
        return wait("Sector or NIFTY relative-strength data is missing.")
    bars = [row for _, row in session]
    closes = [x["close"] for x in bars]
    stock_session_return = ((last["close"] / bars[0]["open"]) - 1) * 100 if bars[0]["open"] else 0.0
    relative_strength = stock_session_return - nifty_return
    if (direction == "LONG" and relative_strength <= 0) or (direction == "SHORT" and relative_strength >= 0):
        return wait("Stock is not outperforming NIFTY for a long or not underperforming NIFTY for a short on the current session.")

    if len(closes) < 21:
        return wait("Insufficient candles for trend filters.")

    ema9, ema20 = _ema(closes, 9), _ema(closes, 20)
    typical = [(x["high"] + x["low"] + x["close"]) / 3 for x in bars]
    total_volume = sum(x["volume"] for x in bars)
    vwap = sum(p * x["volume"] for p, x in zip(typical, bars)) / total_volume
    opening_range = bars[:3]
    opening_high = max(x["high"] for x in opening_range)
    opening_low = min(x["low"] for x in opening_range)
    prior_volumes = [x["volume"] for x in bars[-21:-1]]
    avg_volume = sum(prior_volumes) / len(prior_volumes)
    relative_volume = last["volume"] / avg_volume if avg_volume else 0.0
    atr_values = _true_ranges(bars[-15:])
    atr = sum(atr_values[-14:]) / 14
    if atr <= 0:
        return wait("Volatility estimate is invalid.")

    # Directional cash-market candidate. No probability is inferred from these rules.
    trend_ok = (ema9 > ema20 and last["close"] > vwap) if direction == "LONG" else (ema9 < ema20 and last["close"] < vwap)
    # Require a recent crossing, not merely a price that remains above the opening range
    # long after the initial move. This reduces late, chase-prone entries.
    recent_bars = bars[-3:]
    if direction == "LONG":
        crossed_recently = any(
            recent_bars[j - 1]["close"] <= opening_high and recent_bars[j]["close"] > opening_high
            for j in range(1, len(recent_bars))
        )
        if len(bars) >= 4:
            crossed_recently = crossed_recently or (bars[-4]["close"] <= opening_high and recent_bars[0]["close"] > opening_high)
        breakout = last["close"] > opening_high and crossed_recently
        momentum_ok = last["close"] > bars[-2]["close"]
    else:
        crossed_recently = any(
            recent_bars[j - 1]["close"] >= opening_low and recent_bars[j]["close"] < opening_low
            for j in range(1, len(recent_bars))
        )
        if len(bars) >= 4:
            crossed_recently = crossed_recently or (bars[-4]["close"] >= opening_low and recent_bars[0]["close"] < opening_low)
        breakout = last["close"] < opening_low and crossed_recently
        momentum_ok = last["close"] < bars[-2]["close"]
    volume_ok = relative_volume >= 1.5
    if not all((trend_ok, breakout, volume_ok, momentum_ok)):
        failed = [name for name, ok in (
            ("directional EMA/VWAP trend", trend_ok), ("fresh 15-minute opening-range breakout (within last 3 candles)", breakout),
            ("relative volume >= 1.5x", volume_ok), ("directional candle momentum", momentum_ok)
        ) if not ok]
        return {"decision": "WAIT", "reason": "Filters not satisfied: " + ", ".join(failed),
                "signal_valid": False, "probability": None, "data_status": "timestamped_intraday_candles",
                "metrics": {"close": round(last["close"], 2), "vwap": round(vwap, 2),
                            "ema9": round(ema9, 2), "ema20": round(ema20, 2),
                            "relative_volume": round(relative_volume, 2), "atr14": round(atr, 2),
                            "stock_session_return_pct": round(stock_session_return, 3),
                            "nifty_session_return_pct": round(nifty_return, 3),
                            "relative_strength_vs_nifty_pct": round(relative_strength, 3)}}

    entry = last["close"]
    risk_distance = max(1.2 * atr, entry * 0.002)
    stop = entry - risk_distance if direction == "LONG" else entry + risk_distance
    risk_per_share = abs(entry - stop)
    quantity = min(floor(RISK_PER_TRADE / risk_per_share), floor(CAPITAL / entry))
    target = entry + 2 * risk_per_share if direction == "LONG" else entry - 2 * risk_per_share
    if quantity < 1:
        result = wait("NO TRADE: one share exceeds the ₹10 planned risk or ₹1,000 cash limit.")
        result.update({
            "setup_detected": True,
            "setup_block_status": "POSITION_SIZE_BLOCKED",
            "raw_setup": {
                "direction": direction,
                "entry_reference": round(entry, 2),
                "stop_loss": round(stop, 2),
                "target_2R": round(target, 2),
                "quantity": 0,
                "planned_risk": round(risk_per_share, 2),
                "block_status": "POSITION_SIZE_BLOCKED",
                "metrics": {
                    "close": round(last["close"], 2), "vwap": round(vwap, 2),
                    "ema9": round(ema9, 2), "ema20": round(ema20, 2),
                    "relative_volume": round(relative_volume, 2), "atr14": round(atr, 2),
                    "stock_session_return_pct": round(stock_session_return, 3),
                    "nifty_session_return_pct": round(nifty_return, 3),
                    "relative_strength_vs_nifty_pct": round(relative_strength, 3),
                },
            },
        })
        return result
    planned_risk = quantity * risk_per_share
    stop_costs = estimate_groww_intraday_charges(entry, stop, quantity, direction=direction)
    stop_slippage = estimate_slippage(entry, stop, quantity, 2.0)
    worst_case_stop_net_loss = planned_risk + stop_costs["total"] + stop_slippage
    remaining_daily_loss = DAILY_LOSS_LIMIT + float(realised_pnl)
    estimated_costs = estimate_groww_intraday_charges(entry, target, quantity, direction=direction)
    gross_target_profit = quantity * ((target - entry) if direction == "LONG" else (entry - target))
    estimated_slippage = estimate_slippage(entry, target, quantity, 2.0)
    expected_net_target_profit = gross_target_profit - estimated_costs["total"] - estimated_slippage

    def blocked_setup(reason: str, block_status: str) -> dict:
        result = wait(reason)
        result.update({
            "setup_detected": True,
            "setup_block_status": block_status,
            "planned_risk": round(planned_risk, 2),
            "estimated_round_trip_costs": estimated_costs["total"],
            "estimated_slippage_2bps": round(estimated_slippage, 2),
            "estimated_stop_round_trip_costs": stop_costs["total"],
            "estimated_stop_slippage_2bps": round(stop_slippage, 2),
            "gross_target_profit": round(gross_target_profit, 2),
            "expected_net_target_profit": round(expected_net_target_profit, 2),
            "worst_case_stop_net_loss": round(worst_case_stop_net_loss, 2),
            "remaining_daily_loss_budget": round(remaining_daily_loss, 2),
            "raw_setup": {
                "direction": direction,
                "entry_reference": round(entry, 2),
                "stop_loss": round(stop, 2),
                "target_2R": round(target, 2),
                "quantity": quantity,
                "planned_risk": round(planned_risk, 2),
                "gross_target_profit": round(gross_target_profit, 2),
                "estimated_round_trip_costs": estimated_costs["total"],
                "estimated_slippage_2bps": round(estimated_slippage, 2),
                "expected_net_target_profit": round(expected_net_target_profit, 2),
                "worst_case_stop_net_loss": round(worst_case_stop_net_loss, 2),
                "remaining_daily_loss_budget": round(remaining_daily_loss, 2),
                "block_status": block_status,
                "metrics": {
                    "close": round(last["close"], 2), "vwap": round(vwap, 2),
                    "ema9": round(ema9, 2), "ema20": round(ema20, 2),
                    "relative_volume": round(relative_volume, 2), "atr14": round(atr, 2),
                    "stock_session_return_pct": round(stock_session_return, 3),
                    "nifty_session_return_pct": round(nifty_return, 3),
                    "relative_strength_vs_nifty_pct": round(relative_strength, 3),
                },
            },
        })
        return result
    if enforce_cost_gate and worst_case_stop_net_loss > remaining_daily_loss:
        return blocked_setup(
            "Worst-case stop loss including estimated charges and slippage exceeds the remaining daily loss budget.",
            "DAILY_RISK_BLOCKED",
        )
    if enforce_cost_gate and expected_net_target_profit <= 0:
        return blocked_setup(
            "Estimated Groww round-trip charges exceed the 2R target reward; no cost-positive setup.",
            "COST_BLOCKED",
        )
    if enforce_cost_gate and not passes_after_cost_reward_risk(expected_net_target_profit, worst_case_stop_net_loss):
        return blocked_setup(
            "After-cost target reward is below the after-cost stop risk; minimum 1:1 net reward-to-risk not met.",
            "COST_BLOCKED",
        )
    return {
        "decision": candidate_name, "direction": direction,
        "reason": f"All {direction.lower()} rule-based filters and estimated cost gate passed; paper trade only.",
        "signal_valid": True, "probability": None, "data_status": "timestamped_intraday_candles",
        "entry_reference": round(entry, 2), "stop_loss": round(stop, 2),
        "target_2R": round(target, 2), "quantity": quantity,
        "capital_required": round(quantity * entry, 2),
        "planned_risk": round(planned_risk, 2),
        "estimated_stop_round_trip_costs": stop_costs["total"],
        "estimated_stop_slippage_2bps": round(stop_slippage, 2),
        "worst_case_stop_net_loss": round(worst_case_stop_net_loss, 2),
        "remaining_daily_loss_budget": round(remaining_daily_loss, 2),
        "gross_target_profit": round(gross_target_profit, 2),
        "estimated_round_trip_costs": estimated_costs["total"],
        "estimated_slippage_2bps": round(estimated_slippage, 2),
        "expected_net_target_profit": round(expected_net_target_profit, 2),
        "metrics": {"vwap": round(vwap, 2), "ema9": round(ema9, 2),
                    "ema20": round(ema20, 2), "relative_volume": round(relative_volume, 2),
                    "atr14": round(atr, 2), "opening_range_high": round(opening_high, 2),
                    "stock_session_return_pct": round(stock_session_return, 3),
                    "nifty_session_return_pct": round(nifty_return, 3),
                    "relative_strength_vs_nifty_pct": round(relative_strength, 3)},
        "disclaimer": "Not a probability or guaranteed outcome. Estimated Groww standard-balance charges and a 2 bps per-side slippage haircut are deducted; actual spread, market impact and gaps remain."
    }
