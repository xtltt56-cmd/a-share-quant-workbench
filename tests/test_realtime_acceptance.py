from datetime import datetime, timedelta, timezone

from a_share_quant.storage.atomic_json import read_checked_json, write_checked_json
from a_share_quant.workbench.service import WorkbenchService
from scripts import measure_realtime_acceptance as acceptance


def test_workflow_health_resolves_exchange_clock_independently_of_scheduler_tick():
    now = datetime(2026, 12, 1, 1, 30, 10, tzinfo=timezone.utc)
    service = WorkbenchService(allow_network=False, clock=lambda: now)
    service.state.session = "PRE_MARKET"

    realtime = service.workflow_health()["stages"]["realtime"]

    assert realtime["session"] == "OPEN"
    assert realtime["scheduler_session"] == "PRE_MARKET"
    assert realtime["priority_fresh"] == 0


def good_point(at, *, cohort="listed-basket"):
    return {
        "at": at, "required": 10, "fresh": 10, "passed": True, "runtime_version": "test-build",
        "maximum_age_seconds": 90, "priority_cohort": cohort, "source": "public",
    }


def test_resume_preserves_existing_point_and_persists_missed_slots(tmp_path):
    opening = datetime(2026, 12, 1, 1, 30, tzinfo=timezone.utc)
    windows = [(opening, opening + timedelta(seconds=30))]
    day = opening.date()
    output = tmp_path / f"realtime-HK-{day}.json"
    checkpoint = output.with_suffix(".progress.json")
    profile = acceptance.run_profile("HK", "test-revision")
    original = good_point(opening.isoformat())
    write_checked_json(
        checkpoint,
        {
            "schema_version": acceptance.SCHEMA_VERSION, "market": "HK",
            "session": str(day), "profile": profile, "expected": 2, "samples": [original],
        },
        maximum_bytes=acceptance.MAX_BYTES,
    )

    assert not acceptance.measure("HK", day, 65535, windows, output, profile)

    report = read_checked_json(output, maximum_bytes=acceptance.MAX_BYTES)
    assert report["complete"]
    assert report["passed"] == report["observed"] == 1
    assert report["samples"][0] == original
    assert report["samples"][1]["status"] == "NOT_OBSERVED"
    assert not checkpoint.exists()


def test_three_session_report_requires_consecutive_sessions_and_same_hk_cohort():
    profile = acceptance.run_profile("HK", "test-revision")

    def report(session, cohort="listed-basket"):
        return acceptance.summarize_session({
            "schema_version": acceptance.SCHEMA_VERSION, "market": "HK",
            "session": session, "profile": profile, "expected": 1,
            "samples": [good_point(session, cohort=cohort)],
        })

    rows = [report("2026-11-27"), report("2026-11-30"), report("2026-12-01")]
    assert acceptance.summarize_report("HK", rows)["target_met"]
    assert not acceptance.summarize_report(
        "HK", [*rows[:2], report("2026-12-02")],
    )["target_met"]
    assert not acceptance.summarize_report(
        "HK", [*rows[:2], report("2026-12-01", "different-basket")],
    )["target_met"]

    legacy = {"market": "HK", "session": "2026-12-01", "passed": 1320,
              "expected": 1320, "target_met": True}
    legacy_report = acceptance.summarize_report("HK", [*rows[:2], legacy])
    assert not legacy_report["target_met"]
    assert legacy_report["sessions"][-1]["legacy_unversioned"]
