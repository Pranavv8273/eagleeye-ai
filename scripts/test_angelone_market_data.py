import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from angelone_market_data import resolve_instrument, completed_session_candles

IST = ZoneInfo("Asia/Kolkata")


class AngelOneMarketDataTests(unittest.TestCase):
    def test_resolves_equity_token_from_scrip_master(self):
        master = [{"exch_seg":"NSE","instrumenttype":"EQ","symbol":"RELIANCE-EQ","token":"2885"}]
        result = resolve_instrument(master, "RELIANCE")
        self.assertEqual(result["token"], "2885")
        self.assertEqual(result["exchange"], "NSE")

    def test_resolves_index_using_symbol_or_name_alias(self):
        master = [{"exch_seg":"NSE","instrumenttype":"AMXIDX","symbol":"Nifty 50","name":"Nifty 50","token":"99926000"}]
        result = resolve_instrument(master, "NIFTY50")
        self.assertEqual(result["token"], "99926000")

    def test_missing_token_returns_none(self):
        self.assertIsNone(resolve_instrument([], "RELIANCE"))

    def test_removes_unfinished_candle_and_checks_continuity(self):
        now = datetime.fromisoformat("2026-12-23T10:01:00+05:30")
        rows = [
            {"timestamp":"2026-12-23T09:15:00+05:30","open":100,"high":101,"low":99,"close":100.5,"volume":10},
            {"timestamp":"2026-12-23T09:20:00+05:30","open":100.5,"high":101,"low":100,"close":100.8,"volume":12},
            {"timestamp":"2026-12-23T10:00:00+05:30","open":100.8,"high":101,"low":100.5,"close":100.9,"volume":5},
        ]
        candles, diag = completed_session_candles(rows, now)
        self.assertEqual(len(candles), 2)
        self.assertTrue(diag["strict_five_minute_continuity"])
        self.assertEqual(diag["latest_bar_close_at"], "2026-12-23T09:25:00+05:30")

    def test_interior_gap_is_not_hidden(self):
        now = datetime.fromisoformat("2026-12-23T10:01:00+05:30")
        rows = [
            {"timestamp":"2026-12-23T09:15:00+05:30","open":100,"high":101,"low":99,"close":100.5,"volume":10},
            {"timestamp":"2026-12-23T09:25:00+05:30","open":100.5,"high":101,"low":100,"close":100.8,"volume":12},
        ]
        candles, diag = completed_session_candles(rows, now)
        self.assertEqual(diag["interior_gap_count"], 1)
        self.assertFalse(diag["strict_five_minute_continuity"])

    def test_bad_ohlcv_is_rejected(self):
        now = datetime.fromisoformat("2026-12-23T10:01:00+05:30")
        rows = [{"timestamp":"2026-12-23T09:15:00+05:30","open":100,"high":90,"low":99,"close":100.5,"volume":10}]
        candles, diag = completed_session_candles(rows, now)
        self.assertEqual(candles, [])
        self.assertEqual(diag["invalid_or_duplicate_rows"], 1)


if __name__ == "__main__":
    unittest.main()
