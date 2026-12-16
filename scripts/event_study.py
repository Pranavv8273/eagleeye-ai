"""Event-time alignment and benchmark-relative daily return calculations."""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
HORIZONS = (0, 1, 3, 5)


def event_reaction(stock_bars: list[dict], benchmark_bars: list[dict], published_at: str | None) -> dict | None:
    """Return stock-minus-Nifty returns at trading-session horizons, or None if not computable.

    The baseline is the prior session close. News at/before 15:30 IST is aligned
    to that date's close; later news is aligned to the next trading session.
    """
    if not published_at:
        return None
    try:
        event_time = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        if event_time.tzinfo is None:
            return None
        event_time = event_time.astimezone(IST)
    except (TypeError, ValueError):
        return None
    after_close = event_time.time() > time(15, 30)
    stock = sorted(stock_bars, key=lambda row: row["trading_date"])
    benchmark = {row["trading_date"]: float(row.get("adjusted_close") or row["close"]) for row in benchmark_bars}
    target = event_time.date().isoformat()
    event_index = next((i for i, row in enumerate(stock)
                        if row["trading_date"] > target if after_close), None) if after_close else next(
                            (i for i, row in enumerate(stock) if row["trading_date"] >= target), None)
    if event_index is None or event_index < 1:
        return None
    baseline_date = stock[event_index - 1]["trading_date"]
    event_date = stock[event_index]["trading_date"]
    if baseline_date not in benchmark or event_date not in benchmark:
        return None
    stock_base = float(stock[event_index - 1].get("adjusted_close") or stock[event_index - 1]["close"])
    bench_base = benchmark[baseline_date]
    if stock_base <= 0 or bench_base <= 0:
        return None
    returns = {}
    for horizon in HORIZONS:
        index = event_index + horizon
        if index >= len(stock):
            continue
        bar = stock[index]
        date = bar["trading_date"]
        if date not in benchmark:
            continue
        stock_close = float(bar.get("adjusted_close") or bar["close"])
        bench_close = benchmark[date]
        if stock_close <= 0 or bench_close <= 0:
            continue
        stock_return = (stock_close / stock_base - 1) * 100
        benchmark_return = (bench_close / bench_base - 1) * 100
        returns[str(horizon)] = round(stock_return - benchmark_return, 4)
    if "0" not in returns:
        return None
    return {"event_date": event_date, "baseline_date": baseline_date, "excess_returns_pct": returns}
