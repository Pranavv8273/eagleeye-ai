#!/usr/bin/env python3
"""EagleEye AI — collect public Indian market/regulatory headlines into private Cloudflare D1.

Uses publisher RSS feeds first, plus NSE equity and Nifty 500 reference files when
available. GDELT is deliberately not required because its DOC endpoint rate-limited
the scheduled collector. Headlines remain discovery-only:
they are not verified facts or trading signals.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from news_intelligence import NSE_EQUITY_MASTER_URLS, NSE_NIFTY500_URLS, enrich, parse_nifty500_industries, parse_nse_equity_master

EAGLEEYE_API_URL = "https://eagleeye-api.pranavkangude07.workers.dev"
USER_AGENT = "EagleEyeAI-NewsCollector/1.0 (+personal research)"
REQUEST_TIMEOUT = 20
BATCH_SIZE = 80
MAX_ITEMS_PER_RUN = 80
MAX_ITEMS_PER_FEED = 60

# Official feeds first, followed by publishers that provide RSS for personal,
# non-commercial reading. Feed failure is isolated; other feeds still run.
FEEDS = [
    ("NSE", "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml", "official"),
    ("RBI Press Releases", "https://www.rbi.org.in/pressreleases_rss.xml", "official"),
    ("RBI Notifications", "https://www.rbi.org.in/notifications_rss.xml", "official"),
    ("RBI Speeches", "https://www.rbi.org.in/speeches_rss.xml", "official"),
    ("RBI Tenders", "https://www.rbi.org.in/tenders_rss.xml", "official"),
    ("RBI Publications", "https://www.rbi.org.in/Publication_rss.xml", "official"),
    ("SEBI", "https://www.sebi.gov.in/sebirss.xml", "official"),
    ("Economic Times Markets", "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms", "publisher"),
    ("Mint Markets", "https://www.livemint.com/rss/markets", "publisher"),
    ("Zerodha Pulse", "https://pulse.zerodha.com/feed.php", "aggregator"),
]

TRACKING_PARAMS = {
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source",
    "utm_campaign", "utm_medium", "utm_source", "utm_term",
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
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


def child_text(element: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in list(element):
        local = child.tag.rsplit("}", 1)[-1].lower()
        if local in wanted:
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return ""


def parse_date(value: str) -> str | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")
        except (TypeError, ValueError):
            return None


def fetch_feed(name: str, url: str, feed_type: str, collected_at: str, company_master: dict) -> list[dict]:
    request = Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
    })
    with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        raw = response.read(3_000_000)
    root = ET.fromstring(raw)
    entries = [
        node for node in root.iter()
        if node.tag.rsplit("}", 1)[-1].lower() in {"item", "entry"}
    ]

    items = []
    for entry in entries[:MAX_ITEMS_PER_FEED]:
        title = child_text(entry, "title")
        link = child_text(entry, "link")
        if not link:
            for child in list(entry):
                if child.tag.rsplit("}", 1)[-1].lower() == "link":
                    link = child.attrib.get("href", "").strip()
                    if link:
                        break
        link = link.strip()
        canonical = canonicalize_url(link)
        if not title or not canonical:
            continue

        date_text = child_text(entry, "pubdate", "published", "updated", "date")
        published = parse_date(date_text)
        item = {
            "id": canonical,
            "headline": " ".join(title.split())[:1000],
            "source_name": name,
            "source_url": link,
            "canonical_url": canonical,
            "published_at": published,
            "discovered_at": collected_at,
            "collected_at": collected_at,
            "company_names": [],
            "symbols": [],
            "sectors": [],
            "event_type": "unclassified",
            "verification_status": "discovery_only",
            "market_impact": "not_assessed",
            "provider": f"RSS:{feed_type}",
        }
        items.append(enrich(item, company_master))
    return items


def select_items_for_storage(items: list[dict], limit: int = MAX_ITEMS_PER_RUN) -> tuple[list[dict], int]:
    """Deduplicate, then prioritize newest headlines with official-source tie breaks."""
    unique: dict[str, dict] = {}
    for item in items:
        canonical = item.get("canonical_url")
        if canonical:
            unique.setdefault(canonical, item)
    selected = list(unique.values())
    source_priority = {"RSS:official": 3, "RSS:publisher": 2, "RSS:aggregator": 1}
    selected.sort(
        key=lambda item: (item.get("published_at") or "", source_priority.get(item.get("provider"), 0)),
        reverse=True,
    )
    return selected[:max(0, limit)], len(selected)


def read_json_response(response) -> dict:
    raw = response.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Cloudflare API returned non-JSON: {raw[:180]!r}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Cloudflare API returned an unexpected JSON structure")
    return payload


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
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            result = read_json_response(response)
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Cloudflare API rejected batch (HTTP {exc.code}): {detail}") from exc
    if "inserted" not in result:
        raise RuntimeError(f"Cloudflare API response missing inserted count: {result}")
    return result


def main() -> None:
    token = os.environ.get("EAGLEEYE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing EAGLEEYE_TOKEN GitHub Actions secret")

    collected_at = utc_now()
    all_items: list[dict] = []
    successful_feeds = 0
    company_master = {}
    for master_url in NSE_EQUITY_MASTER_URLS:
        try:
            request = Request(master_url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/csv,application/octet-stream,*/*",
            })
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                raw_master = response.read(5_000_000).decode("utf-8-sig", errors="replace")
            company_master = parse_nse_equity_master(raw_master)
            log.info("NSE equity master loaded from %s: %s EQ-series companies",
                     urlsplit(master_url).hostname, len(company_master))
            break
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeError) as exc:
            log.warning("NSE equity master host failed (%s): %s",
                        urlsplit(master_url).hostname, exc)

    industry_map = {}
    for industry_url in NSE_NIFTY500_URLS:
        try:
            request = Request(industry_url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/csv,application/octet-stream,*/*",
            })
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                raw_industries = response.read(2_000_000).decode("utf-8-sig", errors="replace")
            industry_map = parse_nifty500_industries(raw_industries)
            log.info("NSE Nifty 500 industry map loaded: %s companies",
                     len(industry_map))
            break
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeError) as exc:
            log.warning("NSE Nifty 500 industry host failed (%s): %s",
                        urlsplit(industry_url).hostname, exc)

    for symbol, industry in industry_map.items():
        if symbol in company_master:
            company_master[symbol]["sector"] = industry

    for name, url, feed_type in FEEDS:
        try:
            items = fetch_feed(name, url, feed_type, collected_at, company_master)
            successful_feeds += 1
            all_items.extend(items)
            log.info("%s feed: %s headlines", name, len(items))
        except (HTTPError, URLError, TimeoutError, ET.ParseError, OSError, ValueError) as exc:
            log.warning("%s feed unavailable: %s", name, exc)

    if successful_feeds == 0:
        raise RuntimeError("Every RSS source failed; nothing was sent to Cloudflare")

    selected, unique_count = select_items_for_storage(all_items)
    log.info("RSS collection: feeds_ok=%s headlines=%s unique=%s selected=%s omitted=%s",
             successful_feeds, len(all_items), unique_count, len(selected), max(0, unique_count - len(selected)))

    totals = {"received": 0, "inserted": 0, "duplicates": 0}
    for offset in range(0, len(selected), BATCH_SIZE):
        try:
            result = post_batch(selected[offset:offset + BATCH_SIZE], token)
        except RuntimeError as exc:
            if "exceeded D1's free tier daily row write limit" in str(exc):
                log.warning("Cloudflare D1 free-tier daily write quota reached; stopping this run gracefully.")
                break
            raise
        for key in totals:
            totals[key] += int(result.get(key, 0))
        log.info("Cloudflare batch result: %s", result)

    log.info("Collection complete: received=%s inserted=%s duplicates=%s",
             totals["received"], totals["inserted"], totals["duplicates"])


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log.error("Collector stopped: %s", exc)
        sys.exit(1)
