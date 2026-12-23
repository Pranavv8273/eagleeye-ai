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




class FiveMinuteTickAggregator:
    """Build completed 5-minute OHLCV candles from exchange-timestamped SmartAPI ticks."""

    def __init__(self):
        from zoneinfo import ZoneInfo
        self.timezone = ZoneInfo("Asia/Kolkata")
        self.open_candles = {}
        self.closed_candles = {}
        self.last_tick_at = {}
        self.last_cumulative_volume = {}
        self.out_of_order_ticks = {}

    def _close_due(self, now: datetime) -> None:
        current = now.astimezone(self.timezone)
        for symbol, candle in list(self.open_candles.items()):
            start = datetime.fromisoformat(candle["timestamp"])
            if start + __import__("datetime").timedelta(minutes=5) <= current:
                self.closed_candles.setdefault(symbol, []).append(candle)
                del self.open_candles[symbol]

    def update(self, tick: dict) -> dict | None:
        try:
            symbol = str(tick["symbol"])
            stamp = datetime.fromisoformat(str(tick["exchange_timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("exchange timestamp must include a timezone")
            stamp = stamp.astimezone(self.timezone)
            price = float(tick["last_traded_price"])
            if not symbol or price <= 0:
                raise ValueError("symbol and positive last traded price are required")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise SmartAPIWebSocketPacketError("Tick is missing valid symbol, timestamp, or price") from exc

        previous_stamp = self.last_tick_at.get(symbol)
        if previous_stamp is not None and stamp <= previous_stamp:
            self.out_of_order_ticks[symbol] = self.out_of_order_ticks.get(symbol, 0) + 1
            return None

        self._close_due(stamp)
        bucket = stamp.replace(minute=(stamp.minute // 5) * 5, second=0, microsecond=0)
        volume = tick.get("volume_traded_for_day")
        volume_delta = 0.0
        baseline_partial = False
        volume_reset = False
        if volume is not None:
            try:
                cumulative = float(volume)
                prior = self.last_cumulative_volume.get(symbol)
                if prior is None:
                    baseline_partial = True
                elif cumulative >= prior:
                    volume_delta = cumulative - prior
                else:
                    volume_reset = True
                self.last_cumulative_volume[symbol] = cumulative
            except (TypeError, ValueError):
                baseline_partial = True
        else:
            baseline_partial = True

        candle = self.open_candles.get(symbol)
        if candle is None:
            candle = {
                "timestamp": bucket.isoformat(),
                "open": price, "high": price, "low": price, "close": price,
                "volume": volume_delta,
                "volume_baseline_partial": baseline_partial,
                "volume_counter_reset": volume_reset,
                "provider": "Angel One SmartAPI WebSocket 2.0",
            }
            self.open_candles[symbol] = candle
        else:
            candle["high"] = max(candle["high"], price)
            candle["low"] = min(candle["low"], price)
            candle["close"] = price
            candle["volume"] += volume_delta
            candle["volume_baseline_partial"] = candle["volume_baseline_partial"] or baseline_partial
            candle["volume_counter_reset"] = candle["volume_counter_reset"] or volume_reset

        candle["last_tick_at"] = stamp.isoformat()
        candle["total_buy_quantity"] = tick.get("total_buy_quantity")
        candle["total_sell_quantity"] = tick.get("total_sell_quantity")
        buy = tick.get("total_buy_quantity")
        sell = tick.get("total_sell_quantity")
        if isinstance(buy, (int, float)) and isinstance(sell, (int, float)) and buy + sell > 0:
            candle["buy_sell_quantity_imbalance"] = round((buy - sell) / (buy + sell), 6)
        if isinstance(tick.get("best_five_buy"), list):
            candle["best_five_buy"] = tick["best_five_buy"]
        if isinstance(tick.get("best_five_sell"), list):
            candle["best_five_sell"] = tick["best_five_sell"]
        self.last_tick_at[symbol] = stamp
        return dict(candle)

    def completed_candles(self, symbol: str, now: datetime) -> list[dict]:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        self._close_due(now)
        return [dict(row) for row in self.closed_candles.get(symbol, [])]

    def diagnostics(self, symbol: str) -> dict:
        return {
            "out_of_order_ticks_dropped": self.out_of_order_ticks.get(symbol, 0),
            "open_candle_present": symbol in self.open_candles,
            "completed_candle_count": len(self.closed_candles.get(symbol, [])),
        }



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
