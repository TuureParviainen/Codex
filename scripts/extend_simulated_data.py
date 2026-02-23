#!/usr/bin/env python3
"""Extend simulated results data while preserving generation rules.

Rules used for each result:
- run_id is unique and monotonically increasing: run-000001, run-000002, ...
- status is deterministic by index: success/failure/pending distribution via modulo
- score is an integer from 0-100
- duration_ms is an integer from 50-5000
- timestamp is ISO-8601 UTC and strictly increasing by 60 seconds
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA_PATH = Path("data/simulated_results.json")
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)


def status_for(index: int) -> str:
    if index % 10 in (0, 1):
        return "failure"
    if index % 10 == 2:
        return "pending"
    return "success"


def score_for(index: int, status: str) -> int:
    if status == "success":
        return 70 + (index % 31)  # 70-100
    if status == "pending":
        return 40 + (index % 30)  # 40-69
    return 5 + (index % 45)  # 5-49


def duration_for(index: int, status: str) -> int:
    if status == "success":
        return 100 + ((index * 37) % 1900)
    if status == "pending":
        return 500 + ((index * 53) % 2500)
    return 1000 + ((index * 67) % 3500)


def timestamp_for(index: int) -> str:
    ts = BASE_TIME + timedelta(seconds=index * 60)
    return ts.isoformat().replace("+00:00", "Z")


def generate_record(index: int) -> dict:
    status = status_for(index)
    return {
        "run_id": f"run-{index:06d}",
        "status": status,
        "score": score_for(index, status),
        "duration_ms": duration_for(index, status),
        "timestamp": timestamp_for(index),
    }


def validate(records: list[dict]) -> None:
    seen_ids: set[str] = set()
    previous_ts: datetime | None = None

    for idx, record in enumerate(records, start=1):
        required = {"run_id", "status", "score", "duration_ms", "timestamp"}
        missing = required - set(record)
        if missing:
            raise ValueError(f"record #{idx} missing keys: {sorted(missing)}")

        run_id = record["run_id"]
        if run_id in seen_ids:
            raise ValueError(f"duplicate run_id found: {run_id}")
        seen_ids.add(run_id)

        status = record["status"]
        if status not in {"success", "failure", "pending"}:
            raise ValueError(f"invalid status in {run_id}: {status}")

        score = record["score"]
        if not isinstance(score, int) or not (0 <= score <= 100):
            raise ValueError(f"invalid score in {run_id}: {score}")

        duration_ms = record["duration_ms"]
        if not isinstance(duration_ms, int) or not (50 <= duration_ms <= 5000):
            raise ValueError(f"invalid duration_ms in {run_id}: {duration_ms}")

        ts = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
        if previous_ts is not None and ts <= previous_ts:
            raise ValueError(f"timestamp not increasing at {run_id}")
        previous_ts = ts


def load_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_records(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)
        f.write("\n")


def extend_records(records: list[dict], add_count: int) -> list[dict]:
    start_index = len(records) + 1
    new_records = [generate_record(i) for i in range(start_index, start_index + add_count)]
    return records + new_records


def main() -> None:
    parser = argparse.ArgumentParser(description="Extend simulated results data")
    parser.add_argument("--add-count", type=int, default=500, help="How many records to append")
    parser.add_argument("--verify-only", action="store_true", help="Validate data without appending")
    args = parser.parse_args()

    records = load_records(DATA_PATH)
    validate(records)

    if args.verify_only:
        print(f"Validation passed: {len(records)} records")
        return

    if args.add_count < 1:
        raise ValueError("--add-count must be > 0")

    records = extend_records(records, args.add_count)
    validate(records)
    save_records(DATA_PATH, records)
    print(f"Appended {args.add_count} records. Total records: {len(records)}")


if __name__ == "__main__":
    main()
