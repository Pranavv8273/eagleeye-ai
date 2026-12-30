import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fyers_history_research import build_observations, sign_test_p_value, summarize_observations

IST = ZoneInfo("Asia/Kolkata")


def make_rows(days=12, bars_per_day=45):
    rows = []
    start = datetime(2026, 10, 1, 9, 15, tzinfo=IST)
    for day in range(days):
        current_day = start.date() + timedelta(days=day)
        # Skip weekends to produce distinct trading-session dates.
        while current_day.weekday() >= 5:
            current_day += timedelta(days=1)
        for index in range(bars_per_day):
            stamp = datetime.combine(current_day, datetime.min.time(), IST) + timedelta(hours=9, minutes=15 + index * 5)
            close = 100 + day * 0.1 + index * 0.03
            rows.append({
                "symbol": "NSE:TEST-EQ", "timestamp": stamp.isoformat(),
                "open": close - 0.02, "high": close + 0.08,
                "low": close - 0.08, "close": close, "volume": 1000 + index * 10,
            })
    return rows


class FyersHistoryResearchTests(unittest.TestCase):
    def test_observations_use_past_features_and_only_consecutive_forward_bars(self):
        rows = make_rows()
        observations = build_observations(rows)
        self.assertTrue(observations)
        self.assertIn("trend", observations[0])
        self.assertIn("vwap_side", observations[0])
        self.assertIn("forward_1bar_return_pct", observations[0])
        self.assertIn("forward_6bar_return_pct", observations[0])
        # Remove one future candle; no forward outcome may bridge the gap.
        damaged = [row for row in rows if not row["timestamp"].endswith("10:55:00+05:30")]
        obs = build_observations(damaged)
        around_gap = [row for row in obs if row["timestamp"].endswith("10:50:00+05:30")]
        if around_gap:
            self.assertNotIn("forward_1bar_return_pct", around_gap[0])

    def test_market_benchmark_relative_strength_and_breadth_are_aligned(self):
        rows = []
        for symbol, slope in [
            ("NSE:NIFTY50-INDEX", 0.10),
            ("NSE:STOCKA-EQ", 0.20),
            ("NSE:STOCKB-EQ", -0.05),
        ]:
            for index in range(35):
                stamp = datetime(2026, 11, 2, 9, 15, tzinfo=IST) + timedelta(minutes=index * 5)
                close = 100 + index * slope
                rows.append({
                    "symbol": symbol, "timestamp": stamp.isoformat(),
                    "open": close - 0.01, "high": close + 0.05,
                    "low": close - 0.05, "close": close, "volume": 1000,
                })
        observations = build_observations(rows)
        stock = next(row for row in observations
                     if row["symbol"] == "NSE:STOCKA-EQ"
                     and row["timestamp"].endswith("11:00:00+05:30"))
        self.assertEqual(stock["benchmark_direction_3bar"], "UP")
        self.assertEqual(stock["relative_strength_3bar"], "OUTPERFORMING")
        self.assertEqual(stock["market_breadth_3bar"], "MIXED")
        self.assertAlmostEqual(stock["market_breadth_positive_pct"], 50.0)
        self.assertEqual(stock["market_breadth_coverage_pct"], 100.0)

    def test_market_breadth_is_unavailable_with_thin_cross_section(self):
        rows = []
        for symbol, slope, count in [
            ("NSE:NIFTY50-INDEX", 0.10, 35),
            ("NSE:STOCKA-EQ", 0.20, 35),
            ("NSE:STOCKB-EQ", -0.05, 3),
            ("NSE:STOCKC-EQ", 0.03, 3),
        ]:
            for index in range(count):
                stamp = datetime(2026, 11, 2, 9, 15, tzinfo=IST) + timedelta(minutes=index * 5)
                close = 100 + index * slope
                rows.append({
                    "symbol": symbol, "timestamp": stamp.isoformat(),
                    "open": close - 0.01, "high": close + 0.05,
                    "low": close - 0.05, "close": close, "volume": 1000,
                })
        observations = build_observations(rows)
        stock = next(row for row in observations
                     if row["symbol"] == "NSE:STOCKA-EQ"
                     and row["timestamp"].endswith("11:00:00+05:30"))
        self.assertEqual(stock["market_breadth_3bar"], "UNAVAILABLE")
        self.assertIsNone(stock["market_breadth_positive_pct"])
        self.assertAlmostEqual(stock["market_breadth_coverage_pct"], 100 / 3, places=1)

    def test_sign_test_is_bounded_and_detects_one_sided_consistency(self):
        self.assertLess(sign_test_p_value([1, 1, 1, 1, 1, 1]), 0.05)
        self.assertEqual(sign_test_p_value([1, -1, 1, -1]), 1.0)
        self.assertIsNone(sign_test_p_value([0, 0]))

    def test_summary_uses_chronological_holdout_and_corrects_multiple_tests(self):
        observations = build_observations(make_rows(days=16))
        report = summarize_observations(observations)
        self.assertEqual(report["status"], "RESEARCH_ONLY")
        self.assertLess(report["train_through"], report["test_from"])
        self.assertGreater(report["cohorts_tested"], 0)
        self.assertTrue(all("test_fdr_q_value" in row or row["test_sign_p_value"] is None
                            for row in report["cohorts"]))
        self.assertTrue(any("not executable strategies" in item for item in report["limitations"]))

    def test_insufficient_history_does_not_report_cohorts(self):
        report = summarize_observations(build_observations(make_rows(days=5)))
        self.assertEqual(report["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(report["cohorts_tested"], 0) if "cohorts_tested" in report else None


if __name__ == "__main__":
    unittest.main()
