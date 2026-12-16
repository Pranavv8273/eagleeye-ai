"""Unit tests for EagleEye's deterministic news enrichment."""
import unittest

from news_intelligence import enrich, parse_nifty500_industries, parse_nse_equity_master, source_verification


class NSEMasterTests(unittest.TestCase):
    def test_eq_series_master_matching(self):
        rows = ["SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER"]
        rows += [f"TEST{i},Test Listed Company Number {i} Limited,EQ,INE000A{i:05d}" for i in range(100)]
        rows += ["ABCNEW,ABC New Industries Limited,EQ,INE000A01000",
                 "ABCNEWBE,ABC New Industries Limited,BE,INE000A01001"]
        master = parse_nse_equity_master("\n".join(rows))
        self.assertIn("ABCNEW", master)
        self.assertNotIn("ABCNEWBE", master)
        item = enrich({"headline": "ABC New Industries Limited announces quarterly results"}, master)
        self.assertIn("ABCNEW", item["symbols"])

    def test_nifty500_industry_map(self):
        rows = ["Company Name,Industry,Symbol,Series,ISIN Code"]
        rows += [f"Test Company {i},Test Industry {i},TST{i},EQ,INE000A{i:05d}" for i in range(100)]
        rows += ["Example Industries Limited,Industrial Manufacturing,EXAMPLE,EQ,INE000A99999",
                 "Placeholder,Dummy Industry,DUMMYHEG,EQ,DUM545A01024"]
        industries = parse_nifty500_industries("\n".join(rows))
        self.assertEqual(industries["EXAMPLE"], "Industrial Manufacturing")
        self.assertNotIn("DUMMYHEG", industries)

    def test_rejects_bad_or_too_small_master(self):
        with self.assertRaises(ValueError):
            parse_nse_equity_master("ticker,name,series\nABC,ABC Limited,EQ")
        with self.assertRaises(ValueError):
            parse_nse_equity_master("SYMBOL,NAME OF COMPANY,SERIES\nABC,ABC Limited,EQ")


class MacroSectorExposureTests(unittest.TestCase):
    def test_crude_oil_headline_adds_labelled_potential_exposures(self):
        item = enrich({"headline": "Brent crude oil prices rise sharply"})
        self.assertIn("Potential exposure: Aviation", item["sectors"])
        self.assertIn("Potential exposure: Oil & Gas", item["sectors"])

    def test_unrelated_headline_does_not_invent_sector_exposure(self):
        item = enrich({"headline": "Company announces board meeting"})
        self.assertFalse(any(x.startswith("Potential exposure:") for x in item["sectors"]))


class SourceVerificationTests(unittest.TestCase):
    def test_official_rbi_article_is_primary(self):
        item = {"source_url": "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx"}
        self.assertEqual(source_verification(item), "primary_source")

    def test_official_exchange_subdomain_is_primary(self):
        item = {"source_url": "https://nsearchives.nseindia.com/content/RSS/item.xml"}
        self.assertEqual(source_verification(item), "primary_source")

    def test_feed_name_does_not_override_external_article_domain(self):
        item = {
            "source_name": "NSE",
            "provider": "RSS:official",
            "source_url": "https://example.com/market-news",
        }
        self.assertEqual(enrich(item)["verification_status"], "secondary_only")

    def test_missing_or_invalid_url_is_unverified(self):
        self.assertEqual(source_verification({}), "unverified")
        self.assertEqual(source_verification({"source_url": "not a url"}), "unverified")


if __name__ == "__main__":
    unittest.main()
