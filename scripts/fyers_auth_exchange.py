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
    try:
        token = exchange_auth_code(
            os.environ.get("FYERS_APP_ID", ""),
            os.environ.get("FYERS_APP_SECRET", ""),
            os.environ.get("FYERS_REDIRECT_URI", ""),
            auth_code,
        )
    except FyersAuthError as exc:
        import json
        from datetime import datetime
        from pathlib import Path
        from zoneinfo import ZoneInfo
        report = {
            "generated_at": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(),
            "provider": "FYERS Data Socket",
            "read_only": True,
            "status": "AUTHENTICATION_FAILED",
            "reason": str(exc),
        }
        Path(__file__).resolve().parents[1].joinpath("fyers-feed-status.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        raise
    print("::add-mask::" + token)
    os.environ["FYERS_ACCESS_TOKEN"] = token
    print("FYERS daily access token generated and masked in process memory.")
    from fyers_feed_health import main as feed_health_main
    feed_status = feed_health_main()
    # Optional history backfill runs in this same process so the daily access
    # token never needs to be persisted between GitHub Actions steps.
    if os.environ.get("FYERS_HISTORY_DAYS", "0") != "0":
        from fyers_history_backfill import main as history_backfill_main
        history_status = history_backfill_main()
        return history_status or feed_status
    return feed_status


if __name__ == "__main__":
    raise SystemExit(main())
