"""Historical walk-forward backtest for the EagleEye rule-based intraday setup.

Research only. Uses unofficial Yahoo 5-minute history, next-bar-open entries,
conservative stop-first handling when stop and target are touched in one bar,
and indicative Groww brokerage/statutory charges plus a 2 bps per-side slippage haircut.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, time, timedelta
from math import floor, isfinite
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from historical_intraday_data import fetch_historical_intraday_candles
from intraday_engine import (
    CAPITAL, DAILY_LOSS_LIMIT, MAX_TRADES_PER_DAY, RISK_PER_TRADE,
    evaluate_intraday, evaluate_market_regime,
)
from trading_costs import estimate_groww_intraday_charges, estimate_slippage

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
WATCHLIST = ROOT / "config" / "intraday_watchlist.json"
OUTPUT = ROOT / "intraday-backtest.json"
BAR = timedelta(minutes=5)


def parse_sessions(candles: list[dict]) -> dict:
    sessions = defaultdict(list)
    for row in candles:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                continue
            stamp = stamp.astimezone(IST)
            values = {key: float(row[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(isfinite(value) for value in values.values()):
                continue
            if min(values["open"], values["high"], values["low"], values["close"]) <= 0 or values["volume"] < 0:
                continue
            if values["high"] < max(values["open"], values["close"], values["low"]):
                continue
            if values["low"] > min(values["open"], values["close"]):
                continue
            if stamp.weekday() < 5 and (stamp.hour, stamp.minute) >= (9, 15) and (stamp.hour, stamp.minute) <= (15, 25):
                sessions[stamp.date()].append({"timestamp": stamp, **values})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    for day in sessions:
        sessions[day].sort(key=lambda item: item["timestamp"])
    return dict(sessions)


def data_coverage_audit(sessions_by_symbol: dict) -> dict:
    """Audit expected 5-minute NSE session slots without silently filling gaps."""
    expected_minutes = list(range(9 * 60 + 15, 15 * 60 + 30, 5))
    expected_count = len(expected_minutes)
    symbols = {}
    total_expected = total_observed = total_missing = total_interior_gaps = 0
    total_sessions = 0
    for symbol, sessions in sorted(sessions_by_symbol.items()):
        session_rows = []
        symbol_expected = symbol_observed = symbol_missing = symbol_interior = 0
        for day, bars in sorted(sessions.items()):
            stamps = [row["timestamp"] for row in bars if row.get("timestamp") is not None]
            unique = sorted(set(stamps))
            minute_slots = {stamp.hour * 60 + stamp.minute for stamp in unique}
            observed = sum(1 for minute in expected_minutes if minute in minute_slots)
            missing = max(0, expected_count - observed)
            interior = 0
            if minute_slots:
                first, last = min(minute_slots), max(minute_slots)
                interior = sum(1 for minute in expected_minutes
                               if first < minute < last and minute not in minute_slots)
            coverage = round(observed / expected_count * 100, 2)
            session_rows.append({
                "date": day.isoformat(),
                "observed_bars": observed,
                "expected_bars": expected_count,
                "missing_slots": missing,
                "interior_missing_slots": interior,
                "duplicate_timestamps": len(stamps) - len(set(stamps)),
                "coverage_pct": coverage,
                "quality": "COMPLETE" if observed == expected_count and len(stamps) == len(set(stamps))
                           else "PARTIAL" if observed else "NO_DATA",
            })
            symbol_expected += expected_count
            symbol_observed += observed
            symbol_missing += missing
            symbol_interior += interior
        session_count = len(session_rows)
        symbols[symbol] = {
            "sessions": session_count,
            "expected_bars": symbol_expected,
            "observed_bars": symbol_observed,
            "missing_slots": symbol_missing,
            "interior_missing_slots": symbol_interior,
            "coverage_pct": round(symbol_observed / symbol_expected * 100, 2) if symbol_expected else None,
            "complete_sessions": sum(1 for row in session_rows if row["quality"] == "COMPLETE"),
            "partial_sessions": sum(1 for row in session_rows if row["quality"] == "PARTIAL"),
            "sessions_detail": session_rows,
        }
        total_sessions += session_count
        total_expected += symbol_expected
        total_observed += symbol_observed
        total_missing += symbol_missing
        total_interior_gaps += symbol_interior
    return {
        "expected_bars_per_session": expected_count,
        "symbols_audited": len(symbols),
        "symbol_sessions_audited": total_sessions,
        "expected_bars": total_expected,
        "observed_bars": total_observed,
        "missing_slots": total_missing,
        "interior_missing_slots": total_interior_gaps,
        "coverage_pct": round(total_observed / total_expected * 100, 2) if total_expected else None,
        "symbols": symbols,
        "warning": "Coverage is measured against 75 regular-session five-minute slots (09:15–15:25 IST). Partial first/last sessions and provider omissions reduce coverage; this audit does not impute missing candles.",
    }


def size_position(entry: float, stop: float) -> int:
    """Size either direction by absolute stop distance and cash-notional cap."""
    if not isfinite(entry) or not isfinite(stop) or entry <= 0 or stop <= 0 or entry == stop:
        return 0
    risk_per_share = abs(entry - stop)
    return max(0, min(floor(RISK_PER_TRADE / risk_per_share), floor(CAPITAL / entry)))


def simulate_exit(bars: list[dict], entry_index: int, stop: float, target: float,
                  direction: str = "LONG") -> dict:
    """Simulate long/short exits; ambiguous same-bar touches assume stop first."""
    direction = direction.upper()
    if direction not in {"LONG", "SHORT"}:
        raise ValueError("direction must be LONG or SHORT")
    for index in range(entry_index, len(bars)):
        bar = bars[index]
        if index > entry_index:
            previous = bars[index - 1]
            if bar["timestamp"] - previous["timestamp"] != BAR:
                return {"exit_index": index - 1, "exit_price": float(previous["close"]),
                        "exit_reason": "data_gap_censored"}
        opening = float(bar["open"])
        if direction == "LONG":
            if opening <= stop:
                return {"exit_index": index, "exit_price": opening, "exit_reason": "gap_through_stop"}
            if opening >= target:
                return {"exit_index": index, "exit_price": opening, "exit_reason": "gap_through_target"}
            stop_hit, target_hit = float(bar["low"]) <= stop, float(bar["high"]) >= target
        else:
            if opening >= stop:
                return {"exit_index": index, "exit_price": opening, "exit_reason": "gap_through_stop"}
            if opening <= target:
                return {"exit_index": index, "exit_price": opening, "exit_reason": "gap_through_target"}
            stop_hit, target_hit = float(bar["high"]) >= stop, float(bar["low"]) <= target
        if stop_hit and target_hit:
            return {"exit_index": index, "exit_price": stop, "exit_reason": "both_hit_stop_first"}
        if stop_hit:
            return {"exit_index": index, "exit_price": stop, "exit_reason": "stop"}
        if target_hit:
            return {"exit_index": index, "exit_price": target, "exit_reason": "target"}
        stamp = bar.get("timestamp")
        if stamp is not None and stamp.time() >= time(15, 10):
            return {"exit_index": index, "exit_price": float(bar["close"]),
                    "exit_reason": "manual_squareoff_15_15"}
    last_index = len(bars) - 1
    return {"exit_index": last_index, "exit_price": float(bars[last_index]["close"]), "exit_reason": "session_end"}

def build_candidates(symbol: str, stock_sessions: dict, nifty_sessions: dict,
                     sector_sessions: dict) -> list[dict]:
    candidates = []
    for day, bars in sorted(stock_sessions.items()):
        nifty = nifty_sessions.get(day, [])
        sector = sector_sessions.get(day, [])
        nifty_by_time = {row["timestamp"]: index for index, row in enumerate(nifty)}
        sector_by_time = {row["timestamp"]: index for index, row in enumerate(sector)}
        last_signal_index = {"LONG": -10, "SHORT": -10}
        for index in range(29, len(bars) - 1):
            stamp = bars[index]["timestamp"]
            nifty_index, sector_index = nifty_by_time.get(stamp), sector_by_time.get(stamp)
            if nifty_index is None or sector_index is None:
                continue
            now = stamp + BAR
            nifty_context = evaluate_market_regime(nifty[:nifty_index + 1], now)
            sector_context = evaluate_market_regime(sector[:sector_index + 1], now)
            market_context = dict(nifty_context)
            market_context["sector"] = sector_context
            for direction, expected in (("LONG", "BULLISH"), ("SHORT", "BEARISH")):
                if nifty_context.get("regime") != expected or sector_context.get("regime") != expected:
                    continue
                result = evaluate_intraday(
                    bars[:index + 1], now, market_context=market_context,
                    enforce_cost_gate=False, direction=direction
                )
                if result.get("decision") != f"{direction}_CANDIDATE":
                    continue
                if index - last_signal_index[direction] <= 2:
                    continue
                next_bar = bars[index + 1]
                if next_bar["timestamp"] - stamp != BAR:
                    continue
                entry = float(next_bar["open"])
                signal_stop, signal_target = float(result["stop_loss"]), float(result["target_2R"])
                valid_prices = (entry > signal_stop and entry < signal_target) if direction == "LONG" else (entry < signal_stop and entry > signal_target)
                if not valid_prices:
                    continue
                quantity = size_position(entry, signal_stop)
                if quantity < 1:
                    continue
                last_signal_index[direction] = index
                exit_result = simulate_exit(bars, index + 1, signal_stop, signal_target, direction)
                exit_index, exit_price = exit_result["exit_index"], float(exit_result["exit_price"])
                risk = abs(entry - signal_stop) * quantity
                pnl = ((exit_price - entry) if direction == "LONG" else (entry - exit_price)) * quantity
                charges = estimate_groww_intraday_charges(entry, exit_price, quantity, direction=direction)
                target_charges = estimate_groww_intraday_charges(entry, signal_target, quantity, direction=direction)
                stop_charges = estimate_groww_intraday_charges(entry, signal_stop, quantity, direction=direction)
                slip1 = estimate_slippage(entry, exit_price, quantity, 1.0)
                slip2 = estimate_slippage(entry, exit_price, quantity, 2.0)
                slip5 = estimate_slippage(entry, exit_price, quantity, 5.0)
                target_slip = estimate_slippage(entry, signal_target, quantity, 2.0)
                stop_slip = estimate_slippage(entry, signal_stop, quantity, 2.0)
                gross_target = ((signal_target - entry) if direction == "LONG" else (entry - signal_target)) * quantity
                gross_stop = abs(entry - signal_stop) * quantity
                expected_net_target = gross_target - target_charges["total"] - target_slip
                worst_stop_loss = gross_stop + stop_charges["total"] + stop_slip
                relative_strength = float(result.get("metrics", {}).get("relative_strength_vs_nifty_pct", 0))
                candidates.append({
                    "symbol": symbol, "direction": direction, "date": day.isoformat(),
                    "backtest_eligible": exit_result["exit_reason"] != "data_gap_censored",
                    "signal_time": stamp.isoformat(), "entry_time": next_bar["timestamp"].isoformat(),
                    "exit_time": (bars[exit_index]["timestamp"] + BAR).isoformat(),
                    "entry": round(entry, 4), "stop": round(signal_stop, 4),
                    "target": round(signal_target, 4), "exit": round(exit_price, 4),
                    "quantity": quantity, "planned_risk": round(risk, 2),
                    "gross_pnl": round(pnl, 2), "estimated_charges": charges,
                    "estimated_total_charges": charges["total"],
                    "estimated_slippage_1bps": round(slip1, 4),
                    "estimated_slippage_2bps": round(slip2, 4),
                    "estimated_slippage_inr": round(slip2, 4),
                    "estimated_slippage_5bps": round(slip5, 4),
                    "net_pnl_1bps": round(pnl - charges["total"] - slip1, 2),
                    "net_pnl": round(pnl - charges["total"] - slip2, 2),
                    "net_pnl_5bps": round(pnl - charges["total"] - slip5, 2),
                    "worst_case_stop_net_loss": round(worst_stop_loss, 2),
                    "expected_net_target_profit": round(expected_net_target, 2),
                    "target_total_charges": round(target_charges["total"], 4),
                    "stop_total_charges": round(stop_charges["total"], 4),
                    "cost_gate_pass": passes_cost_gate(expected_net_target, worst_stop_loss),
                    "cost_gate_slippage_assumption_bps": 2.0,
                    "gross_r_multiple": round(pnl / risk, 3) if risk > 0 else None,
                    "net_r_multiple": round((pnl - charges["total"] - slip2) / risk, 3) if risk > 0 else None,
                    "exit_reason": exit_result["exit_reason"],
                    "relative_strength_vs_nifty_pct": relative_strength,
                    "relative_volume": result.get("metrics", {}).get("relative_volume", 0),
                })
    return candidates

def passes_cost_gate(expected_net_target_profit: float, worst_case_stop_net_loss: float) -> bool:
    """Require at least 1:1 net reward-to-risk after estimated costs."""
    return (isfinite(expected_net_target_profit) and isfinite(worst_case_stop_net_loss)
            and expected_net_target_profit > 0
            and worst_case_stop_net_loss > 0
            and expected_net_target_profit >= worst_case_stop_net_loss)


def select_portfolio_trades(candidates: list[dict], require_cost_eligible: bool = True) -> list[dict]:
    """Apply cost gate, one-position-at-a-time, two-trades/day and daily-loss controls."""
    by_day = defaultdict(list)
    for candidate in candidates:
        if not candidate.get("backtest_eligible", True):
            continue
        if require_cost_eligible and not candidate.get("cost_gate_pass", False):
            continue
        by_day[candidate["date"]].append(candidate)
    selected = []
    for day, items in sorted(by_day.items()):
        items.sort(key=lambda row: (row["signal_time"],
                                    -abs(float(row["relative_strength_vs_nifty_pct"])),
                                    -row["relative_volume"], row["symbol"]))
        daily_pnl = 0.0
        trades = 0
        available_at = None
        seen_signal_times = set()
        for trade in items:
            if trades >= MAX_TRADES_PER_DAY or daily_pnl <= -DAILY_LOSS_LIMIT:
                break
            if trade["signal_time"] in seen_signal_times:
                continue
            seen_signal_times.add(trade["signal_time"])
            if available_at is not None and trade["entry_time"] < available_at:
                continue
            worst_case = float(trade.get("worst_case_stop_net_loss", 0.0))
            # Preserve a buffer so the next planned stop does not knowingly breach the daily loss budget.
            if daily_pnl - worst_case < -DAILY_LOSS_LIMIT:
                continue
            selected.append(trade)
            daily_pnl += trade["net_pnl"]
            trades += 1
            available_at = trade["exit_time"]
    return selected


def metrics(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0, "status": "NO_TRADES", "gross_pnl_inr": 0.0,
                "estimated_charges_inr": 0.0, "net_pnl_inr": 0.0}
    gross = [float(row["gross_pnl"]) for row in trades]
    net = [float(row["net_pnl"]) for row in trades]
    charges = [float(row["estimated_total_charges"]) for row in trades]
    slippage = [float(row.get("estimated_slippage_inr", row.get("estimated_slippage_2bps", 0.0))) for row in trades]
    wins = [value for value in net if value > 0]
    losses = [value for value in net if value < 0]
    gross_wins = [value for value in gross if value > 0]
    gross_losses = [value for value in gross if value < 0]
    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for value in net:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    gross_equity = 0.0
    gross_peak = 0.0
    gross_max_drawdown = 0.0
    for value in gross:
        gross_equity += value
        gross_peak = max(gross_peak, gross_equity)
        gross_max_drawdown = max(gross_max_drawdown, gross_peak - gross_equity)
    net_profit = sum(wins)
    net_loss = abs(sum(losses))
    gross_profit = sum(gross_wins)
    gross_loss = abs(sum(gross_losses))
    total_cost_drag = sum(charges) + sum(slippage)
    return {
        "trades": len(trades),
        "status": "INITIAL_SAMPLE" if len(trades) < 30 else "RESEARCH_SAMPLE",
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2),
        "gross_wins": len(gross_wins),
        "gross_losses": len(gross_losses),
        "gross_win_rate_pct": round(len(gross_wins) / len(trades) * 100, 2),
        "gross_profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else None,
        "gross_pnl_inr": round(sum(gross), 2),
        "estimated_charges_inr": round(sum(charges), 2),
        "estimated_slippage_inr": round(sum(slippage), 2),
        "total_cost_drag_inr": round(total_cost_drag, 2),
        "gross_max_drawdown_inr": round(gross_max_drawdown, 2),
        "net_pnl_inr": round(sum(net), 2),
        "average_gross_pnl_per_trade_inr": round(mean(gross), 2),
        "average_net_pnl_per_trade_inr": round(mean(net), 2),
        "average_net_r_multiple": round(mean([float(row["net_r_multiple"]) for row in trades]), 3),
        "profit_factor": round(net_profit / net_loss, 3) if net_loss else None,
        "max_drawdown_inr": round(max_drawdown, 2),
        "exit_reasons": {reason: sum(1 for row in trades if row["exit_reason"] == reason)
                         for reason in sorted({row["exit_reason"] for row in trades})},
    }



def slippage_sensitivity(candidates: list[dict], cutoff: str) -> dict:
    """Re-run portfolio selection at 1/2/5 bps per-side slippage without refitting rules."""
    output = {}
    for bps in (1, 2, 5):
        scenario = []
        for original in candidates:
            row = dict(original)
            entry, exit_price = float(row["entry"]), float(row["exit"])
            target, stop = float(row["target"]), float(row["stop"])
            quantity = int(row["quantity"])
            realised = estimate_slippage(entry, exit_price, quantity, float(bps))
            target_cost = estimate_slippage(entry, target, quantity, float(bps))
            stop_cost = estimate_slippage(entry, stop, quantity, float(bps))
            row["net_pnl"] = round(float(row["gross_pnl"]) - float(row["estimated_total_charges"]) - realised, 2)
            row["net_r_multiple"] = round(row["net_pnl"] / float(row["planned_risk"]), 3) if row["planned_risk"] else None
            row["estimated_slippage_inr"] = round(realised, 4)
            row["worst_case_stop_net_loss"] = round(
                abs(entry - stop) * quantity + float(row["stop_total_charges"]) + stop_cost, 2
            )
            row["expected_net_target_profit"] = round(
                abs(target - entry) * quantity - float(row["target_total_charges"]) - target_cost, 2
            )
            row["cost_gate_pass"] = passes_cost_gate(row["expected_net_target_profit"], row["worst_case_stop_net_loss"])
            scenario.append(row)
        selected = select_portfolio_trades(scenario, require_cost_eligible=True)
        output[f"{bps}bps_per_side"] = {
            "cost_eligible_candidate_events": sum(1 for row in scenario if row.get("backtest_eligible", True) and row["cost_gate_pass"]),
            "selected_trades": len(selected),
            "train": metrics([row for row in selected if row["date"] < cutoff]),
            "test": metrics([row for row in selected if row["date"] >= cutoff]),
        }
    return output


def sequential_holdout_folds(candidates: list[dict], dates: list, warmup_sessions: int = 30,
                           fold_sessions: int = 10) -> list[dict]:
    """Evaluate the unchanged rule set on sequential, non-overlapping holdout windows."""
    folds = []
    if fold_sessions < 1 or len(dates) <= warmup_sessions:
        return folds
    for start in range(warmup_sessions, len(dates), fold_sessions):
        window = dates[start:start + fold_sessions]
        if not window:
            break
        date_keys = {day.isoformat() for day in window}
        fold_candidates = [row for row in candidates if row["date"] in date_keys]
        raw = select_portfolio_trades(fold_candidates, require_cost_eligible=False)
        selected = select_portfolio_trades(fold_candidates, require_cost_eligible=True)
        folds.append({
            "fold": len(folds) + 1,
            "prior_sessions_available": start,
            "prior_history_through": dates[start - 1].isoformat(),
            "test_from": window[0].isoformat(),
            "test_through": window[-1].isoformat(),
            "test_sessions": len(window),
            "candidate_events": len(fold_candidates),
            "cost_eligible_candidate_events": sum(1 for row in fold_candidates if row.get("backtest_eligible", True) and row.get("cost_gate_pass", False)),
            "raw_selected_trades": len(raw),
            "selected_trades": len(selected),
            "pre_cost_gate": metrics(raw),
            "net_after_costs": metrics(selected),
        })
    return folds



def directional_summary(candidates: list[dict], selected: list[dict], cutoff: str) -> dict:
    """Report long and short performance separately; never infer edge from pooled results."""
    output = {}
    for direction in ("LONG", "SHORT"):
        side_candidates = [row for row in candidates if row.get("direction") == direction]
        side_selected = [row for row in selected if row.get("direction") == direction]
        output[direction.lower()] = {
            "candidate_events": len(side_candidates),
            "cost_eligible_candidate_events": sum(1 for row in side_candidates if row.get("backtest_eligible", True) and row.get("cost_gate_pass", False)),
            "selected_trades": len(side_selected),
            "train": metrics([row for row in side_selected if row["date"] < cutoff]),
            "test": metrics([row for row in side_selected if row["date"] >= cutoff]),
        }
    return output


def main() -> None:
    config = json.loads(WATCHLIST.read_text())
    entries = config.get("symbols", [])
    symbols = [entry["symbol"] if isinstance(entry, dict) else entry for entry in entries]
    sector_map = {entry["symbol"]: entry.get("sector_index") for entry in entries if isinstance(entry, dict)}
    needed_indices = sorted({"NIFTY50"} | {value for value in sector_map.values() if value})
    all_sessions = {}
    errors = {}
    for ticker in sorted(set(symbols) | set(needed_indices)):
        try:
            all_sessions[ticker] = parse_sessions(fetch_historical_intraday_candles(ticker))
        except Exception as exc:
            errors[ticker] = type(exc).__name__
            all_sessions[ticker] = {}
    dates = sorted({day for sessions in all_sessions.values() for day in sessions})
    if len(dates) < 10:
        OUTPUT.write_text(json.dumps({
            "generated_at": datetime.now(IST).isoformat(),
            "mode": "HISTORICAL_RULE_STRATEGY_BACKTEST",
            "status": "INSUFFICIENT_HISTORY",
            "sessions": len(dates),
            "errors": errors,
            "warning": "Unofficial Yahoo 5-minute data; no licensed live feed. No trades are recommended."
        }, indent=2) + "\n")
        return
    split_index = max(1, min(len(dates) - 1, int(len(dates) * 0.7)))
    train_through = dates[split_index - 1].isoformat()
    cutoff = dates[split_index].isoformat()
    candidates = []
    for symbol in symbols:
        sector_index = sector_map.get(symbol)
        if not sector_index or symbol not in all_sessions or sector_index not in all_sessions:
            continue
        candidates.extend(build_candidates(symbol, all_sessions[symbol], all_sessions["NIFTY50"],
                                            all_sessions[sector_index]))
    for row in candidates:
        row["split"] = "train" if row["date"] < cutoff else "test"
    raw_selected = select_portfolio_trades(candidates, require_cost_eligible=False)
    selected = select_portfolio_trades(candidates, require_cost_eligible=True)
    train = [row for row in selected if row["date"] < cutoff]
    test = [row for row in selected if row["date"] >= cutoff]
    raw_train = [row for row in raw_selected if row["date"] < cutoff]
    raw_test = [row for row in raw_selected if row["date"] >= cutoff]
    OUTPUT.write_text(json.dumps({
        "generated_at": datetime.now(IST).isoformat(),
        "mode": "HISTORICAL_TWO_SIDED_RULE_STRATEGY_BACKTEST",
        "status": "RESEARCH_ONLY",
        "provider": "Yahoo Finance unofficial; not exchange-licensed",
        "symbols": symbols,
        "sessions": len(dates),
        "data_coverage_audit": data_coverage_audit(all_sessions),
        "train_through": train_through,
        "test_from": cutoff,
        "candidate_events": len(candidates),
        "data_quality_censored_candidate_events": sum(1 for row in candidates if not row.get("backtest_eligible", True)),
        "backtest_eligible_candidate_events": sum(1 for row in candidates if row.get("backtest_eligible", True)),
        "long_candidate_events": sum(1 for row in candidates if row["direction"] == "LONG"),
        "short_candidate_events": sum(1 for row in candidates if row["direction"] == "SHORT"),
        "cost_eligible_candidate_events": sum(1 for row in candidates if row.get("backtest_eligible", True) and row["cost_gate_pass"]),
        "cost_blocked_candidate_events": sum(1 for row in candidates if row.get("backtest_eligible", True) and not row["cost_gate_pass"]),
        "raw_selected_trades": len(raw_selected),
        "selected_trades": len(selected),
        "pre_cost_gate_train": metrics(raw_train),
        "pre_cost_gate_test": metrics(raw_test),
        "train": metrics(train),
        "test": metrics(test),
        "slippage_sensitivity": slippage_sensitivity(candidates, cutoff),
        "directional_summary": directional_summary(candidates, selected, cutoff),
        "sequential_holdout_folds": sequential_holdout_folds(candidates, dates),
        "walk_forward_method": "Fixed rule set; no parameter fitting. First 30 sessions provide initial history context, followed by non-overlapping 10-session holdout windows.",
        "raw_trades": raw_selected[-100:],
        "trades": selected[-100:],
        "assumptions": {
            "signal": "Existing EagleEye two-sided long/short rule engine; no parameter fitting",
            "entry": "Next consecutive 5-minute candle open after a valid signal close",
            "exit": "Stop, 2R target, or manual square-off by 15:15 IST to stay ahead of Groww's 15:20 auto-square-off threshold",
            "intrabar_ambiguity": "If stop and target are both touched in one candle, stop is assumed first",
            "portfolio": "One open position at a time; maximum two trades/day; stop new trades at -₹20 realised daily net P&L",
            "sizing": "₹1,000 notional cap per trade; ₹10 planned risk/trade for both directions; short borrow/availability and broker execution are not simulated",
            "costs": "Indicative Groww standard-balance NSE intraday brokerage and statutory charges plus a 2 bps per-side slippage haircut are deducted; UPI-mandate pricing may differ; spread and market impact remain unmodelled",
            "slippage_sensitivity": "Each trade also records 1 bps and 5 bps per-side execution-cost scenarios; the 2 bps scenario is used for net P&L and selection",
            "cost_gate": "A setup is blocked unless estimated net reward at the 2R target is positive and at least equal to the estimated net stop loss (minimum 1:1 after-cost reward-to-risk), including round-trip charges and 2 bps per-side slippage",
            "daily_loss_guard": "Before selecting a trade, block it if its planned stop plus estimated charges and 2 bps slippage would push realised daily net P&L below -₹20; gaps can still exceed this limit",
            "data": "Unofficial Yahoo 5-minute history; incomplete or delayed data may distort results"
        },
        "warning": "Historical paper backtest only. Short-side availability, borrow constraints and broker execution are not simulated. No predictive probability or profit guarantee. Net P&L includes indicative Groww charges and an assumed 2 bps per-side slippage haircut; actual spread, slippage and market impact can be worse. The estimate may differ from the contract note. Multiple-testing and data-source risks remain.",
        "errors": errors,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
