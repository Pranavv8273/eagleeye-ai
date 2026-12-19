import unittest

from collect_news import select_items_for_storage


class NewsStorageSelectionTests(unittest.TestCase):
    def test_selects_newest_items_with_official_source_tie_break(self):
        items = [
            {"canonical_url":"https://example.com/old","published_at":"2026-12-18T12:00:00+00:00","provider":"RSS:publisher"},
            {"canonical_url":"https://example.com/agg","published_at":"2026-12-19T12:00:00+00:00","provider":"RSS:aggregator"},
            {"canonical_url":"https://example.com/official","published_at":"2026-12-19T12:00:00+00:00","provider":"RSS:official"},
            {"canonical_url":"https://example.com/unknown","published_at":None,"provider":"RSS:publisher"},
            {"canonical_url":"https://example.com/official","published_at":"2026-12-19T13:00:00+00:00","provider":"RSS:publisher"},
        ]
        selected, unique_count = select_items_for_storage(items, limit=3)
        self.assertEqual(unique_count, 4)
        self.assertEqual(
            [item["canonical_url"] for item in selected],
            ["https://example.com/official","https://example.com/agg","https://example.com/old"],
        )

    def test_zero_limit_returns_no_items_but_counts_unique(self):
        selected, unique_count = select_items_for_storage([
            {"canonical_url":"https://example.com/a","published_at":"2026-12-19T12:00:00+00:00"}
        ], limit=0)
        self.assertEqual(selected, [])
        self.assertEqual(unique_count, 1)


if __name__ == "__main__":
    unittest.main()
