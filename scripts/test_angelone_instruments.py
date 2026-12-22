import unittest
from angelone_instruments import (
    resolve_nse_equity_token, build_nse_subscription_groups, InstrumentMasterError,
)


class AngelOneInstrumentTests(unittest.TestCase):
    def setUp(self):
        self.master = [
            {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE",
             "exch_seg": "NSE", "instrumenttype": ""},
            {"token": "111", "symbol": "RELIANCE-FUT", "name": "RELIANCE",
             "exch_seg": "NFO", "instrumenttype": "FUT"},
            {"token": "3045", "symbol": "SBIN-EQ", "name": "SBIN",
             "exch_seg": "NSE", "instrumenttype": ""},
            {"token": "999", "symbol": "SBIN-EQ", "name": "SBIN",
             "exch_seg": "BSE", "instrumenttype": ""},
        ]

    def test_resolves_exact_nse_cash_equity(self):
        item = resolve_nse_equity_token("RELIANCE", self.master)
        self.assertEqual(item["symboltoken"], "2885")
        self.assertEqual(item["exchangeType"], 1)

    def test_rejects_unknown_symbol(self):
        with self.assertRaises(InstrumentMasterError):
            resolve_nse_equity_token("UNKNOWN", self.master)

    def test_never_selects_futures_or_bse_duplicate(self):
        item = resolve_nse_equity_token("SBIN", self.master)
        self.assertEqual(item["symboltoken"], "3045")

    def test_builds_deduplicated_subscription_and_reports_misses(self):
        groups, missing = build_nse_subscription_groups(
            ["RELIANCE", "SBIN", "RELIANCE", "UNKNOWN"], self.master)
        self.assertEqual(groups, [{"exchangeType": 1, "tokens": ["2885", "3045"]}])
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["symbol"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
