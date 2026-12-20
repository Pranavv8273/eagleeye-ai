import unittest
from datetime import datetime, timezone
from market_state_transition_research import _valid_candles
from angelone_smartapi import totp, AngelOneReadOnlyClient, SmartAPIError


class AngelOneAdapterTests(unittest.TestCase):
    def test_totp_matches_rfc6238_sha1_vector(self):
        # RFC 6238 test secret for SHA-1, 8 digits; validate core HOTP calculation.
        import base64
        secret = base64.b32encode(b"12345678901234567890").decode()
        self.assertEqual(totp(secret, timestamp=59, digits=8), "94287082")

    def test_missing_credentials_fail_closed(self):
        with self.assertRaises(SmartAPIError):
            AngelOneReadOnlyClient(environ={})

    def test_candle_parser_normalizes_response(self):
        env = {
            "ANGELONE_API_KEY":"test", "ANGELONE_CLIENT_CODE":"test",
            "ANGELONE_PIN":"test", "ANGELONE_TOTP_SECRET":"JBSWY3DPEHPK3PXP",
            "ANGELONE_LOCAL_IP":"127.0.0.1", "ANGELONE_PUBLIC_IP":"192.0.2.1",
            "ANGELONE_MAC_ADDRESS":"00:00:00:00:00:00",
        }
        client = AngelOneReadOnlyClient(environ=env)
        client.jwt = "test-jwt"
        client._post = lambda *args, **kwargs: [["2026-12-01T09:15:00+05:30",100,101,99,100.5,1000]]
        from datetime import datetime
        rows = client.historical_candles("3045",
            datetime(2026,12,1,9,15,tzinfo=timezone.utc),
            datetime(2026,12,1,10,15,tzinfo=timezone.utc))
        self.assertEqual(rows[0]["close"],100.5)
        self.assertEqual(rows[0]["provider"],"Angel One SmartAPI historical")

    def test_no_order_method_exists(self):
        client = object.__new__(AngelOneReadOnlyClient)
        self.assertFalse(hasattr(client, "place_order"))


if __name__ == "__main__":
    unittest.main()
