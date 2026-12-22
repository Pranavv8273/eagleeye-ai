"""Read-only resolver for Angel One's daily public instrument master."""
from __future__ import annotations

import json
from urllib.request import Request, urlopen

MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"


class InstrumentMasterError(RuntimeError):
    pass


def fetch_instrument_master(opener=urlopen) -> list[dict]:
    request = Request(MASTER_URL, headers={
        "User-Agent": "Mozilla/5.0 EagleEye personal market research",
        "Accept": "application/json",
    })
    try:
        with opener(request, timeout=30) as response:
            payload = response.read(100_000_000).decode("utf-8")
        rows = json.loads(payload)
    except Exception as exc:
        raise InstrumentMasterError("Instrument master download/parse failed: " + type(exc).__name__) from exc
    if not isinstance(rows, list) or not rows:
        raise InstrumentMasterError("Instrument master returned no instrument rows")
    return [row for row in rows if isinstance(row, dict)]


def resolve_nse_equity_token(symbol: str, instruments: list[dict]) -> dict:
    """Resolve an exact NSE cash-equity symbol; never fuzzy-match a derivative."""
    requested = str(symbol).strip().upper()
    if not requested or not requested.replace("&", "").replace("-", "").isalnum():
        raise ValueError("Invalid NSE symbol")
    expected = requested if requested.endswith("-EQ") else requested + "-EQ"
    matches = []
    for row in instruments:
        exchange = str(row.get("exch_seg", "")).strip().upper()
        trading_symbol = str(row.get("symbol", row.get("tradingsymbol", ""))).strip().upper()
        token = str(row.get("token", row.get("symboltoken", ""))).strip()
        if exchange not in {"NSE", "NSE_CM", "NSE_CM"}:
            continue
        if trading_symbol != expected or not token.isdigit():
            continue
        # The instrument master uses an empty instrumenttype for NSE cash EQ rows.
        instrument_type = str(row.get("instrumenttype", "")).strip().upper()
        if instrument_type not in {"", "EQ"}:
            continue
        matches.append({
            "symbol": requested, "tradingsymbol": trading_symbol,
            "symboltoken": token, "exchange": "NSE", "exchangeType": 1,
            "source": "Angel One OpenAPI Scrip Master",
        })
    unique = {item["symboltoken"]: item for item in matches}
    if len(unique) != 1:
        if not unique:
            raise InstrumentMasterError(f"No exact NSE cash-equity token found for {requested}")
        raise InstrumentMasterError(f"Ambiguous NSE cash-equity token for {requested}")
    return next(iter(unique.values()))


def build_nse_subscription_groups(symbols: list[str], instruments: list[dict]) -> tuple[list[dict], list[dict]]:
    """Resolve a list of symbols into SmartAPI exchangeType/token groups and explicit misses."""
    tokens, missing = [], []
    seen = set()
    for symbol in symbols:
        try:
            resolved = resolve_nse_equity_token(symbol, instruments)
            token = resolved["symboltoken"]
            if token not in seen:
                seen.add(token)
                tokens.append(token)
        except (InstrumentMasterError, ValueError) as exc:
            missing.append({"symbol": str(symbol), "reason": str(exc)})
    groups = [{"exchangeType": 1, "tokens": tokens}] if tokens else []
    return groups, missing
