import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fyers_readonly import (
    build_fyers_symbols, resolve_fyers_symbols, validate_access_token, normalize_fyers_tick, INDEX_TICKERS,
    FiveMinuteCandleBuilder, FyersFeedError, classify_stream_health,
)

IST = ZoneInfo("Asia/Kolkata")


class FyersReadOnlyTests(unittest.TestCase):
    def test_stream_health_requires_fresh_ticks_and_symbol_coverage(self):
        self.assertEqual(classify_stream_health(False, 0, 0, None, 0)[0], "CONNECTION_FAILED")
        self.assertEqual(classify_stream_health(True, 0, 0, None, 0)[0], "CONNECTED_NO_TICKS")
        self.assertEqual(classify_stream_health(True, 10, 5, 12.0, 0)[0], "HEALTHY")
        self.assertEqual(classify_stream_health(True, 10, 2, 12.0, 0)[0], "PARTIAL_COVERAGE")
        self.assertEqual(classify_stream_health(True, 10, 8, 45.0, 0)[0], "STALE_STREAM")
        self.assertEqual(classify_stream_health(True, 10, 8, 12.0, 1)[0], "PARTIAL_COVERAGE")

    def test_builds_watchlist_with_indices_and_deduplicates(self):
        symbols = build_fyers_symbols(
            ["RELIANCE", "SBIN", "RELIANCE"],
            ["NIFTY50", "NIFTYBANK", "SENSEX"],
        )
        self.assertEqual(symbols, [
            "NSE:RELIANCE-EQ", "NSE:SBIN-EQ",
            "NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX", "BSE:SENSEX-INDEX",
        ])

    def test_standard_plan_100_symbol_limit_is_enforced(self):
        stocks = [f"STOCK{i}" for i in range(101)]
        with self.assertRaisesRegex(ValueError, "quota exceeded"):
            build_fyers_symbols(stocks, [])

    def test_nifty_surveillance_universe_fits_standard_100_symbol_quota(self):
        stocks = [f"STOCK{i}" for i in range(51)]
        indices = ["NIFTY50", "SENSEX", "NIFTYBANK", "NIFTYIT", "NIFTYENERGY",
                   "NIFTYAUTO", "NIFTYPHARMA", "NIFTYMETAL", "NIFTYFMCG", "NIFTYREALTY"]
        symbols = build_fyers_symbols(stocks, indices)
        self.assertEqual(len(symbols), 61)
        self.assertLessEqual(len(symbols), 100)

    def test_symbol_master_resolver_does_not_guess_missing_instruments(self):
        nse = {
            "NSE:RELIANCE-EQ": {},
            "NSE:NIFTY50-INDEX": {},
            "NSE:NIFTYBANK-INDEX": {},
        }
        bse = {"BSE:SENSEX-INDEX": {}}
        resolved, missing = resolve_fyers_symbols(
            ["RELIANCE", "SBIN"],
            ["NIFTY50", "NIFTYBANK", "SENSEX", "NIFTYIT"],
            nse, bse,
        )
        self.assertEqual(resolved, [
            "NSE:RELIANCE-EQ", "NSE:NIFTY50-INDEX",
            "NSE:NIFTYBANK-INDEX", "BSE:SENSEX-INDEX",
        ])
        self.assertEqual(missing, ["NSE:SBIN-EQ", "NSE:NIFTYIT-INDEX"])

    def test_full_51_stock_plus_10_index_universe_resolves_under_standard_quota(self):
        stocks = [f"STOCK{i}" for i in range(51)]
        indices = ["NIFTY50", "SENSEX", "NIFTYBANK", "NIFTYIT", "NIFTYENERGY",
                   "NIFTYAUTO", "NIFTYPHARMA", "NIFTYMETAL", "NIFTYFMCG", "NIFTYREALTY"]
        nse = {f"NSE:{symbol}-EQ": {} for symbol in stocks}
        nse.update({ticker: {} for key, ticker in INDEX_TICKERS.items() if key != "SENSEX"})
        bse = {"BSE:SENSEX-INDEX": {}}
        resolved, missing = resolve_fyers_symbols(stocks, indices, nse, bse)
        self.assertEqual(len(resolved), 61)
        self.assertEqual(missing, [])

    def test_symbol_master_must_contain_nifty_benchmark(self):
        with self.assertRaisesRegex(Exception, "NIFTY50 benchmark"):
            resolve_fyers_symbols(["RELIANCE"], ["NIFTY50"], {"NSE:RELIANCE-EQ": {}}, {})

    def test_unknown_index_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsupported FYERS index"):
            build_fyers_symbols([], ["UNKNOWN_INDEX"])

    def test_invalid_stock_symbol_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Invalid NSE equity"):
            build_fyers_symbols(["BAD SYMBOL"], [])

    def test_token_format_is_validated_without_exposing_it(self):
        self.assertEqual(validate_access_token("APP-100", "secret-token"), "APP-100:secret-token")
        with self.assertRaises(FyersFeedError):
            validate_access_token("APP-100", "")

    def test_control_messages_are_ignored(self):
        self.assertIsNone(normalize_fyers_tick({"type": "cn"}))
        self.assertIsNone(normalize_fyers_tick({"type": "sub"}))

    def test_equity_tick_is_normalized_using_exchange_feed_time(self):
        epoch = int(datetime(2026, 12, 24, 9, 15, tzinfo=IST).timestamp())
        tick = normalize_fyers_tick({
            "type": "sf", "symbol": "NSE:SBIN-EQ", "ltp": 800.5,
            "exch_feed_time": epoch, "last_traded_time": epoch - 5,
            "vol_traded_today": 1000, "bid_price": 800.4, "ask_price": 800.6,
        })
        self.assertEqual(tick["symbol"], "NSE:SBIN-EQ")
        self.assertEqual(tick["last_traded_price"], 800.5)
        self.assertEqual(tick["volume_traded_today"], 1000)
        self.assertIn("09:15", tick["timestamp"])

    def test_index_tick_without_volume_is_supported(self):
        epoch = int(datetime(2026, 12, 24, 9, 15, tzinfo=IST).timestamp())
        tick = normalize_fyers_tick({
            "type": "if", "symbol": "NSE:NIFTY50-INDEX",
            "ltp": 25000, "exch_feed_time": epoch,
        })
        self.assertEqual(tick["symbol"], "NSE:NIFTY50-INDEX")
        self.assertEqual(tick["volume_traded_today"], 0)

    def test_depth_and_unknown_messages_are_not_mistaken_for_ticks(self):
        self.assertIsNone(normalize_fyers_tick({"type": "dp", "symbol": "NSE:SBIN-EQ"}))
        self.assertIsNone(normalize_fyers_tick({"type": "unknown"}))

    def test_invalid_tick_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_fyers_tick({"type": "sf", "symbol": "NSE:SBIN-EQ", "ltp": 0, "exch_feed_time": 1})

    def test_candle_builder_aggregates_ohlcv_and_cumulative_volume(self):
        builder = FiveMinuteCandleBuilder()
        first = {"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:15:10+05:30",
                 "last_traded_price":100,"volume_traded_today":1000}
        second = {"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:16:10+05:30",
                  "last_traded_price":102,"volume_traded_today":1010}
        third = {"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:20:10+05:30",
                 "last_traded_price":101,"volume_traded_today":1015}
        self.assertEqual(builder.update(first), [])
        self.assertEqual(builder.update(second), [])
        closed = builder.update(third)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["timestamp"], "2026-12-24T09:15:00+05:30")
        self.assertEqual(closed[0]["open"], 100)
        self.assertEqual(closed[0]["high"], 102)
        self.assertEqual(closed[0]["low"], 100)
        self.assertEqual(closed[0]["close"], 102)
        self.assertEqual(closed[0]["volume"], 1010)
        self.assertFalse(closed[0]["volume_baseline_partial"])

    def test_late_start_marks_first_volume_baseline_partial(self):
        builder = FiveMinuteCandleBuilder()
        builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:25:10+05:30",
                        "last_traded_price":100,"volume_traded_today":5000})
        closed = builder.finalize_due(datetime.fromisoformat("2026-12-24T09:30:00+05:30"))
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["volume"], 0)
        self.assertTrue(closed[0]["volume_baseline_partial"])

    def test_out_of_order_tick_is_dropped(self):
        builder = FiveMinuteCandleBuilder()
        builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:16:00+05:30",
                        "last_traded_price":100,"volume_traded_today":1000})
        builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:15:00+05:30",
                        "last_traded_price":99,"volume_traded_today":999})
        self.assertEqual(builder.diagnostics("NSE:SBIN-EQ")["out_of_order_ticks_dropped"], 1)

    def test_finalize_due_does_not_close_current_incomplete_bar(self):
        builder = FiveMinuteCandleBuilder()
        builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:15:10+05:30",
                        "last_traded_price":100,"volume_traded_today":1000})
        self.assertEqual(builder.finalize_due(datetime.fromisoformat("2026-12-24T09:19:59+05:30")), [])
        self.assertEqual(len(builder.candles("NSE:SBIN-EQ")), 0)
        self.assertEqual(len(builder.finalize_due(datetime.fromisoformat("2026-12-24T09:20:00+05:30"))), 1)

    def test_counter_reset_does_not_create_negative_volume(self):
        builder = FiveMinuteCandleBuilder()
        builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:15:10+05:30",
                        "last_traded_price":100,"volume_traded_today":1000})
        builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T09:16:10+05:30",
                        "last_traded_price":100,"volume_traded_today":900})
        closed = builder.finalize_due(datetime.fromisoformat("2026-12-24T09:20:00+05:30"))
        self.assertEqual(closed[0]["volume"], 1000)
        self.assertTrue(closed[0]["volume_counter_reset"])
        self.assertEqual(builder.diagnostics("NSE:SBIN-EQ")["volume_counter_resets"], 1)

    def test_market_close_excludes_ticks_at_or_after_1530(self):
        builder = FiveMinuteCandleBuilder()
        rows = builder.update({"symbol":"NSE:SBIN-EQ","timestamp":"2026-12-24T15:30:00+05:30",
                               "last_traded_price":100,"volume_traded_today":1000})
        self.assertEqual(rows, [])
        self.assertEqual(builder.active, {})


if __name__ == "__main__":
    unittest.main()
