from datetime import date

import pandas as pd
import pytest

from a_share_quant.research.daily_candidates import (
    DailyDataStaleError,
    generate_from_data_root,
    generate_official_signals,
    latest_complete_signal_date,
    validate_daily_data_freshness,
)


def _bars(*, symbols: int = 31, source: str = "baostock") -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-02", periods=270)
    rows: list[dict[str, object]] = []
    all_symbols = [f"{index:06d}" for index in range(1, symbols + 1)] + ["000300"]
    for index, symbol in enumerate(all_symbols):
        base = 8.0 + index
        drift = 0.0004 + index * 0.00001 if symbol != "000300" else 0.0002
        for day_index, current in enumerate(dates):
            close = base * (1 + drift) ** day_index
            rows.append(
                {
                    "symbol": symbol,
                    "date": current.date(),
                    "open": close * 0.995,
                    "high": close * 1.01,
                    "low": close * 0.99,
                    "close": close,
                    "volume": 2_000_000 + index * 100,
                    "amount": 30_000_000 + index * 100_000,
                    "source": source,
                }
            )
    return pd.DataFrame(rows)


def test_daily_candidates_require_real_history_and_return_ranked_signals() -> None:
    signals = generate_official_signals(_bars(), top_k=5)

    assert len(signals) == 5
    assert all(signal.data_mode == "historical" for signal in signals)
    assert all(signal.source == "baostock" for signal in signals)
    assert all(signal.signal_date == date(2026, 1, 14) for signal in signals)
    assert [signal.rank for signal in signals] == [1, 2, 3, 4, 5]
    assert all(signal.reference_price and signal.invalidation_price for signal in signals)
    assert all("60日均线" in signal.reasons[0] for signal in signals)
    for candidate in signals:
        evidence = candidate.score_explanation
        assert evidence is not None
        assert evidence.population >= len(signals)
        assert sum(f.contribution for f in evidence.factors) == pytest.approx(
            candidate.normalized_score
        )
        valuation = next(f for f in evidence.factors if f.name == "valuation")
        assert valuation.raw is None and valuation.score is None and valuation.contribution == 0


def test_daily_candidates_reject_fixture_or_insufficient_cross_section() -> None:
    with pytest.raises(ValueError, match="fixture|non-market"):
        generate_official_signals(_bars(source="fixture"))

    with pytest.raises(ValueError, match="cross-section"):
        generate_official_signals(_bars(symbols=5))


def test_daily_candidates_do_not_use_inverse_price_as_valuation() -> None:
    bars = _bars()
    first = generate_official_signals(bars, top_k=1)[0]
    bars.loc[bars["symbol"] == first.symbol, "close"] *= 100
    changed = generate_official_signals(bars, top_k=1)[0]

    # The initial free-data model has no fundamental valuation factor; a price
    # scale change alone must not turn into a valuation preference.
    assert changed.symbol == first.symbol


def test_daily_data_freshness_rejects_two_business_day_lag_before_close() -> None:
    with pytest.raises(DailyDataStaleError, match="日线数据截止"):
        validate_daily_data_freshness(
            date(2026, 8, 10),
            now=pd.Timestamp("2026-08-13 10:00", tz="Asia/Shanghai").to_pydatetime(),
        )


def test_daily_data_freshness_accepts_previous_complete_day_before_close() -> None:
    validate_daily_data_freshness(
        date(2026, 8, 12),
        now=pd.Timestamp("2026-08-13 10:00", tz="Asia/Shanghai").to_pydatetime(),
    )


def test_daily_candidates_filter_point_in_time_universe_before_common_date() -> None:
    bars = _bars(symbols=32)
    lagging_symbol = "000032"
    bars = bars.loc[
        ~((bars["symbol"] == lagging_symbol) & (bars["date"] > date(2026, 1, 9)))
    ]
    instruments = pd.DataFrame(
        {
            "symbol": [f"{index:06d}" for index in range(1, 33)],
            "name": [f"股票{index}" for index in range(1, 33)],
            "listed_date": [date(2000, 1, 1)] * 32,
            "as_of": [date(2026, 1, 14)] * 32,
            "is_st": [True, False] + [False] * 30,
            "is_delisting_risk": [False] * 32,
            "is_suspended": [False, True] + [False] * 29 + [True],
        }
    )

    signals = generate_official_signals(
        bars,
        instruments=instruments,
        top_k=10,
        min_cross_section=29,
    )

    assert all(signal.signal_date == date(2026, 1, 14) for signal in signals)
    assert {"000001", "000002", lagging_symbol}.isdisjoint(
        signal.symbol for signal in signals
    )


def test_latest_complete_signal_date_uses_previous_day_before_close() -> None:
    assert latest_complete_signal_date(
        pd.Timestamp("2026-08-21 10:00", tz="Asia/Shanghai").to_pydatetime()
    ) == date(2026, 8, 20)
    assert latest_complete_signal_date(
        pd.Timestamp("2026-08-21 15:01", tz="Asia/Shanghai").to_pydatetime()
    ) == date(2026, 8, 21)


def test_daily_candidates_ignore_stale_but_long_history_symbol_for_common_date() -> None:
    bars = _bars()
    stale_symbol = "000001"
    bars = bars.loc[
        ~(
            (bars["symbol"] == stale_symbol)
            & (bars["date"] > date(2026, 1, 5))
        )
    ]

    signals = generate_official_signals(bars, top_k=10)

    assert all(signal.signal_date == date(2026, 1, 14) for signal in signals)
    assert stale_symbol not in {signal.symbol for signal in signals}


def test_generate_from_data_root_uses_latest_instrument_snapshot_visible_at_cutoff(
    tmp_path,
) -> None:
    bars = _bars()
    bars_root = tmp_path / "lake" / "daily_bars"
    instruments_root = tmp_path / "lake" / "instruments"
    bars_root.mkdir(parents=True)
    instruments_root.mkdir(parents=True)
    bars.to_parquet(bars_root / "bars.parquet", index=False)
    (bars_root / "bars.parquet.interrupted.tmp.parquet").write_bytes(b"incomplete write")

    symbols = [f"{index:06d}" for index in range(1, 32)]
    common = {
        "symbol": symbols,
        "name": [f"股票{index}" for index in range(1, 32)],
        "listed_date": [date(2000, 1, 1)] * 31,
        "is_st": [False] * 31,
        "is_delisting_risk": [False] * 31,
        "is_suspended": [False] * 31,
    }
    pd.DataFrame({**common, "as_of": [date(2026, 1, 14)] * 31}).to_parquet(
        instruments_root / "as_of=2026-01-14.parquet", index=False
    )
    pd.DataFrame({**common, "as_of": [date(2026, 1, 15)] * 31}).to_parquet(
        instruments_root / "as_of=2026-01-15.parquet", index=False
    )

    signals = generate_from_data_root(tmp_path, top_k=5)

    assert len(signals) == 5
    assert all(signal.signal_date == date(2026, 1, 14) for signal in signals)
