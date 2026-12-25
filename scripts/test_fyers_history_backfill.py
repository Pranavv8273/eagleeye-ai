import gzip
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fyers_history_backfill import run_backfill

IST = ZoneInfo("Asia/Kolkata")


class FakeHistoryClient:
    def __init__(self, rows=None, fail=False):
        self.rows = rows or []
        self.fail = fail
        self.calls = []

    def fetch(self, symbol, start, end, retrieved_at):
        self.calls.append((symbol, start, end))
        if self.fail:
            raise RuntimeError("simulated provider failure")
        return [{**row, "symbol": symbol} for row in self.rows]


class FyersHistoryBackfillTests(unittest.TestCase):
    def test_backfill_writes_compressed_ndjson_and_sanitized_coverage(self):
        candle = {
            "timestamp": "2026-12-24T09:15:00+05:30",
            "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1000,
            "symbol": "NSE:SBIN-EQ", "provider": "FYERS History API (read-only)",
        }
        fake = FakeHistoryClient([candle])
        with tempfile.TemporaryDirectory() as directory:
            data_path = Path(directory) / "history.json.gz"
            status_path = Path(directory) / "status.json"
            with patch("fyers_history_backfill.resolve_universe",
                       return_value=([{"symbol": f"STOCK{i}"} for i in range(5)], {"status": "SUCCESS"})), \
                 patch("fyers_history_backfill.fetch_symbol_master", return_value={}), \
                 patch("fyers_history_backfill.resolve_fyers_symbols",
                       return_value=([f"NSE:STOCK{i}-EQ" for i in range(5)], [])):
                report = run_backfill(30, "APP", "TOKEN", date(2026, 12, 25),
                                      data_path, status_path, fake)
            self.assertEqual(report["status"], "SUCCESS")
            self.assertEqual(report["total_completed_candles"], 5)
            with gzip.open(data_path, "rt", encoding="utf-8") as stream:
                stored = [json.loads(line) for line in stream]
            self.assertEqual(stored[0]["symbol"], "NSE:STOCK0-EQ")
            saved_status = json.loads(status_path.read_text())
            self.assertNotIn("TOKEN", json.dumps(saved_status))
            self.assertEqual(saved_status["symbols_with_data"], 5)

    def test_backfill_fails_closed_when_no_symbol_returns_candles(self):
        fake = FakeHistoryClient(fail=True)
        with tempfile.TemporaryDirectory() as directory:
            data_path = Path(directory) / "history.json.gz"
            status_path = Path(directory) / "status.json"
            with patch("fyers_history_backfill.resolve_universe",
                       return_value=([{"symbol": f"STOCK{i}"} for i in range(5)], {"status": "SUCCESS"})), \
                 patch("fyers_history_backfill.fetch_symbol_master", return_value={}), \
                 patch("fyers_history_backfill.resolve_fyers_symbols",
                       return_value=([f"NSE:STOCK{i}-EQ" for i in range(5)], [])):
                report = run_backfill(30, "APP", "TOKEN", date(2026, 12, 25),
                                      data_path, status_path, fake)
            self.assertEqual(report["status"], "FAILED")
            self.assertEqual(report["symbols_with_data"], 0)
            self.assertEqual(len(report["errors_by_symbol"]), 5)


if __name__ == "__main__":
    unittest.main()
