"""Parser and subscription builder for Angel One SmartAPI WebSocket 2.0.

This module does not place or modify orders. Binary offsets follow the official
SmartAPI WebSocket response contract (little-endian).
"""
from __future__ import annotations

import json
import struct
from datetime import datetime, timezone


PACKET_LENGTHS = {1: 51, 2: 123, 3: 379}
EXCHANGE_TYPES = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5}


class SmartAPIWebSocketPacketError(ValueError):
    pass


def _unpack(fmt: str, payload: bytes, offset: int):
    return struct.unpack_from("<" + fmt, payload, offset)[0]


def _price(raw: int) -> float:
    return raw / 100.0


def parse_smartapi_packet(payload: bytes) -> dict:
    """Decode LTP, Quote, or Snap Quote packet; reject truncated/unknown frames."""
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise SmartAPIWebSocketPacketError("Expected binary WebSocket payload")
    packet = bytes(payload)
    if len(packet) < 2:
        raise SmartAPIWebSocketPacketError("Packet is shorter than its header")
    mode, exchange_type = packet[0], packet[1]
    expected = PACKET_LENGTHS.get(mode)
    if expected is None:
        raise SmartAPIWebSocketPacketError(f"Unsupported subscription mode: {mode}")
    if len(packet) != expected:
        raise SmartAPIWebSocketPacketError(
            f"Mode {mode} packet length mismatch: expected {expected}, got {len(packet)}"
        )
    try:
        token = packet[2:27].split(b"\x00", 1)[0].decode("utf-8")
        sequence = _unpack("q", packet, 27)
        exchange_ms = _unpack("q", packet, 35)
        ltp = _price(_unpack("i", packet, 43))
        if not token or exchange_ms <= 0 or ltp <= 0:
            raise SmartAPIWebSocketPacketError("Packet contains missing token or invalid price/time")
        result = {
            "subscription_mode": mode,
            "exchange_type": exchange_type,
            "token": token,
            "sequence_number": sequence,
            "exchange_timestamp": datetime.fromtimestamp(exchange_ms / 1000, timezone.utc).isoformat(),
            "last_traded_price": ltp,
        }
        if mode == 1:
            return result

        result.update({
            "last_traded_quantity": _unpack("q", packet, 51),
            "average_traded_price": _price(_unpack("q", packet, 59)),
            "volume_traded_for_day": _unpack("q", packet, 67),
            "total_buy_quantity": _unpack("d", packet, 75),
            "total_sell_quantity": _unpack("d", packet, 83),
            "open": _price(_unpack("q", packet, 91)),
            "high": _price(_unpack("q", packet, 99)),
            "low": _price(_unpack("q", packet, 107)),
            "previous_close": _price(_unpack("q", packet, 115)),
        })
        if mode == 2:
            return result

        result.update({
            "last_traded_timestamp_ms": _unpack("q", packet, 123),
            "open_interest": _unpack("q", packet, 131),
            # Official documentation marks this field as dummy/garbage; do not expose it.
            "best_five": [],
            "upper_circuit": _price(_unpack("q", packet, 347)),
            "lower_circuit": _price(_unpack("q", packet, 355)),
            "week_52_high": _price(_unpack("q", packet, 363)),
            "week_52_low": _price(_unpack("q", packet, 371)),
        })
        for index in range(10):
            offset = 147 + index * 20
            flag = _unpack("h", packet, offset)
            quantity = _unpack("q", packet, offset + 2)
            price = _price(_unpack("q", packet, offset + 10))
            orders = _unpack("h", packet, offset + 18)
            result["best_five"].append({
                "side": "BUY" if flag == 1 else "SELL" if flag == 0 else "UNKNOWN",
                "quantity": quantity,
                "price": price,
                "orders": orders,
            })
        result["best_five_buy"] = result["best_five"][:5]
        result["best_five_sell"] = result["best_five"][5:]
        return result
    except (struct.error, UnicodeDecodeError, OverflowError) as exc:
        raise SmartAPIWebSocketPacketError("Malformed SmartAPI binary packet") from exc


def build_subscription_payload(instruments: list[dict], mode: int = 2) -> dict:
    """Group tokens by exchange type. One subscription per token/mode."""
    if mode not in (1, 2, 3):
        raise ValueError("mode must be 1 (LTP), 2 (Quote), or 3 (Snap Quote)")
    grouped = {}
    seen = set()
    for item in instruments:
        exchange = str(item.get("exchange", "")).upper()
        token = str(item.get("token", "")).strip()
        if exchange not in EXCHANGE_TYPES or not token:
            raise ValueError("Every instrument needs a supported exchange and token")
        key = (exchange, token)
        if key in seen:
            continue
        seen.add(key)
        grouped.setdefault(EXCHANGE_TYPES[exchange], []).append(token)
    if len(seen) > 1000:
        raise ValueError("SmartAPI WebSocket limit is 1000 token subscriptions per session")
    token_list = [
        {"exchangeType": exchange_type, "tokens": sorted(tokens)}
        for exchange_type, tokens in sorted(grouped.items())
    ]
    return {
        "correlationID": "eagleeye01",
        "action": 1,
        "params": {"mode": mode, "tokenList": token_list},
    }


def encode_subscription(instruments: list[dict], mode: int = 2) -> str:
    return json.dumps(build_subscription_payload(instruments, mode), separators=(",", ":"))
