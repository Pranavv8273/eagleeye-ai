import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from angelone_feed_preflight import assess_preflight, market_session

IST = ZoneInfo("Asia/Kolkata")
BASE = {
    "ANGELONE_API_KEY": "dummy",
    "ANGELONE_CLIENT_CODE": "dummy",
    "ANGELONE_PIN": "dummy",
    "ANGELONE_TOTP_SECRET": "dummy",
    "ANGELONE_REGISTERED_STATIC_IP": "203.0.113.10",
}


class AngelOnePreflightTests(unittest.TestCase):
    def test_missing_credentials_block_before_network(self):
        result = assess_preflight({}, None, datetime(2026, 12, 24, 10, 0, tzinfo=IST))
        self.assertEqual(result["status"], "BLOCKED_MISSING_CREDENTIALS")
        self.assertFalse(result["credentials_present"])
        self.assertIn("ANGELONE_REGISTERED_STATIC_IP", result["missing_configuration"])

    def test_missing_registered_static_ip_blocks(self):
        env = {key: value for key, value in BASE.items() if key != "ANGELONE_REGISTERED_STATIC_IP"}
        result = assess_preflight(env, "203.0.113.10", datetime(2026, 12, 24, 10, 0, tzinfo=IST))
        self.assertEqual(result["status"], "BLOCKED_STATIC_IP_NOT_CONFIGURED")

    def test_runner_ip_mismatch_blocks_without_api_access(self):
        result = assess_preflight(BASE, "198.51.100.22", datetime(2026, 12, 24, 10, 0, tzinfo=IST))
        self.assertEqual(result["status"], "BLOCKED_STATIC_IP_MISMATCH")
        self.assertFalse(result["registered_static_ip_match"])

    def test_matching_registered_ipv4_allows_read_only_preflight(self):
        result = assess_preflight(BASE, "203.0.113.10", datetime(2026, 12, 24, 10, 0, tzinfo=IST))
        self.assertEqual(result["status"], "READY")
        self.assertTrue(result["registered_static_ip_match"])

    def test_invalid_or_ipv6_registered_address_is_rejected(self):
        for value in ("not-an-ip", "2001:db8::1"):
            env = {**BASE, "ANGELONE_REGISTERED_STATIC_IP": value}
            result = assess_preflight(env, "203.0.113.10", datetime(2026, 12, 24, 10, 0, tzinfo=IST))
            self.assertEqual(result["status"], "BLOCKED_INVALID_REGISTERED_STATIC_IP")

    def test_market_closed_does_not_attempt_feed(self):
        result = assess_preflight(BASE, "203.0.113.10", datetime(2026, 12, 24, 16, 0, tzinfo=IST))
        self.assertEqual(result["status"], "MARKET_CLOSED")

    def test_market_session_uses_india_cash_market_window(self):
        self.assertTrue(market_session(datetime(2026, 12, 24, 9, 20, tzinfo=IST))["is_open"])
        self.assertFalse(market_session(datetime(2026, 12, 24, 15, 30, tzinfo=IST))["is_open"])


if __name__ == "__main__":
    unittest.main()
