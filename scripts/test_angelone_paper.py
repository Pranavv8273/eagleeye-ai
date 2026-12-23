import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from angelone_paper import build_paper_state

IST = ZoneInfo("Asia/Kolkata")


class AngelOnePaperTests(unittest.TestCase):
    def test_missing_benchmark_fails_closed_to_wait(self):
        config = {"indices":["NIFTY50"],"symbols":[{"symbol":"RELIANCE","sector_index":"NIFTY50"}]}
        snapshot = {"generated_at":"2026-12-23T10:30:00+05:30","symbols":{
            "RELIANCE":{"candles":[],"diagnostics":{}}
        }}
        state = build_paper_state(snapshot, config)
        self.assertEqual(state["market_regime"]["regime"], "UNAVAILABLE")
        self.assertEqual(state["results"][0]["decision"], "WAIT")
        self.assertEqual(state["ranked_candidates"], [])
        self.assertIsNone(state["results"][0]["probability"])

    def test_authenticated_provider_is_explicit_and_no_order_automation(self):
        config = {"indices":["NIFTY50"],"symbols":[{"symbol":"RELIANCE","sector_index":"NIFTY50"}]}
        snapshot = {"generated_at":"2026-12-23T10:30:00+05:30","symbols":{
            "NIFTY50":{"candles":[],"diagnostics":{}},
            "RELIANCE":{"candles":[],"diagnostics":{}}
        }}
        state = build_paper_state(snapshot, config)
        self.assertIn("Angel One SmartAPI", state["provider"])
        self.assertFalse(state["risk_controls_enforced"])
        self.assertIn("No order endpoint", state["automation_warning"])


if __name__ == "__main__":
    unittest.main()
