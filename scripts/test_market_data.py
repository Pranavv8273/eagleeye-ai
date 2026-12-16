"""Tests for market-data parsing and event-study calculations."""
import unittest
from datetime import datetime, timedelta, timezone

from market_data import parse_chart_payload
from event_study import event_reaction


def chart_payload(count=25):
    base = datetime(2025, 10, 9, tzinfo=timezone.utc)
    timestamps = [int((base + timedelta(days=i)).timestamp()) for i in range(count)]
    values = list(range(100, 100 + count))
    return {
        "chart": {"result": [{
            "timestamp": timestamps,
            "indicators": {
                "quote": [{"open": values, "high": [v + 2 for v in values],
                           "low": [v - 1 for v in values], "close": [v + 1 for v in values],
                           "volume": [1000 + i for i in range(count)]}],
                "adjclose": [{"adjclose": [v + 0.5 for v in values]}],
            },
        }], "error": None}
    }
