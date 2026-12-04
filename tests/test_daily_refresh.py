from datetime import date

import pandas as pd

from a_share_quant.runtime.daily_refresh import refresh_daily_data_if_due


class FakeProvider:
    name = "baostock"

    def __init__(self) -> None:
        self.list_calls = 0

    def list_instruments(self, as_of=None):
        self.list_calls += 1
        return pd.DataFrame(
            {
                "symbol": ["000001"],
                "name": ["平安银行"],
                "as_of": [as_of],
                "source": ["baostock"],
            }
        )

    def get_daily_bars(self, symbol, start_date, end_date):
        return pd.DataFrame(
            [
                {
                    "symbol": symbol,
                    "date": end_date,
                    "open": 10,
                    "high": 11,
                    "low": 9,
                    "close": 10.5,
                    "volume": 100,
                    "amount": 1000,
                    "source": "baostock",
                }
            ]
        )

    def get_index_daily_bars(self, symbol, start_date, end_date):
        return pd.DataFrame(
            [
                {
                    "symbol": symbol,
                    "date": end_date,
                    "open": 4000,
                    "high": 4010,
                    "low": 3990,
                    "close": 4005,
                    "volume": 100,
                    "amount": 1000,
                    "source": "baostock",
                }
            ]
        )

    def close(self):
        return None


def test_daily_refresh_if_due_updates_local_lake(tmp_path) -> None:
    provider = FakeProvider()
    seed = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "date": date(2026, 8, 10),
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10.2,
                "volume": 100,
                "amount": 1000,
                "source": "baostock",
            }
        ]
    )
    from a_share_quant.storage.market_store import MarketDataStore

    MarketDataStore(tmp_path).write_daily_bars(seed)

    summary = refresh_daily_data_if_due(
        tmp_path,
        end_date=date(2026, 8, 12),
        provider=provider,
    )

    assert summary.rows_written == 1
    assert summary.symbols_failed == 0
    assert provider.list_calls == 1


def test_probe_target_populates_missing_benchmark_without_full_universe_scan(tmp_path) -> None:
    provider = FakeProvider()

    summary = refresh_daily_data_if_due(
        tmp_path,
        end_date=date(2026, 8, 12),
        provider=provider,
        minimum_history_rows=1,
        probe_target=True,
    )

    index = pd.read_parquet(tmp_path / "lake" / "daily_bars" / "000300.parquet")
    assert summary.symbols_failed == 0
    assert summary.symbols_seen == 1
    assert index["symbol"].astype(str).tolist() == ["000300"]
    assert provider.list_calls == 1


def test_daily_refresh_if_due_skips_when_all_files_are_current(tmp_path) -> None:
    provider = FakeProvider()
    refresh_daily_data_if_due(tmp_path, end_date=date(2026, 8, 12), provider=provider)
    provider.list_calls = 0

    summary = refresh_daily_data_if_due(
        tmp_path,
        end_date=date(2026, 8, 12),
        provider=provider,
        minimum_history_rows=1,
    )

    assert summary.skipped is True
    assert provider.list_calls == 0


def test_daily_refresh_backfills_current_but_short_history(tmp_path) -> None:
    provider = FakeProvider()
    from a_share_quant.storage.market_store import MarketDataStore

    MarketDataStore(tmp_path).write_daily_bars(
        pd.DataFrame([
            {"symbol": "000001", "date": date(2026, 8, 12), "open": 10,
             "high": 11, "low": 9, "close": 10.5, "volume": 100,
             "amount": 1000, "source": "baostock",
             "data_version": "baostock-unadjusted-v1"}
        ])
    )

    summary = refresh_daily_data_if_due(
        tmp_path,
        end_date=date(2026, 8, 12),
        provider=provider,
        minimum_history_rows=2,
    )

    assert summary.skipped is False
    assert provider.list_calls == 1


def test_daily_refresh_repairs_corrupt_current_file(tmp_path) -> None:
    provider = FakeProvider()
    daily_dir = tmp_path / "lake" / "daily_bars"
    daily_dir.mkdir(parents=True)
    (daily_dir / "000001.parquet").write_bytes(b"not parquet")

    summary = refresh_daily_data_if_due(
        tmp_path,
        end_date=date(2026, 8, 12),
        provider=provider,
        minimum_history_rows=1,
    )

    assert summary.skipped is False
    assert provider.list_calls == 1
    assert pd.read_parquet(daily_dir / "000001.parquet").iloc[-1]["close"] == 10.5
    assert tuple(daily_dir.glob("000001.parquet.corrupt-*"))


def test_daily_refresh_updates_existing_benchmark_index(tmp_path) -> None:
    provider = FakeProvider()
    from a_share_quant.storage.market_store import MarketDataStore

    store = MarketDataStore(tmp_path)
    seed = pd.DataFrame(
        [
            {
                "symbol": "000001",
                "date": date(2026, 8, 10),
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10.2,
                "volume": 100,
                "amount": 1000,
                "source": "baostock",
            },
            {
                "symbol": "000300",
                "date": date(2026, 8, 10),
                "open": 4000,
                "high": 4010,
                "low": 3990,
                "close": 4000,
                "volume": 100,
                "amount": 1000,
                "source": "baostock",
            },
        ]
    )
    store.write_daily_bars(seed)

    summary = refresh_daily_data_if_due(
        tmp_path,
        end_date=date(2026, 8, 12),
        provider=provider,
        minimum_history_rows=1,
    )

    assert summary.symbols_failed == 0
    assert summary.symbols_updated == 2
    index = pd.read_parquet(tmp_path / "lake" / "daily_bars" / "000300.parquet")
    assert index["date"].max() == date(2026, 8, 12)
    assert float(index.loc[index["date"].eq(date(2026, 8, 12)), "close"].iloc[0]) == 4005
