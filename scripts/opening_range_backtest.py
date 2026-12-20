"""Execution-aware backtest of first-touch opening-range failure setups.

Uses next 5-minute bar open, event-candle extreme as stop, fixed 2R target,
₹1,000 notional cap, ₹10 planned risk, Groww indicative charges and 2 bps
per-side slippage. Historical Yahoo data is unofficial. Research only.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

from candle_research import build_observations
from historical_intraday_data import fetch_historical_intraday_candles
from intraday_engine import CAPITAL, DAILY_LOSS_LIMIT, MAX_TRADES_PER_DAY, RISK_PER_TRADE
from strategy_backtest import parse_sessions, simulate_exit, size_position
from trading_costs import estimate_groww_intraday_charges, estimate_slippage

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "opening-range-backtest.json"
BAR = timedelta(minutes=5)
REWARD_R = 2.0
SLIPPAGE_BPS_PER_SIDE = 2.0


def minimum_reward_multiple_for_cost_gate(entry: float, stop: float,
                                                quantity: int, side: str,
                                                max_multiple: float = 20.0,
                                                step: float = 0.25,
                                                slippage_bps_per_side: float = SLIPPAGE_BPS_PER_SIDE) -> float | None:
    """Find the smallest reward multiple on a fixed grid that clears round-trip costs."""
    risk_per_share = abs(entry - stop)
    stop_charges = estimate_groww_intraday_charges(entry, stop, quantity, side)["total"]
    stop_slippage = estimate_slippage(entry, stop, quantity, slippage_bps_per_side)
    net_stop_loss = risk_per_share * quantity + stop_charges + stop_slippage
    steps = int(max_multiple / step)
    for index in range(1, steps + 1):
        multiple = index * step
        target = entry + (multiple * risk_per_share if side == "LONG" else -multiple * risk_per_share)
        if target <= 0:
            continue
        target_charges = estimate_groww_intraday_charges(entry, target, quantity, side)["total"]
        target_slippage = estimate_slippage(entry, target, quantity, slippage_bps_per_side)
        net_target_reward = multiple * risk_per_share * quantity - target_charges - target_slippage
        if net_target_reward > 0 and net_target_reward >= net_stop_loss:
            return round(multiple, 2)
    return None


def build_trade_candidate(symbol: str, bars: list[dict], event: dict,
                          strategy: str, reward_multiple: float = REWARD_R,
                          slippage_bps_per_side: float = SLIPPAGE_BPS_PER_SIDE) -> dict:
    """Create a next-bar-open trade; all signal fields are known at event close."""
    stamps = {row["timestamp"].isoformat(): index for index, row in enumerate(bars)}
    event_stamp = datetime.fromisoformat(event["timestamp"])
    event_index = stamps.get(event_stamp.isoformat())
    if event_index is None or event_index + 1 >= len(bars):
        return {"status": "missing_next_bar", "strategy": strategy, "reward_multiple": reward_multiple, "slippage_bps_per_side": slippage_bps_per_side, "symbol": symbol}
    entry_index = event_index + 1
    event_bar, entry_bar = bars[event_index], bars[entry_index]
    if entry_bar["timestamp"] - event_bar["timestamp"] != BAR:
        return {"status": "entry_gap", "strategy": strategy, "reward_multiple": reward_multiple, "symbol": symbol}
    kind = event.get("opening_range_event_type") or event.get("false_breakout_type")
    if kind == "failed_upside_breakout":
        side = "SHORT"
        stop = float(event_bar["high"])
    elif kind == "failed_downside_breakout":
        side = "LONG"
        stop = float(event_bar["low"])
    else:
        return {"status": "unsupported_event", "strategy": strategy, "reward_multiple": reward_multiple, "symbol": symbol}
    entry = float(entry_bar["open"])
    if (side == "LONG" and entry <= stop) or (side == "SHORT" and entry >= stop):
        return {"status": "invalid_gap_entry", "strategy": strategy, "reward_multiple": reward_multiple, "symbol": symbol}
    quantity = size_position(entry, stop)
    if quantity <= 0:
        return {"status": "position_size_zero", "strategy": strategy, "reward_multiple": reward_multiple, "symbol": symbol}
    risk_per_share = abs(entry - stop)
    if reward_multiple <= 0:
        raise ValueError("reward_multiple must be positive")
    target = entry + (reward_multiple * risk_per_share if side == "LONG" else -reward_multiple * risk_per_share)
    target_charges = estimate_groww_intraday_charges(entry, target, quantity, side)["total"]
    stop_charges = estimate_groww_intraday_charges(entry, stop, quantity, side)["total"]
    target_slippage = estimate_slippage(entry, target, quantity, slippage_bps_per_side)
    stop_slippage = estimate_slippage(entry, stop, quantity, slippage_bps_per_side)
    net_target_reward = abs(target - entry) * quantity - target_charges - target_slippage
    net_stop_loss = abs(entry - stop) * quantity + stop_charges + stop_slippage
    cost_eligible = net_target_reward > 0 and net_target_reward >= net_stop_loss
    minimum_r = minimum_reward_multiple_for_cost_gate(entry, stop, quantity, side,
                                                       slippage_bps_per_side=slippage_bps_per_side)
    exit_result = simulate_exit(bars, entry_index, stop, target, side)
    if exit_result["exit_reason"] == "data_gap_censored":
        return {"status": "data_gap_censored", "strategy": strategy, "reward_multiple": reward_multiple, "symbol": symbol}
    exit_price = float(exit_result["exit_price"])
    direction_sign = 1.0 if side == "LONG" else -1.0
    gross_pnl = (exit_price - entry) * quantity * direction_sign
    charges = estimate_groww_intraday_charges(entry, exit_price, quantity, side)["total"]
    slippage = estimate_slippage(entry, exit_price, quantity, slippage_bps_per_side)
    exit_index = int(exit_result["exit_index"])
    return {
        "status": "COST_ELIGIBLE" if cost_eligible else "COST_BLOCKED",
        "strategy": strategy,
        "reward_multiple": reward_multiple,
        "slippage_bps_per_side": slippage_bps_per_side,
        "symbol": symbol,
        "date": event_stamp.date().isoformat(),
        "signal_timestamp": event_stamp.isoformat(),
        "entry_timestamp": entry_bar["timestamp"].isoformat(),
        "exit_timestamp": bars[exit_index]["timestamp"].isoformat(),
        "side": side,
        "event_type": kind,
        "relative_volume_ratio": event.get("relative_volume_ratio"),
        "relative_volume_band": event.get("relative_volume_band"),
        "entry": round(entry, 4),
        "stop": round(stop, 4),
        "target": round(target, 4),
        "exit": round(exit_price, 4),
        "quantity": quantity,
        "notional": round(entry * quantity, 2),
        "planned_risk": round(risk_per_share * quantity, 2),
        "net_target_reward_after_costs": round(net_target_reward, 2),
        "net_stop_loss_after_costs": round(net_stop_loss, 2),
        "minimum_reward_multiple_for_cost_gate": minimum_r,
        "gross_pnl": round(gross_pnl, 2),
        "charges": round(charges, 2),
        "slippage": round(slippage, 2),
        "net_pnl": round(gross_pnl - charges - slippage, 2),
        "exit_reason": exit_result["exit_reason"],
        "cost_eligible": cost_eligible,
    }


def select_portfolio(candidates: list[dict]) -> list[dict]:
    """Apply one-position-at-a-time, two-trades/day and daily-loss controls."""
    selected = []
    daily_net = defaultdict(float)
    daily_count = defaultdict(int)
    last_exit = {}
    for trade in sorted(candidates, key=lambda row: (row["entry_timestamp"], row["symbol"])):
        day = trade["date"]
        if daily_count[day] >= MAX_TRADES_PER_DAY:
            continue
        if daily_net[day] <= -DAILY_LOSS_LIMIT:
            continue
        if day in last_exit and trade["entry_timestamp"] <= last_exit[day]:
            continue
        if daily_net[day] - trade["net_stop_loss_after_costs"] < -DAILY_LOSS_LIMIT:
            continue
        selected.append(trade)
        daily_count[day] += 1
        daily_net[day] += trade["net_pnl"]
        last_exit[day] = trade["exit_timestamp"]
    return selected


def trade_metrics(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0, "status": "NO_TRADES", "gross_pnl_inr": 0.0,
                "charges_inr": 0.0, "slippage_inr": 0.0, "net_pnl_inr": 0.0,
                "win_rate_pct": None, "profit_factor": None}
    wins = [row for row in trades if row["net_pnl"] > 0]
    gross_wins = sum(row["net_pnl"] for row in trades if row["net_pnl"] > 0)
    gross_losses = abs(sum(row["net_pnl"] for row in trades if row["net_pnl"] < 0))
    equity = peak = drawdown = 0.0
    for row in sorted(trades, key=lambda item: item["exit_timestamp"]):
        equity += row["net_pnl"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return {
        "trades": len(trades),
        "sessions": len({row.get("date") for row in trades if row.get("date")}),
        "status": "INITIAL_SAMPLE" if len(trades) < 100 else "RESEARCH_SAMPLE",
        "wins": len(wins),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2),
        "gross_pnl_inr": round(sum(row["gross_pnl"] for row in trades), 2),
        "charges_inr": round(sum(row["charges"] for row in trades), 2),
        "slippage_inr": round(sum(row["slippage"] for row in trades), 2),
        "net_pnl_inr": round(sum(row["net_pnl"] for row in trades), 2),
        "average_net_pnl_inr": round(mean(row["net_pnl"] for row in trades), 2),
        "profit_factor": round(gross_wins / gross_losses, 3) if gross_losses else None,
        "max_drawdown_inr": round(drawdown, 2),
    }


def assess_real_money_readiness(test_metrics: dict, folds: list[dict],
                                 licensed_live_feed: bool = False,
                                 live_shadow_sessions: int = 0,
                                 broker_fill_reconciliation: bool = False) -> dict:
    """Fail-closed gate; historical backtest alone can never authorise live signals."""
    positive_folds = sum(
        fold.get("trades", 0) > 0 and fold.get("net_pnl_inr", 0) > 0
        for fold in folds
    )
    evaluated_folds = sum(fold.get("trades", 0) > 0 for fold in folds)
    positive_fold_share = positive_folds / evaluated_folds if evaluated_folds else 0.0
    checks = {
        "holdout_trade_count": test_metrics.get("trades", 0) >= 100,
        "holdout_session_count": test_metrics.get("sessions", 0) >= 60,
        "holdout_net_expectancy": test_metrics.get("net_pnl_inr", 0) > 0,
        "holdout_profit_factor": (test_metrics.get("profit_factor") or 0) >= 1.2,
        "walk_forward_fold_count": evaluated_folds >= 12,
        "walk_forward_consistency": evaluated_folds >= 12 and positive_fold_share >= 0.80,
        "licensed_live_market_data": licensed_live_feed,
        "live_shadow_sessions": live_shadow_sessions >= 60,
        "broker_fill_reconciliation": broker_fill_reconciliation,
    }
    return {
        "status": "ELIGIBLE_FOR_MANUAL_REVIEW" if all(checks.values()) else "BLOCKED",
        "real_money_signals_authorised": False,
        "checks": checks,
        "positive_walk_forward_folds": positive_folds,
        "evaluated_walk_forward_folds": evaluated_folds,
        "positive_fold_share_pct": round(positive_fold_share * 100, 2),
        "failed_checks": [name for name, passed in checks.items() if not passed],
        "warning": "Passing this research gate only permits independent manual review; it does not authorise a live signal or guarantee profitability.",
    }


def walk_forward_folds(trades: list[dict], ordered_sessions: list[str],
                        initial_sessions: int = 30, test_window: int = 5) -> list[dict]:
    """Report fixed-rule, non-overlapping forward test windows after initial history."""
    folds = []
    for start in range(initial_sessions, len(ordered_sessions), test_window):
        test_days = ordered_sessions[start:start + test_window]
        if not test_days:
            continue
        day_set = set(test_days)
        fold_trades = [row for row in trades if row["date"] in day_set]
        folds.append({
            "test_from": test_days[0],
            "test_through": test_days[-1],
            "sessions": len(test_days),
            **trade_metrics(fold_trades),
        })
    return folds


def evaluate_strategy(strategy: str, raw_candidates: list[dict],
                      cutoff: str, ordered_sessions: list[str] | None = None) -> dict:
    candidates = [row for row in raw_candidates if row.get("strategy") == strategy]
    eligible = [row for row in candidates if row["status"] == "COST_ELIGIBLE"]
    status_counts = defaultdict(int)
    for row in candidates:
        status_counts[row["status"]] += 1
    selected = select_portfolio(eligible)
    train = [row for row in selected if row["date"] < cutoff]
    test = [row for row in selected if row["date"] >= cutoff]
    folds = walk_forward_folds(selected, ordered_sessions or [])
    readiness = assess_real_money_readiness(
        trade_metrics(test), folds,
        licensed_live_feed=False,
        live_shadow_sessions=0,
        broker_fill_reconciliation=False,
    )
    return {
        "strategy": strategy,
        "real_money_readiness": readiness,
        "raw_events": len(candidates),
        "cost_eligible_events": len(eligible),
        "cost_blocked_events": sum(row["status"] == "COST_BLOCKED" for row in candidates),
        "position_size_or_entry_blocked": sum(row["status"] in {
            "position_size_zero", "invalid_gap_entry", "entry_gap", "missing_next_bar"
        } for row in candidates),
        "data_gap_censored": sum(row["status"] == "data_gap_censored" for row in candidates),
        "blocked_reasons": dict(sorted(status_counts.items())),
        "reward_multiple": candidates[0].get("reward_multiple") if candidates else None,
        "slippage_bps_per_side": candidates[0].get("slippage_bps_per_side") if candidates else None,
        "minimum_cost_covering_r_median": round(median([row["minimum_reward_multiple_for_cost_gate"] for row in candidates if row.get("minimum_reward_multiple_for_cost_gate") is not None]), 2) if any(row.get("minimum_reward_multiple_for_cost_gate") is not None for row in candidates) else None,
        "minimum_cost_covering_r_p90": round(sorted([row["minimum_reward_multiple_for_cost_gate"] for row in candidates if row.get("minimum_reward_multiple_for_cost_gate") is not None])[int((len([row for row in candidates if row.get("minimum_reward_multiple_for_cost_gate") is not None])-1)*0.9)], 2) if any(row.get("minimum_reward_multiple_for_cost_gate") is not None for row in candidates) else None,
        "selected_trades": len(selected),
        "portfolio_rejected_events": max(0, len(eligible) - len(selected)),
        "train": trade_metrics(train),
        "test": trade_metrics(test),
        "walk_forward_folds": folds,
        "trades": selected[-100:],
    }


def main() -> None:
    config = json.loads(WATCHLIST.read_text())
    symbols = [item["symbol"] if isinstance(item, dict) else item
               for item in config.get("symbols", [])]
    all_candidates = []
    errors = []
    sessions = set()
    fetched = 0
    for symbol in symbols:
        try:
            candles = fetch_historical_intraday_candles(symbol)
            by_day = parse_sessions(candles)
            observations = build_observations(candles, symbol)
            events = [row for row in observations if row.get("pattern") == "__baseline__"
                      and row.get("opening_range_event_type") in {
                          "failed_upside_breakout", "failed_downside_breakout"
                      }]
            fetched += 1
            sessions.update(day.isoformat() for day in by_day)
            for event in events:
                for base_strategy in ("all_first_failed_breakouts", "high_relative_volume_failed_breakouts"):
                    if base_strategy.startswith("high_") and event.get("relative_volume_band") != "volume_high":
                        continue
                    bars = by_day.get(datetime.fromisoformat(event["timestamp"]).date(), [])
                    for reward_multiple in (2.0, 3.0, 4.0):
                        for slippage_bps in (2.0, 5.0, 10.0):
                            strategy = f"{base_strategy}_{int(reward_multiple)}r_{int(slippage_bps)}bps"
                            result = build_trade_candidate(
                                symbol, bars, event, strategy, reward_multiple, slippage_bps
                            )
                            if result.get("status") != "unsupported_event":
                                all_candidates.append(result)
        except Exception as exc:
            errors.append({"symbol": symbol, "error": type(exc).__name__})
    ordered_days = sorted(sessions)
    split = max(1, min(len(ordered_days) - 1, int(len(ordered_days) * 0.7))) if len(ordered_days) >= 2 else 0
    cutoff = ordered_days[split] if split else None
    strategies = []
    strategy_names = [
        f"{base}_{int(reward_multiple)}r_{int(slippage_bps)}bps"
        for base in ("all_first_failed_breakouts", "high_relative_volume_failed_breakouts")
        for reward_multiple in (2.0, 3.0, 4.0)
        for slippage_bps in (2.0, 5.0, 10.0)
    ]
    for strategy in strategy_names:
        strategies.append(evaluate_strategy(strategy, all_candidates, cutoff or "9999-12-31", ordered_days))
    OUTPUT.write_text(json.dumps({
        "generated_at": datetime.now(IST).isoformat(),
        "mode": "FIRST_TOUCH_OPENING_RANGE_FAILURE_EXECUTION_BACKTEST",
        "provider": "Yahoo Finance 5-minute history (unofficial; not exchange-licensed)",
        "symbols_configured": len(symbols),
        "symbols_fetched": fetched,
        "sessions": len(ordered_days),
        "train_through": ordered_days[split - 1] if split else None,
        "test_from": cutoff,
        "assumptions": {
            "event": "Only first opening-range boundary breach per side per session; failed means close returns inside the first 15-minute range. Two-sided sweeps excluded.",
            "entry": "Next consecutive 5-minute candle open after event candle close.",
            "stop": "Event candle high for failed upside (short) and event candle low for failed downside (long); no discretionary buffer.",
            "target_sensitivity": "Predefined 2R, 3R and 4R variants across 2, 5 and 10 bps per-side slippage; reported side by side, not optimised or selected as a winner.",
            "sizing": f"Maximum ₹{CAPITAL} notional and ₹{RISK_PER_TRADE} planned risk per trade.",
            "portfolio": f"One open position at a time, maximum {MAX_TRADES_PER_DAY} trades per session, stop new entries when realised daily net P&L reaches ₹{DAILY_LOSS_LIMIT}.",
            "costs": "Indicative Groww equity intraday charges with 2, 5 and 10 bps per-side slippage stress variants; spread and market impact are not separately modelled.",
            "cost_gate": "Each reward-multiple and slippage-stress variant is evaluated separately; block unless its target reward after estimated round-trip charges and slippage is positive and at least the estimated net stop loss.",
            "validation": "Fixed 70/30 chronological split plus non-overlapping 5-session holdout folds after 30 initial sessions; no parameter optimisation. Reward-multiple variants are sensitivity analysis, not a tuning search. Small holdout samples are not proof of edge.",
        },
        "results": strategies,
        "errors": errors,
        "real_money_policy": "No real-money signals are authorised by this engine. Each strategy must pass the fail-closed historical, walk-forward, licensed-feed, live-shadow and broker-reconciliation checks before independent manual review.",
        "warning": "Research only. Yahoo data is unofficial. No live feed, no broker fills, no predictive probabilities, no real-money approval. Actual slippage, spread, gaps, fees and short availability can differ.",
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
