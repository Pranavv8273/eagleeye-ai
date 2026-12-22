import struct
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from angelone_live_feed import (
    parse_binary_tick, build_subscription_request, FiveMinuteCandleBuilder,
    SmartAPIStreamError, MODE_LTP, MODE_QUOTE, MODE_SNAP_QUOTE,
)

IST = ZoneInfo("Asia/Kolkata")


def packet(mode=MODE_QUOTE, timestamp_ms=1796202900000, ltp=12345):
    base = bytearray(379 if mode == MODE_SNAP_QUOTE else 123 if mode == MODE_QUOTE else 51)
    struct.pack_into("<BB", base, 0, mode, 1)
    base[2:27] = b"3045\0" + bytes(20)
    struct.pack_into("<qqq", base, 27, 123456, timestamp_ms, ltp)
    if mode >= MODE_QUOTE:
        struct.pack_into("<qqqddqqqq", base, 51,
                         10, 12200, 100000, 5000.0, 4000.0,
                         12000, 13000, 11000, 11800)
    if mode == MODE_SNAP_QUOTE:
        struct.pack_into("<qqd", base, 123, timestamp_ms, 1000, 0.0)
        offset = 147
        for i in range(10):
            struct.pack_into("<hqqh", base, offset, 1 if i < 5 else 0,
                             100 + i, 12300 + i, 2 + i)
            offset += 20
        struct.pack_into("<qqqq", base, 347, 15000, 9000, 16000, 8000)
    return bytes(base)


class AngelOneLiveFeedTests(unittest.TestCase):
    def test_parse_ltp_packet(self):
        tick = parse_binary_tick(packet(MODE_LTP))
        self.assertEqual(tick["token"], "3045")
        self.assertEqual(tick["last_traded_price"], 123.45)
        self.assertEqual(tick["sequence_number"], 123456)
        self.assertNotIn("volume_traded_for_day", tick)

    def test_parse_quote_packet(self):
        tick = parse_binary_tick(packet(MODE_QUOTE))
        self.assertEqual(tick["volume_traded_for_day"], 100000)
        self.assertEqual(tick["total_buy_quantity"], 5000.0)
        self.assertEqual(tick["day_open"], 120.0)
        self.assertEqual(tick["previous_close"], 118.0)

    def test_parse_snap_quote_depth(self):
        tick = parse_binary_tick(packet(MODE_SNAP_QUOTE))
        self.assertEqual(len(tick["best_five"]["buy"]), 5)
        self.assertEqual(len(tick["best_five"]["sell"]), 5)
        self.assertEqual(tick["upper_circuit"], 150.0)
        self.assertEqual(tick["low_52_week"], 80.0)

    def test_rejects_short_and_unknown_packets(self):
        with self.assertRaises(SmartAPIStreamError):
            parse_binary_tick(b"too short")
        bad = bytearray(packet())
        bad[0] = 9
        with self.assertRaises(SmartAPIStreamError):
            parse_binary_tick(bad)

    def test_subscription_request_deduplicates_and_validates_quota(self):
        request = build_subscription_request([
            {"exchangeType": 1, "tokens": ["3045", "2885", "3045"]},
            {"exchangeType": 3, "tokens": ["5001"]},
        ])
        self.assertEqual(request["params"]["mode"], MODE_QUOTE)
        self.assertEqual(request["params"]["tokenList"][0]["tokens"], ["3045", "2885"])
        with self.assertRaises(ValueError):
            build_subscription_request([{"exchangeType": 1, "tokens": ["ABC"]}])
        with self.assertRaises(ValueError):
            build_subscription_request([{"exchangeType": 1, "tokens": [str(i) for i in range(1001)]}])

    def test_candle_builder_uses_exchange_time_and_cumulative_volume_delta(self):
        builder = FiveMinuteCandleBuilder()
        def tick(h, m, price, volume):
            stamp = datetime(2026, 12, 22, h, m, tzinfo=IST)
            return {"exchange_type": 1, "token": "3045",
                    "exchange_timestamp_ms": int(stamp.timestamp() * 1000),
                    "last_traded_price": price, "volume_traded_for_day": volume}
        self.assertEqual(builder.update(tick(9, 15, 100, 5000)), [])
        self.assertEqual(builder.update(tick(9, 17, 101, 5010)), [])
        completed = builder.update(tick(9, 20, 102, 5025))
        self.assertEqual(len(completed), 1)
        candle = completed[0]
        self.assertEqual(candle["open"], 100)
        self.assertEqual(candle["high"], 101)
        self.assertEqual(candle["low"], 100)
        self.assertEqual(candle["close"], 101)
        self.assertEqual(candle["volume"], 10)
        self.assertEqual(candle["bar_status"], "COMPLETED_ON_NEXT_TICK")

    def test_candle_builder_rejects_ltp_without_volume(self):
        builder = FiveMinuteCandleBuilder()
        tick = parse_binary_tick(packet(MODE_LTP))
        with self.assertRaises(ValueError):
            builder.update(tick)

    def test_flush_discards_unfinished_bar(self):
        builder = FiveMinuteCandleBuilder()
        stamp = datetime(2026, 12, 22, 9, 15, tzinfo=IST)
        builder.update({"exchange_type": 1, "token": "3045",
                        "exchange_timestamp_ms": int(stamp.timestamp()*1000),
                        "last_traded_price": 100, "volume_traded_for_day": 10})
        builder.flush()
        self.assertEqual(builder._active, {})


if __name__ == "__main__":
    unittest.main()
