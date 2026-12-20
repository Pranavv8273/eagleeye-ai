import json
import tempfile
import unittest
from pathlib import Path

from paper_journal import append_scan, build_scan_record


def sample_state():
    return {
        "generated_at": "2026-12-21T04:00:00+00:00",
        "mode": "PAPER_ONLY",
        "source_warning": "Unofficial source",
        "universe_configured": 2,
        "universe_fetched": 1,
        "market_regime": {"regime": "UNAVAILABLE"},
        "results": [
            {"symbol": "AAA", "decision": "WAIT", "reason": "Stale candles",
             "data_status": "unverified_until_validated", "provider": "Yahoo unofficial",
             "candles_received": 5, "latest_candle_at": "2026-12-20T10:00:00+00:00",
             "raw_setups": [{"direction": "LONG", "block_status": "COST_BLOCKED"}]},
            {"symbol": "BBB", "decision": "LONG_CANDIDATE", "direction": "LONG",
             "reason": "Rules passed", "probability": None, "entry_reference": 100,
             "stop_loss": 99, "target_2R": 102, "quantity": 1,
             "planned_risk": 1, "expected_net_target_profit": -8,
             "worst_case_stop_net_loss": 14, "confluence_score": 50,
             "score_type": "rule_confluence_not_probability"}
        ],
        "fetch_errors": {"CCC": "timeout"}
    }


class PaperJournalTests(unittest.TestCase):
    def test_records_wait_and_candidate_with_provenance(self):
        record = build_scan_record(sample_state())
        self.assertEqual(record["instrument_count"], 2)
        self.assertEqual(record["candidate_count"], 1)
        self.assertEqual(record["wait_count"], 1)
        self.assertEqual(record["raw_setup_count"], 1)
        self.assertEqual(record["cost_blocked_setup_count"], 1)
        self.assertEqual(record["instruments"][0]["reason"], "Stale candles")
        self.assertEqual(record["instruments"][0]["raw_setups"][0]["block_status"], "COST_BLOCKED")
        self.assertEqual(record["instruments"][1]["probability"], None)
        self.assertEqual(record["market_date_ist"], "2026-12-21")

    def test_append_is_idempotent_for_same_scan_id(self):
        with tempfile.TemporaryDirectory() as temp:
            state_path = Path(temp) / "state.json"
            journal_path = Path(temp) / "journal" / "2026-12-21.jsonl"
            state_path.write_text(json.dumps(sample_state()))
            first = append_scan(state_path, journal_path)
            second = append_scan(state_path, journal_path)
            self.assertEqual(first["status"], "APPENDED")
            self.assertEqual(second["status"], "DUPLICATE_SKIPPED")
            self.assertEqual(len(journal_path.read_text().splitlines()), 1)

    def test_new_scan_appends_without_overwriting_previous_scan(self):
        with tempfile.TemporaryDirectory() as temp:
            state_path = Path(temp) / "state.json"
            journal_path = Path(temp) / "journal.jsonl"
            state = sample_state()
            state_path.write_text(json.dumps(state))
            append_scan(state_path, journal_path)
            state["generated_at"] = "2026-12-21T04:05:00+00:00"
            state_path.write_text(json.dumps(state))
            append_scan(state_path, journal_path)
            self.assertEqual(len(journal_path.read_text().splitlines()), 2)

    def test_refuses_malformed_existing_journal(self):
        with tempfile.TemporaryDirectory() as temp:
            state_path = Path(temp) / "state.json"
            journal_path = Path(temp) / "journal.jsonl"
            state_path.write_text(json.dumps(sample_state()))
            journal_path.write_text("{bad json}\n")
            with self.assertRaises(ValueError):
                append_scan(state_path, journal_path)


if __name__ == "__main__":
    unittest.main()
