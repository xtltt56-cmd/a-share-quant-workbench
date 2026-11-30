"""Measure or report complete realtime sessions from the local workbench."""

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

from a_share_quant.market.foreign_sessions import TIMEZONES, schedule
from a_share_quant.market.trading_calendar import AShareTradingCalendar
from a_share_quant.storage.atomic_json import read_checked_json, write_checked_json
from a_share_quant.storage.project_storage import ProjectStoragePolicy

SHANGHAI = ZoneInfo("Asia/Shanghai")
INTERVAL = timedelta(seconds=15)
MAX_BYTES = 512 * 1024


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


def accept_point(market: str, body: dict) -> dict:
    if market == "CN":
        stage = body["stages"]["realtime"]
        needed, fresh = stage["priority_required"], stage["priority_fresh"]
        return {
            "status": stage["status"], "required": needed, "fresh": fresh,
            "request_ms": stage.get("priority_request_ms"),
            "quote_age_seconds": stage.get("data_age_seconds"),
            "passed": stage["session"] == "OPEN" and needed > 0 and fresh * 100 >= needed * 95,
        }
    needed, fresh = body["requested"], body["fresh_count"]
    return {
        "status": body["status"], "required": needed, "fresh": fresh,
        "request_ms": body.get("request_elapsed_ms"),
        "quote_age_seconds": body.get("oldest_fresh_seconds"),
        "passed": body["status"] == "OK" and needed > 0 and fresh * 100 >= needed * 95,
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
    policy = ProjectStoragePolicy(Path(__file__).resolve().parents[1])
    prefix = "realtime-" if args.market == "CN" else f"realtime-{args.market}-"
    if args.report:
        path = policy.revalidate(".runtime/acceptance")
        files = sorted(path.glob(prefix + "20*.json"), reverse=True)
        evidence = [read_checked_json(policy.revalidate(item), maximum_bytes=MAX_BYTES)
                    for item in files[:3]]
        target = len(evidence) == 3 and all(item["target_met"] for item in evidence)
        print(json.dumps({
            "market": args.market, "target_met": target,
            "sessions": [{key: item[key] for key in ("session", "passed", "expected", "target_met")}
                         for item in evidence],
        }))
        return 0 if target else 1
    if args.watch is not None:
        if not 1 <= args.watch <= 3:
            parser.error("watch supports one to three complete sessions")
        zone = ZoneInfo(TIMEZONES.get(args.market, "Asia/Shanghai"))
        current = datetime.now(zone)
        days = []
        for offset in range(30):
            day = current.date() + timedelta(days=offset)
            windows = intervals(args.market, day)
            if windows and windows[0][0] + INTERVAL > current:
                output = policy.revalidate(f".runtime/acceptance/{prefix}{day}.json")
                if not output.exists():
                    days.append(day)
            if len(days) == args.watch:
                break
        if len(days) != args.watch:
            parser.error("the verified calendar does not cover the requested sessions")
    else:
        days = [args.session]
    results = []
    for day in days:
        windows = intervals(args.market, day)
        if not windows or datetime.now(timezone.utc) >= windows[0][0] + INTERVAL:
            parser.error("start before or within 15 seconds of a verified opening")
        output = policy.revalidate(f".runtime/acceptance/{prefix}{day}.json")
        if output.exists():
            parser.error("an acceptance result already exists for this session")
        results.append(measure(args.market, day, args.port, windows, output))
    return 0 if all(results) else 1


def measure(market: str, day: date, port: int, windows: list, output: Path) -> bool:
    route = f"http://127.0.0.1:{port}/api/workflow/health"
    if market != "CN":
        route = f"http://127.0.0.1:{port}/api/foreign/quotes?market={market}"
    http = build_opener(ProxyHandler({}))
    points = []
    for slot, finish in windows:
        while slot < finish:
            wait = (slot - datetime.now(SHANGHAI)).total_seconds()
            if wait > 0:
                time.sleep(wait)
            point = {"at": slot.isoformat(), "status": "NOT_OBSERVED", "passed": False}
            try:
                if datetime.now(SHANGHAI) < slot + INTERVAL:
                    with http.open(route, timeout=5) as response:
                        point.update(accept_point(market, json.loads(response.read(MAX_BYTES))))
            except (OSError, ValueError, KeyError, TypeError):
                point["status"] = "WORKBENCH_UNAVAILABLE"
            points.append(point)
            slot += INTERVAL
    passed = sum(point["passed"] for point in points)
    result = {"market": market, "session": day.isoformat(), "passed": passed,
              "expected": len(points), "target_met": passed * 100 >= len(points) * 95,
              "samples": points}
    write_checked_json(output, result, maximum_bytes=MAX_BYTES)
    print(f"{market} {day}: {passed}/{len(points)} eligible, target_met={result['target_met']}",
          flush=True)
    return result["target_met"]


if __name__ == "__main__":
    raise SystemExit(main())
