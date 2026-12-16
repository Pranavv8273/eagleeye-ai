#!/usr/bin/env python3
"""EagleEye AI — discover public news headlines and store them in private Cloudflare D1.

GDELT is a discovery source, not a complete or guaranteed real-time market feed.
This script never writes collected headlines into the public GitHub repository.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
EAGLEEYE_API_URL = "https://eagleeye-api.pranavkangude07.workers.dev"
USER_AGENT = "EagleEyeAI-NewsCollector/1.0"
MAX_RECORDS = 100
BATCH_SIZE = 100
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3

# One combined query limits pressure on GDELT compared with multiple back-to-back calls.
QUERY = (
    '("NSE" OR "BSE" OR "Nifty" OR "Sensex" OR "Indian stocks" OR '
    '"Indian shares" OR "SEBI" OR "RBI" OR "India corporate results" OR '
    '"India earnings" OR "India order win")'
)

TRACKING_PARAMS = {
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source",
    "utm_campaign", "utm_medium", "utm_source", "utm_term",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("eagleeye.news")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonicalize_url(value: str) -> str | None:
    try:
        parts = urlsplit(value.strip())
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return None
        host = parts.hostname.lower()
        if parts.port:
            host = f"{host}:{parts.port}"
        query = [
            (key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() not in TRACKING_PARAMS
        ]
        path = re.sub(r"/+$", "", parts.path) or "/"
        return urlunsplit((parts.scheme.lower(), host, path, urlencode(sorted(query)), ""))
    except (ValueError, AttributeError):
        return None


def parse_gdelt_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ")
        return parsed.replace(tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def read_json_response(response) -> dict:
    raw = response.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        preview = raw[:180].replace("\n", " ")
        raise RuntimeError(f"Provider returned non-JSON response: {preview!r}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Provider returned an unexpected JSON structure")
    return payload


def fetch_articles() -> list[dict]:
    params = {
        "query": QUERY,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": str(MAX_RECORDS),
        "timespan": "24h",
        "sort": "DateDesc",
    }
    request = Request(
        f"{GDELT_URL}?{urlencode(params)}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )

    for attempt in range(MAX_RETRIES):
        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                payload = read_json_response(response)
            articles = payload.get("articles", [])
            if not isinstance(articles, list):
                raise RuntimeError("GDELT response did not contain an articles list")
            return [item for item in articles if isinstance(item, dict)]

        except HTTPError as exc:
            # Do not hammer GDELT with repeated requests when it explicitly rate-limits us.
            if exc.code == 429:
                raise RuntimeError(
                    "GDELT rate-limited this run (HTTP 429). Collector will try again "
                    "on its next scheduled run; no data was written to the public repo."
                ) from exc
            if exc.code not in {500, 502, 503, 504} or attempt == MAX_RETRIES - 1:
                raise
            delay = min(30, 5 * (2 ** attempt))
            log.warning("GDELT HTTP %s; retrying in %s seconds", exc.code, delay)
            time.sleep(delay)
        except (URLError, TimeoutError) as exc:
            if attempt == MAX_RETRIES - 1:
                raise
            delay = min(30, 5 * (2 ** attempt))
            log.warning("GDELT connection error: %s; retrying in %s seconds", exc, delay)
            time.sleep(delay)

    raise RuntimeError("GDELT request exhausted retries")


def normalize_article(article: dict, collected_at: str) -> dict | None:
    headline = " ".join(str(article.get("title") or "").split())
    source_url = str(article.get("url") or "").strip()
    canonical_url = canonicalize_url(source_url)
    if not headline or not canonical_url:
        return None

    domain = str(article.get("domain") or "").strip().lower()
    seen_at = parse_gdelt_date(article.get("seendate"))
    return {
        "id": canonical_url,
        "headline": headline[:1000],
        "source_name": domain or "Unknown source",
        "source_url": source_url,
        "canonical_url": canonical_url,
        "published_at": None,
        "discovered_at": seen_at,
        "collected_at": collected_at,
        "company_names": [],
        "symbols": [],
        "sectors": [],
        "event_type": "unclassified",
        "verification_status": "discovery_only",
        "market_impact": "not_assessed",
        "provider": "GDELT DOC 2.0",
    }


def post_batch(items: list[dict], token: str) -> dict:
    body = json.dumps({"items": items}, ensure_ascii=False).encode("utf-8")
    request = Request(
        f"{EAGLEEYE_API_URL}/api/news",
        data=body,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )

    for attempt in range(MAX_RETRIES):
        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                result = read_json_response(response)
            if "inserted" not in result:
                raise RuntimeError(f"Cloudflare API returned an unexpected response: {result}")
            return result
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code in {400, 401, 403, 404}:
                raise RuntimeError(
                    f"Cloudflare API rejected the batch (HTTP {exc.code}): {detail}"
                ) from exc
            if attempt == MAX_RETRIES - 1:
                raise RuntimeError(
                    f"Cloudflare API failed after retries (HTTP {exc.code}): {detail}"
                ) from exc
            time.sleep(3 * (attempt + 1))
        except (URLError, TimeoutError) as exc:
            if attempt == MAX_RETRIES - 1:
                raise RuntimeError(f"Cloudflare API connection failed: {exc}") from exc
            time.sleep(3 * (attempt + 1))

    raise RuntimeError("Cloudflare API request exhausted retries")


def main() -> None:
    token = os.environ.get("EAGLEEYE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing EAGLEEYE_TOKEN GitHub Actions secret")

    started_at = utc_now()
    articles = fetch_articles()
    normalized = []
    seen = set()

    for article in articles:
        item = normalize_article(article, started_at)
        if item and item["canonical_url"] not in seen:
            seen.add(item["canonical_url"])
            normalized.append(item)

    log.info("GDELT returned %s articles; %s valid unique headlines", len(articles), len(normalized))

    totals = {"received": 0, "inserted": 0, "duplicates": 0}
    for offset in range(0, len(normalized), BATCH_SIZE):
        result = post_batch(normalized[offset:offset + BATCH_SIZE], token)
        for key in totals:
            totals[key] += int(result.get(key, 0))
        log.info("Cloudflare batch result: %s", result)

    log.info(
        "Collection complete: received=%s inserted=%s duplicates=%s",
        totals["received"], totals["inserted"], totals["duplicates"],
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Collector stopped: %s", exc)
        sys.exit(1)
