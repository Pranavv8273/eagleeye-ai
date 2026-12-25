import unittest
from datetime import date, datetime, timezone
from urllib.parse import urlparse, parse_qs
from zoneinfo import ZoneInfo

from fyers_history import (
    FyersHistoryClient, FyersHistoryError, split_date_range,
    normalize_history_candles, history_quality, MIN_REQUEST_INTERVAL_SECONDS,
)

IST = ZoneInfo("Asia/Kolkata")


class FakeResponse:
    def __init__(self, payload):
        import json
        self.body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _limit):
        return self.body


class FyersHistoryTests(unittest.TestCase):
    def test_date_range_splits_at_provider_limit(self):
        chunks = split_date_range(date(2026, 1, 1), date(2026, 7, 1))
        self.assertTrue(all((end - start).days < 100 for start, end in chunks))
        self.assertEqual(chunks[0][0], date(2026, 1, 1))
        self.assertEqual(chunks[-1][1], date(2026, 7, 1))
        self.assertEqual(chunks[0][1].toordinal() + 1, chunks[1][0].toordinal())

    def test_invalid_date_range_is_rejected(self):
        with self.assertRaises(ValueError):
            split_date_range(date(2026, 2, 1), date(2026, 1, 1))

    def test_normalizer_validates_ohlcv_and_drops_incomplete_terminal_bar(self):
        t1 = int(datetime(2026, 12, 24, 9, 15, tzinfo=IST).timestamp())
        t2 = int(datetime(2026, 12, 24, 9, 20, tzinfo=IST).timestamp())
        payload = {"s": "ok", "candles": [
            [t1, 100, 102, 99, 101, 1000],
            [t2, 101, 103, 100, 102, 1200],
            [t1 + 600, 100, 99, 101, 100, 5],  # invalid high/low
        ]}
        retrieved = datetime(2026, 12, 24, 9, 24, tzinfo=IST)
        rows = normalize_history_candles(payload, "NSE:SBIN-EQ", retrieved)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["open"], 100)
        self.assertEqual(rows[0]["volume"], 1000)
        self.assertEqual(rows[0]["provider"], "FYERS History API (read-only)")

    def test_normalizer_rejects_provider_error(self):
        with self.assertRaises(FyersHistoryError):
            normalize_history_candles({"s": "error", "code": -50}, "NSE:SBIN-EQ",
                                      datetime.now(timezone.utc))

    def test_quality_reports_gaps_and_duplicates_without_filling_them(self):
        rows = [
            {"timestamp": "2026-12-24T09:15:00+05:30"},
            {"timestamp": "2026-12-24T09:15:00+05:30"},
            {"timestamp": "2026-12-24T09:25:00+05:30"},
        ]
        report = history_quality(rows)
        self.assertEqual(report["duplicate_timestamps"], 1)
        self.assertEqual(report["interior_gaps"], 1)
        self.assertFalse(report["strict_continuity"])
        self.assertEqual(len(rows), 3)

    def test_client_chunks_requests_and_sends_read_only_auth_header(self):
        t1 = int(datetime(2026, 12, 24, 9, 15, tzinfo=IST).timestamp())
        captured = []
        clock = {"now": 0.0}
        def opener(request, timeout=0):
            captured.append((request, timeout))
            return FakeResponse({"s": "ok", "candles": [[t1, 100, 101, 99, 100, 50]]})
        def sleep(seconds):
            clock["now"] += seconds
        def monotonic():
            value = clock["now"]
            clock["now"] += 0.01
            return value
        client = FyersHistoryClient("APP-1", "TOKEN", opener, sleep, monotonic)
        rows = client.fetch("NSE:SBIN-EQ", date(2026, 12, 24), date(2026, 12, 24),
                            datetime(2026, 12, 24, 9, 30, tzinfo=IST))
        self.assertEqual(len(rows), 1)
        request, timeout = captured[0]
        self.assertEqual(request.get_header("Authorization"), "APP-1:TOKEN")
        self.assertEqual(timeout, 25)
        params = parse_qs(urlparse(request.full_url).query)
        self.assertEqual(params["resolution"], ["5"])
        self.assertEqual(params["symbol"], ["NSE:SBIN-EQ"])
        self.assertEqual(params["range_from"], ["2026-12-24"])

    def test_client_rejects_unvalidated_symbol_and_missing_credentials(self):
        with self.assertRaises(ValueError):
            FyersHistoryClient("APP", "TOKEN").fetch("SBIN", date(2026, 1, 1), date(2026, 1, 2))
        with self.assertRaises(FyersHistoryError):
            FyersHistoryClient("", "TOKEN")

    def test_request_pacing_applies_between_chunks(self):
        t1 = int(datetime(2026, 12, 24, 9, 15, tzinfo=IST).timestamp())
        clock = {"now": 0.0, "slept": 0.0, "calls": 0}
        def opener(request, timeout=0):
            clock["calls"] += 1
            return FakeResponse({"s": "ok", "candles": [[t1, 100, 101, 99, 100, 50]]})
        def sleep(seconds):
            clock["slept"] += seconds
            clock["now"] += seconds
        def monotonic():
            value = clock["now"]
            clock["now"] += 0.01
            return value
        client = FyersHistoryClient("APP", "TOKEN", opener, sleep, monotonic)
        client.fetch("NSE:SBIN-EQ", date(2026, 1, 1), date(2026, 5, 1),
                     datetime(2026, 12, 24, 9, 30, tzinfo=IST))
        self.assertEqual(clock["calls"], 2)
        self.assertGreaterEqual(clock["slept"], MIN_REQUEST_INTERVAL_SECONDS - 0.02)


if __name__ == "__main__":
    unittest.main()
