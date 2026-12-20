"""Indicative Groww standard-balance NSE equity intraday charges.

Rates are sourced from Groww's public pricing schedule. Actual contract notes,
UPI-mandate pricing, rounding and exchange tariff changes may differ.
"""
from __future__ import annotations


def estimate_groww_intraday_charges(entry: float, exit_price: float, quantity: int,
                                     direction: str = "LONG") -> dict:
    direction = str(direction).upper()
    if direction not in {"LONG", "SHORT"}:
        raise ValueError("direction must be LONG or SHORT")
    if entry <= 0 or exit_price <= 0 or quantity < 0:
        raise ValueError("Prices must be positive and quantity non-negative")
    # Long opens with a buy and closes with a sell; short reverses that order.
    buy_value = (entry if direction == "LONG" else exit_price) * quantity
    sell_value = (exit_price if direction == "LONG" else entry) * quantity
    turnover = buy_value + sell_value
    brokerage_buy = min(20.0, max(5.0, buy_value * 0.001), buy_value * 0.025)
    brokerage_sell = min(20.0, max(5.0, sell_value * 0.001), sell_value * 0.025)
    stt = sell_value * 0.00025
    stamp_duty = buy_value * 0.00003
    exchange = turnover * 0.0000307
    sebi = turnover * 0.000001
    ipft = turnover * 0.000001
    gst = 0.18 * (brokerage_buy + brokerage_sell + exchange + sebi + ipft)
    total = brokerage_buy + brokerage_sell + stt + stamp_duty + exchange + sebi + ipft + gst
    return {
        "brokerage": round(brokerage_buy + brokerage_sell, 2),
        "stt": round(stt, 2),
        "stamp_duty": round(stamp_duty, 2),
        "exchange": round(exchange, 2),
        "sebi": round(sebi, 2),
        "ipft": round(ipft, 2),
        "gst": round(gst, 2),
        "total": round(total, 2),
    }

def estimate_slippage(entry: float, exit_price: float, quantity: int, basis_points: float = 2.0) -> float:
    """Adverse two-sided execution haircut on entry and exit turnover."""
    if quantity < 0 or basis_points < 0:
        raise ValueError("Quantity and slippage basis points must be non-negative")
    return (entry + exit_price) * quantity * basis_points / 10000.0
