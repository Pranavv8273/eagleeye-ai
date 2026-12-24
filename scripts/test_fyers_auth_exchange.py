import unittest

from fyers_auth_exchange import exchange_auth_code, FyersAuthError


class FakeSession:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.auth_code = None

    def set_token(self, value):
        self.auth_code = value

    def generate_token(self):
        return {"s": "ok", "access_token": "fake-token", "refresh_token": "must-not-be-used"}


class FailedSession(FakeSession):
    def generate_token(self):
        return {"s": "error", "message": "bad auth code"}


class FyersAuthExchangeTests(unittest.TestCase):
    def test_exchanges_user_auth_code_without_using_refresh_token(self):
        captured = {}
        def factory(**kwargs):
            captured.update(kwargs)
            session = FakeSession(**kwargs)
            captured["session"] = session
            return session
        token = exchange_auth_code("APP-100", "app-secret", "https://example.test/callback",
                                   "one-time-code", session_factory=factory)
        self.assertEqual(token, "fake-token")
        self.assertEqual(captured["session"].auth_code, "one-time-code")
        self.assertEqual(captured["grant_type"], "authorization_code")

    def test_missing_fields_fail_closed(self):
        with self.assertRaises(FyersAuthError):
            exchange_auth_code("APP-100", "", "https://example.test/callback",
                               "one-time-code", session_factory=FakeSession)

    def test_rejected_auth_code_fails_without_returning_response(self):
        with self.assertRaises(FyersAuthError):
            exchange_auth_code("APP-100", "app-secret", "https://example.test/callback",
                               "bad-code", session_factory=FailedSession)


if __name__ == "__main__":
    unittest.main()
