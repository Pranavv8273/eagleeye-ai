"""Forward outcome measurement for historical paper candidates.

Uses subsequent unofficial 5-minute OHLCV bars. Reference-price outcomes are
research observations, not broker fills, executable P&L, or calibrated probabilities.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CANDLES_PATH = ROOT / "intraday-candles.json"
IST = ZoneInfo("Asia/Kolkata")
HORIZONS = (1, 2, 3, 6)


def parse_stamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Candle timestamps must include timezone information")
    return stamp


def candidate_signal_id(record: dict, item: dict) -> str:
    return "|".join((
        str(record.get("market_date_ist", "")),
        str(item.get("symbol", "")),
        str(item.get("direction", "")),
        str(item.get("latest_candle_at", "")),
    ))


def first_barrier(bars: list[dict], direction: str, stop: float, target: float) -> dict:
    for bar in bars:
        open_price = float(bar["open"])
        high, low = float(bar["high"]), float(bar["low"])
        if direction == "LONG" and open_price <= stop:
            return {"event": "STOP_GAP", "timestamp": bar["timestamp"], "ambiguous_same_bar": False}
        if direction == "LONG" and open_price >= target:
            return {"event": "TARGET_GAP", "timestamp": bar["timestamp"], "ambiguous_same_bar": False}
        if direction == "SHORT" and open_price >= stop:
            return {"event": "STOP_GAP", "timestamp": bar["timestamp"], "ambiguous_same_bar": False}
        if direction == "SHORT" and open_price <= target:
            return {"event": "TARGET_GAP", "timestamp": bar["timestamp"], "ambiguous_same_bar": False}
        stop_hit = low <= stop if direction == "LONG" else high >= stop
        target_hit = high >= target if direction == "LONG" else low <= target
        if stop_hit:
            return {"event": "STOP", "timestamp": bar["timestamp"],
                    "ambiguous_same_bar": bool(target_hit)}
        if target_hit:
            return {"event": "TARGET", "timestamp": bar["timestamp"],
                    "ambiguous_same_bar": False}
    return {"event": "NOT_REACHED", "timestamp": None, "ambiguous_same_bar": False}


def calculate_horizon_outcome(item: dict, bars: list[dict], horizon: int) -> dict | None:
    direction = str(item.get("direction", "")).upper()
    entry = float(item.get("entry_reference") or 0)
    stop = float(item.get("stop_loss") or 0)
    target = float(item.get("target_2R") or 0)
    if direction not in {"LONG", "SHORT"} or min(entry, stop, target) <= 0:
        return None
    signal_stamp = parse_stamp(item["latest_candle_at"])
    future = []
    previous_stamp = signal_stamp
    for bar in sorted(bars, key=lambda row: row["timestamp"]):
        stamp = parse_stamp(bar["timestamp"])
        local_stamp = stamp.astimezone(IST)
        if (stamp <= signal_stamp or local_stamp.date() != signal_stamp.astimezone(IST).date()
                or not time(9, 15) <= local_stamp.time() < time(15, 30)):
            continue
        # Do not silently treat missing 5-minute intervals as consecutive observations.
        if stamp - previous_stamp != timedelta(minutes=5):
            break
        future.append(bar)
        previous_stamp = stamp
    if len(future) < horizon:
        return None
    window = future[:horizon]
    sign = 1 if direction == "LONG" else -1
    # The next bar open is the first observable execution reference after the signal candle.
    execution_reference = float(window[0]["open"])
    closes = float(window[-1]["close"])
    high = max(float(bar["high"]) for bar in window)
    low = min(float(bar["low"]) for bar in window)
    favourable = (high - execution_reference) if direction == "LONG" else (execution_reference - low)
    adverse = (execution_reference - low) if direction == "LONG" else (high - execution_reference)
    barrier = first_barrier(window, direction, stop, target)
    return {
        "horizon_bars": horizon,
        "horizon_minutes": horizon * 5,
        "observed_through": window[-1]["timestamp"],
        "signal_close_reference": round(entry, 4),
        "reference_entry": round(execution_reference, 4),
        "reference_close": round(closes, 4),
        "directional_return_pct": round(sign * (closes / execution_reference - 1) * 100, 5),
        "max_favourable_excursion_pct": round(max(0.0, favourable) / execution_reference * 100, 5),
        "max_adverse_excursion_pct": round(max(0.0, adverse) / execution_reference * 100, 5),
        "first_barrier": barrier,
        "outcome_basis": "next 5-minute bar open reference; theoretical only, not executable fill",
        "provider": item.get("provider"),
    }


def build_outcome_events(journal_records: list[dict], candles_by_symbol: dict,
                         existing_keys: set[str]) -> list[dict]:
    events = []
    for record in journal_records:
        for instrument in record.get("instruments", []):
            symbol = instrument.get("symbol")
            raw_setups = instrument.get("raw_setups") or []
            if not raw_setups and instrument.get("decision") in {"LONG_CANDIDATE", "SHORT_CANDIDATE"}:
                raw_setups = [instrument]
            for raw in raw_setups:
                item = {
                    **raw,
                    "symbol": symbol,
                    "decision": raw.get("block_status", instrument.get("decision", "RAW_SETUP")),
                    "latest_candle_at": instrument.get("latest_candle_at"),
                    "provider": instrument.get("provider"),
                    "confluence_score": instrument.get("confluence_score"),
                    "score_type": instrument.get("score_type"),
                }
                signal_id = candidate_signal_id(record, item)
                for horizon in HORIZONS:
                    key = f"{signal_id}|{horizon}"
                    if key in existing_keys:
                        continue
                    outcome = calculate_horizon_outcome(item, candles_by_symbol.get(symbol, []), horizon)
                    if outcome is None:
                        continue
                    events.append({
                        "outcome_id": key,
                        "signal_id": signal_id,
                        "scan_id": record.get("scan_id"),
                        "market_date_ist": record.get("market_date_ist"),
                        "symbol": symbol,
                        "direction": item.get("direction"),
                        "decision": item.get("decision"),
                        "confluence_score": item.get("confluence_score"),
                        "score_type": item.get("score_type"),
                        **outcome,
                        "warning": "Unofficial Yahoo candles; reference-price observation, not a fill or calibrated probability.",
                    })
                    existing_keys.add(key)
    return events


def run_outcome_measurement(journal_path: Path, candles_path: Path, outcomes_path: Path) -> dict:
    journal_records = [json.loads(line) for line in journal_path.read_text().splitlines() if line.strip()]
    candles_by_symbol = json.loads(candles_path.read_text())
    existing_keys = set()
    if outcomes_path.exists():
        for line in outcomes_path.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            existing_keys.add(row["outcome_id"])
    events = build_outcome_events(journal_records, candles_by_symbol, existing_keys)
    outcomes_path.parent.mkdir(parents=True, exist_ok=True)
    with outcomes_path.open("a", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
    return {
        "status": "APPENDED" if events else "NO_MATURED_OUTCOMES",
        "new_outcomes": len(events),
        "total_outcomes": len(existing_keys) + len(events),
        "horizons_minutes": list(HORIZONS[i] * 5 for i in range(len(HORIZONS))),
        "outcomes_file": str(outcomes_path),
        "warning": "No candidate outcomes are invented when forward candles are missing.",
    }


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python paper_outcomes.py <daily-scan-journal-jsonl-path> <daily-outcomes-jsonl-path>")
    journal_path = Path(sys.argv[1])
    outcomes_path = Path(sys.argv[2])
    if not journal_path.is_absolute():
        journal_path = ROOT / journal_path
    if not outcomes_path.is_absolute():
        outcomes_path = ROOT / outcomes_path
    print(json.dumps(run_outcome_measurement(journal_path, CANDLES_PATH, outcomes_path), ensure_ascii=False))


if __name__ == "__main__":
    main()
