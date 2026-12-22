# Angel One read-only feed connection

EagleEye's Angel One integration is read-only. It authenticates, subscribes to market-data packets, and measures feed health. It has no order placement, modification, cancellation, or position-management functions.

## Requirements

- An Angel One account with SmartAPI access enabled.
- A SmartAPI API key.
- Client code, trading PIN, and authenticator TOTP secret.
- The user must add the credentials as GitHub Actions repository secrets. Never paste them into chat, source code, issues, or workflow logs.

## Configure repository secrets

In the GitHub repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:

- `ANGELONE_API_KEY`
- `ANGELONE_CLIENT_CODE`
- `ANGELONE_PIN`
- `ANGELONE_TOTP_SECRET`

The workflow derives the runner's local IP, public IP, and MAC address at runtime for SmartAPI request headers. This is a temporary GitHub-hosted runner identity; it is not a fixed/static IP.

## Run a feed health test

Open **Actions → EagleEye Angel One Read-Only Feed Health → Run workflow**. Select 60–240 seconds. Run only during NSE cash-market hours (weekdays, 09:15–15:30 IST).

The test downloads Angel One's public instrument master, resolves exact NSE cash-equity tokens for the configured 25-stock pilot list, logs in, subscribes in QUOTE mode, and reports:
- connection and tick counts
- number and percentage of instruments observed
- age of the newest exchange timestamp
- unmapped symbols and stream errors

It does not print or persist prices, raw ticks, authentication tokens, or candles. This avoids publishing broker market data in this public repository.

## Important limits

- This is a read-only feed-health probe, not a trading signal generator.
- A successful connection does not prove complete market coverage or reliable candle history.
- The current workflow uses GitHub-hosted infrastructure. Network identity can change between runs; API access may reject a runner's IP/MAC headers.
- Static-IP requirements for API order execution are separate; EagleEye does not call order endpoints.
- Angel One documents a 1,000 token-mode subscription quota per WebSocket session. The current test subscribes to the configured stock universe only.
- SmartAPI sessions expire daily. The workflow logs in for each test and discards session tokens when it exits.
- Do not use this integration to place trades automatically.

## Current status

The packet decoder, subscription validation, exact NSE equity token resolver, and five-minute candle builder have automated unit tests. A real authenticated WebSocket test still requires the four repository secrets and an open market session.
