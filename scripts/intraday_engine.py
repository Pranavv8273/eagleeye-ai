"""Rule-based intraday candidate engine. Research/paper use only; never places orders."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from math import floor, isfinite
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
DAILY_LOSS_LIMIT = 20.0
RISK_PER_TRADE = 10.0
MAX_TRADES_PER_DAY = 2
MAX_CANDLE_AGE = timedelta(minutes=7)
BAR_INTERVAL = timedelta(minutes=5)


def _ema(values: list[float], period: int) -> float:
    alpha = 2.0 / (period + 1)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1 - alpha) * result
    return result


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
    """Classify NIFTY regime from fresh current-session completed 5-minute bars."""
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
        if len(parsed) < 30:
            return {"regime": "UNAVAILABLE", "reason": "Insufficient current-session benchmark candles."}
        if any(parsed[i][0] == parsed[i-1][0] for i in range(1, len(parsed))):
            return {"regime": "UNAVAILABLE", "reason": "benchmark contains duplicate five-minute timestamps."}
        if any(parsed[i][0] - parsed[i-1][0] != BAR_INTERVAL for i in range(1, len(parsed))):
            return {"regime": "UNAVAILABLE", "reason": "benchmark has missing five-minute intervals."}
        stamp, last_close, _ = parsed[-1]
        bar_close_time = stamp + BAR_INTERVAL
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
    """Evaluate completed 5-minute bars using a strict breakout + trend + VWAP filter."""
    direction = str(direction).upper()
    if direction not in {"LONG", "SHORT"}:
        raise ValueError("direction must be LONG or SHORT")
    expected_regime = "BULLISH" if direction == "LONG" else "BEARISH"
    candidate_name = "LONG_CANDIDATE" if direction == "LONG" else "SHORT_CANDIDATE"

    def wait(reason: str) -> dict:
        return {"decision": "WAIT", "reason": reason, "signal_valid": False,
                "probability": None, "data_status": "unverified_until_validated"}

    if not isinstance(candles, list) or len(candles) < 30:
        return wait("Need at least 30 valid five-minute candles from the current session.")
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
    if len(session) < 30:
        return wait("Insufficient current-session candles; historical daily bars cannot substitute.")
    if any(session[i][0] == session[i-1][0] for i in range(1, len(session))):
        return wait("Duplicate five-minute candle timestamps; refusing to evaluate.")
    if any(session[i][0] - session[i-1][0] != BAR_INTERVAL for i in range(1, len(session))):
        return wait("Missing five-minute candle intervals; refusing to evaluate.")
    last_time, last = session[-1]
    bar_close_time = last_time + BAR_INTERVAL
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
        benchmark_close_time = benchmark_time + BAR_INTERVAL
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
        sector_close_time = sector_time + BAR_INTERVAL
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
    average_volume = sum(prior_volumes) / len(prior_volumes) if prior_volumes else 0
    relative_volume = last["volume"] / average_volume if average_volume > 0 else 0
    prior_closes = closes[-4:-1]
    momentum = (last["close"] - prior_closes[0]) if prior_closes else 0
    aligned_trend = ema9 > ema20 and last["close"] > vwap if direction == "LONG" else ema9 < ema20 and last["close"] < vwap
    breakout = last["close"] > opening_high if direction == "LONG" else last["close"] < opening_low
    momentum_aligned = momentum > 0 if direction == "LONG" else momentum < 0
    recent_breakout = any(
        bars[index]["close"] > opening_high if direction == "LONG" else bars[index]["close"] < opening_low
        for index in range(max(3, len(bars) - 3), len(bars))
    )
    checks = {
        "directional EMA/VWAP trend": aligned_trend,
        "fresh 15-minute opening-range breakout (within last 3 candles)": recent_breakout,
        "relative volume >= 1.5x": relative_volume >= 1.5,
        "directional candle momentum": momentum_aligned,
    }
    failed = [label for label, passed in checks.items() if not passed]
    if failed:
        return wait("Filters not satisfied: " + ", ".join(failed))

    entry = last["close"]
    atr = _ema(_true_ranges(bars[-14:]), 14)
    risk_per_share = max(atr * 0.5, entry * 0.002)
    stop = entry - risk_per_share if direction == "LONG" else entry + risk_per_share
    target = entry + 2 * risk_per_share if direction == "LONG" else entry - 2 * risk_per_share
    quantity_by_risk = floor(RISK_PER_TRADE / risk_per_share) if risk_per_share > 0 else 0
    quantity_by_cash = floor(1000 / entry) if entry > 0 else 0
    quantity = max(0, min(quantity_by_risk, quantity_by_cash))
    if quantity < 1:
        return wait("Position size is zero under ₹1,000 capital and ₹10 planned risk.")
    from trading_costs import estimate_groww_intraday_charges
    charges = estimate_groww_intraday_charges(entry, target, quantity, direction=direction)
    gross_target_profit = (target - entry) * quantity if direction == "LONG" else (entry - target) * quantity
    gross_stop_loss = (entry - stop) * quantity if direction == "LONG" else (stop - entry) * quantity
    estimated_slippage = (entry + target) * quantity * 0.0002
    net_target = gross_target_profit - charges["total"] - estimated_slippage
    net_stop = gross_stop_loss + charges["total"] + estimated_slippage
    if enforce_cost_gate and not passes_after_cost_reward_risk(net_target, net_stop):
        return {
            **wait("After-cost reward/risk is insufficient; no trade candidate."),
            "setup_detected": True, "setup_block_status": "COST_BLOCKED",
            "raw_setup": {"direction": direction, "entry_reference": round(entry, 2),
                          "stop_loss": round(stop, 2), "target_2R": round(target, 2),
                          "quantity": quantity, "planned_risk": round(gross_stop_loss, 2)},
        }
    return {
        "decision": candidate_name, "direction": direction, "signal_valid": True,
        "probability": None, "entry_reference": round(entry, 2),
        "stop_loss": round(stop, 2), "target_2R": round(target, 2),
        "quantity": quantity, "planned_risk": round(gross_stop_loss, 2),
        "capital_required": round(entry * quantity, 2),
        "gross_target_profit": round(gross_target_profit, 2),
        "gross_stop_loss": round(gross_stop_loss, 2),
        "estimated_round_trip_costs": round(charges["total"], 2),
        "estimated_slippage_2bps": round(estimated_slippage, 2),
        "expected_net_target_profit": round(net_target, 2),
        "worst_case_stop_net_loss": round(net_stop, 2),
        "metrics": {"ema9": round(ema9, 3), "ema20": round(ema20, 3),
                    "vwap": round(vwap, 3), "relative_volume": round(relative_volume, 3),
                    "relative_strength_vs_nifty_pct": round(relative_strength, 3),
                    "momentum": round(momentum, 3)},
    }
