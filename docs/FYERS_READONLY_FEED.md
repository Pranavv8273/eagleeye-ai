# FYERS read-only market-data path

## Why this provider is preferred over Angel One for EagleEye

Current FYERS Standard API terms list free market-data access and up to 100 symbols on one Data Socket. The existing EagleEye NIFTY surveillance set requires 51 stocks plus 10 indices (61 total), within that limit. FYERS says static IP is required for API order placement, not data-only access. Account opening and demat AMC are listed as ₹0.

EagleEye will use FYERS only as a read-only data source. Groww remains the user's manual execution broker. The FYERS API app must be configured with Market Data permission only; do not enable order placement, modify/cancel, positions, or transaction permissions.

## Daily authentication requirement

FYERS access tokens expire every day at 6:30 AM. The user must complete FYERS login and 2FA each trading day after 6:30 AM. FYERS says automated login using stored PIN/TOTP is not an approved substitute for daily user authentication. Refresh-token login is disabled under the daily 2FA requirement.

The mobile callback page `https://pranavv8273.github.io/eagleeye-ai/fyers-auth.html` starts the official FYERS login, creates a random OAuth state, and verifies that the returned state matches. It displays only the one-time authorization code; it never asks for your PIN, TOTP or app secret.

The manual feed-health workflow exchanges that one-time code using these repository secrets:

- `FYERS_APP_ID`
- `FYERS_APP_SECRET`

The redirect URI must exactly match the callback page URL. The workflow masks the one-time code and generated access token, keeps the access token only in the current job environment, runs a bounded read-only socket test, and publishes only a sanitized status report. It does not store the access token as a repository file or print it in logs.

Do not paste the one-time code, app secret, PIN, TOTP or access token into ChatGPT, source files, public issues or commit messages.

## Standard-plan capacity

- Data Socket: 100 symbols per user across all Data Socket connections.
- Quotes API: up to 50 symbols per request.
- Data API limits: 5 requests/second, 50/minute, 5,000/day.
- Intraday history: last one year on Standard.
- 5-minute candles are available through History API; use the Data Socket for streaming live ticks.
- Index and equity ticks are handled separately by FYERS message type.

## Candle integrity

The read-only adapter:
- resolves equities and indices against the current official NSE/BSE symbol-master JSON before subscribing; missing instruments are reported rather than guessed;
- uses exchange feed time, falling back to last-traded time;
- aggregates tick prices into 5-minute OHLC bars;
- converts cumulative day volume into per-bar volume deltas;
- marks the first observed volume baseline partial if the feed starts after the 09:15 opening bar;
- drops out-of-order ticks;
- never fabricates missing candles;
- finalizes only after the five-minute interval ends;
- never exposes a partially formed candle as completed.

The health test marks a stream `HEALTHY` only when the socket connects, fresh exchange-time ticks arrive, at least five symbols are observed, and callbacks report no errors. `PARTIAL_COVERAGE`, `STALE_STREAM`, `CONNECTED_NO_TICKS` and `CONNECTION_FAILED` remain distinct failure states.

A successful unit test is not proof of a live connection. The manual feed-health workflow must receive a fresh token and real ticks before the provider can be marked connected.

## Account and API setup

1. Open a FYERS trading/demat account only if willing to use a second broker account for data access. FYERS currently lists ₹0 account opening and ₹0 AMC; verify the current terms during onboarding.
2. Activate an individual API app in the FYERS API Dashboard.
3. Select Market Data permission only. Do not grant order-placement permission.
4. Complete login and 2FA daily after 6:30 AM.
5. Store the resulting daily access token in GitHub repository Actions secrets as `FYERS_ACCESS_TOKEN`; store the app ID as `FYERS_APP_ID`.
6. Run the manual read-only feed-health workflow. Do not use the FYERS account for order execution through EagleEye.

Account creation and KYC are user actions. EagleEye does not create accounts or handle PAN, bank statements, passwords, PINs, TOTP secrets, or access tokens.


## Optional historical 5-minute backfill

The FYERS read-only health workflow now has a `history_days` input. Leave it at
`0` to skip history. Select 30, 90, 180 or 365 only after the FYERS account and
daily authentication are working. The workflow fetches the validated watchlist
through the official History API, paces requests below the Standard-plan rate
limit, drops incomplete terminal candles, and publishes a compressed
`fyers-history.json.gz` NDJSON file plus `fyers-history-status.json` coverage
report to the `intraday-data` branch. It does not submit orders or publish
access tokens. Missing candles are reported and never imputed.


## Historical context research

When a non-zero `history_days` backfill completes with any returned data, the
same workflow runs `scripts/fyers_history_research.py`. It calculates
past/current-bar features (EMA regime, VWAP side, relative volume, candle
structure and opening-range position), then measures 5/10/15/30-minute
close-to-close outcomes only where every intervening 5-minute candle exists.
The train/test split is chronological by session. Exploratory session-level
sign tests are adjusted with Benjamini-Hochberg across the reported cohorts.
The workflow publishes `fyers-history-research.json`.

This is an association study, not an executable strategy or a calibrated
probability model. It does not subtract transaction costs, and cross-symbol
observations are not fully independent. A statistically significant cohort
must not be interpreted as a trading edge without separate cost-aware,
walk-forward and out-of-sample validation.
