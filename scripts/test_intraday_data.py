"""Tests for the unofficial intraday data adapter."""
import unittest
from datetime import datetime, timezone
from intraday_data import parse_intraday_payload


class IntradayDataTests(unittest.TestCase):
    def payload(self):
        ts = int(datetime(2026, 12, 19, 5, 0, tzinfo=timezone.utc).timestamp())
        return {"chart": {"result": [{
            "timestamp": [ts, ts + 300],
            "indicators": {"quote": [{
                "open": [100, 101], "high": [102, 103], "low": [99, 100],
                "close": [101, 102], "volume": [1000, 1200]
            }]}
        }], "error": None}}

    def test_parses_5m_candles_and_labels_unofficial_provider(self):
        rows = parse_intraday_payload(self.payload(), "TEST", "2026-12-19T05:10:00+00:00")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["close"], 101)
        self.assertEqual(rows[1]["volume"], 1200)
        self.assertIn("unofficial", rows[0]["provider"])
        self.assertFalse(rows[0]["partial_terminal_candle_dropped"])

    def test_drops_only_fresh_incomplete_terminal_candle(self):
        data = self.payload()
        ts = data["chart"]["result"][0]["timestamp"][-1]
        data["chart"]["result"][0]["timestamp"].append(ts + 255)
        quote = data["chart"]["result"][0]["indicators"]["quote"][0]
        for key, value in {"open":102,"high":104,"low":101,"close":103,"volume":500}.items():
            quote[key].append(value)
        retrieved = datetime.fromtimestamp(ts + 256, timezone.utc).isoformat()
        rows = parse_intraday_payload(data, "TEST", retrieved)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[-1]["partial_terminal_candle_dropped"])
        self.assertEqual(rows[-1]["timestamp"], datetime.fromtimestamp(ts + 300, timezone.utc).isoformat())

    def test_keeps_interior_gap_for_downstream_rejection(self):
        data = self.payload()
        data["chart"]["result"][0]["timestamp"][-1] += 600
        retrieved = datetime.fromtimestamp(data["chart"]["result"][0]["timestamp"][-1] + 120, timezone.utc).isoformat()
        rows = parse_intraday_payload(data, "TEST", retrieved)
        self.assertEqual(len(rows), 2)
        self.assertFalse(rows[-1]["partial_terminal_candle_dropped"])

    def test_rejects_empty_payload(self):
        with self.assertRaisesRegex(ValueError, "No intraday"):
            parse_intraday_payload({"chart": {"result": []}}, "TEST", "now")

    def test_discards_malformed_candle(self):
        data = self.payload()
        data["chart"]["result"][0]["indicators"]["quote"][0]["high"][0] = 90
        rows = parse_intraday_payload(data, "TEST", "now")
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
