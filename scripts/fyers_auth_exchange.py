"""Exchange a user-completed FYERS daily auth code for a short-lived access token.

The auth code is one-time. This script never logs the code, app secret or access
token. The access token is passed only to the current GitHub Actions job.
"""
from __future__ import annotations

import os


class FyersAuthError(RuntimeError):
    pass


def exchange_auth_code(app_id: str, app_secret: str, redirect_uri: str,
                       auth_code: str, session_factory=None) -> str:
    app_id = str(app_id or "").strip()
    app_secret = str(app_secret or "").strip()
    redirect_uri = str(redirect_uri or "").strip()
    auth_code = str(auth_code or "").strip()
    if not all((app_id, app_secret, redirect_uri, auth_code)):
        raise FyersAuthError("FYERS app credentials, redirect URI and one-time auth code are required")
    if session_factory is None:
        try:
            from fyers_apiv3 import fyersModel
            session_factory = fyersModel.SessionModel
        except Exception as exc:
            raise FyersAuthError("FYERS API SDK is unavailable") from exc
    try:
        session = session_factory(
            client_id=app_id,
            secret_key=app_secret,
            redirect_uri=redirect_uri,
            response_type="code",
            grant_type="authorization_code",
        )
        session.set_token(auth_code)
        response = session.generate_token()
    except Exception as exc:
        raise FyersAuthError("FYERS auth-code exchange failed") from exc
    if not isinstance(response, dict) or response.get("s") != "ok":
        raise FyersAuthError("FYERS rejected the one-time auth code")
    token = response.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise FyersAuthError("FYERS did not return an access token")
    return token.strip()


def main() -> int:
    auth_code = os.environ.get("FYERS_AUTH_CODE", "")
    if auth_code:
        print("::add-mask::" + auth_code)
    token = exchange_auth_code(
        os.environ.get("FYERS_APP_ID", ""),
        os.environ.get("FYERS_APP_SECRET", ""),
        os.environ.get("FYERS_REDIRECT_URI", ""),
        auth_code,
    )
    print("::add-mask::" + token)
    env_file = os.environ.get("GITHUB_ENV")
    if not env_file:
        raise FyersAuthError("This token exchange must run inside a protected workflow environment")
    with open(env_file, "a", encoding="utf-8") as handle:
        handle.write("FYERS_ACCESS_TOKEN=" + token + "\n")
    print("FYERS daily access token generated and masked for this workflow job.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
