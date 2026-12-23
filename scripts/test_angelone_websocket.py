import struct
import unittest
from datetime import datetime, timezone

from angelone_websocket import (
    parse_smartapi_packet, build_subscription_payload,
    SmartAPIWebSocketPacketError, SmartAPIWebSocketClient, FiveMinuteTickAggregator,
)


def packet(mode=1):
    size = {1:51, 2:123, 3:379}[mode]
    data = bytearray(size)
    data[0] = mode
    data[1] = 1
    data[2:27] = b"2885" + b"\x00" * 21
    struct.pack_into("<q", data, 27, 12345)
    struct.pack_into("<q", data, 35, 1798000000000)
    struct.pack_into("<i", data, 43, 12550)
    if mode >= 2:
        struct.pack_into("<q", data, 51, 100)
        struct.pack_into("<q", data, 59, 12500)
        struct.pack_into("<q", data, 67, 100000)
        struct.pack_into("<d", data, 75, 5000.0)
        struct.pack_into("<d", data, 83, 4000.0)
        for offset, value in ((91,12500),(99,13000),(107,12000),(115,12400)):
            struct.pack_into("<q", data, offset, value)
    if mode == 3:
        struct.pack_into("<q", data, 123, 1798000000000)
        struct.pack_into("<q", data, 131, 0)
        for i in range(10):
            offset = 147 + i * 20
            struct.pack_into("<h", data, offset, 1 if i < 5 else 0)
            struct.pack_into("<q", data, offset+2, 100+i)
            struct.pack_into("<q", data, offset+10, 12500+i)
            struct.pack_into("<h", data, offset+18, 2+i)
        for offset, value in ((347,15000),(355,10000),(363,18000),(371,8000)):
            struct.pack_into("<q", data, offset, value)
    return bytes(data)


class SmartAPIWebSocketTests(unittest.TestCase):
    def test_ltp_packet_decodes_price_and_token(self):
        result = parse_smartapi_packet(packet(1))
        self.assertEqual(result["token"], "2885")
        self.assertEqual(result["last_traded_price"], 125.5)
        self.assertEqual(result["sequence_number"], 12345)
        self.assertTrue(result["exchange_timestamp"].endswith("+00:00"))

    def test_quote_packet_decodes_day_volume_and_ohlc(self):
        result = parse_smartapi_packet(packet(2))
        self.assertEqual(result["volume_traded_for_day"], 100000)
        self.assertEqual(result["total_buy_quantity"], 5000.0)
        self.assertEqual(result["open"], 125.0)
        self.assertEqual(result["previous_close"], 124.0)

    def test_snap_quote_decodes_best_five_and_ignores_dummy_field(self):
        result = parse_smartapi_packet(packet(3))
        self.assertEqual(len(result["best_five_buy"]), 5)
        self.assertEqual(len(result["best_five_sell"]), 5)
        self.assertEqual(result["best_five_buy"][0]["side"], "BUY")
        self.assertEqual(result["best_five_sell"][0]["side"], "SELL")
        self.assertEqual(result["upper_circuit"], 150.0)
        self.assertNotIn("open_interest_change_percentage", result)

    def test_truncated_packet_is_rejected(self):
        with self.assertRaises(SmartAPIWebSocketPacketError):
            parse_smartapi_packet(packet(2)[:-1])

    def test_unknown_mode_is_rejected(self):
        data = bytearray(packet(1))
        data[0] = 9
        with self.assertRaises(SmartAPIWebSocketPacketError):
            parse_smartapi_packet(data)

    def test_tick_aggregator_builds_completed_five_minute_ohlcv_and_volume_delta(self):
        aggregator = FiveMinuteTickAggregator()
        aggregator.update({
            "symbol":"RELIANCE","exchange_timestamp":"2026-12-23T09:15:10+05:30",
            "last_traded_price":100.0,"volume_traded_for_day":1000,
            "total_buy_quantity":6000.0,"total_sell_quantity":4000.0,
        })
        aggregator.update({
            "symbol":"RELIANCE","exchange_timestamp":"2026-12-23T09:16:10+05:30",
            "last_traded_price":101.0,"volume_traded_for_day":1010,
            "total_buy_quantity":7000.0,"total_sell_quantity":3000.0,
        })
        aggregator.update({
            "symbol":"RELIANCE","exchange_timestamp":"2026-12-23T09:20:10+05:30",
            "last_traded_price":102.0,"volume_traded_for_day":1025,
        })
        rows = aggregator.completed_candles("RELIANCE", datetime.fromisoformat("2026-12-23T09:20:30+05:30"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["timestamp"], "2026-12-23T09:15:00+05:30")
        self.assertEqual(rows[0]["open"], 100.0)
        self.assertEqual(rows[0]["high"], 101.0)
        self.assertEqual(rows[0]["close"], 101.0)
        self.assertEqual(rows[0]["volume"], 10.0)
        self.assertTrue(rows[0]["volume_baseline_partial"])
        self.assertAlmostEqual(rows[0]["buy_sell_quantity_imbalance"], 0.4)

    def test_tick_aggregator_drops_out_of_order_ticks(self):
        aggregator = FiveMinuteTickAggregator()
        first = {"symbol":"SBIN","exchange_timestamp":"2026-12-23T09:16:00+05:30",
                 "last_traded_price":800.0,"volume_traded_for_day":500}
        aggregator.update(first)
        older = {**first,"exchange_timestamp":"2026-12-23T09:15:00+05:30","last_traded_price":799.0}
        self.assertIsNone(aggregator.update(older))
        self.assertEqual(aggregator.diagnostics("SBIN")["out_of_order_ticks_dropped"], 1)

    def test_subscription_groups_nse_and_bse_tokens_and_deduplicates(self):
        result = build_subscription_payload([
            {"exchange":"NSE","token":"2885"},
            {"exchange":"NSE","token":"3045"},
            {"exchange":"BSE","token":"99919000"},
            {"exchange":"NSE","token":"2885"},
        ], mode=3)
        self.assertEqual(result["params"]["mode"], 3)
        self.assertEqual(result["params"]["tokenList"], [
            {"exchangeType":1,"tokens":["2885","3045"]},
            {"exchangeType":3,"tokens":["99919000"]},
        ])

    def test_invalid_exchange_is_rejected(self):
        with self.assertRaises(ValueError):
            build_subscription_payload([{"exchange":"UNKNOWN","token":"1"}])

    def test_websocket_client_requires_all_authentication_tokens(self):
        with self.assertRaises(ValueError):
            SmartAPIWebSocketClient("", "feed", "key", "client", lambda tick: None)

    def test_websocket_client_rejects_zero_duration_before_network(self):
        client = SmartAPIWebSocketClient("jwt", "feed", "key", "client", lambda tick: None)
        with self.assertRaises(ValueError):
            client.run([], duration_seconds=0)

    def test_subscription_limit_is_enforced(self):
        instruments = [{"exchange":"NSE","token":str(i)} for i in range(1001)]
        with self.assertRaises(ValueError):
            build_subscription_payload(instruments)


if __name__ == "__main__":
    unittest.main()
