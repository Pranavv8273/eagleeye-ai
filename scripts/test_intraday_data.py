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
