# Angel One SmartAPI integration boundary

## Current status

EagleEye contains a read-only SmartAPI historical-candle adapter, a WebSocket 2.0 parser, a five-minute candle builder, and a bounded feed-health probe. Unit tests can validate parsing and decision logic without a broker login. These tests do not establish that a live broker session is connected.

The scheduled feed workflow previously reported a successful workflow even when credentials were absent and collection steps were skipped. The workflow now publishes an explicit preflight status and blocks every SmartAPI request unless the runtime public IPv4 matches the account's registered static IPv4.

## Access requirement

Angel One's October 2026 SmartAPI forum response says static IP is required across SmartAPI app types, including data-only access. This is stricter than older guidance that limited static-IP enforcement to order endpoints. Treat the latest account-specific SmartAPI dashboard and Angel One support response as authoritative.

GitHub-hosted runners do not provide a fixed public IPv4 by default. Their current public IPv4 must not be assumed to match a registered static IP. The preflight therefore compares the observed runner IPv4 with the registered address and fails closed on missing, invalid, or mismatched configuration.

## Required repository secrets

Only if a valid registered static IPv4 and a supported runtime are available:

- `ANGELONE_API_KEY`
- `ANGELONE_CLIENT_CODE`
- `ANGELONE_PIN`
- `ANGELONE_TOTP_SECRET`
- `ANGELONE_REGISTERED_STATIC_IP`

Never paste these values into chat, source files, logs, or issue reports. Do not configure the current GitHub-hosted runner with a guessed or temporary IP.

## Status meanings

- `READY`: credentials are present and the current runtime public IPv4 matches the configured registered static IPv4. This is only preflight readiness, not proof that login or streaming works.
- `BLOCKED_MISSING_CREDENTIALS`: required SmartAPI credentials are absent.
- `BLOCKED_STATIC_IP_NOT_CONFIGURED`: registered static IPv4 is absent.
- `BLOCKED_STATIC_IP_MISMATCH`: runtime public IPv4 does not match the registered static IPv4.
- `BLOCKED_*`: other preflight failure; no SmartAPI request is attempted.
- `MARKET_CLOSED`: no live session is attempted outside NSE cash-market hours.

## Data and execution boundary

- No order-placement, modification, cancellation, GTT, or other trading method is implemented in the EagleEye adapter.
- Historical candles and WebSocket ticks are distinct feed modes. A historical-candle polling run must not be described as a continuous live stream.
- WebSocket ticks are aggregated into five-minute candles; an unfinished candle is never treated as completed.
- A passing parser test or workflow test is not a live broker test.
- Any market output remains advisory/paper-only until data freshness, symbol mapping, session continuity, fees, slippage, and out-of-sample results are independently validated.
