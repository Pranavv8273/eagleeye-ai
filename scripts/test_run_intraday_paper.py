import unittest
from datetime import datetime, timezone

from run_intraday_paper import capital_affordability, extract_raw_setup, timestamp_integrity


class CapitalAffordabilityTests(unittest.TestCase):
    def test_one_whole_share_fits_under_capital(self):
        result = capital_affordability(965, capital=1000)
        self.assertEqual(result["max_quantity_by_capital"], 1)
        self.assertTrue(result["capital_affordable_whole_share"])

    def test_share_above_capital_is_not_affordable(self):
        result = capital_affordability(1200, capital=1000)
        self.assertEqual(result["max_quantity_by_capital"], 0)
        self.assertFalse(result["capital_affordable_whole_share"])
        self.assertIn("exceeds", result["capital_note"])

    def test_invalid_price_fails_closed(self):
        result = capital_affordability(float("nan"), capital=1000)
        self.assertIsNone(result["latest_price"])
        self.assertFalse(result["capital_affordable_whole_share"])
        self.assertIn("unavailable", result["capital_note"])


class TimestampIntegrityTests(unittest.TestCase):
    def test_regular_five_minute_sequence_passes(self):
        rows = [
            {"timestamp":"2026-12-22T09:15:00+00:00"},
            {"timestamp":"2026-12-22T09:20:00+00:00"},
            {"timestamp":"2026-12-22T09:25:00+00:00"},
        ]
        result = timestamp_integrity(rows, datetime(2026, 12, 22, 9, 31, tzinfo=timezone.utc))
        self.assertTrue(result["strict_five_minute_continuity"])
        self.assertEqual(result["five_minute_intervals"], 2)
        self.assertEqual(result["non_five_minute_intervals"], 0)
        self.assertEqual(result["latest_bar_close_at"], "2026-12-22T09:30:00+00:00")
        self.assertEqual(result["latest_candle_age_seconds_at_scan"], 60.0)

    def test_gap_and_duplicate_are_reported_without_being_hidden(self):
        rows = [
            {"timestamp":"2026-12-22T09:15:00+00:00"},
            {"timestamp":"2026-12-22T09:20:00+00:00"},
            {"timestamp":"2026-12-22T09:20:00+00:00"},
            {"timestamp":"2026-12-22T09:30:00+00:00"},
        ]
        result = timestamp_integrity(rows)
        self.assertFalse(result["strict_five_minute_continuity"])
        self.assertEqual(result["duplicate_intervals"], 1)
        self.assertEqual(result["non_five_minute_intervals"], 2)
        self.assertEqual(result["largest_gap_minutes"], 10.0)


class RawSetupExtractionTests(unittest.TestCase):
    def test_cost_blocked_setup_is_kept_for_research(self):
        result = {
            "decision": "WAIT",
            "setup_block_status": "COST_BLOCKED",
            "raw_setup": {"direction": "SHORT", "entry_reference": 100.0,
                          "stop_loss": 101.0, "target_2R": 98.0},
        }
        setup = extract_raw_setup(result, "SHORT")
        self.assertEqual(setup["direction"], "SHORT")
        self.assertEqual(setup["block_status"], "COST_BLOCKED")
        self.assertEqual(setup["target_2R"], 98.0)

    def test_executable_candidate_is_normalised_as_raw_setup(self):
        result = {"decision": "LONG_CANDIDATE", "entry_reference": 100.0,
                  "stop_loss": 99.0, "target_2R": 102.0, "quantity": 1,
                  "planned_risk": 1.0, "metrics": {"relative_volume": 2.0}}
        setup = extract_raw_setup(result, "LONG")
        self.assertEqual(setup["block_status"], "EXECUTION_GATE_PASSED")
        self.assertEqual(setup["direction"], "LONG")
        self.assertEqual(setup["entry_reference"], 100.0)

    def test_filter_wait_is_not_mislabelled_as_a_raw_setup(self):
        self.assertIsNone(extract_raw_setup(
            {"decision": "WAIT", "reason": "Filters not satisfied"}, "LONG"
        ))


if __name__ == "__main__":
    unittest.main()
