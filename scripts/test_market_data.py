"""Tests for market-data parsing and event-study calculations."""
import unittest

from market_data import parse_chart_payload
from event_study import event_reaction


def chart_payload():
    return {
        "chart": {"result": [{
            "timestamp": [1760000000, 1760086400, 1760172800],
            "indicators": {
                "quote": [{"open": [100, 102, 103], "high": [105, 106, 107],
                           "low": [99, 101, 102], "close": [102, 104, 106],
                           "volume": [1000, 1100, 1200]}],
                "adjclose": [{"adjclose": [101, 103, 105]}],
            },
        }], "error": None}
    }


class MarketDataParserTests(unittest.TestCase):
    def test_parses_adjusted_close_and_daily_bars(self):
        bars = parse_chart_payload(chart_payload(), "TEST", "2026-12-16T00:00:00+00:00")
        self.assertEqual(len(bars), 3)
        self.assertEqual(bars[0]["adjusted_close"], 101.0)
        self.assertEqual(bars[0]["close"], 102.0)
        self.assertEqual(bars[0]["symbol"], "TEST")

    def test_rejects_empty_chart(self):
        with self.assertRaises(ValueError):
            parse_chart_payload({"chart": {"result": [], "error": None}}, "TEST", "now")

    def test_rejects_insufficient_history(self):
        payload = chart_payload()
        with self.assertRaises(ValueError):
            parse_chart_payload(payload, "TEST", "now")


class EventStudyTests(unittest.TestCase):
    def test_excess_returns_against_benchmark(self):
        stock = [
            {"trading_date": "2026-01-01", "adjusted_close": 100},
            {"trading_date": "2026-01-02", "adjusted_close": 102},
            {"trading_date": "2026-01-05", "adjusted_close": 105},
            {"trading_date": "2026-01-06", "adjusted_close": 106},
            {"trading_date": "2026-01-07", "adjusted_close": 108},
            {"trading_date": "2026-01-08", "adjusted_close": 110},
        ]
        benchmark = [
            {"trading_date": "2026-01-01", "adjusted_close": 100},
            {"trading_date": "2026-01-02", "adjusted_close": 101},
            {"trading_date": "2026-01-05", "adjusted_close": 102},
            {"trading_date": "2026-01-06", "adjusted_close": 103},
            {"trading_date": "2026-01-07", "adjusted_close": 104},
            {"trading_date": "2026-01-08", "adjusted_close": 105},
        ]
        result = event_reaction(stock, benchmark, "2026-01-02T09:00:00+05:30")
        self.assertEqual(result["event_date"], "2026-01-02")
        self.assertAlmostEqual(result["excess_returns_pct"]["0"], 1.0)
        self.assertAlmostEqual(result["excess_returns_pct"]["1"], (105 / 100 - 1) * 100 - (102 / 100 - 1) * 100)

    def test_after_market_close_uses_next_trading_session(self):
        stock = [
            {"trading_date": "2026-01-01", "adjusted_close": 100},
            {"trading_date": "2026-01-02", "adjusted_close": 101},
            {"trading_date": "2026-01-05", "adjusted_close": 103},
            {"trading_date": "2026-01-06", "adjusted_close": 104},
            {"trading_date": "2026-01-07", "adjusted_close": 105},
            {"trading_date": "2026-01-08", "adjusted_close": 106},
            {"trading_date": "2026-01-09", "adjusted_close": 107},
        ]
        benchmark = [dict(bar) for bar in stock]
        result = event_reaction(stock, benchmark, "2026-01-02T16:00:00+05:30")
        self.assertEqual(result["event_date"], "2026-01-05")

    def test_missing_timestamp_or_history_is_not_guessed(self):
        stock = [{"trading_date": "2026-01-01", "adjusted_close": 100}]
        self.assertIsNone(event_reaction(stock, stock, None))
        self.assertIsNone(event_reaction(stock, stock, "2026-01-01T09:00:00+05:30"))


if __name__ == "__main__":
    unittest.main()
