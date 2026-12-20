import unittest
from datetime import datetime, timedelta

from market_state_transition_research import (
    classify_market_state, build_transition_observations,
    _paired_holdout, apply_global_bh,
)


class MarketStateTransitionTests(unittest.TestCase):
    def make_bars(self, n=45):
        start = datetime.fromisoformat("2026-12-01T09:15:00+05:30")
        rows = []
        for i in range(n):
            price = 100 + i * (0.18 if i < 30 else -0.35)
            rows.append({"timestamp": (start + timedelta(minutes=5*i)).isoformat(),
                         "open": price - 0.04, "high": price + 0.12,
                         "low": price - 0.12, "close": price, "volume": 100})
        return rows

    def test_state_requires_twenty_prior_bars(self):
        rows = self.make_bars()
        parsed = [{"open":x["open"],"high":x["high"],"low":x["low"],"close":x["close"],"volume":x["volume"]} for x in rows]
        self.assertIsNone(classify_market_state(parsed, 19))
        self.assertIsNotNone(classify_market_state(parsed, 20))

    def test_transition_is_detected_at_close_and_future_uses_next_open(self):
        rows = self.make_bars()
        obs = build_transition_observations(rows, "TEST")
        events = [x for x in obs if x["is_transition"]]
        self.assertTrue(events)
        event = events[0]
        self.assertTrue(event["transition_components"])\n        self.assertIn("trend_flip", event["transition_components"])
        event_index = next(i for i, row in enumerate(rows) if row["timestamp"] == event["timestamp"])
        self.assertEqual(event["timestamp"], rows[event_index]["timestamp"])
        self.assertIn("forward_1bar_return_pct", event)
        # Alter bars strictly after the event: the event's state labels must not change.
        altered = [dict(row) for row in rows]
        for row in altered[event_index + 1:]:
            row["close"] += 25
            row["high"] += 25
            row["low"] += 25
            row["open"] += 25
        from market_state_transition_research import _valid_candles
        original_bars = _valid_candles(rows)[datetime.fromisoformat(event["timestamp"]).date()][:]
        altered_bars = _valid_candles(altered)[datetime.fromisoformat(event["timestamp"]).date()][:]
        self.assertEqual(
            classify_market_state(original_bars, event_index),
            classify_market_state(altered_bars, event_index),
        )

    def test_controls_must_match_destination_state_and_time(self):
        event = {"date":"2026-12-01","time_bucket":"02","current_state":"trend_up","timestamp":"event","forward_1bar_return_pct":2.0}
        controls = [
            {"date":"2026-12-01","time_bucket":"02","current_state":"trend_up","timestamp":"control","forward_1bar_return_pct":1.0},
            {"date":"2026-12-01","time_bucket":"02","current_state":"trend_down","timestamp":"wrong-state","forward_1bar_return_pct":100.0},
        ]
        result = _paired_holdout([event], controls, "forward_1bar_return_pct", "2026-12-01")
        self.assertEqual(result["matched_events"], 1)
        self.assertEqual(result["paired_excess_mean_pct"], 1.0)
        self.assertIsNone(result["sign_p_value"])

    def test_global_bh_adjustment(self):
        rows = [{"sign_p_value":0.01},{"sign_p_value":0.04},{"sign_p_value":0.03}]
        apply_global_bh(rows)
        self.assertEqual(rows[0]["fdr_q_value"], 0.03)
        self.assertEqual(rows[2]["fdr_q_value"], 0.04)
        self.assertEqual(rows[1]["fdr_q_value"], 0.04)

    def test_transition_cohorts_are_component_level_not_sparse_full_states(self):
        rows = [
            {"date":"2026-12-01","is_transition":True,"transition_components":["trend_flip","vol_expansion"],
             "current_state":"trend_up|above_vwap","forward_1bar_return_pct":0.2},
            {"date":"2026-12-02","is_transition":False,"current_state":"trend_up|above_vwap",
             "forward_1bar_return_pct":0.1},
        ]
        from market_state_transition_research import summarize_symbol
        result = summarize_symbol(rows * 10, "TEST")
        self.assertTrue(all(x["transition"] in {"trend_flip","vol_expansion"} for x in result))


if __name__ == "__main__":
    unittest.main()
