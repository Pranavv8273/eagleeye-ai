"""Contextual intraday candle intelligence. Descriptive features, never standalone signals."""
from __future__ import annotations
from statistics import median


def analyze_candle_intelligence(candles: list[dict]) -> dict:
    """Describe the latest candle in relation to prior candles in the same supplied series."""
    if not candles:
        return {"status": "unavailable", "reason": "No candles supplied."}
    try:
        rows = sorted(candles, key=lambda x: x["timestamp"])
        feature_index = next((i for i in range(len(rows) - 1, -1, -1)
                              if float(rows[i]["high"]) > float(rows[i]["low"])), None)
        if feature_index is None:
            return {"status": "unavailable", "reason": "No non-zero-range candle available."}
        last = rows[feature_index]
        o, h, low, c, v = (float(last[k]) for k in ("open", "high", "low", "close", "volume"))
        if min(o, h, low, c) <= 0 or v < 0 or h < max(o, c, low) or low > min(o, c):
            raise ValueError("Malformed OHLCV candle.")
        span = h - low
        body = abs(c - o)
        upper = h - max(o, c)
        lower = min(o, c) - low
        close_location = (c - low) / span
        body_ratio = body / span
        prior = rows[max(0, feature_index - 20):feature_index]
        prior_ranges = [float(x["high"]) - float(x["low"]) for x in prior
                        if float(x["high"]) > float(x["low"])]
        prior_volumes = [float(x["volume"]) for x in prior if float(x["volume"]) > 0]
        range_median = median(prior_ranges) if prior_ranges else None
        volume_mean = sum(prior_volumes) / len(prior_volumes) if prior_volumes else None
        labels = []
        if body_ratio <= 0.10:
            labels.append("DOJI_LIKE")
        if body_ratio >= 0.85 and upper / span <= 0.08 and lower / span <= 0.08:
            labels.append("MARUBOZU_LIKE")
        if lower >= 2 * max(body, span * 0.03) and upper <= max(body * 0.5, span * 0.08) and body_ratio <= 0.40:
            labels.append("HAMMER_SHAPE")
        if upper >= 2 * max(body, span * 0.03) and lower <= max(body * 0.5, span * 0.08) and body_ratio <= 0.40:
            labels.append("SHOOTING_STAR_SHAPE")
        if feature_index >= 1:
            prev = rows[feature_index - 1]
            po, pc = float(prev["open"]), float(prev["close"])
            if c > o and pc < po and o <= pc and c >= po:
                labels.append("BULLISH_ENGULFING")
            if c < o and pc > po and o >= pc and c <= po:
                labels.append("BEARISH_ENGULFING")
            if h <= float(prev["high"]) and low >= float(prev["low"]):
                labels.append("INSIDE_BAR")
            if h > float(prev["high"]) and low < float(prev["low"]):
                labels.append("OUTSIDE_BAR")
        range_expansion = span / range_median if range_median else None
        relative_volume = v / volume_mean if volume_mean else None
        return {
            "status": "descriptive_features",
            "feature_candle_timestamp": last.get("timestamp"),
            "used_previous_nonzero_range_candle": feature_index != len(rows) - 1,
            "labels": labels or ["NO_STANDARD_PATTERN"],
            "direction": "BULLISH" if c > o else "BEARISH" if c < o else "NEUTRAL",
            "body_pct_of_range": round(body_ratio * 100, 1),
            "upper_wick_pct_of_range": round(upper / span * 100, 1),
            "lower_wick_pct_of_range": round(lower / span * 100, 1),
            "close_location_pct": round(close_location * 100, 1),
            "range_vs_prior_median": round(range_expansion, 2) if range_expansion is not None else None,
            "relative_volume_vs_prior_mean": round(relative_volume, 2) if relative_volume is not None else None,
            "sample_size_for_baseline": len(prior),
            "warning": "Candle labels and ratios are descriptive, not a trade signal or probability."
        }
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"status": "unavailable", "reason": "Malformed candle data."}


def summarize_market_regimes(contexts: dict) -> dict:
    """Summarise index regime agreement without treating it as a validated forecast."""
    usable = {name: value.get("regime", "UNAVAILABLE")
              for name, value in contexts.items() if isinstance(value, dict)}
    bullish = sum(value == "BULLISH" for value in usable.values())
    bearish = sum(value == "BEARISH" for value in usable.values())
    neutral = sum(value == "NEUTRAL" for value in usable.values())
    available = bullish + bearish + neutral
    if available == 0:
        consensus = "UNAVAILABLE"
    elif bullish > bearish and bullish > neutral:
        consensus = "BULLISH_LEAN"
    elif bearish > bullish and bearish > neutral:
        consensus = "BEARISH_LEAN"
    else:
        consensus = "MIXED"
    return {"consensus": consensus, "available_indices": available,
            "bullish_indices": bullish, "bearish_indices": bearish,
            "neutral_indices": neutral, "index_regimes": usable,
            "warning": "Index agreement is contextual evidence, not a standalone direction forecast."}
