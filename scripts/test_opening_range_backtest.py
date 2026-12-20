import unittest
from datetime import datetime, timedelta

from opening_range_backtest import build_trade_candidate, select_portfolio, trade_metrics, walk_forward_folds, minimum_reward_multiple_for_cost_gate, assess_real_money_readiness


class OpeningRangeBacktestTests(unittest.TestCase):
    def test_failed_upside_enters_short_on_next_bar_open(self):
        start = datetime.fromisoformat("2026-12-01T10:00:00+05:30")
        bars = [
            {"timestamp": start, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5},
            {"timestamp": start + timedelta(minutes=5), "open": 100.4, "high": 100.5,
             "low": 99.0, "close": 99.2},
            {"timestamp": start + timedelta(minutes=10), "open": 99.2, "high": 99.4,
             "low": 98.8, "close": 99.0},
        ]
        event = {
            "timestamp": start.isoformat(),
            "opening_range_event_type": "failed_upside_breakout",
            "relative_volume_band": "volume_high",
            "relative_volume_ratio": 1.8,
        }
        result = build_trade_candidate("TEST", bars, event, "all_first_failed_breakouts")
        self.assertEqual(result["side"], "SHORT")
        self.assertEqual(result["entry"], 100.4)
        self.assertEqual(result["stop"], 101.0)
        self.assertEqual(result["target"], 99.2)
        self.assertEqual(result["quantity"], 9)
        self.assertIn(result["status"], {"COST_ELIGIBLE", "COST_BLOCKED"})

    def test_failed_downside_enters_long_on_next_bar_open(self):
        start = datetime.fromisoformat("2026-12-01T10:00:00+05:30")
        bars = [
            {"timestamp": start, "open": 100.0, "high": 100.5, "low": 99.0, "close": 99.5},
            {"timestamp": start + timedelta(minutes=5), "open": 99.6, "high": 101.0,
             "low": 99.5, "close": 100.8},
        ]
        event = {"timestamp": start.isoformat(),
                 "opening_range_event_type": "failed_downside_breakout"}
        result = build_trade_candidate("TEST", bars, event, "all_first_failed_breakouts")
        self.assertEqual(result["side"], "LONG")
        self.assertEqual(result["entry"], 99.6)
        self.assertEqual(result["stop"], 99.0)
        self.assertEqual(result["target"], 100.8)

    def test_gap_through_stop_invalidates_next_bar_entry(self):
        start = datetime.fromisoformat("2026-12-01T10:00:00+05:30")
        bars = [
            {"timestamp": start, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5},
            {"timestamp": start + timedelta(minutes=5), "open": 101.2, "high": 101.5,
             "low": 100.8, "close": 101.0},
        ]
        event = {"timestamp": start.isoformat(),
                 "opening_range_event_type": "failed_upside_breakout"}
        result = build_trade_candidate("TEST", bars, event, "all_first_failed_breakouts")
        self.assertEqual(result["status"], "invalid_gap_entry")

    def test_entry_requires_consecutive_five_minute_bar(self):
        start = datetime.fromisoformat("2026-12-01T10:00:00+05:30")
        bars = [
            {"timestamp": start, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5},
            {"timestamp": start + timedelta(minutes=10), "open": 100.4, "high": 100.5,
             "low": 99.0, "close": 99.2},
        ]
        event = {"timestamp": start.isoformat(),
                 "opening_range_event_type": "failed_upside_breakout"}
        result = build_trade_candidate("TEST", bars, event, "all_first_failed_breakouts")
        self.assertEqual(result["status"], "entry_gap")

    def test_portfolio_rejects_overlapping_and_excess_daily_trades(self):
        base = {
            "date": "2026-12-01",
            "net_pnl": 2.0,
            "net_stop_loss_after_costs": 8.0,
        }
        trades = [
            {**base, "symbol": "A", "entry_timestamp": "2026-12-01T10:05:00+05:30",
             "exit_timestamp": "2026-12-01T10:20:00+05:30"},
            {**base, "symbol": "B", "entry_timestamp": "2026-12-01T10:10:00+05:30",
             "exit_timestamp": "2026-12-01T10:25:00+05:30"},
            {**base, "symbol": "C", "entry_timestamp": "2026-12-01T10:25:00+05:30",
             "exit_timestamp": "2026-12-01T10:40:00+05:30"},
        ]
        selected = select_portfolio(trades)
        self.assertEqual([row["symbol"] for row in selected], ["A", "C"])

    def test_metrics_are_net_of_charges_and_slippage(self):
        trades = [
            {"net_pnl": 2.0, "gross_pnl": 5.0, "charges": 2.0, "slippage": 1.0,
             "exit_timestamp": "2026-12-01T10:20:00+05:30"},
            {"net_pnl": -1.0, "gross_pnl": 2.0, "charges": 2.0, "slippage": 1.0,
             "exit_timestamp": "2026-12-01T10:40:00+05:30"},
        ]
        result = trade_metrics(trades)
        self.assertEqual(result["net_pnl_inr"], 1.0)
        self.assertEqual(result["charges_inr"], 4.0)
        self.assertEqual(result["slippage_inr"], 2.0)
        self.assertEqual(result["win_rate_pct"], 50.0)
        self.assertEqual(result["profit_factor"], 2.0)



    def test_walk_forward_folds_are_non_overlapping_and_skip_initial_history(self):
        sessions=[f"2026-12-{day:02d}" for day in range(1,42)]
        trades=[
            {"date":day,"net_pnl":1.0,"gross_pnl":2.0,"charges":0.5,"slippage":0.5,
             "exit_timestamp":day+"T10:00:00+05:30"}
            for day in sessions
        ]
        folds=walk_forward_folds(trades,sessions,initial_sessions=30,test_window=5)
        self.assertEqual(len(folds),3)
        self.assertEqual(folds[0]["test_from"],sessions[30])
        self.assertEqual(folds[0]["test_through"],sessions[34])
        self.assertEqual(folds[0]["trades"],5)
        self.assertEqual(folds[1]["test_from"],sessions[35])
        self.assertEqual(folds[2]["test_from"],sessions[40])


    def test_reward_multiple_sensitivity_changes_target_without_changing_entry(self):
        start = datetime.fromisoformat("2026-12-01T10:00:00+05:30")
        bars = [
            {"timestamp": start, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5},
            {"timestamp": start + timedelta(minutes=5), "open": 100.4, "high": 100.5,
             "low": 99.0, "close": 99.2},
            {"timestamp": start + timedelta(minutes=10), "open": 99.2, "high": 99.4,
             "low": 98.8, "close": 99.0},
        ]
        event = {"timestamp": start.isoformat(),
                 "opening_range_event_type": "failed_upside_breakout"}
        two_r = build_trade_candidate("TEST", bars, event, "test_2r", 2.0)
        four_r = build_trade_candidate("TEST", bars, event, "test_4r", 4.0)
        self.assertEqual(two_r["entry"], four_r["entry"])
        self.assertEqual(two_r["stop"], four_r["stop"])
        self.assertAlmostEqual(two_r["target"], 99.2)
        self.assertAlmostEqual(four_r["target"], 98.0)
        self.assertEqual(four_r["reward_multiple"], 4.0)


    def test_minimum_reward_multiple_accounts_for_round_trip_costs(self):
        required = minimum_reward_multiple_for_cost_gate(100.0, 99.0, 10, "LONG")
        self.assertIsNotNone(required)
        self.assertGreater(required, 3.0)
        self.assertLessEqual(required, 4.0)
        stressed = minimum_reward_multiple_for_cost_gate(
            100.0, 99.0, 10, "LONG", slippage_bps_per_side=10.0
        )
        self.assertIsNotNone(stressed)
        self.assertGreaterEqual(stressed, required)


    def test_real_money_gate_fails_closed_without_live_data_and_shadow_validation(self):
        metrics={"trades":150,"sessions":70,"net_pnl_inr":500.0,"profit_factor":1.5}
        folds=[{"trades":10,"net_pnl_inr":5.0} for _ in range(12)]
        result=assess_real_money_readiness(metrics,folds)
        self.assertEqual(result["status"],"BLOCKED")
        self.assertFalse(result["real_money_signals_authorised"])
        self.assertIn("licensed_live_market_data",result["failed_checks"])
        self.assertIn("live_shadow_sessions",result["failed_checks"])
        self.assertIn("broker_fill_reconciliation",result["failed_checks"])

    def test_real_money_gate_requires_all_evidence_even_when_metrics_pass(self):
        metrics={"trades":150,"sessions":70,"net_pnl_inr":500.0,"profit_factor":1.5}
        folds=[{"trades":10,"net_pnl_inr":5.0} for _ in range(12)]
        result=assess_real_money_readiness(metrics,folds,True,60,True)
        self.assertEqual(result["status"],"ELIGIBLE_FOR_MANUAL_REVIEW")
        self.assertFalse(result["real_money_signals_authorised"])

    def test_real_money_gate_rejects_inconsistent_walk_forward_folds(self):
        metrics={"trades":150,"sessions":70,"net_pnl_inr":500.0,"profit_factor":1.5}
        folds=[{"trades":10,"net_pnl_inr":5.0} for _ in range(8)]
        folds += [{"trades":10,"net_pnl_inr":-5.0} for _ in range(4)]
        result=assess_real_money_readiness(metrics,folds,True,60,True)
        self.assertEqual(result["status"],"BLOCKED")
        self.assertIn("walk_forward_consistency",result["failed_checks"])

if __name__ == "__main__":
    unittest.main()
