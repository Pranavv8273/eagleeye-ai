"""Parser and subscription builder for Angel One SmartAPI WebSocket 2.0.

This module does not place or modify orders. Binary offsets follow the official
SmartAPI WebSocket response contract (little-endian).
"""
from __future__ import annotations

import json
import struct
import threading
import time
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



class SmartAPIWebSocketClient:
    """Authenticated read-only SmartAPI stream wrapper; requires websocket-client."""

    URL = "wss://smartapisocket.angelone.in/smart-stream"

    def __init__(self, jwt: str, feed_token: str, api_key: str, client_code: str,
                 on_tick, ws_app_factory=None):
        if not all((jwt, feed_token, api_key, client_code)):
            raise ValueError("JWT, feed token, API key and client code are required")
        if not callable(on_tick):
            raise ValueError("on_tick callback is required")
        self.jwt = jwt
        self.feed_token = feed_token
        self.api_key = api_key
        self.client_code = client_code
        self.on_tick = on_tick
        self.ws_app_factory = ws_app_factory
        self.last_error = None
        self.received_ticks = 0
        self._stop = threading.Event()

    def run(self, instruments: list[dict], mode: int = 2,
            duration_seconds: int = 300, heartbeat_seconds: int = 30) -> dict:
        if duration_seconds <= 0 or heartbeat_seconds <= 0:
            raise ValueError("Stream duration and heartbeat must be positive")
        try:
            import websocket
        except ImportError as exc:
            raise RuntimeError("Install websocket-client to use SmartAPI streaming") from exc

        app_factory = self.ws_app_factory or websocket.WebSocketApp
        subscription = encode_subscription(instruments, mode)
        instrument_map = {
            (EXCHANGE_TYPES[str(item["exchange"]).upper()], str(item["token"])): item
            for item in instruments
        }
        heartbeat_thread = None

        def heartbeat(ws):
            while not self._stop.wait(heartbeat_seconds):
                try:
                    if getattr(getattr(ws, "sock", None), "connected", False):
                        ws.send("ping")
                except Exception as exc:
                    self.last_error = "Heartbeat failed: " + type(exc).__name__
                    self._stop.set()
                    try:
                        ws.close()
                    except Exception:
                        pass
                    return

        def on_open(ws):
            nonlocal heartbeat_thread
            ws.send(subscription)
            heartbeat_thread = threading.Thread(target=heartbeat, args=(ws,), daemon=True)
            heartbeat_thread.start()

        def on_message(ws, message):
            if isinstance(message, str):
                return  # Text pong/diagnostic frames are not market ticks.
            try:
                tick = parse_smartapi_packet(message)
                instrument = instrument_map.get((tick["exchange_type"], tick["token"]))
                if instrument is None:
                    return
                tick["symbol"] = instrument.get("symbol")
                tick["received_at"] = datetime.now(timezone.utc).isoformat()
                self.received_ticks += 1
                self.on_tick(tick)
            except Exception as exc:
                self.last_error = "Market packet rejected: " + type(exc).__name__

        def on_error(ws, error):
            self.last_error = "WebSocket error: " + str(error)[:180]
            self._stop.set()

        def on_close(ws, status_code, message):
            self._stop.set()

        headers = [
            "Authorization: Bearer " + self.jwt,
            "x-api-key: " + self.api_key,
            "x-client-code: " + self.client_code,
            "x-feed-token: " + self.feed_token,
        ]
        app = app_factory(
            self.URL, header=headers,
            on_open=on_open, on_message=on_message,
            on_error=on_error, on_close=on_close,
        )
        timer = threading.Timer(duration_seconds, app.close)
        timer.daemon = True
        timer.start()
        try:
            app.run_forever(ping_interval=0)
        finally:
            self._stop.set()
            timer.cancel()
            if heartbeat_thread and heartbeat_thread.is_alive():
                heartbeat_thread.join(timeout=1)
        if self.last_error:
            raise RuntimeError(self.last_error)
        return {"status": "CLOSED", "received_ticks": self.received_ticks,
                "duration_seconds": duration_seconds, "mode": mode}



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
