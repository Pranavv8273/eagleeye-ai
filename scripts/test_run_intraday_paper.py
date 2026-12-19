import unittest

from run_intraday_paper import capital_affordability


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


if __name__ == "__main__":
    unittest.main()
