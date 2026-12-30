"""Tests for contextual candle and index intelligence."""
import unittest
from market_intelligence import analyze_candle_intelligence, analyze_orderflow_proxy, summarize_market_regimes
from run_intraday_paper import market_breadth, resolve_universe
from unittest.mock import patch
from datetime import datetime


def candles(last):
    rows = []
    for i in range(25):
        rows.append({"timestamp": f"2026-12-19T09:{15+i*5//60:02d}:{(i*5)%60:02d}+05:30",
                     "open": 100, "high": 101, "low": 99, "close": 100.2, "volume": 100})
    rows[-1].update(last)
    return rows


class MarketIntelligenceTests(unittest.TestCase):
    def test_doji_like_candle_and_context_metrics(self):
        result = analyze_candle_intelligence(candles({"open": 100, "high": 101, "low": 99,
                                                       "close": 100.05, "volume": 200}))
        self.assertIn("DOJI_LIKE", result["labels"])
        self.assertEqual(result["direction"], "BULLISH")
        self.assertEqual(result["relative_volume_vs_prior_mean"], 2.0)

    def test_hammer_shape_is_contextual_label_not_signal(self):
        result = analyze_candle_intelligence(candles({"open": 100.8, "high": 101, "low": 98,
                                                       "close": 100.9, "volume": 150}))
        self.assertIn("HAMMER_SHAPE", result["labels"])
        self.assertIn("not a trade signal", result["warning"])

    def test_zero_range_terminal_bar_falls_back_to_last_meaningful_candle(self):
        rows = candles({"open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 120})
        rows.append({"timestamp": "2026-12-19T11:20:00+05:30", "open": 100.5,
                     "high": 100.5, "low": 100.5, "close": 100.5, "volume": 0})
        result = analyze_candle_intelligence(rows)
        self.assertEqual(result["status"], "descriptive_features")
        self.assertTrue(result["used_previous_nonzero_range_candle"])
        self.assertEqual(result["feature_candle_timestamp"], rows[-2]["timestamp"])

    def test_inside_bar(self):
        rows = candles({"open": 100, "high": 100.8, "low": 99.2, "close": 100.3, "volume": 100})
        rows[-2].update({"open": 100, "high": 101, "low": 99, "close": 100.1})
        result = analyze_candle_intelligence(rows)
        self.assertIn("INSIDE_BAR", result["labels"])

    def test_empty_and_malformed_data_rejected(self):
        self.assertEqual(analyze_candle_intelligence([])["status"], "unavailable")
        self.assertEqual(analyze_candle_intelligence([{"timestamp": "x"}])["status"], "unavailable")

    def test_breadth_marks_previous_session_as_historical_not_current(self):
        rows = [
            {"session_return_pct": 1.0, "latest_candle_at": "2026-12-18T10:00:00+00:00"},
            {"session_return_pct": -0.5, "latest_candle_at": "2026-12-18T10:00:00+00:00"}
        ]
        result = market_breadth(rows, datetime.fromisoformat("2026-12-20T09:00:00+05:30"))
        self.assertEqual(result["status"], "LAST_AVAILABLE_SESSION")
        self.assertEqual(result["as_of_session"], "2026-12-18")
        self.assertEqual(result["advancing"], 1)
        self.assertEqual(result["declining"], 1)

    def test_breadth_is_suppressed_below_seventy_percent_coverage(self):
        rows = [
            {"session_return_pct": 1.0, "latest_candle_at": "2026-12-30T10:00:00+05:30"}
            for _ in range(34)
        ]
        result = market_breadth(rows, datetime.fromisoformat("2026-12-30T12:00:00+05:30"),
                                expected_universe=51)
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["coverage_pct"], 66.7)
        self.assertIn("Insufficient", result["reason"])

    def test_breadth_uses_only_the_latest_common_session_date(self):
        rows = [
            {"session_return_pct": 1.0, "latest_candle_at": "2026-12-29T10:00:00+05:30"}
            for _ in range(20)
        ] + [
            {"session_return_pct": -1.0, "latest_candle_at": "2026-12-30T10:00:00+05:30"}
            for _ in range(36)
        ]
        result = market_breadth(rows, datetime.fromisoformat("2026-12-30T12:00:00+05:30"),
                                expected_universe=51)
        self.assertEqual(result["status"], "CURRENT_SESSION")
        self.assertEqual(result["stocks_with_return_data"], 36)
        self.assertEqual(result["declining"], 36)
        self.assertEqual(result["coverage_pct"], 70.6)

    def test_breadth_rejects_non_finite_returns(self):
        rows = [
            {"session_return_pct": float("nan"), "latest_candle_at": "2026-12-30T10:00:00+05:30"}
            for _ in range(51)
        ]
        result = market_breadth(rows, datetime.fromisoformat("2026-12-30T12:00:00+05:30"),
                                expected_universe=51)
        self.assertEqual(result["status"], "UNAVAILABLE")

    def test_official_constituents_are_merged_with_curated_universe(self):
        official = ([{"symbol": f"OFFICIAL{i}", "sector_index": "NIFTY50", "industry": "test"}
                     for i in range(50)], {"status": "SUCCESS", "constituents": 50})
        config = {"symbols": [{"symbol": "CURATED", "sector_index": "NIFTYIT"},
                              {"symbol": "OFFICIAL0", "sector_index": "NIFTY50"}]}
        with patch("run_intraday_paper.fetch_official_nifty50", return_value=official):
            rows, source = resolve_universe(config)
        symbols = {row["symbol"] for row in rows}
        self.assertEqual(len(rows), 51)
        self.assertIn("CURATED", symbols)
        self.assertEqual(source["status"], "SUCCESS")

    def test_official_constituent_failure_uses_curated_fallback(self):
        config = {"symbols": [{"symbol": "RELIANCE", "sector_index": "NIFTYENERGY"}]}
        with patch("run_intraday_paper.fetch_official_nifty50", side_effect=TimeoutError("timeout")):
            rows, source = resolve_universe(config)
        self.assertEqual([row["symbol"] for row in rows], ["RELIANCE"])
        self.assertEqual(source["status"], "FALLBACK_CURATED_UNIVERSE")

    def test_orderflow_proxy_detects_close_location_weighted_buy_pressure(self):
        rows = []
        for i in range(5):
            rows.append({"timestamp": f"2026-12-19T10:{i*5:02d}:00+05:30",
                         "open": 100, "high": 101, "low": 99,
                         "close": 100.8, "volume": 100})
        result = analyze_orderflow_proxy(rows)
        self.assertEqual(result["status"], "ohlcv_pressure_proxy")
        self.assertEqual(result["bias"], "BUYING_PRESSURE_PROXY")
        self.assertGreater(result["signed_pressure_pct"], 0)
        self.assertIn("not true bid/ask", result["warning"])

    def test_orderflow_proxy_rejects_insufficient_data(self):
        self.assertEqual(analyze_orderflow_proxy([])["status"], "insufficient_ohlcv")

    def test_index_consensus_and_missing_data(self):
        result = summarize_market_regimes({"NIFTY50": {"regime": "BULLISH"},
                                           "SENSEX": {"regime": "BULLISH"},
                                           "NIFTYBANK": {"regime": "BEARISH"}})
        self.assertEqual(result["consensus"], "BULLISH_LEAN")
        self.assertEqual(result["available_indices"], 3)
        self.assertEqual(summarize_market_regimes({})["consensus"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
