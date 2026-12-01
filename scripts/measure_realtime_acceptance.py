"""Collect and report real-market acceptance evidence from a local workbench."""

from __future__ import annotations

import argparse
import json
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as market_time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
from zoneinfo import ZoneInfo

import pandas as pd
from exchange_calendars import __version__ as exchange_calendars_version

from a_share_quant.market.foreign_sessions import TIMEZONES, schedule
from a_share_quant.market.trading_calendar import AShareTradingCalendar, CalendarUnavailableError
from a_share_quant.storage.atomic_json import read_checked_json, write_checked_json
from a_share_quant.storage.project_storage import ProjectStoragePolicy
from a_share_quant.storage.prospective_ledger_store import _lock_file, _unlock_file

SHANGHAI = ZoneInfo("Asia/Shanghai")
INTERVAL = timedelta(seconds=15)
MAX_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 512 * 1024
SCHEMA_VERSION = 2


def intervals(market: str, session: date) -> list[tuple[datetime, datetime]]:
    if market == "CN":
        if not AShareTradingCalendar().is_session(session):
            return []
        windows = ((market_time(9, 30), market_time(11, 30)), (market_time(13), market_time(15)))
        return [(datetime.combine(session, start, SHANGHAI),
                 datetime.combine(session, stop, SHANGHAI)) for start, stop in windows]
    days = schedule(market, session.year)
    if pd.Timestamp(session) not in days.index:
        return []
    row = days.loc[session.isoformat()]
    if market == "HK" and row["break_start"] < row["break_end"]:
        return [(row["open"], row["break_start"]), (row["break_end"], row["close"])]
    return [(row["open"], row["close"])]


def sample_slots(windows: list[tuple[datetime, datetime]]) -> list[datetime]:
    slots = []
    for slot, finish in windows:
        while slot < finish:
            slots.append(slot.astimezone(timezone.utc))
            slot += INTERVAL
    return slots


def accept_point(market: str, body: dict) -> dict:
    if market == "CN":
        stage = body["stages"]["realtime"]
        needed, fresh = stage["priority_required"], stage["priority_fresh"]
        in_session = stage["session"] == "OPEN"
        point = {
            "status": stage["status"], "session": stage["session"],
            "scheduler_session": stage.get("scheduler_session"),
            "error_code": stage.get("error_code"),
            "request_ms": stage.get("priority_request_ms"),
            "quote_age_seconds": stage.get("data_age_seconds"),
            "source": stage.get("source"),
            "priority_sources": stage.get("priority_sources", []),
            "priority_cohort": stage.get("priority_cohort"),
            "maximum_age_seconds": stage.get("maximum_age_seconds"),
        }
    else:
        needed, fresh = body["requested"], body["fresh_count"]
        in_session = body["status"] == "OK"
        point = {
            "status": body["status"], "request_ms": body.get("request_elapsed_ms"),
            "quote_age_seconds": body.get("oldest_fresh_seconds"),
            "source": body.get("source"), "priority_cohort": body.get("priority_cohort"),
            "maximum_age_seconds": body.get("maximum_age_seconds"),
        }
    if type(needed) is not int or type(fresh) is not int or not 0 <= fresh <= needed:
        raise ValueError("invalid quote coverage counts")
    return {
        **point, "required": needed, "fresh": fresh, "runtime_version": body.get("runtime_version"),
        "passed": in_session and needed > 0 and fresh * 100 >= needed * 95,
    }


def run_profile(market: str, revision: str) -> dict:
    calendar = (
        AShareTradingCalendar().metadata()["sha256"]
        if market == "CN" else f"exchange-calendars:{exchange_calendars_version}"
    )
    return {
        "collector_revision": revision,
        "calendar_revision": calendar,
        "interval_seconds": int(INTERVAL.total_seconds()),
        "maximum_age_seconds": 60 if market == "CN" else 90,
    }


def summarize_session(document: dict) -> dict:
    points = document["samples"]
    profile = document["profile"]
    observed = [point for point in points if point.get("required") is not None]
    versions = {point.get("runtime_version") for point in observed}
    ages = {point.get("maximum_age_seconds") for point in observed}
    cohorts = {point.get("priority_cohort") for point in observed}
    sources = {
        source for point in observed
        for source in (point.get("priority_sources") or [point.get("source")])
        if source
    }
    comparable = (
        len(versions) == 1 and None not in versions
        and ages == {profile["maximum_age_seconds"]}
        and len(cohorts) == 1 and None not in cohorts
        and bool(sources)
    )
    passed = sum(point["passed"] for point in points)
    complete = len(points) == document["expected"]
    return {
        **document, "complete": complete, "comparable": comparable,
        "passed": passed, "observed": len(observed),
        "runtime_versions": sorted(version for version in versions if version),
        "priority_cohorts": sorted(cohort for cohort in cohorts if cohort),
        "sources": sorted(sources),
        "target_met": (complete and comparable and document["expected"] > 0
                       and passed * 100 >= document["expected"] * 95),
    }


def summarize_report(market: str, evidence: list[dict]) -> dict:
    rows = sorted(evidence, key=lambda item: item["session"])[-3:]
    dates = [date.fromisoformat(item["session"]) for item in rows]
    current = all(row.get("schema_version") == SCHEMA_VERSION for row in rows)
    consecutive = False
    comparable = False
    if len(dates) == 3 and len(set(dates)) == 3:
        try:
            expected = [dates[0] + timedelta(days=offset)
                        for offset in range((dates[-1] - dates[0]).days + 1)]
            consecutive = [day for day in expected if intervals(market, day)] == dates
        except CalendarUnavailableError:
            consecutive = False
    if current and rows:
        first = rows[0]
        comparable = all(
            row.get("market") == market and row.get("comparable") and row.get("complete")
            and row.get("profile") == first.get("profile")
            and row.get("runtime_versions") == first.get("runtime_versions")
            and (market == "CN" or row.get("priority_cohorts") == first.get("priority_cohorts"))
            for row in rows
        )
    return {
        "market": market, "consecutive": consecutive, "comparable": comparable,
        "profile": rows[-1].get("profile") if rows and comparable else None,
        "target_met": consecutive and comparable and all(row["target_met"] for row in rows),
        "sessions": [{
            **{key: row.get(key) for key in (
                "session", "passed", "expected", "observed", "target_met",
                "runtime_versions", "sources", "priority_cohorts",
            )},
            "legacy_unversioned": row.get("schema_version") != SCHEMA_VERSION,
        } for row in rows],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--session", type=date.fromisoformat)
    choice.add_argument("--report", action="store_true")
    choice.add_argument("--watch", type=int, metavar="SESSIONS")
    parser.add_argument("--market", choices=("CN", "HK", "US"), default="CN")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("expected a valid port")
    root = Path(__file__).resolve().parents[1]
    policy = ProjectStoragePolicy(root)
    prefix = "realtime-" if args.market == "CN" else f"realtime-{args.market}-"
    directory = policy.revalidate(".runtime/acceptance")
    if args.report:
        files = sorted(directory.glob(prefix + "20??-??-??.json"), reverse=True)
        evidence = [read_checked_json(policy.revalidate(item), maximum_bytes=MAX_BYTES)
                    for item in files[:3]]
        result = summarize_report(args.market, evidence)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["target_met"] else 1

    def session_path(day: date) -> Path:
        return policy.revalidate(directory / f"{prefix}{day}.json")

    if args.watch is not None:
        if not 1 <= args.watch <= 3:
            parser.error("watch supports one to three complete sessions")
        zone = ZoneInfo(TIMEZONES.get(args.market, "Asia/Shanghai"))
        current = datetime.now(zone)
        days = []
        for offset in range(30):
            day = current.date() + timedelta(days=offset)
            try:
                windows = intervals(args.market, day)
            except CalendarUnavailableError:
                break
            output = session_path(day)
            can_resume = output.with_suffix(".progress.json").is_file()
            if windows and not output.exists() and (
                windows[0][0] + INTERVAL > current or (can_resume and windows[-1][1] > current)
            ):
                days.append(day)
            if len(days) == args.watch:
                break
        if len(days) != args.watch:
            parser.error("the verified calendar does not cover the requested sessions")
    else:
        days = [args.session]
    from workbench_code_fingerprint import code_fingerprint

    profile = run_profile(args.market, code_fingerprint(root))
    results = []
    for day in days:
        try:
            windows = intervals(args.market, day)
            if not windows:
                parser.error("the selected day has no verified session")
            result = measure(args.market, day, args.port, windows, session_path(day), profile)
            results.append(result)
        except (CalendarUnavailableError, OSError, ValueError) as exc:
            parser.error(str(exc))
    return 0 if all(results) else 1


def measure(
    market: str, day: date, port: int, windows: list[tuple[datetime, datetime]],
    output: Path, profile: dict,
) -> bool:
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = output.with_suffix(".lock")
    if lock.is_symlink():
        raise ValueError("invalid acceptance lock")
    with lock.open("a+b") as handle:
        _lock_file(handle, timeout_seconds=1)
        try:
            return collect_session(market, day, port, windows, output, profile)
        finally:
            _unlock_file(handle)


def collect_session(
    market: str, day: date, port: int, windows: list[tuple[datetime, datetime]],
    output: Path, profile: dict,
) -> bool:
    slots = sample_slots(windows)
    checkpoint = output.with_suffix(".progress.json")
    record = {
        "schema_version": SCHEMA_VERSION, "market": market, "session": day.isoformat(),
        "profile": profile, "expected": len(slots),
    }
    if output.exists():
        raise ValueError("an acceptance result already exists for this session")
    if checkpoint.exists():
        saved = read_checked_json(checkpoint, maximum_bytes=MAX_BYTES)
        if any(saved.get(key) != value for key, value in record.items()):
            raise ValueError("acceptance checkpoint has different market, calendar or version")
        points = saved["samples"]
        if not isinstance(points, list) or [point["at"] for point in points] != [
            slot.isoformat() for slot in slots[:len(points)]
        ]:
            raise ValueError("acceptance checkpoint does not match the expected sample slots")
    else:
        if datetime.now(timezone.utc) >= slots[0] + INTERVAL:
            raise ValueError("start before or within 15 seconds of a verified opening")
        points = []
        write_checked_json(checkpoint, {**record, "samples": points}, maximum_bytes=MAX_BYTES)

    route = f"http://127.0.0.1:{port}/api/workflow/health"
    if market != "CN":
        route = f"http://127.0.0.1:{port}/api/foreign/quotes?market={market}"
    http = build_opener(ProxyHandler({}))
    for slot in slots[len(points):]:
        wait = (slot - datetime.now(timezone.utc)).total_seconds()
        if wait > 0:
            time.sleep(wait)
        point = {"at": slot.isoformat(), "status": "NOT_OBSERVED", "passed": False}
        if datetime.now(timezone.utc) < slot + INTERVAL:
            try:
                with http.open(route, timeout=5) as response:
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ValueError("workbench response exceeded size limit")
                point.update(accept_point(market, json.loads(raw)))
            except TimeoutError:
                point["status"] = "REQUEST_TIMEOUT"
            except OSError:
                point["status"] = "WORKBENCH_UNAVAILABLE"
            except (ValueError, KeyError, TypeError):
                point["status"] = "INVALID_RESPONSE"
        points.append(point)
        write_checked_json(checkpoint, {**record, "samples": points}, maximum_bytes=MAX_BYTES)

    result = summarize_session({**record, "samples": points})
    write_checked_json(output, result, maximum_bytes=MAX_BYTES)
    checkpoint.unlink()
    print(
        f"{market} {day}: {result['passed']}/{len(slots)} eligible, "
        f"target_met={result['target_met']}", flush=True,
    )
    return result["target_met"]


if __name__ == "__main__":
    raise SystemExit(main())
