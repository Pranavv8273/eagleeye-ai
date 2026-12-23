"""Unit tests for the rule-based intraday engine."""
import unittest
from datetime import datetime, timedelta
from intraday_engine import evaluate_intraday, evaluate_market_regime, passes_after_cost_reward_risk


def bullish_context():
    return {"regime": "BULLISH", "timestamp": "2026-12-19T11:40:00+05:30",
            "metrics": {"session_return_pct": 0.0},
            "sector": {"regime": "BULLISH", "timestamp": "2026-12-19T11:40:00+05:30"}}


def sample_candles():
    start = datetime.fromisoformat("2026-12-19T09:15:00+05:30")
    rows = []
    for i in range(30):
        close = 100.0 if i < 27 else 100.3 + (i - 27) * 0.1
        rows.append({
            "timestamp": (start + timedelta(minutes=5 * i)).isoformat(),
            "open": close - 0.1, "high": close + 0.2,
            "low": close - 0.2, "close": close,
            "volume": 200 if i == 29 else 100,
        })
    return rows


def sample_short_candles():
    start = datetime.fromisoformat("2026-12-19T09:15:00+05:30")
    rows = []
    closes = [100.2] * 21 + [100.2, 100.18, 100.16, 100.14, 100.12, 100.10, 100.08, 99.95, 99.80]
    for i, close in enumerate(closes):
        rows.append({
            "timestamp": (start + timedelta(minutes=5 * i)).isoformat(),
            "open": close + 0.05, "high": close + 0.10,
            "low": 100.0 if i < 3 else close - 0.10, "close": close,
            "volume": 200 if i == 29 else 100,
        })
    return rows


def bearish_context():
    return {"regime": "BEARISH", "timestamp": "2026-12-19T11:40:00+05:30",
            "metrics": {"session_return_pct": 0.0},
            "sector": {"regime": "BEARISH", "timestamp": "2026-12-19T11:40:00+05:30"}}



class IntradayEngineTests(unittest.TestCase):
    def test_twenty_one_completed_bars_are_enough_for_ema20_and_volume_baseline(self):
        candles = sample_candles()[:21]
        context = {"regime":"BULLISH","timestamp":"2026-12-19T10:55:00+05:30",
                   "metrics":{"session_return_pct":0.0},
                   "sector":{"regime":"BULLISH","timestamp":"2026-12-19T10:55:00+05:30"}}
        result = evaluate_intraday(candles, "2026-12-19T11:01:00+05:30",
                                   market_context=context, enforce_cost_gate=False)
        self.assertNotIn("at least 21", result["reason"])

    def test_twenty_bars_are_not_enough_for_twenty_bar_volume_baseline(self):
        result = evaluate_intraday(sample_candles()[:20], "2026-12-19T10:56:00+05:30")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("at least 21", result["reason"])

    def test_nifty_regime_can_be_computed_after_twenty_one_completed_bars(self):
        result = evaluate_market_regime(sample_candles()[:21], "2026-12-19T11:01:00+05:30")
        self.assertNotEqual(result["regime"], "UNAVAILABLE")
    def test_completed_bar_freshness_is_measured_from_close_time(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:51:00+05:30",
                                   market_context=bullish_context(), enforce_cost_gate=False)
        self.assertEqual(result["decision"], "LONG_CANDIDATE")

    def test_incomplete_terminal_bar_is_rejected(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:44:00+05:30",
                                   market_context=bullish_context(), enforce_cost_gate=False)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("incomplete", result["reason"])

    def test_emits_candidate_only_when_all_filters_pass(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", market_context=bullish_context(), enforce_cost_gate=False)
        self.assertEqual(result["decision"], "LONG_CANDIDATE")
        self.assertTrue(result["signal_valid"])
        self.assertIsNone(result["probability"])
        self.assertLessEqual(result["planned_risk"], 10.0)
        self.assertLessEqual(result["capital_required"], 1000.0)
        self.assertGreater(result["target_2R"], result["entry_reference"])

    def test_emits_short_candidate_when_bearish_filters_pass(self):
        result = evaluate_intraday(sample_short_candles(), "2026-12-19T11:45:00+05:30",
                                   market_context=bearish_context(), enforce_cost_gate=False,
                                   direction="SHORT")
        self.assertEqual(result["decision"], "SHORT_CANDIDATE")
        self.assertEqual(result["direction"], "SHORT")
        self.assertLess(result["target_2R"], result["entry_reference"])
        self.assertGreater(result["stop_loss"], result["entry_reference"])
        self.assertLessEqual(result["planned_risk"], 10.0)
        self.assertLessEqual(result["capital_required"], 1000.0)

    def test_short_candidate_is_blocked_by_bullish_market_regime(self):
        result = evaluate_intraday(sample_short_candles(), "2026-12-19T11:45:00+05:30",
                                   market_context=bullish_context(), direction="SHORT")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("BULLISH", result["reason"])

    def test_rejects_unknown_direction(self):
        with self.assertRaisesRegex(ValueError, "direction must be"):
            evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", direction="SIDEWAYS")

    def test_stale_candles_are_rejected(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T12:00:00+05:30")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("stale", result["reason"])

    def test_daily_loss_limit_blocks_new_trade(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", realised_pnl=-20)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("loss limit", result["reason"])

    def test_valid_setup_is_preserved_when_whole_share_exceeds_capital(self):
        candles = sample_candles()
        for row in candles:
            for key in ("open", "high", "low", "close"):
                row[key] *= 20
        result = evaluate_intraday(
            candles, "2026-12-19T11:45:00+05:30",
            market_context=bullish_context(), enforce_cost_gate=True,
        )
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["setup_block_status"], "POSITION_SIZE_BLOCKED")
        self.assertEqual(result["raw_setup"]["quantity"], 0)
        self.assertGreater(result["raw_setup"]["entry_reference"], 1000)

    def test_cost_blocked_setup_is_preserved_for_forward_research(self):
        result = evaluate_intraday(
            sample_candles(), "2026-12-19T11:45:00+05:30",
            market_context=bullish_context(), enforce_cost_gate=True,
        )
        self.assertEqual(result["decision"], "WAIT")
        self.assertTrue(result["setup_detected"])
        self.assertEqual(result["setup_block_status"], "COST_BLOCKED")
        self.assertEqual(result["raw_setup"]["direction"], "LONG")
        self.assertGreater(result["raw_setup"]["entry_reference"], 0)
        self.assertGreater(result["raw_setup"]["target_2R"], result["raw_setup"]["entry_reference"])
        self.assertGreater(result["worst_case_stop_net_loss"], 0)

    def test_cost_inclusive_worst_case_stop_respects_remaining_daily_loss(self):
        result = evaluate_intraday(
            sample_candles(), "2026-12-19T11:45:00+05:30",
            market_context=bullish_context(), realised_pnl=-19,
        )
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("remaining daily loss budget", result["reason"])
        self.assertGreater(result["worst_case_stop_net_loss"], result["remaining_daily_loss_budget"])

    def test_diagnostic_backtest_can_still_observe_candidate_before_risk_gate(self):
        result = evaluate_intraday(
            sample_candles(), "2026-12-19T11:45:00+05:30",
            market_context=bullish_context(), realised_pnl=-19,
            enforce_cost_gate=False,
        )
        self.assertEqual(result["decision"], "LONG_CANDIDATE")

    def test_daily_trade_limit_blocks_new_trade(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", trades_taken=2)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("trade limit", result["reason"])

    def test_zero_volume_historical_bar_does_not_invalidate_entire_session(self):
        candles = sample_candles()
        candles[5]["volume"] = 0
        result = evaluate_intraday(candles, "2026-12-19T11:45:00+05:30", market_context=bullish_context(), enforce_cost_gate=False)
        self.assertEqual(result["decision"], "LONG_CANDIDATE")

    def test_zero_volume_latest_bar_is_rejected(self):
        candles = sample_candles()
        candles[-1]["volume"] = 0
        result = evaluate_intraday(candles, "2026-12-19T11:45:00+05:30")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("zero volume", result["reason"])

    def test_daily_bars_cannot_be_used_as_intraday_candles(self):
        result = evaluate_intraday([], "2026-12-19T11:45:00+05:30")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIsNone(result["probability"])

    def test_old_breakout_is_not_a_fresh_entry(self):
        candles = sample_candles()
        for row in candles[3:]:
            row["open"] = 100.4
            row["high"] = 101.1
            row["low"] = 100.3
            row["close"] = 101.0
        result = evaluate_intraday(candles, "2026-12-19T11:45:00+05:30", market_context=bullish_context())
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("fresh 15-minute opening-range breakout", result["reason"])

    def test_bearish_market_regime_blocks_long_candidate(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30",
                                   market_context={"regime": "BEARISH", "timestamp": "2026-12-19T11:40:00+05:30"})
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("BEARISH", result["reason"])

    def test_missing_market_context_blocks_long_candidate(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30")
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("UNAVAILABLE", result["reason"])

    def test_nifty_regime_requires_fresh_current_session_candles(self):
        rows = sample_candles()
        result = evaluate_market_regime(rows, "2026-12-19T11:45:00+05:30")
        self.assertEqual(result["regime"], "BULLISH")
        stale = evaluate_market_regime(rows, "2026-12-19T12:00:00+05:30")
        self.assertEqual(stale["regime"], "UNAVAILABLE")

    def test_neutral_sector_blocks_candidate(self):
        context = bullish_context()
        context["sector"]["regime"] = "NEUTRAL"
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", market_context=context)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("Sector regime is NEUTRAL", result["reason"])

    def test_stock_underperforming_nifty_is_blocked(self):
        context = bullish_context()
        context["metrics"]["session_return_pct"] = 2.0
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", market_context=context)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("not outperforming NIFTY", result["reason"])

    def test_sector_benchmark_stale_is_blocked(self):
        context = bullish_context()
        context["sector"]["timestamp"] = "2026-12-19T11:00:00+05:30"
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", market_context=context)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("Sector benchmark is stale", result["reason"])


    def test_missing_five_minute_candle_interval_blocks_signal(self):
        candles = sample_candles()
        extra = dict(candles[-1])
        extra["timestamp"] = (datetime.fromisoformat(extra["timestamp"]) + timedelta(minutes=5)).isoformat()
        candles.append(extra)
        del candles[12]
        result = evaluate_intraday(candles, "2026-12-19T11:45:00+05:30", market_context=bullish_context())
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("Missing five-minute candle intervals", result["reason"])

    def test_duplicate_five_minute_timestamp_blocks_signal(self):
        candles = sample_candles()
        candles.insert(15, dict(candles[14]))
        result = evaluate_intraday(candles, "2026-12-19T11:45:00+05:30", market_context=bullish_context())
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("Duplicate five-minute candle timestamps", result["reason"])

    def test_missing_benchmark_interval_makes_market_regime_unavailable(self):
        rows = sample_candles()
        extra = dict(rows[-1])
        extra["timestamp"] = (datetime.fromisoformat(extra["timestamp"]) + timedelta(minutes=5)).isoformat()
        rows.append(extra)
        del rows[12]
        result = evaluate_market_regime(rows, "2026-12-19T11:45:00+05:30")
        self.assertEqual(result["regime"], "UNAVAILABLE")
        self.assertIn("missing five-minute intervals", result["reason"])


    def test_non_finite_ohlcv_blocks_intraday_evaluation(self):
        candles = sample_candles()
        candles[10]["close"] = float("nan")
        result = evaluate_intraday(candles, "2026-12-19T11:45:00+05:30", market_context=bullish_context())
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("Non-finite OHLCV", result["reason"])

    def test_non_finite_benchmark_value_makes_regime_unavailable(self):
        rows = sample_candles()
        rows[10]["close"] = float("nan")
        result = evaluate_market_regime(rows, "2026-12-19T11:45:00+05:30")
        self.assertEqual(result["regime"], "UNAVAILABLE")
        self.assertIn("non-finite", result["reason"])


    def test_cost_gate_blocks_when_target_cannot_cover_groww_charges(self):
        result = evaluate_intraday(sample_candles(), "2026-12-19T11:45:00+05:30", market_context=bullish_context())
        self.assertEqual(result["decision"], "WAIT")
        self.assertGreater(result["estimated_round_trip_costs"], result["gross_target_profit"])
        self.assertLessEqual(result["expected_net_target_profit"], 0)


    def test_short_target_profit_is_calculated_in_the_correct_direction(self):
        result = evaluate_intraday(sample_short_candles(), "2026-12-19T11:45:00+05:30",
                                   market_context=bearish_context(), enforce_cost_gate=False,
                                   direction="SHORT")
        self.assertEqual(result["decision"], "SHORT_CANDIDATE")
        self.assertGreater(result["gross_target_profit"], 0)
        self.assertLess(result["target_2R"], result["entry_reference"])
        self.assertAlmostEqual(
            result["expected_net_target_profit"],
            result["gross_target_profit"] - result["estimated_round_trip_costs"] - result["estimated_slippage_2bps"],
            places=2,
        )

    def test_short_after_cost_stop_and_target_charges_use_correct_trade_sides(self):
        from trading_costs import estimate_groww_intraday_charges
        entry, target, quantity = 100.0, 98.0, 1
        short = estimate_groww_intraday_charges(entry, target, quantity, direction="SHORT")
        self.assertAlmostEqual(short["stt"], round(entry * 0.00025, 2))
        self.assertAlmostEqual(short["stamp_duty"], round(target * 0.00003, 2))

    def test_cost_gate_requires_minimum_one_to_one_after_cost_reward_risk(self):
        self.assertTrue(passes_after_cost_reward_risk(12.0, 10.0))
        self.assertTrue(passes_after_cost_reward_risk(10.0, 10.0))
        self.assertFalse(passes_after_cost_reward_risk(9.99, 10.0))
        self.assertFalse(passes_after_cost_reward_risk(0.0, 10.0))
        self.assertFalse(passes_after_cost_reward_risk(12.0, 0.0))

    def test_new_entries_stop_before_broker_squareoff_cutoff(self):
        candles = sample_candles()
        shift = timedelta(hours=3, minutes=30)
        for row in candles:
            row["timestamp"] = (datetime.fromisoformat(row["timestamp"]) + shift).isoformat()
        context = {"regime":"BULLISH","timestamp":"2026-12-19T15:10:00+05:30",
                   "metrics":{"session_return_pct":0.0},
                   "sector":{"regime":"BULLISH","timestamp":"2026-12-19T15:10:00+05:30"}}
        result = evaluate_intraday(candles, "2026-12-19T15:15:00+05:30",
                                   market_context=context, enforce_cost_gate=False)
        self.assertEqual(result["decision"], "WAIT")
        self.assertIn("15:10", result["reason"])


if __name__ == "__main__":
    unittest.main()
