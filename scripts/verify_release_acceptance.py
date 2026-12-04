"""Verify an exported, aggregate A-share and Hong Kong acceptance report before tagging stable."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from measure_realtime_acceptance import intervals, run_profile, sample_slots
from workbench_code_fingerprint import code_fingerprint

ROOT = Path(__file__).resolve().parents[1]


def verify_market(market: str, report: dict, version: str, revision: str) -> None:
    profile = run_profile(market, revision)
    if (report.get("market") != market or report.get("profile") != profile
            or report.get("target_met") is not True):
        raise ValueError(f"{market}: three-session evidence is missing or belongs to another build")
    sessions = report["sessions"]
    if len(sessions) != 3:
        raise ValueError(f"{market}: expected exactly three complete sessions")
    last = None
    cohorts: set[str] = set()
    for row in sessions:
        day = date.fromisoformat(row["session"])
        if last is not None:
            following = last + timedelta(days=1)
            while following < day and not intervals(market, following):
                following += timedelta(days=1)
            if day <= last or following != day:
                raise ValueError(f"{market}: sessions must be consecutive and ordered")
        expected = len(sample_slots(intervals(market, day)))
        if (
            not expected or row["expected"] != expected
            or row.get("legacy_unversioned") is not False
            or row.get("runtime_versions") != [version] or row.get("target_met") is not True
            or not 0 <= row["passed"] <= row["observed"] <= expected
            or row["passed"] * 100 < expected * 95
            or not row.get("sources") or len(row.get("priority_cohorts", [])) != 1
        ):
            raise ValueError(f"{market} {day}: incomplete or incompatible real-market evidence")
        cohorts.update(row["priority_cohorts"])
        last = day
    if market == "HK" and len(cohorts) != 1:
        raise ValueError("HK: acceptance requires the same symbol cohort across all three sessions")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    revision = code_fingerprint(ROOT)
    data = json.loads(args.evidence.read_text(encoding="utf-8"))
    for market in ("CN", "HK"):
        verify_market(market, data[market], args.version, revision)
    print(f"Verified three complete real-market sessions per market for {args.version}")


if __name__ == "__main__":
    main()
