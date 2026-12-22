"""Read-only Angel One SmartAPI WebSocket 2.0 feed and 5-minute candle builder.

This module only authenticates to the market-data stream, subscribes to quote
packets, parses ticks, and builds completed OHLCV bars. It contains no order API.
"""
from __future__ import annotations

import json
import struct
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
WEBSOCKET_URL = "wss://smartapisocket.angelone.in/smart-stream"
EXCHANGE_TYPES = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5}
MODE_LTP = 1
MODE_QUOTE = 2
MODE_SNAP_QUOTE = 3


class SmartAPIStreamError(RuntimeError):
    pass


def parse_binary_tick(packet: bytes) -> dict:
    """Decode official SmartAPI WebSocket 2.0 LTP/QUOTE/SNAP_QUOTE packets."""
    if not isinstance(packet, (bytes, bytearray, memoryview)):
        raise SmartAPIStreamError("Market tick must be a binary packet")
    data = bytes(packet)
    if len(data) < 51:
        raise SmartAPIStreamError(f"Binary packet too short: {len(data)} bytes")
    mode, exchange_type = struct.unpack_from("<BB", data, 0)
    if mode not in (MODE_LTP, MODE_QUOTE, MODE_SNAP_QUOTE):
        raise SmartAPIStreamError(f"Unsupported subscription mode: {mode}")
    required = {MODE_LTP: 51, MODE_QUOTE: 123, MODE_SNAP_QUOTE: 379}[mode]
    if len(data) < required:
        raise SmartAPIStreamError(f"Mode {mode} packet requires {required} bytes; received {len(data)}")
    token = data[2:27].split(b"\0", 1)[0].decode("utf-8", errors="strict")
    if not token:
        raise SmartAPIStreamError("Packet has an empty instrument token")
    sequence, exchange_ms = struct.unpack_from("<qq", data, 27)
    ltp_raw = struct.unpack_from("<q", data, 43)[0]
    tick = {
        "mode": mode, "exchange_type": exchange_type, "token": token,
        "sequence_number": sequence, "exchange_timestamp_ms": exchange_ms,
        "exchange_timestamp": datetime.fromtimestamp(exchange_ms / 1000, timezone.utc).isoformat(),
        "last_traded_price": ltp_raw / 100.0,
        "provider": "Angel One SmartAPI WebSocket 2.0",
    }
    if mode == MODE_LTP:
        return tick
    fields = struct.unpack_from("<qqqddqqqq", data, 51)
    (last_qty, avg_price, day_volume, buy_qty, sell_qty,
     day_open, day_high, day_low, previous_close) = fields
    tick.update({
        "last_traded_quantity": last_qty,
        "average_traded_price": avg_price / 100.0,
        "volume_traded_for_day": day_volume,
        "total_buy_quantity": buy_qty,
        "total_sell_quantity": sell_qty,
        "day_open": day_open / 100.0,
        "day_high": day_high / 100.0,
        "day_low": day_low / 100.0,
        "previous_close": previous_close / 100.0,
    })
    if mode == MODE_SNAP_QUOTE:
        tick["last_traded_timestamp_ms"] = struct.unpack_from("<q", data, 123)[0]
        tick["open_interest"] = struct.unpack_from("<q", data, 131)[0]
        # Open-interest change at byte 139 is documented as a dummy field; ignore it.
        depth = []
        offset = 147
        for _ in range(10):
            flag, quantity, price, orders = struct.unpack_from("<hqqh", data, offset)
            depth.append({
                "side": "BUY" if flag == 1 else "SELL" if flag == 0 else "UNKNOWN",
                "quantity": quantity, "price": price / 100.0, "orders": orders,
            })
            offset += 20
        tick["best_five"] = {"buy": depth[:5], "sell": depth[5:]}
        upper, lower, high_52w, low_52w = struct.unpack_from("<qqqq", data, 347)
        tick.update({
            "upper_circuit": upper / 100.0, "lower_circuit": lower / 100.0,
            "high_52_week": high_52w / 100.0, "low_52_week": low_52w / 100.0,
        })
    return tick


def build_subscription_request(token_list: list[dict], mode: int = MODE_QUOTE) -> dict:
    """Build a validated subscription request; token quota counts each token/mode."""
    if mode not in (MODE_LTP, MODE_QUOTE, MODE_SNAP_QUOTE):
        raise ValueError("mode must be 1 (LTP), 2 (QUOTE), or 3 (SNAP_QUOTE)")
    if not isinstance(token_list, list) or not token_list:
        raise ValueError("At least one exchange token group is required")
    normalized, seen, count = [], set(), 0
    for group in token_list:
        if not isinstance(group, dict):
            raise ValueError("Each token group must be an object")
        exchange_type = group.get("exchangeType")
        tokens = group.get("tokens")
        if not isinstance(exchange_type, int) or exchange_type not in EXCHANGE_TYPES.values():
            raise ValueError("Unsupported exchangeType")
        if not isinstance(tokens, list) or not tokens:
            raise ValueError("Each exchange group needs at least one token")
        clean = []
        for token in tokens:
            value = str(token).strip()
            if not value or len(value) > 25 or not value.isdigit():
                raise ValueError("Instrument tokens must be numeric strings of at most 25 characters")
            key = (exchange_type, value)
            if key in seen:
                continue
            seen.add(key)
            clean.append(value)
        if clean:
            normalized.append({"exchangeType": exchange_type, "tokens": clean})
            count += len(clean)
    if count == 0:
        raise ValueError("No unique tokens to subscribe")
    if count > 1000:
        raise ValueError("SmartAPI WebSocket subscription quota is 1000 token-mode subscriptions")
    return {
        "correlationID": "eagleeye01",
        "action": 1,
        "params": {"mode": mode, "tokenList": normalized},
    }


class FiveMinuteCandleBuilder:
    """Build candles from quote ticks; first cumulative-volume observation is a baseline."""
    def __init__(self):
        self._active = {}
        self._last_day_volume = {}
        self._last_exchange_timestamp = {}

    def update(self, tick: dict) -> list[dict]:
        if not isinstance(tick, dict) or "exchange_timestamp_ms" not in tick:
            raise ValueError("A decoded exchange tick is required")
        if "volume_traded_for_day" not in tick:
            raise ValueError("QUOTE or SNAP_QUOTE mode is required for candle volume")
        symbol_key = (tick.get("exchange_type"), str(tick.get("token")))
        stamp = datetime.fromtimestamp(int(tick["exchange_timestamp_ms"]) / 1000, timezone.utc).astimezone(IST)
        if stamp.weekday() >= 5 or not (9 <= stamp.hour <= 15):
            return []
        if (stamp.hour, stamp.minute) < (9, 15) or (stamp.hour, stamp.minute) >= (15, 30):
            return []
        price = float(tick["last_traded_price"])
        if price <= 0:
            return []
        day_volume = int(tick["volume_traded_for_day"])
        previous_volume = self._last_day_volume.get(symbol_key)
        volume_delta = 0 if previous_volume is None or day_volume < previous_volume else day_volume - previous_volume
        self._last_day_volume[symbol_key] = day_volume
        last_stamp = self._last_exchange_timestamp.get(symbol_key)
        if last_stamp is not None and stamp < last_stamp:
            return []
        self._last_exchange_timestamp[symbol_key] = stamp
        minute_bucket = (stamp.minute // 5) * 5
        start = stamp.replace(minute=minute_bucket, second=0, microsecond=0)
        key = symbol_key
        active = self._active.get(key)
        completed = []
        if active is not None and active["start"] != start:
            if start > active["start"]:
                completed.append({
                    "timestamp": active["start"].isoformat(),
                    "open": active["open"], "high": active["high"],
                    "low": active["low"], "close": active["close"],
                    "volume": active["volume"], "symbol_token": key[1],
                    "exchange_type": key[0],
                    "provider": "Angel One SmartAPI WebSocket 2.0",
                    "bar_status": "COMPLETED_ON_NEXT_TICK",
                })
            self._active.pop(key, None)
        active = self._active.get(key)
        if active is None:
            self._active[key] = {
                "start": start, "open": price, "high": price, "low": price,
                "close": price, "volume": volume_delta,
            }
        else:
            active["high"] = max(active["high"], price)
            active["low"] = min(active["low"], price)
            active["close"] = price
            active["volume"] += volume_delta
        return completed

    def flush(self) -> None:
        """Discard unfinished bars; never label the current candle as complete."""
        self._active.clear()


def run_read_only_stream(client, token_list: list[dict], duration_seconds: int = 240,
                         on_tick=None, mode: int = MODE_QUOTE) -> dict:
    """Connect, subscribe, heartbeat, and collect ticks for a bounded duration."""
    if duration_seconds < 10 or duration_seconds > 900:
        raise ValueError("duration_seconds must be between 10 and 900")
    if not getattr(client, "jwt", None) or not getattr(client, "feed_token", None):
        raise SmartAPIStreamError("Login is required before opening the market-data stream")
    if not getattr(client, "env", {}).get("ANGELONE_CLIENT_CODE"):
        raise SmartAPIStreamError("Client code is missing")
    try:
        import websocket
    except ImportError as exc:
        raise SmartAPIStreamError("Install websocket-client to use the live stream") from exc
    headers = [
        "Authorization: Bearer " + client.jwt,
        "x-api-key: " + client.env["ANGELONE_API_KEY"],
        "x-client-code: " + client.env["ANGELONE_CLIENT_CODE"],
        "x-feed-token: " + client.feed_token,
    ]
    request = build_subscription_request(token_list, mode)
    ws = None
    ticks = 0
    errors = []
    last_heartbeat = time.monotonic()
    started = time.monotonic()
    try:
        ws = websocket.create_connection(WEBSOCKET_URL, header=headers, timeout=1,
                                         enable_multithread=True)
        ws.send(json.dumps(request))
        while time.monotonic() - started < duration_seconds:
            if time.monotonic() - last_heartbeat >= 25:
                ws.send("ping")
                last_heartbeat = time.monotonic()
            try:
                opcode, payload = ws.recv_data(control_frame=True)
            except websocket.WebSocketTimeoutException:
                continue
            if opcode == websocket.ABNF.OPCODE_TEXT:
                message = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else str(payload)
                if message == "pong":
                    continue
                try:
                    detail = json.loads(message)
                    errors.append({"type": "stream_message", "message": str(detail)[:240]})
                except json.JSONDecodeError:
                    errors.append({"type": "stream_message", "message": message[:240]})
                continue
            if opcode != websocket.ABNF.OPCODE_BINARY:
                continue
            tick = parse_binary_tick(payload)
            ticks += 1
            if on_tick is not None:
                on_tick(tick)
    except Exception as exc:
        if isinstance(exc, SmartAPIStreamError):
            raise
        raise SmartAPIStreamError("WebSocket stream failed: " + type(exc).__name__) from exc
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
    return {
        "status": "TICKS_RECEIVED" if ticks else "CONNECTED_NO_TICKS" if not errors else "STREAM_ERRORS",
        "ticks_received": ticks, "duration_seconds": round(time.monotonic() - started, 2),
        "provider": "Angel One SmartAPI WebSocket 2.0",
        "read_only": True, "errors": errors[:20],
    }
