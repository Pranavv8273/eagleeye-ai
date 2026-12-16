"""Unit tests for EagleEye's deterministic news enrichment."""
import unittest

from news_intelligence import enrich, source_verification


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
