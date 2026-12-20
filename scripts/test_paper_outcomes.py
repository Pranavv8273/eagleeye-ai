import json
import tempfile
import unittest
from pathlib import Path

from paper_outcomes import (
    build_outcome_events, calculate_horizon_outcome, first_barrier,
    run_outcome_measurement,
)


def candidate(direction="LONG"):
    return {
        "symbol": "AAA",
        "decision": direction + "_CANDIDATE",
        "direction": direction,
        "latest_candle_at": "2026-12-21T04:00:00+00:00",
        "provider": "Yahoo unofficial",
        "entry_reference": 100.0,
        "stop_loss": 99.0 if direction == "LONG" else 101.0,
        "target_2R": 102.0 if direction == "LONG" else 98.0,
        "confluence_score": 55,
        "score_type": "rule_confluence_not_probability",
    }


def bars(*rows):
    output = []
    for minute, open_, high, low, close in rows:
        output.append({
            "timestamp": f"2026-12-21T04:{minute:02d}:00+00:00",
            "open": open_, "high": high, "low": low, "close": close, "volume": 100,
        })
    return output


class PaperOutcomeTests(unittest.TestCase):
    def test_long_horizon_measures_directional_return_and_excursions(self):
        item = candidate("LONG")
        result = calculate_horizon_outcome(item, bars(
            (5, 100, 101, 99.5, 100.5),
            (10, 100.5, 101.5, 100, 101),
        ), 2)
        self.assertAlmostEqual(result["directional_return_pct"], 1.0)
        self.assertAlmostEqual(result["max_favourable_excursion_pct"], 1.5)
        self.assertAlmostEqual(result["max_adverse_excursion_pct"], 0.5)
        self.assertEqual(result["first_barrier"]["event"], "NOT_REACHED")

    def test_short_horizon_return_uses_inverse_direction(self):
        item = candidate("SHORT")
        result = calculate_horizon_outcome(item, bars(
            (5, 100, 100.5, 99.5, 99),
        ), 1)
        self.assertAlmostEqual(result["directional_return_pct"], 1.0)
        self.assertAlmostEqual(result["max_favourable_excursion_pct"], 0.5)
        self.assertAlmostEqual(result["max_adverse_excursion_pct"], 0.5)

    def test_stop_wins_when_stop_and_target_touch_same_bar(self):
        item = candidate("LONG")
        result = calculate_horizon_outcome(item, bars(
            (5, 100, 102.5, 98.5, 101),
        ), 1)
        self.assertEqual(result["first_barrier"]["event"], "STOP")
        self.assertTrue(result["first_barrier"]["ambiguous_same_bar"])

    def test_target_barrier_detected_for_short(self):
        barrier = first_barrier([{"timestamp": "t", "open": 99.5, "high": 100.5, "low": 97.5}],
                                "SHORT", 101, 98)
        self.assertEqual(barrier["event"], "TARGET")

    def test_uses_next_bar_open_as_forward_execution_reference(self):
        item = candidate("LONG")
        result = calculate_horizon_outcome(item, bars(
            (5, 101, 102, 100.5, 101.5),
        ), 1)
        self.assertEqual(result["signal_close_reference"], 100.0)
        self.assertEqual(result["reference_entry"], 101.0)
        self.assertAlmostEqual(result["directional_return_pct"], 0.49505, places=4)

    def test_excursions_are_normalized_to_next_bar_open_reference(self):
        item = candidate("LONG")
        result = calculate_horizon_outcome(item, bars(
            (5, 101, 102, 100.5, 101.5),
        ), 1)
        self.assertAlmostEqual(result["max_favourable_excursion_pct"], 100 / 101, places=4)
        self.assertAlmostEqual(result["max_adverse_excursion_pct"], 0.5 / 101 * 100, places=4)

    def test_missing_forward_interval_is_not_treated_as_consecutive_bars(self):
        item = candidate("LONG")
        result = calculate_horizon_outcome(item, bars(
            (5, 100, 101, 99.5, 100.5),
            (15, 100.5, 101.5, 100, 101),
        ), 2)
        self.assertIsNone(result)

    def test_open_gap_through_stop_is_recorded_separately(self):
        barrier = first_barrier([{"timestamp": "t", "open": 98.5, "high": 100,
                                  "low": 98, "close": 99}],
                                "LONG", 99, 102)
        self.assertEqual(barrier["event"], "STOP_GAP")

    def test_no_outcome_without_enough_forward_bars(self):
        self.assertIsNone(calculate_horizon_outcome(candidate(), bars(
            (5, 100, 101, 99.5, 100.5),
        ), 2))

    def test_outcome_generation_is_idempotent(self):
        record = {"scan_id": "2026-12-21T04:00:00+00:00",
                  "market_date_ist": "2026-12-21",
                  "instruments": [candidate("LONG")]}
        candles = {"AAA": bars(
            (5, 100, 101, 99.5, 100.5),
            (10, 100.5, 101.5, 100, 101),
            (15, 101, 102.5, 100.5, 102),
            (20, 102, 103, 101, 102.5),
            (25, 102.5, 103, 101, 102),
            (30, 102, 103, 101, 102.5),
        )}
        events = build_outcome_events([record], candles, set())
        self.assertEqual(len(events), 4)
        keys = {row["outcome_id"] for row in events}
        self.assertEqual(build_outcome_events([record], candles, keys), [])

    def test_cost_blocked_raw_setup_is_measured_without_becoming_candidate(self):
        raw = candidate("LONG")
        raw["block_status"] = "COST_BLOCKED"
        record = {"scan_id": "2026-12-21T04:00:00+00:00",
                  "market_date_ist": "2026-12-21",
                  "instruments": [{
                      "symbol": "AAA", "decision": "WAIT",
                      "latest_candle_at": raw["latest_candle_at"],
                      "provider": "Yahoo unofficial",
                      "raw_setups": [raw],
                  }]}
        candles = {"AAA": bars(
            (5, 100, 101, 99.5, 100.5),
            (10, 100.5, 101.5, 100, 101),
        )}
        events = build_outcome_events([record], candles, set())
        self.assertEqual(len(events), 2)
        self.assertTrue(all(row["decision"] == "COST_BLOCKED" for row in events))
        self.assertTrue(all(row["outcome_basis"].startswith("next 5-minute bar open") for row in events))

    def test_repeated_scans_of_same_candle_do_not_duplicate_signal_outcomes(self):
        first = {"scan_id": "2026-12-21T04:00:00+00:00",
                 "market_date_ist": "2026-12-21", "instruments": [candidate("LONG")]}
        second = {"scan_id": "2026-12-21T04:01:00+00:00",
                  "market_date_ist": "2026-12-21", "instruments": [candidate("LONG")]}
        candles = {"AAA": bars(
            (5, 100, 101, 99.5, 100.5),
            (10, 100.5, 101.5, 100, 101),
            (15, 101, 102.5, 100.5, 102),
            (20, 102, 103, 101, 102.5),
            (25, 102.5, 103, 101, 102),
            (30, 102, 103, 101, 102.5),
        )}
        events = build_outcome_events([first, second], candles, set())
        self.assertEqual(len(events), 4)

    def test_persisted_outcomes_append_once(self):
        record = {"scan_id": "2026-12-21T04:00:00+00:00",
                  "market_date_ist": "2026-12-21",
                  "instruments": [candidate("LONG")]}
        candle_data = {"AAA": bars(
            (5, 100, 101, 99.5, 100.5),
            (10, 100.5, 101.5, 100, 101),
            (15, 101, 102.5, 100.5, 102),
            (20, 102, 103, 101, 102.5),
            (25, 102.5, 103, 101, 102),
            (30, 102, 103, 101, 102.5),
        )}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            journal = root / "journal.jsonl"
            candles_file = root / "candles.json"
            outcomes = root / "outcomes.jsonl"
            journal.write_text(json.dumps(record) + "\n")
            candles_file.write_text(json.dumps(candle_data))
            first = run_outcome_measurement(journal, candles_file, outcomes)
            second = run_outcome_measurement(journal, candles_file, outcomes)
            self.assertEqual(first["new_outcomes"], 4)
            self.assertEqual(second["new_outcomes"], 0)
            self.assertEqual(len(outcomes.read_text().splitlines()), 4)


if __name__ == "__main__":
    unittest.main()
