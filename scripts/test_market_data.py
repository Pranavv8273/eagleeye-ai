"""Tests for Yahoo daily-bar parsing and benchmark-relative event alignment."""
import unittest
from datetime import datetime, timedelta, timezone

from market_data import FALLBACK_COMPANY_SYMBOLS, collection_symbols, parse_chart_payload, bars_requiring_upsert
from event_study import event_reaction


def chart_payload(count=25):
    base = datetime(2025, 10, 9, tzinfo=timezone.utc)
    timestamps = [int((base + timedelta(days=i)).timestamp()) for i in range(count)]
    values = list(range(100, 100 + count))
    return {
        "chart": {"result": [{
            "timestamp": timestamps,
            "indicators": {
                "quote": [{
                    "open": values,
                    "high": [v + 2 for v in values],
                    "low": [v - 1 for v in values],
                    "close": [v + 1 for v in values],
                    "volume": [1000 + i for i in range(count)],
                }],
                "adjclose": [{"adjclose": [v + 0.5 for v in values]}],
            },
        }], "error": None}
    }


def bars(start="2025-10-09", closes=None):
    from datetime import date, timedelta
    closes = closes or [100, 102, 103, 105, 106, 108, 109]
    first = date.fromisoformat(start)
    return [
        {"trading_date": (first + timedelta(days=i)).isoformat(),
         "close": value, "adjusted_close": value}
        for i, value in enumerate(closes)
    ]


class MarketDataParsingTests(unittest.TestCase):
    def test_parses_daily_bars_and_adjusted_close(self):
        result = parse_chart_payload(chart_payload(), "TEST", "2025-11-01T00:00:00+00:00")
        self.assertEqual(len(result), 25)
        self.assertEqual(result[0]["trading_date"], "2025-10-09")
        self.assertEqual(result[0]["close"], 101.0)
        self.assertEqual(result[0]["adjusted_close"], 100.5)
        self.assertEqual(result[0]["volume"], 1000)

    def test_rejects_insufficient_history(self):
        with self.assertRaisesRegex(ValueError, "Insufficient daily history"):
            parse_chart_payload(chart_payload(3), "TEST", "2025-11-01T00:00:00+00:00")


    def test_fallback_universe_has_valid_nse_symbols_and_benchmark(self):
        self.assertEqual(len(FALLBACK_COMPANY_SYMBOLS), 30)
        self.assertEqual(len(set(FALLBACK_COMPANY_SYMBOLS)), 30)
        self.assertTrue(all(__import__("re").fullmatch(r"[A-Z0-9&.-]{1,30}", s) for s in FALLBACK_COMPANY_SYMBOLS))

    def test_rejects_empty_chart(self):
        with self.assertRaisesRegex(ValueError, "No chart data"):
            parse_chart_payload({"chart": {"result": [], "error": None}}, "TEST", "now")


    def test_only_new_or_corrected_price_rows_are_upserted(self):
        base = {"symbol":"SBIN","trading_date":"2026-12-18","open":100.0,"high":102.0,
                "low":99.0,"close":101.0,"adjusted_close":100.5,"volume":1000}
        existing = {("SBIN","2026-12-18"):dict(base)}
        unchanged = dict(base, retrieved_at="later")
        corrected = dict(base, close=101.5)
        new_bar = dict(base, trading_date="2026-12-19")
        pending = bars_requiring_upsert([unchanged, corrected, new_bar], existing)
        self.assertEqual(len(pending), 2)
        self.assertEqual([row["trading_date"] for row in pending],
                         ["2026-12-18","2026-12-19"])


class EventStudyTests(unittest.TestCase):
    def test_intraday_news_uses_same_session_and_nifty_excess_return(self):
        stock = bars(closes=[100, 110, 112, 115, 116, 118, 120])
        nifty = bars(closes=[200, 204, 206, 208, 210, 212, 214])
        result = event_reaction(stock, nifty, "2025-10-10T09:00:00+00:00")
        self.assertEqual(result["event_date"], "2025-10-10")
        self.assertEqual(result["baseline_date"], "2025-10-09")
        self.assertAlmostEqual(result["excess_returns_pct"]["0"], 8.0, places=4)

    def test_after_close_news_moves_to_next_session(self):
        stock = bars(closes=[100, 105, 110, 115, 120, 125, 130])
        nifty = bars(closes=[200, 202, 204, 206, 208, 210, 212])
        result = event_reaction(stock, nifty, "2025-10-10T10:01:00+00:00")
        self.assertEqual(result["event_date"], "2025-10-11")
        self.assertEqual(result["baseline_date"], "2025-10-10")

    def test_rejects_timezone_naive_event_timestamp(self):
        self.assertIsNone(event_reaction(bars(), bars(), "2025-10-10T12:00:00"))

    def test_requires_matching_benchmark_session(self):
        stock = bars()
        nifty = bars()
        nifty = [row for row in nifty if row["trading_date"] != "2025-10-10"]
        self.assertIsNone(event_reaction(stock, nifty, "2025-10-10T09:00:00+00:00"))


if __name__ == "__main__":
    unittest.main()
