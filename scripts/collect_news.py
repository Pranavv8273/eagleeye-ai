
#!/usr/bin/env python3
"""EagleEye AI — persistent Indian-market news discovery collector."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import (
    parse_qsl,
    urlencode,
    urlsplit,
    urlunsplit,
)
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "data" / "news.json"

API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
USER_AGENT = "EagleEyeAI-NewsCollector/1.0 (public research project)"
MAX_RECORDS = 250
MAX_HISTORY = 5000
REQUEST_TIMEOUT = 25
MAX_RETRIES = 4

QUERIES = [
    '("NSE" OR "BSE" OR "Nifty" OR "Sensex" OR "Indian stocks" OR "Indian shares")',
    '("SEBI" OR "RBI" OR "India corporate results" OR "India earnings" OR "India order win")',
]

TRACKING_PARAMS = {
    "fbclid", "gclid", "mc_cid", "mc_eid",
    "ref", "source", "utm_campaign", "utm_medium",
    "utm_source", "utm_term",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("eagleeye.news")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_gdelt_date(value: str | None) -> str | None:
    """GDELT seendate is discovery/seen time, not publisher publication time."""
    if not value:
        return None

    try:
        parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ")
        return parsed.replace(tzinfo=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def canonicalize_url(value: str) -> str | None:
    try:
        parts = urlsplit(value.strip())

        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return None

        host = parts.hostname.lower()
        if parts.port:
            host = f"{host}:{parts.port}"

        query = [
            (key, val)
            for key, val in parse_qsl(parts.query, keep_blank_values=True)
            if key.lower() not in TRACKING_PARAMS
        ]

        path = re.sub(r"/+$", "", parts.path) or "/"

        return urlunsplit((
            parts.scheme.lower(),
            host,
            path,
            urlencode(sorted(query)),
            "",
        ))
    except (ValueError, AttributeError):
        return None


def load_existing() -> dict:
    if not DATA_FILE.exists():
        return {
            "schema_version": 1,
            "generated_at": None,
            "provider": "GDELT DOC 2.0",
            "items": [],
            "collection": {},
        }

    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ValueError("Invalid news archive structure")
        return data
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise RuntimeError(f"Cannot safely read existing archive: {exc}") from exc


def fetch_query(query: str) -> list[dict]:
    from urllib.parse import urlencode

    params = {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": str(MAX_RECORDS),
        "timespan": "24h",
        "sort": "DateDesc",
    }

    url = f"{API_URL}?{urlencode(params)}"
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )

    for attempt in range(MAX_RETRIES):
        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                if response.status != 200:
                    raise RuntimeError(f"GDELT HTTP status {response.status}")

                payload = json.loads(response.read().decode("utf-8"))

            articles = payload.get("articles", [])
            if not isinstance(articles, list):
                raise ValueError("Unexpected GDELT response structure")

            return articles

        except HTTPError as exc:
            retryable = exc.code in {429, 500, 502, 503, 504}
            if not retryable or attempt == MAX_RETRIES - 1:
                raise

            delay = min(60, 10 * (2 ** attempt))
            log.warning("GDELT HTTP %s; retrying in %s seconds", exc.code, delay)
            time.sleep(delay)

        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            if attempt == MAX_RETRIES - 1:
                raise

            delay = min(60, 5 * (2 ** attempt))
            log.warning("GDELT request failed: %s; retrying in %s seconds", exc, delay)
            time.sleep(delay)

    raise RuntimeError("GDELT request exhausted retries")


def normalize_article(article: dict, collected_at: str) -> dict | None:
    title = " ".join(str(article.get("title") or "").split())
    original_url = str(article.get("url") or "").strip()
    canonical_url = canonicalize_url(original_url)

    if not title or not canonical_url:
        return None

    domain = str(article.get("domain") or "").strip().lower()
    seen_at = parse_gdelt_date(article.get("seendate"))

    return {
        "id": canonical_url,
        "headline": title,
        "source_name": domain or "Unknown source",
        "source_domain": domain or None,
        "source_url": original_url,
        "canonical_url": canonical_url,
        "published_at": None,
        "gdelt_seen_at": seen_at,
        "collected_at": collected_at,
        "language": article.get("language"),
        "source_country": article.get("sourcecountry"),
        "companies": [],
        "symbols": [],
        "sectors": [],
        "event_type": "unclassified",
        "verification_status": "discovery_only",
        "market_impact": "not_assessed",
        "provider": "GDELT DOC 2.0",
    }


def collect() -> None:
    started_at = utc_now()
    archive = load_existing()

    existing_items = archive.get("items", [])
    by_id = {
        item.get("id"): item
        for item in existing_items
        if isinstance(item, dict) and item.get("id")
    }

    errors = []
    successful_queries = 0
    discovered = 0

    for index, query in enumerate(QUERIES):
        if index:
            # GDELT asks clients to avoid rapid repeated requests.
            time.sleep(6)

        try:
            articles = fetch_query(query)
            successful_queries += 1
            log.info("Query %s returned %s articles", index + 1, len(articles))

            for raw in articles:
                if not isinstance(raw, dict):
                    continue

                item = normalize_article(raw, started_at)
                if not item:
                    continue

                discovered += 1
                key = item["id"]

                if key in by_id:
                    previous = by_id[key]
                    previous["last_seen_at"] = started_at
                    previous["headline"] = item["headline"]
                else:
                    item["first_seen_at"] = started_at
                    item["last_seen_at"] = started_at
                    by_id[key] = item

        except Exception as exc:
            message = f"Query {index + 1}: {type(exc).__name__}: {exc}"
            errors.append(message)
            log.exception(message)

    if successful_queries == 0:
        raise RuntimeError("All news queries failed; existing archive was not changed")

    items = sorted(
        by_id.values(),
        key=lambda item: (
            item.get("gdelt_seen_at") or "",
            item.get("last_seen_at") or "",
        ),
        reverse=True,
    )[:MAX_HISTORY]

    result = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "provider": "GDELT DOC 2.0",
        "coverage": {
            "description": "News discovery only; not a complete market news feed.",
            "queries_configured": len(QUERIES),
            "queries_succeeded": successful_queries,
            "history_limit": MAX_HISTORY,
        },
        "collection": {
            "started_at": started_at,
            "completed_at": utc_now(),
            "new_discoveries": discovered,
            "unique_articles": len(items),
            "errors": errors,
            "status": "partial" if errors else "success",
        },
        "items": items,
    }

    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary_file = DATA_FILE.with_suffix(".json.tmp")

    temporary_file.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary_file, DATA_FILE)

    log.info(
        "Archive saved: %s unique articles; %s new discoveries",
        len(items),
        discovered,
    )


if __name__ == "__main__":
    try:
        collect()
    except Exception as exc:
        log.error("Collector stopped safely: %s", exc)
        sys.exit(1)
