"""Append-only audit journal for each scheduled EagleEye paper scan.

The journal records WAIT decisions as well as candidates. It is an audit trail,
not an execution ledger or a claim of live/complete market data.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = ROOT / "intraday-state.json"
IST = ZoneInfo("Asia/Kolkata")


def build_scan_record(state: dict) -> dict:
    generated = datetime.fromisoformat(str(state["generated_at"]).replace("Z", "+00:00"))
    if generated.tzinfo is None:
        raise ValueError("generated_at must include a timezone")
    generated_ist = generated.astimezone(IST)
    results = state.get("results")
    if not isinstance(results, list):
        raise ValueError("state.results must be a list")
    instruments = []
    for item in results:
        if not isinstance(item, dict) or not item.get("symbol"):
            continue
        instruments.append({
            "symbol": str(item["symbol"]),
            "decision": item.get("decision", "WAIT"),
            "direction": item.get("direction"),
            "reason": item.get("reason"),
            "data_status": item.get("data_status"),
            "provider": item.get("provider"),
            "candles_received": item.get("candles_received", 0),
            "latest_candle_at": item.get("latest_candle_at"),
            "retrieved_at": item.get("retrieved_at"),
            "probability": item.get("probability"),
            "confluence_score": item.get("confluence_score"),
            "score_type": item.get("score_type"),
            "entry_reference": item.get("entry_reference"),
            "stop_loss": item.get("stop_loss"),
            "target_2R": item.get("target_2R"),
            "quantity": item.get("quantity"),
            "planned_risk": item.get("planned_risk"),
            "expected_net_target_profit": item.get("expected_net_target_profit"),
            "worst_case_stop_net_loss": item.get("worst_case_stop_net_loss"),
            "metrics": item.get("metrics"),
            "long_evaluation": item.get("long_evaluation"),
            "short_evaluation": item.get("short_evaluation"),
            "raw_setups": item.get("raw_setups", []),
        })
    return {
        "scan_id": generated.isoformat(),
        "generated_at_utc": generated.isoformat(),
        "market_date_ist": generated_ist.date().isoformat(),
        "mode": state.get("mode"),
        "provider_warning": state.get("source_warning"),
        "automation_warning": state.get("automation_warning"),
        "universe_source": state.get("universe_source"),
        "universe_configured": state.get("universe_configured"),
        "universe_fetched": state.get("universe_fetched"),
        "market_regime": state.get("market_regime"),
        "index_surveillance": state.get("index_surveillance"),
        "market_breadth": state.get("market_breadth"),
        "fetch_errors": state.get("fetch_errors", {}),
        "instrument_count": len(instruments),
        "candidate_count": sum(x["decision"] in {"LONG_CANDIDATE", "SHORT_CANDIDATE"} for x in instruments),
        "raw_setup_count": sum(len(x.get("raw_setups", [])) for x in instruments),
        "cost_blocked_setup_count": sum(1 for x in instruments for setup in x.get("raw_setups", [])
                                        if setup.get("block_status") == "COST_BLOCKED"),
        "wait_count": sum(x["decision"] == "WAIT" for x in instruments),
        "instruments": instruments,
    }


def append_scan(state_path: Path, journal_path: Path) -> dict:
    state = json.loads(state_path.read_text())
    record = build_scan_record(state)
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    existing_ids = set()
    if journal_path.exists():
        for line in journal_path.read_text().splitlines():
            if not line.strip():
                continue
            try:
                existing_ids.add(json.loads(line).get("scan_id"))
            except json.JSONDecodeError as exc:
                raise ValueError("Existing journal contains invalid JSON; refusing to append.") from exc
    if record["scan_id"] in existing_ids:
        status = "DUPLICATE_SKIPPED"
    else:
        with journal_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n")
        status = "APPENDED"
    summary = {
        "status": status,
        "scan_id": record["scan_id"],
        "market_date_ist": record["market_date_ist"],
        "instrument_count": record["instrument_count"],
        "candidate_count": record["candidate_count"],
        "raw_setup_count": record["raw_setup_count"],
        "cost_blocked_setup_count": record["cost_blocked_setup_count"],
        "wait_count": record["wait_count"],
        "journal_file": str(journal_path),
        "warning": "Append-only scan audit; paper decisions only. No broker fills or realised P&L are inferred.",
    }
    state["journal"] = summary
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    return summary


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python paper_journal.py <journal-jsonl-path>")
    path = Path(sys.argv[1])
    if not path.is_absolute():
        path = ROOT / path
    print(json.dumps(append_scan(STATE_PATH, path), ensure_ascii=False))


if __name__ == "__main__":
    main()
