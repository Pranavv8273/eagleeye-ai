"""Fail-closed SmartAPI preflight for read-only data collection.

SmartAPI access is not attempted unless the current runner public IPv4 matches
the account's registered static IPv4. No credentials or IP values are logged.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import uuid
from datetime import datetime, time
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
STATUS_FILE = ROOT / "angelone-feed-status.json"
IST = ZoneInfo("Asia/Kolkata")
REQUIRED_CREDENTIALS = (
    "ANGELONE_API_KEY",
    "ANGELONE_CLIENT_CODE",
    "ANGELONE_PIN",
    "ANGELONE_TOTP_SECRET",
)


def market_session(now: datetime | None = None) -> dict:
    current = now or datetime.now(IST)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(IST)
    is_open = current.weekday() < 5 and time(9, 15) <= current.time() < time(15, 30)
    return {"is_open": is_open, "local_time": current.isoformat(),
            "session": "NSE_CASH" if is_open else "CLOSED"}


def assess_preflight(environ: dict, current_public_ip: str | None,
                     now: datetime | None = None) -> dict:
    session = market_session(now)
    base = {
        "generated_at": (now or datetime.now(IST)).astimezone(IST).isoformat(),
        "provider": "Angel One SmartAPI",
        "read_only": True,
        "session": session,
        "registered_static_ip_match": False,
        "credentials_present": False,
    }
    if not session["is_open"]:
        return {**base, "status": "MARKET_CLOSED",
                "reason": "Live feed preflight is only run during NSE cash-market hours."}

    missing = [key for key in REQUIRED_CREDENTIALS if not environ.get(key)]
    if not environ.get("ANGELONE_REGISTERED_STATIC_IP"):
        missing.append("ANGELONE_REGISTERED_STATIC_IP")
    if [key for key in missing if key in REQUIRED_CREDENTIALS]:
        return {**base, "status": "BLOCKED_MISSING_CREDENTIALS",
                "missing_configuration": missing,
                "reason": "Required SmartAPI credentials and/or registered static-IP configuration are not complete."}

    registered = str(environ.get("ANGELONE_REGISTERED_STATIC_IP", "")).strip()
    if not registered:
        return {**base, "credentials_present": True,
                "status": "BLOCKED_STATIC_IP_NOT_CONFIGURED",
                "reason": "SmartAPI registered static IPv4 is not configured; no API request was attempted."}

    try:
        registered_ip = ipaddress.ip_address(registered)
        if registered_ip.version != 4:
            raise ValueError("IPv4 required")
    except ValueError:
        return {**base, "credentials_present": True,
                "status": "BLOCKED_INVALID_REGISTERED_STATIC_IP",
                "reason": "Registered SmartAPI address must be a valid IPv4 address."}

    if not current_public_ip:
        return {**base, "credentials_present": True,
                "status": "BLOCKED_PUBLIC_IP_UNAVAILABLE",
                "reason": "Could not determine the runner's public IPv4; no API request was attempted."}
    try:
        runner_ip = ipaddress.ip_address(str(current_public_ip).strip())
        if runner_ip.version != 4:
            raise ValueError("IPv4 required")
    except ValueError:
        return {**base, "credentials_present": True,
                "status": "BLOCKED_INVALID_RUNNER_PUBLIC_IP",
                "reason": "Runner public address was not a valid IPv4 address."}

    if runner_ip != registered_ip:
        return {**base, "credentials_present": True,
                "status": "BLOCKED_STATIC_IP_MISMATCH",
                "reason": "GitHub runner public IPv4 does not match the registered SmartAPI static IPv4; no API request was attempted."}

    return {**base, "credentials_present": True,
            "registered_static_ip_match": True,
            "status": "READY",
            "reason": "Runner public IPv4 matches the configured registered SmartAPI static IPv4."}


def _network_identity() -> tuple[str, str, str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("1.1.1.1", 80))
        local_ip = sock.getsockname()[0]
    finally:
        sock.close()
    with urlopen("https://api.ipify.org", timeout=10) as response:
        public_ip = response.read(64).decode("ascii").strip()
    mac_int = uuid.getnode()
    mac = ":".join(f"{(mac_int >> shift) & 0xff:02x}" for shift in range(40, -1, -8))
    return local_ip, public_ip, mac


def main() -> int:
    now = datetime.now(IST)
    env = dict(os.environ)
    missing_credentials = [key for key in REQUIRED_CREDENTIALS if not env.get(key)]
    if missing_credentials:
        report = assess_preflight(env, None, now)
        public_ip = None
    elif not env.get("ANGELONE_REGISTERED_STATIC_IP"):
        report = assess_preflight(env, None, now)
        public_ip = None
    elif not market_session(now)["is_open"]:
        report = assess_preflight(env, None, now)
        public_ip = None
    else:
        try:
            local_ip, public_ip, mac = _network_identity()
            report = assess_preflight(env, public_ip, now)
            if report["status"] == "READY":
                with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as handle:
                    handle.write(f"ANGELONE_LOCAL_IP={local_ip}\n")
                    handle.write(f"ANGELONE_PUBLIC_IP={public_ip}\n")
                    handle.write(f"ANGELONE_MAC_ADDRESS={mac}\n")
        except Exception as exc:
            report = assess_preflight(env, None, now)
            report["status"] = "BLOCKED_NETWORK_PREFLIGHT_ERROR"
            report["reason"] = "Runner network identity check failed: " + type(exc).__name__
            public_ip = None

    STATUS_FILE.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write("ready=" + ("true" if report["status"] == "READY" else "false") + "\n")
            handle.write("status=" + report["status"] + "\n")
    print(json.dumps({key: report[key] for key in
                      ("status", "reason", "credentials_present", "registered_static_ip_match", "session")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
