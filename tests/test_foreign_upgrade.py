from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

import pytest

from a_share_quant.workbench.foreign_disclosures import ForeignDisclosures
from a_share_quant.workbench.foreign_markets import _ranking
from a_share_quant.workbench.foreign_signals import _grid_price, daily_price_reference
from a_share_quant.workbench.foreign_validation import (
    advance_observations,
    frozen_observation_report,
    historical_replay,
    observation_input,
)


@pytest.fixture
def sample():
    first = datetime(2026, 8, 3, 13, 30, tzinfo=timezone.utc)
    opens = {(first + timedelta(days=i)).date().isoformat(): first + timedelta(days=i)
             for i in range(96)}
    days = list(opens)
    pool = {chr(65 + i): {"symbol": chr(65 + i), "listing_id": str(i)} for i in range(5)}
    rows = {}
    for i, symbol in enumerate(pool):
        rows[symbol] = []
        for j, day in enumerate(days):
            price = 100 + j * (i + 1) / 8
            rows[symbol].append({
                "date": day, "open": price, "close": price, "adjusted_close": price / 2,
                "high": price + 2, "low": price - 2, "volume": 10_000,
            })
    return days, opens, pool, rows


def test_foreign_price_reference_is_raw_and_respects_exchange_grid(sample):
    days, _, _, rows = sample
    reference = daily_price_reference(
        "HK", {"symbol": "00700", "spread_table": 1, "currency": "HKD"}, rows["A"][:61],
        days[:61], source="Public OHLCV", next_day=days[61],
    )
    assert reference["state"] == "RESEARCH_REFERENCE"
    assert 100 < reference["invalidation_price"] < reference["entry_lower"]
    assert reference["entry_lower"] <= reference["entry_upper"] < 110
    assert _grid_price("HK", Decimal("10.001"), ROUND_CEILING) == Decimal("10.01")
    assert _grid_price("HK", Decimal("1.009"), ROUND_FLOOR) == Decimal("1.005")
    assert _grid_price("US", Decimal("10.004"), ROUND_CEILING) == Decimal("10.01")
    assert daily_price_reference(
        "US", {"symbol": "A", "currency": "USD"}, rows["A"][:60],
        days[:61], source="Public OHLCV", next_day=days[61],
    )["state"] == "NO_RELIABLE_GUIDANCE"


def test_replay_skips_costed_outcomes_with_data_gaps(sample):
    days, _, pool, rows = sample
    report = historical_replay("US", rows, pool, days[:66], _ranking)
    five = report["reports"]["5"]
    assert five["tested"] == 1
    assert five["first"] == days[60] and five["last"] == days[65]
    outcome = five["summary"]["equal"]["net_return"]
    expected = sum(row[65]["close"] * 0.9985 / (row[61]["open"] * 1.0015) - 1
                   for row in rows.values()) / len(rows)
    assert outcome == pytest.approx(expected)
    rows["A"].pop(62)
    missing = historical_replay("US", rows, pool, days[:66], _ranking)["reports"]["5"]
    assert (missing["tested"], missing["skipped"]) == (0, 1)
    assert missing["summary"]["equal"]["net_return"] is None


def test_forward_freezes_before_open_and_requires_same_listing_and_source(sample):
    days, opens, pool, rows = sample
    observed = {code: series[:61] for code, series in rows.items()}
    ranks = _ranking(observed, pool, days[:61], days[61])
    state = dict(ranks=ranks, rows=observed, sessions=days, as_of=days[60],
                 expected=days[60], source="public", pool=pool, opens=opens)
    ledger, changed = advance_observations(
        "US", {}, **state, now=opens[days[61]] - timedelta(seconds=1),
    )
    assert changed and len(ledger["observations"]) == 2
    _, changed = advance_observations("US", {}, **state, now=opens[days[61]])
    assert not changed
    state.update(ranks=[], rows=rows, as_of=days[65], expected=days[65])
    now = opens[days[65]] + timedelta(hours=8)
    _, changed = advance_observations("US", ledger, **{**state, "source": "other"}, now=now)
    assert not changed
    reused = {**pool, "A": {**pool["A"], "listing_id": "different"}}
    _, changed = advance_observations("US", ledger, **{**state, "pool": reused}, now=now)
    assert not changed
    result, changed = advance_observations("US", ledger, **state, now=now)
    assert changed
    five, twenty = result["observations"].values()
    assert five["outcomes"] is not None and twenty["outcomes"] is None
    assert five["baskets"] == next(iter(ledger["observations"].values()))["baskets"]


def test_frozen_input_counts_only_evidenced_nonoverlapping_windows(sample):
    days, opens, pool, rows = sample
    ledger = {}
    for index in (60, 61, 62, 65):
        previous = {symbol: bars[:index + 1] for symbol, bars in rows.items()}
        ranks = _ranking(previous, pool, days[index - 60:index + 1], days[index + 1])
        now = opens[days[index + 1]] - timedelta(seconds=1)
        updated = (now - timedelta(hours=1)).isoformat()
        snapshot = {"as_of": days[index], "bars": previous, "updated_at": updated}
        catalog = {"as_of": days[index], "rows": pool, "updated_at": updated}
        if index == 62:
            catalog["as_of"] = days[index + 1]
        ledger, _ = advance_observations(
            "US", ledger, ranks=ranks, rows=previous, sessions=days, as_of=days[index],
            expected=days[index], source="public", pool=pool, now=now, opens=opens,
            input_evidence=lambda: observation_input("US", catalog, snapshot, pool, ranks, now),
        )
    ledger, _ = advance_observations(
        "US", ledger, ranks=[], rows=rows, sessions=days, as_of=days[71],
        expected=days[71], source="public", pool=pool, now=opens[days[72]], opens=opens,
    )
    frozen = frozen_observation_report(ledger, days[71])
    five, twenty = frozen["reports"]
    assert frozen["verified_input_days"] == 3
    assert (five["tested"], five["overlaps"], five["due"]) == (2, 1, 0)
    assert five["first"] == days[61] and five["last"] == days[70]
    assert twenty["tested"] == 0 and twenty["waiting"] == 3
    entry = next(iter(ledger["inputs"].values()))
    assert {row["status"] for row in entry["membership"].values()} == {"ELIGIBLE"}
    assert len(entry["daily_sha256"]) == len(entry["catalog_sha256"]) == 64
    assert not any(row["input_id"] for row in ledger["observations"].values()
                   if row["as_of"] == days[62])


def test_disclosure_partial_does_not_clear_earlier_risk(tmp_path, monkeypatch):
    stamp = datetime.now(timezone.utc).date().isoformat()
    risk = {"level": "RISK", "announced_at": stamp, "title": "Trading suspension"}
    results = iter([
        {"source": "SEC", "complete": True, "events": [risk], "window_days": 30},
        {"source": "index", "complete": False, "events": [], "window_days": 30},
        {"source": "index", "complete": False, "events": [], "window_days": 30},
    ])
    monkeypatch.setattr(
        "a_share_quant.workbench.foreign_disclosures.load_foreign_filings", lambda *_: next(results)
    )
    disclosures = ForeignDisclosures(tmp_path, allow_network=False)
    try:
        disclosures._refresh("US", "AAPL", "test-identity")
        disclosures._refresh("US", "AAPL", "test-identity")
        disclosures._refresh("US", "AAPL", "test-identity")
        result = disclosures.read("US", "test-identity")
        assert result["level"] == "RISK" and result["events"] == [risk]
        assert not result["complete"]
    finally:
        disclosures.close()
