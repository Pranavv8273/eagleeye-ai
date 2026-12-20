import unittest

from strategy_backtest import size_position, simulate_exit, metrics, select_portfolio_trades, slippage_sensitivity, sequential_holdout_folds, passes_cost_gate, directional_summary, data_coverage_audit
from trading_costs import estimate_groww_intraday_charges, estimate_slippage


def candidate(signal, entry, exit_time, pnl, strength=0.1):
    return {
        "symbol": "TEST",
        "date": "2026-12-01",
        "signal_time": signal,
        "entry_time": entry,
        "exit_time": exit_time,
        "gross_pnl": pnl,
        "net_pnl": pnl,
        "estimated_total_charges": 0.0,
        "estimated_slippage_2bps": 0.0,
        "worst_case_stop_net_loss": 0.0,
        "cost_gate_pass": True,
        "r_multiple": pnl / 10,
        "net_r_multiple": pnl / 10,
        "exit_reason": "test_exit",
        "relative_strength_vs_nifty_pct": strength,
        "relative_volume": 2.0,
    }


class StrategyBacktestTests(unittest.TestCase):
    def test_directional_summary_keeps_long_and_short_separate(self):
        long_row = candidate("09:30", "09:35", "09:45", 4)
        long_row.update({"direction": "LONG", "cost_gate_pass": True})
        short_row = candidate("09:40", "09:45", "09:55", -3)
        short_row.update({"direction": "SHORT", "cost_gate_pass": False})
        result = directional_summary([long_row, short_row], [long_row], "2026-11-30")
        self.assertEqual(result["long"]["candidate_events"], 1)
        self.assertEqual(result["long"]["test"]["trades"], 1)
        self.assertEqual(result["short"]["candidate_events"], 1)
        self.assertEqual(result["short"]["cost_eligible_candidate_events"], 0)
        self.assertEqual(result["short"]["test"]["trades"], 0)

    def test_cost_gate_requires_positive_net_reward_and_at_least_one_to_one_net_rr(self):
        self.assertTrue(passes_cost_gate(12.0, 10.0))
        self.assertFalse(passes_cost_gate(0.5, 18.64))
        self.assertFalse(passes_cost_gate(-1.0, 2.0))
        self.assertFalse(passes_cost_gate(5.0, 0.0))

    def test_sequential_holdout_folds_are_non_overlapping_and_chronological(self):
        from datetime import date, timedelta
        dates = [date(2026, 1, 1) + timedelta(days=index) for index in range(60)]
        folds = sequential_holdout_folds([], dates, warmup_sessions=30, fold_sessions=10)
        self.assertEqual(len(folds), 3)
        self.assertEqual(folds[0]["prior_history_through"], dates[29].isoformat())
        self.assertEqual(folds[0]["test_from"], dates[30].isoformat())
        self.assertEqual(folds[0]["test_sessions"], 10)
        self.assertEqual(folds[1]["test_from"], dates[40].isoformat())
        self.assertEqual(folds[2]["test_from"], dates[50].isoformat())
        self.assertEqual(folds[2]["selected_trades"], 0)

    def test_data_coverage_audit_counts_missing_and_interior_slots(self):
        from datetime import datetime
        day = datetime(2026, 12, 1).date()
        times = ["09:15", "09:20", "09:30", "15:25"]
        bars = []
        for value in times:
            stamp = datetime.fromisoformat(f"2026-12-01T{value}:00+05:30")
            bars.append({"timestamp": stamp})
        result = data_coverage_audit({"TEST": {day: bars}})
        symbol = result["symbols"]["TEST"]
        self.assertEqual(result["expected_bars_per_session"], 75)
        self.assertEqual(symbol["sessions"], 1)
        self.assertEqual(symbol["observed_bars"], 4)
        self.assertEqual(symbol["missing_slots"], 71)
        self.assertEqual(symbol["interior_missing_slots"], 71)
        self.assertEqual(symbol["partial_sessions"], 1)
        self.assertEqual(symbol["complete_sessions"], 0)

    def test_data_coverage_audit_marks_complete_session(self):
        from datetime import datetime, timedelta
        day = datetime(2026, 12, 1).date()
        start = datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        bars = [{"timestamp": start + timedelta(minutes=5 * index)} for index in range(75)]
        result = data_coverage_audit({"TEST": {day: bars}})
        symbol = result["symbols"]["TEST"]
        self.assertEqual(result["coverage_pct"], 100.0)
        self.assertEqual(symbol["complete_sessions"], 1)
        self.assertEqual(symbol["missing_slots"], 0)
        self.assertEqual(symbol["interior_missing_slots"], 0)

    def test_data_coverage_audit_flags_duplicate_timestamps(self):
        from datetime import datetime
        day = datetime(2026, 12, 1).date()
        stamp = datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        result = data_coverage_audit({"TEST": {day: [{"timestamp": stamp}, {"timestamp": stamp}]}})
        session = result["symbols"]["TEST"]["sessions_detail"][0]
        self.assertEqual(session["duplicate_timestamps"], 1)
        self.assertEqual(session["quality"], "PARTIAL")

    def test_position_size_respects_risk_and_cash_limits(self):
        self.assertEqual(size_position(100, 98), 5)
        self.assertEqual(size_position(2000, 1990), 0)
        self.assertEqual(size_position(100, 100), 0)

    def test_short_position_size_respects_risk_and_cash_limits(self):
        self.assertEqual(size_position(100, 102), 5)
        self.assertEqual(size_position(2000, 2010), 0)
        self.assertEqual(size_position(100, 100), 0)

    def test_short_stop_is_assumed_first_when_both_levels_hit(self):
        bars = [{"open":100,"high":105,"low":95,"close":99}]
        result = simulate_exit(bars, 0, 102, 96, direction="SHORT")
        self.assertEqual(result["exit_reason"], "both_hit_stop_first")
        self.assertEqual(result["exit_price"], 102)

    def test_short_gap_through_stop_exits_at_open(self):
        bars = [{"open":103,"high":105,"low":101,"close":104}]
        result = simulate_exit(bars, 0, 102, 96, direction="SHORT")
        self.assertEqual(result["exit_reason"], "gap_through_stop")
        self.assertEqual(result["exit_price"], 103)

    def test_short_gap_through_target_exits_at_open(self):
        bars = [{"open":95,"high":98,"low":93,"close":96}]
        result = simulate_exit(bars, 0, 102, 96, direction="SHORT")
        self.assertEqual(result["exit_reason"], "gap_through_target")
        self.assertEqual(result["exit_price"], 95)

    def test_short_target_hit_exits_at_target(self):
        bars = [{"open":100,"high":101,"low":95,"close":96}]
        result = simulate_exit(bars, 0, 102, 96, direction="SHORT")
        self.assertEqual(result["exit_reason"], "target")
        self.assertEqual(result["exit_price"], 96)

    def test_stop_is_assumed_first_when_both_levels_hit(self):
        bars = [{"open":100,"high":105,"low":95,"close":101}]
        result = simulate_exit(bars, 0, 98, 104)
        self.assertEqual(result["exit_reason"], "both_hit_stop_first")
        self.assertEqual(result["exit_price"], 98)

    def test_gap_through_stop_exits_at_open(self):
        bars = [{"open":97,"high":99,"low":96,"close":98}]
        result = simulate_exit(bars, 0, 98, 104)
        self.assertEqual(result["exit_reason"], "gap_through_stop")
        self.assertEqual(result["exit_price"], 97)

    def test_target_hit_exits_at_target(self):
        bars = [{"open":100,"high":105,"low":99,"close":104}]
        result = simulate_exit(bars, 0, 98, 104)
        self.assertEqual(result["exit_reason"], "target")
        self.assertEqual(result["exit_price"], 104)

    def test_unclosed_trade_exits_at_session_end(self):
        bars = [{"open":100,"high":102,"low":99,"close":101}]
        result = simulate_exit(bars, 0, 98, 104)
        self.assertEqual(result["exit_reason"], "session_end")
        self.assertEqual(result["exit_price"], 101)

    def test_portfolio_allows_one_open_position_at_a_time(self):
        trades = [
            candidate("09:30","09:35","09:55",-2),
            candidate("09:45","09:50","10:00",5),
            candidate("09:50","09:55","10:10",3),
        ]
        selected = select_portfolio_trades(trades)
        self.assertEqual(len(selected), 2)
        self.assertEqual([x["entry_time"] for x in selected],["09:35","09:55"])

    def test_daily_loss_limit_blocks_trades_after_minus_twenty(self):
        trades = [
            candidate("09:30","09:35","09:45",-10),
            candidate("09:45","09:50","10:00",-10),
            candidate("10:00","10:05","10:15",8),
        ]
        selected = select_portfolio_trades(trades)
        self.assertEqual(len(selected), 2)
        self.assertEqual(sum(x["gross_pnl"] for x in selected),-20)


    def test_two_sided_slippage_haircut_scales_with_turnover(self):
        from strategy_backtest import estimate_slippage
        self.assertAlmostEqual(estimate_slippage(100, 101, 2, 2), 0.0804)

    def test_daily_loss_guard_blocks_trade_whose_planned_stop_breaks_budget(self):
        first = candidate("09:30", "09:35", "09:45", -12)
        first["worst_case_stop_net_loss"] = 9
        second = candidate("09:45", "09:50", "10:00", 5)
        second["worst_case_stop_net_loss"] = 9
        selected = select_portfolio_trades([first, second])
        self.assertEqual(len(selected), 1)

    def test_metrics_report_gross_performance_and_drawdown(self):
        result = metrics([
            {"gross_pnl":20,"net_pnl":10,"estimated_total_charges":10,"net_r_multiple":1.0,"exit_reason":"target"},
            {"gross_pnl":-5,"net_pnl":-15,"estimated_total_charges":10,"net_r_multiple":-1.5,"exit_reason":"stop"},
            {"gross_pnl":10,"net_pnl":0,"estimated_total_charges":10,"net_r_multiple":0.0,"exit_reason":"target"},
        ])
        self.assertEqual(result["trades"],3)
        self.assertEqual(result["win_rate_pct"],33.33)
        self.assertEqual(result["gross_pnl_inr"],25)
        self.assertEqual(result["gross_wins"],2)
        self.assertEqual(result["gross_losses"],1)
        self.assertEqual(result["gross_win_rate_pct"],66.67)
        self.assertEqual(result["estimated_charges_inr"],30)
        self.assertEqual(result["total_cost_drag_inr"],30)
        self.assertEqual(result["net_pnl_inr"],-5)
        self.assertEqual(result["max_drawdown_inr"],15)


    def test_groww_intraday_minimum_brokerage_is_charged_per_order(self):
        charges = estimate_groww_intraday_charges(876.95, 880.31, 1)
        self.assertEqual(charges["brokerage"],10.0)
        self.assertGreater(charges["total"],10.0)
        self.assertLess(charges["total"],13.0)


    def test_short_groww_charges_apply_stt_to_entry_sell_and_stamp_to_exit_buy(self):
        charges = estimate_groww_intraday_charges(100.0, 98.0, 1, direction="SHORT")
        self.assertEqual(charges["stt"], 0.03)
        self.assertEqual(charges["stamp_duty"], 0.0)
        with self.assertRaisesRegex(ValueError, "direction"):
            estimate_groww_intraday_charges(100.0, 98.0, 1, direction="SIDEWAYS")

    def test_missing_interval_censors_exit_instead_of_skipping_forward(self):
        from datetime import datetime
        bars = [
            {"timestamp":datetime.fromisoformat("2026-12-01T10:00:00+05:30"),
             "open":100,"high":101,"low":99,"close":100.5},
            {"timestamp":datetime.fromisoformat("2026-12-01T10:10:00+05:30"),
             "open":100.5,"high":101.5,"low":100,"close":101},
        ]
        result = simulate_exit(bars, 0, 98, 104)
        self.assertEqual(result["exit_reason"], "data_gap_censored")
        self.assertEqual(result["exit_price"], 100.5)

    def test_portfolio_selection_excludes_data_gap_censored_candidates(self):
        row = candidate("09:30", "09:35", "09:45", 5)
        row["backtest_eligible"] = False
        self.assertEqual(select_portfolio_trades([row], require_cost_eligible=False), [])

    def test_position_is_manually_squared_off_before_broker_cutoff(self):
        from datetime import datetime
        bars = [{"timestamp":datetime.fromisoformat("2026-12-01T15:10:00+05:30"),
                 "open":100,"high":101,"low":99,"close":100.5}]
        result = simulate_exit(bars, 0, 98, 104)
        self.assertEqual(result["exit_reason"], "manual_squareoff_15_15")
        self.assertEqual(result["exit_price"], 100.5)


    def test_slippage_sensitivity_recalculates_cost_gate_and_holdout(self):
        row = candidate("09:30", "09:35", "09:45", 5)
        row.update({
            "entry": 100.0, "exit": 105.0, "stop": 98.0, "target": 104.0,
            "quantity": 1, "planned_risk": 2.0,
            "target_total_charges": 0.0, "stop_total_charges": 0.0,
        })
        result = slippage_sensitivity([row], "2026-12-02")
        self.assertEqual(set(result), {"1bps_per_side", "2bps_per_side", "5bps_per_side"})
        for scenario in result.values():
            self.assertEqual(scenario["cost_eligible_candidate_events"], 1)
            self.assertEqual(scenario["selected_trades"], 1)
            self.assertEqual(scenario["train"]["trades"], 1)
            self.assertEqual(scenario["test"]["trades"], 0)


    def test_two_sided_slippage_haircut_is_applied(self):
        self.assertAlmostEqual(estimate_slippage(100, 102, 1, 2), 0.0404)


if __name__ == "__main__":
    unittest.main()
