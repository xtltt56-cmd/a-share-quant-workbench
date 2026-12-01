from datetime import date, datetime, timezone

import pandas as pd
import pytest

from a_share_quant.account.foreign_ledger import account_snapshot, prepare_event
from a_share_quant.data.pipeline import IncrementalUpdater, UpdateSummary
from a_share_quant.market.foreign_settlement import equity_settlement_date
from a_share_quant.runtime.daily_refresh import refresh_daily_data_if_due
from a_share_quant.runtime.eod_coordinator import EODCoordinator, EODRefreshResult
from a_share_quant.storage.atomic_json import write_checked_json
from a_share_quant.workbench.foreign_markets import ForeignMarkets
from a_share_quant.workbench.workspace_backup import WorkspaceBackup


@pytest.mark.parametrize(("market", "day", "settles"), [
    ("US", "2026-11-10", "2026-11-12"),
    ("US", "2026-11-11", "2026-11-12"),
    ("US", "2026-10-09", "2026-10-13"),
    ("US", "2027-11-10", None),
    ("HK", "2026-12-23", "2026-12-29"),
    ("HK", "2027-02-04", "2027-02-10"),
])
def test_clearing_day_is_independent_of_trading_day(market, day, settles):
    assert equity_settlement_date(market, date.fromisoformat(day)) == settles


def test_ledger_reconciles_legacy_estimate_without_overwriting_trade(tmp_path):
    now = datetime(2026, 11, 30, 16, tzinfo=timezone.utc)
    events = []
    for number, action, day in [
        (1, "deposit", "2026-11-09"), (2, "buy", "2026-11-09"), (3, "sell", "2026-11-10"),
    ]:
        stock = action != "deposit"
        data = {
            "id": f"00000000-0000-4000-8000-{number:012}", "action": action,
            "date": day, "symbol": "AAPL" if stock else "", "quantity": "10" if stock else "",
            "price": "100" if stock else "", "fee": "0", "amount": "" if stock else "1000",
        }
        events.append(prepare_event("US", data, {"AAPL": {}}, now))
    assert account_snapshot(events, "2026-11-11", intraday=True)["pending"] == "1000.00"
    assert account_snapshot(events, "2026-11-12", intraday=True)["cash"] == "0.00"
    assert account_snapshot(events, "2026-11-13", intraday=True)["cash"] == "1000.00"

    events[-1] = {**events[-1], "settles_on": "2026-11-11"}
    events[-1].pop("settlement_status")
    markets = ForeignMarkets(tmp_path, allow_network=False)
    try:
        markets._save("US", "ledger", {"events": events}, 100_000)
        legacy = markets.account("US")
        assert legacy["settlement_review_count"] == 1
        assert legacy["pending"] == "1000.00"
        assert legacy["settlement_review"][0]["estimate"] == "2026-11-12"
        request = {"event_id": events[-1]["id"], "date": "2026-11-12"}
        preview = markets.revise_settlement("US", request, commit=False)
        confirmation = {**request, "token": preview["token"]}
        actual = markets.revise_settlement("US", confirmation, commit=True)
        assert actual["settlement_review_count"] == 0
        assert actual["history"][0]["settlement_status"] == "CONFIRMED"
        assert markets._load("US", "ledger", 100_000)["events"] == events
        with pytest.raises(ValueError, match="重新预览"):
            markets.revise_settlement("US", confirmation, commit=True)
    finally:
        markets.close()


def test_eod_uses_persisted_target_and_completed_evidence(tmp_path):
    day = date(2026, 11, 30)
    called = []
    checkpoint = tmp_path / "foreign-checkpoint.json"

    def refresh(target):
        called.append(target)
        return EODRefreshResult(True, "FRESH", "complete")

    args = dict(refresh=refresh, session_target=lambda _now: day, checkpoint_path=checkpoint)
    assert EODCoordinator(**args).run_initial()
    assert not EODCoordinator(**args, completion_is_valid=lambda _target: True).run_initial()
    assert EODCoordinator(**args, completion_is_valid=lambda _target: False).run_initial()
    assert called == [day, day]


def test_daily_retry_uses_only_complete_exact_provider_snapshot(tmp_path, monkeypatch):
    day = date(2026, 11, 30)
    daily = tmp_path / "lake" / "daily_bars"
    daily.mkdir(parents=True)
    instruments = tmp_path / "lake" / "instruments"
    instruments.mkdir()
    pd.DataFrame({"date": [date(2026, 11, 27)], "data_version": ["same"]}).to_parquet(
        daily / "600519.parquet",
    )
    pd.DataFrame({
        "date": pd.bdate_range(end=day, periods=252).date,
        "data_version": ["baostock-unadjusted-v1"] * 252,
    }).to_parquet(daily / "000300.parquet", index=False)
    (daily / "600519.parquet.abandoned.tmp.parquet").write_bytes(b"incomplete write")
    snapshot = instruments / f"as_of={day}.parquet"
    calls = []

    class Provider:
        name = "baostock"

        def get_index_daily_bars(self, _symbol, _start, end):
            return pd.DataFrame({"date": [end]})

        def list_instruments(self, as_of):
            calls.append(as_of)
            return pd.DataFrame({"symbol": ["600519"]})

    def refresh(updater, *, start_date, end_date):
        del start_date
        assert updater.provider.list_instruments(as_of=end_date)["symbol"].tolist() == ["600519"]
        return UpdateSummary(symbols_seen=1)

    monkeypatch.setattr(IncrementalUpdater, "run", refresh)
    provider = Provider()
    for source in ("other", "baostock"):
        pd.DataFrame({"as_of": [day], "source": [source], "symbol": ["600519"]}).to_parquet(
            snapshot,
        )
        summary = refresh_daily_data_if_due(
            tmp_path, end_date=day, provider=provider, probe_target=True,
        )
        assert summary.symbols_failed == 0
    assert calls == [day]


def test_workspace_copy_apply_on_restart_and_preserve_other_files(tmp_path):
    source = tmp_path / "existing"
    target = tmp_path / "clean"
    source.mkdir()
    target.mkdir()
    relative = ".runtime/foreign-markets/US/ledger.json"
    write_checked_json(source / relative, {"events": [{"id": "test"}]}, maximum_bytes=1000)
    write_checked_json(target / relative, {"events": []}, maximum_bytes=1000)
    (source / ".env").write_text("NOT_EXPORTED=true", encoding="utf-8")

    exporter = WorkspaceBackup(source, {})
    exported = exporter.export()
    assert exported["files"] == 1
    importer = WorkspaceBackup(target, {})
    archive = importer._archive(exported["archive"])
    archive.write_bytes(exporter._archive(exported["archive"]).read_bytes())
    preview = importer.preview(exported["archive"])
    assert preview["files"] == ["us-ledger.json"]
    assert importer.queue(preview["token"])["status"] == "QUEUED"
    assert (target / relative).read_bytes() != (source / relative).read_bytes()
    state = WorkspaceBackup(target, {}).apply_queued()
    assert state["status"] == "RESTORED" and state["before"]
    assert (target / relative).read_bytes() == (source / relative).read_bytes()
