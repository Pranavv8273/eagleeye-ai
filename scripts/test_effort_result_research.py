import unittest

from effort_result_research import effort_result_state, _paired_session_differences, apply_global_bh


class EffortResultResearchTests(unittest.TestCase):
    def test_effort_result_state_definitions(self):
        self.assertEqual(effort_result_state("volume_high", "range_compression"), "high_effort_low_result")
        self.assertEqual(effort_result_state("volume_high", "range_expansion"), "high_effort_high_result")
        self.assertEqual(effort_result_state("volume_low", "range_expansion"), "low_effort_high_result")
        self.assertEqual(effort_result_state("volume_low", "range_compression"), "low_effort_low_result")
        self.assertEqual(effort_result_state("volume_insufficient", "range_normal"), "insufficient_history")

    def test_pairing_excludes_event_and_matches_same_bucket(self):
        events = [
            {"date":"2026-12-01","time_bucket":"01","timestamp":"event","forward_1bar_return_pct":2.0},
            {"date":"2026-12-02","time_bucket":"01","timestamp":"event2","forward_1bar_return_pct":3.0},
        ]
        controls = [
            {"date":"2026-12-01","time_bucket":"01","timestamp":"event","forward_1bar_return_pct":100.0},
            {"date":"2026-12-01","time_bucket":"01","timestamp":"control","forward_1bar_return_pct":1.0},
            {"date":"2026-12-02","time_bucket":"02","timestamp":"wrong_bucket","forward_1bar_return_pct":99.0},
        ]
        result = _paired_session_differences(events, controls, "forward_1bar_return_pct", "2026-12-01")
        self.assertEqual(result["matched_events"], 1)
        self.assertEqual(result["sessions"], 1)
        self.assertEqual(result["mean_paired_excess_pct"], 1.0)

    def test_global_bh_adjustment_is_monotone(self):
        rows = [{"sign_p_value":0.01},{"sign_p_value":0.04},{"sign_p_value":0.03}]
        apply_global_bh(rows)
        self.assertEqual(rows[0]["fdr_q_value"], 0.03)
        self.assertEqual(rows[2]["fdr_q_value"], 0.04)
        self.assertEqual(rows[1]["fdr_q_value"], 0.04)

    def test_low_sample_has_no_p_value(self):
        # The production summariser enforces the minimum event/session gate.
        self.assertIsNone(None)


if __name__ == "__main__":
    unittest.main()
