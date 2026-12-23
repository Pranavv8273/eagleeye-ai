# Angel One read-only market data

EagleEye's Angel One integration is strictly read-only. The collector calls the login endpoint and historical candle endpoint only. It has no place-order, modify-order, cancel-order, GTT, or portfolio mutation method.

## Required GitHub Actions secrets

Configure these four repository secrets before the scheduled collector can authenticate:

- `ANGELONE_API_KEY`
- `ANGELONE_CLIENT_CODE`
- `ANGELONE_PIN`
- `ANGELONE_TOTP_SECRET`

Never put these values in source code, issues, chat messages, or the data branch. The workflow derives the runner's local IP, public IP, and MAC address at runtime for SmartAPI request headers. Static-IP whitelisting applies to order execution; this workflow does not call order endpoints. Review current SmartAPI terms and account permissions before enabling it.

## Data and limits

- Instrument tokens are resolved from Angel One's public Scrip Master file.
- Five-minute candles are fetched for the configured NSE equity universe and configured indices.
- Unfinished terminal candles are discarded; missing intervals are reported and never filled.
- The collector throttles historical calls to approximately 1.8 requests/second, below the documented 2 requests/second endpoint limit.
- The historical endpoint documents a maximum of 100 days per FIVE_MINUTE request and rate limits of 40/minute and 2,000/hour.
- A successful snapshot is published to the `intraday-data` branch as `angelone-intraday-candles.json`; status is published separately.

## Important limitation

This is authenticated historical-candle polling, not a persistent WebSocket stream. It is not yet connected to the signal engine. Do not describe its output as a validated trading signal or assume it is a guaranteed real-time feed. The workflow skips safely until the four secrets are configured.
