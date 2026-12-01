"""Market-scoped state for US and Hong Kong end-of-day research."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo

import pandas as pd

from a_share_quant import __version__
from a_share_quant.account.foreign_import import ledger_csv_rows
from a_share_quant.account.foreign_ledger import (
    account_snapshot,
    estimated_hk_levies,
    prepare_event,
)
from a_share_quant.data.providers.foreign_daily import (
    ALPACA_SOURCE,
    SINA_SOURCE,
    SINA_US_SOURCE,
    ForeignDataError,
    alpaca_credentials,
    alpaca_daily,
    alpaca_iex_trades,
    hkex_board_lots,
    sina_daily,
    sina_hk_trades,
)
from a_share_quant.market.foreign_sessions import TIMEZONES, market_session
from a_share_quant.market.foreign_settlement import equity_settlement_date
from a_share_quant.runtime.eod_coordinator import EODCoordinator, EODRefreshResult
from a_share_quant.signals.score_explanation import build_explanation
from a_share_quant.storage.atomic_json import canonical_bytes, read_checked_json, write_checked_json
from a_share_quant.storage.project_storage import ProjectStoragePolicy
from a_share_quant.workbench.foreign_catalog import (
    fetch_catalog,
    legacy_listing_id,
    normalize_code,
    public_security,
    rank_matches,
    search_key,
    update_listings,
)
from a_share_quant.workbench.foreign_disclosures import ForeignDisclosures
from a_share_quant.workbench.foreign_signals import daily_price_reference
from a_share_quant.workbench.foreign_validation import (
    MODEL_VERSION,
    advance_observations,
    frozen_observation_report,
    historical_replay,
    observation_input,
    observation_summary,
)

MARKET_META = {
    "HK": {"name": "港股", "currency": "HKD", "source": SINA_SOURCE},
    "US": {"name": "美股", "currency": "USD", "source": SINA_US_SOURCE},
}

_HK = (
    ("00001", "长和"), ("00002", "中电控股"), ("00003", "香港中华煤气"),
    ("00005", "汇丰控股"), ("00016", "新鸿基地产"),
    ("00027", "银河娱乐"), ("00066", "港铁公司"), ("00175", "吉利汽车"),
    ("00267", "中信股份"), ("00288", "万洲国际"), ("00322", "康师傅控股"),
    ("00388", "香港交易所"), ("00669", "创科实业"), ("00700", "腾讯控股"),
    ("00883", "中国海洋石油"), ("00939", "建设银行"),
    ("00941", "中国移动"), ("00981", "中芯国际"), ("00992", "联想集团"),
    ("01024", "快手"), ("01211", "比亚迪股份"), ("01299", "友邦保险"),
    ("01810", "小米集团"), ("02318", "中国平安"), ("03690", "美团"),
    ("09618", "京东集团"), ("09961", "携程集团"), ("09988", "阿里巴巴"),
    ("09999", "网易"), ("02020", "安踏体育"),
)
_NASDAQ = (
    ("AAPL", "Apple"), ("MSFT", "Microsoft"), ("NVDA", "NVIDIA"), ("AMZN", "Amazon"),
    ("GOOGL", "Alphabet A"), ("META", "Meta Platforms"), ("TSLA", "Tesla"),
    ("AVGO", "Broadcom"), ("COST", "Costco"), ("NFLX", "Netflix"),
    ("AMD", "AMD"), ("INTC", "Intel"), ("QCOM", "Qualcomm"), ("PEP", "PepsiCo"),
    ("ADBE", "Adobe"), ("CSCO", "Cisco"), ("AMAT", "Applied Materials"), ("WMT", "Walmart"),
)
_NYSE = (
    ("BRK.B", "Berkshire Hathaway B"), ("JPM", "JPMorgan Chase"), ("V", "Visa"),
    ("XOM", "Exxon Mobil"), ("JNJ", "Johnson & Johnson"),
    ("PG", "Procter & Gamble"), ("HD", "Home Depot"), ("UNH", "UnitedHealth"),
    ("KO", "Coca-Cola"), ("DIS", "Disney"), ("CAT", "Caterpillar"),
    ("CRM", "Salesforce"), ("LLY", "Eli Lilly"),
)
UNIVERSES = {
    "HK": {symbol: {"symbol": symbol, "name": name, "exchange": "XHKG"}
           for symbol, name in _HK},
    "US": {symbol: {"symbol": symbol, "name": name, "exchange": exchange}
           for exchange, entries in (("XNAS", _NASDAQ), ("XNYS", _NYSE))
           for symbol, name in entries},
}
_SNAPSHOT_BYTES = 4 * 1024 * 1024
_FAVORITES_BYTES = 128 * 1024
_LEDGER_BYTES = 2 * 1024 * 1024
_CATALOG_BYTES = 24 * 1024 * 1024
_HISTORY_BYTES = 256 * 1024
_OBSERVATION_BYTES = 16 * 1024 * 1024
_BAR_FIELDS = ("open", "high", "low", "close", "volume", "adjusted_close")


def _checked_bars(rows: list[dict], allowed_dates: set[str]) -> tuple[list[dict], int]:
    bars, seen, rejected = {}, set(), set()
    for row in rows:
        day = row["date"]
        if day not in allowed_dates:
            continue
        try:
            values = {key: float(row[key]) for key in _BAR_FIELDS}
        except (ValueError, TypeError, KeyError):
            seen.add(day)
            rejected.add(day)
            continue
        if (
            day in seen or not all(math.isfinite(x) and x > 0 for x in values.values())
            or not (
                values["low"] <= min(values["open"], values["close"])
                <= max(values["open"], values["close"]) <= values["high"]
            )
        ):
            rejected.add(day)
        else:
            bars[day] = {"date": day, **values}
        seen.add(day)
    return [bars[day] for day in sorted(bars.keys() - rejected)], len(rejected)


def _ranking(snapshot: dict, pool: dict, recent_dates: list[str], next_session: str) -> list[dict]:
    features, details = {}, {}
    for symbol, rows in snapshot.items():
        recent = rows[-61:]
        if symbol not in pool or len(recent) != 61 or [x["date"] for x in recent] != recent_dates:
            continue
        adjusted = pd.Series([bar["adjusted_close"] for bar in recent])
        close = adjusted.iloc[-1]
        ret20, ret60 = close / adjusted.iloc[-21] - 1, close / adjusted.iloc[0] - 1
        volatility = adjusted.pct_change().tail(20).std()
        features[symbol] = (ret20, ret60, -volatility)
        details[symbol] = {
            **pool[symbol], "close": recent[-1]["close"], "ret20": ret20, "ret60": ret60,
            "volatility20": volatility, "as_of": recent[-1]["date"], "next_session": next_session,
        }
    if not features:
        return []
    weights = {"ret20": 0.45, "ret60": 0.35, "volatility20": 0.20}
    samples = pd.DataFrame.from_dict(features, orient="index", columns=list(weights))
    percentiles = samples.rank(pct=True)
    scores = percentiles.mul(list(weights.values())).sum(axis=1) * 100
    ordered = sorted(features, key=lambda symbol: (-scores[symbol], symbol))
    result = []
    for index, symbol in enumerate(ordered, start=1):
        detail = details[symbol]
        explanation = build_explanation(
            MODEL_VERSION, len(ordered), index,
            {factor: detail[factor] for factor in weights},
            (percentiles.loc[symbol] * 100).to_dict(), weights,
        )
        result.append(dict(detail, score=round(scores[symbol], 2),
                           score_explanation=explanation.to_dict()))
    return result


class ForeignMarkets:
    def __init__(self, root: Path, *, allow_network: bool) -> None:
        self.root = root
        self.allow_network = allow_network
        self.policy = ProjectStoragePolicy(root)
        self.locks = {market: threading.RLock() for market in MARKET_META}
        self.stop = threading.Event()
        self.quote_locks = {market: threading.Lock() for market in MARKET_META}
        self.quote_cache: dict[str, tuple[datetime, tuple[tuple[str, str], ...], dict]] = {}
        self.catalogs: dict[str, dict] = {}
        self.catalog_running: set[str] = set()
        self.catalog_errors: dict[str, str] = {}
        self.catalog_attempts: dict[str, float] = {}
        self.history_executor = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="foreign-stock"
        )
        self.history_lock = threading.Lock()
        self.history_pending: set[str] = set()
        self.history_results: dict[str, tuple[float, str, str]] = {}
        self.disclosures = ForeignDisclosures(root, allow_network=allow_network)
        self.observed_snapshots: dict[str, tuple] = {}
        self.observation_errors: dict[str, str] = {}
        self.references: dict[str, tuple[tuple, dict]] = {}
        self.daily_workflows = {
            market: EODCoordinator(
                refresh=lambda day, market=market: self._refresh(market, day),
                session_target=lambda now, market=market: self._target_session(market, now),
                checkpoint_path=self.policy.revalidate(
                    f".runtime/foreign-markets/{market}/daily-checkpoint.json",
                ),
                completion_is_valid=lambda day, market=market: self._daily_complete(market, day),
                retry_base_seconds=120, maximum_attempts=12,
            ) for market in MARKET_META
        } if allow_network else {}
        self.validation_thread: threading.Thread | None = None
        self.settlement_token_key = secrets.token_bytes(32)

    def start(self) -> None:
        for workflow in self.daily_workflows.values():
            workflow.start()
        if self.allow_network and self.validation_thread is None:
            self.validation_thread = threading.Thread(
                target=self._validation_loop, name="foreign-validation", daemon=True,
            )
            self.validation_thread.start()

    def close(self) -> None:
        self.stop.set()
        for workflow in self.daily_workflows.values():
            workflow.stop()
        if self.validation_thread is not None:
            self.validation_thread.join(timeout=3)
        self.disclosures.close()
        with self.history_lock:
            self.history_executor.shutdown(wait=False, cancel_futures=True)

    def _load(self, market: str, name: str, maximum: int) -> dict:
        path = self.policy.revalidate(f".runtime/foreign-markets/{market}/{name}.json")
        return read_checked_json(path, maximum_bytes=maximum) if path.exists() else {}

    def _save(self, market: str, name: str, data: dict, maximum: int) -> None:
        path = self.policy.revalidate(f".runtime/foreign-markets/{market}/{name}.json")
        write_checked_json(path, data, maximum_bytes=maximum)

    def _catalog(self, market: str) -> dict:
        if market not in self.catalogs:
            try:
                self.catalogs[market] = self._load(market, "catalog", _CATALOG_BYTES)
            except (ValueError, OSError):
                self.catalog_errors[market] = "本地名录校验失败，请更新名录"
                self.catalogs[market] = {}
        return self.catalogs[market]

    def _current_listings(self, market: str) -> dict:
        catalog = self._catalog(market)
        if catalog:
            return catalog["rows"]
        return {
            symbol: {**row, "currency": MARKET_META[market]["currency"],
                     "listing_id": legacy_listing_id(market, symbol),
                     "keys": [search_key(row["name"])]}
            for symbol, row in UNIVERSES[market].items()
        }

    def _lookup(self, market: str, symbol: str, listing_id: str = "") -> tuple[dict | None, bool]:
        row = self._current_listings(market).get(symbol)
        if row is not None and (not listing_id or row["listing_id"] == listing_id):
            return row, True
        if listing_id:
            archived = self._catalog(market).get("archived", {}).get(listing_id)
            if archived and archived["symbol"] == symbol:
                return archived, False
            seed = UNIVERSES[market].get(symbol)
            if seed and listing_id == legacy_listing_id(market, symbol):
                return {
                    **seed, "listing_id": listing_id, "currency": MARKET_META[market]["currency"],
                }, False
        return None, False

    def refresh_catalog(self, market: str, *, force: bool = False) -> None:
        if not self.allow_network or self.stop.is_set():
            return
        with self.locks[market]:
            clock = datetime.now(timezone.utc)
            catalog = self._catalog(market)
            updated = catalog.get("updated_at")
            if market in self.catalog_running:
                return
            usable_schema = market == "US" or catalog.get("spread_table_available")
            if not force and (
                (usable_schema and updated and clock - datetime.fromisoformat(updated)
                 < timedelta(days=1))
                or monotonic() - self.catalog_attempts.get(market, -60) < 60
            ):
                return
            self.catalog_attempts[market] = monotonic()
            self.catalog_running.add(market)
            threading.Thread(
                target=self._refresh_catalog, args=(market,), daemon=True,
                name=f"foreign-catalog-{market}",
            ).start()

    def _refresh_catalog(self, market: str) -> None:
        try:
            as_of, rows = fetch_catalog(market)
            with self.locks[market]:
                if self.stop.is_set():
                    return
                previous = self._catalog(market)
                too_small = len(rows) < len(previous.get("rows", {})) * 0.8
                if as_of < previous.get("as_of", "") or too_small:
                    raise ForeignDataError("新证券名录日期或数量异常，继续使用已有名录")
                current, archived = update_listings(
                    market, previous, rows, UNIVERSES[market], as_of
                )
                catalog = {
                    "as_of": as_of, "updated_at": datetime.now(timezone.utc).isoformat(),
                    "rows": current, "archived": archived,
                    "spread_table_available": any("spread_table" in row for row in rows.values()),
                }
                self._save(market, "catalog", catalog, _CATALOG_BYTES)
                self.catalogs[market] = catalog
                self.catalog_errors.pop(market, None)
        except ForeignDataError as exc:
            with self.locks[market]:
                self.catalog_errors[market] = str(exc)
        except (OSError, KeyError, ValueError, TypeError, ImportError):
            with self.locks[market]:
                self.catalog_errors[market] = "证券名录更新失败，已保留已有名录"
        finally:
            with self.locks[market]:
                self.catalog_running.discard(market)

    def search(self, market: str, query: str, *, page: int = 1) -> dict:
        if len(query) > 80:
            raise ValueError("搜索词过长")
        if type(page) is not int or page < 1:
            raise ValueError("搜索页码须为正整数")
        self.refresh_catalog(market)
        with self.locks[market]:
            catalog = self._catalog(market)
            rows = self._current_listings(market)
            matches = rank_matches(market, rows, query)
            page_size = 30
            page_count = max(1, (len(matches) + page_size - 1) // page_size)
            page = min(page, page_count)
            start = (page - 1) * page_size
            return {
                "rows": [public_security(row) for row in matches[start:start + page_size]],
                "matches": len(matches), "page": page, "page_count": page_count,
                "size": len(rows), "complete_catalog": bool(catalog), "as_of": catalog.get("as_of"),
                "running": market in self.catalog_running, "error": self.catalog_errors.get(market),
                "network": self.allow_network,
            }

    def _favorites(self, market: str) -> list[dict]:
        saved = self._load(market, "favorites", _FAVORITES_BYTES)
        if "items" in saved:
            return saved["items"]
        return [
            {**UNIVERSES[market].get(symbol, {"symbol": symbol, "name": symbol}),
             "listing_id": legacy_listing_id(market, symbol),
             "currency": MARKET_META[market]["currency"]}
            for symbol in saved.get("symbols", [])
        ]

    def _history(self, market: str, row: dict, snapshot: dict) -> dict:
        listing_id, symbol = row["listing_id"], row["symbol"]
        try:
            history = self._load(market, f"history/{listing_id}", _HISTORY_BYTES)
        except (OSError, ValueError):
            history = {}
        if listing_id == legacy_listing_id(market, symbol):
            bars = snapshot.get("bars", {}).get(symbol, [])
            if bars and (not history or bars[-1]["date"] > history["bars"][-1]["date"]):
                source = snapshot.get("source", MARKET_META[market]["source"])
                return {"source": source, "bars": bars}
        return history

    def _market_sample(self, market: str) -> tuple[dict, dict]:
        pool, active = {}, {}
        for symbol, seed in UNIVERSES[market].items():
            identity = legacy_listing_id(market, symbol)
            item = {**seed, "listing_id": identity, "currency": MARKET_META[market]["currency"]}
            pool[symbol] = item
            row, current = self._lookup(market, symbol, identity)
            if current:
                active[symbol] = {**item, **public_security(row)}
        return pool, active

    def validation(self, market: str, *, replay: bool = False) -> dict:
        with self.locks[market]:
            now = datetime.now(timezone.utc)
            snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
            source = snapshot.get("source", MARKET_META[market]["source"])
            _, cutoff, _, schedule = market_session(
                market, now, vendor_day_bar=source == ALPACA_SOURCE,
            )
            ledger = self._load(market, "observations", _OBSERVATION_BYTES)
            report = self._load(market, "validation-replay", _HISTORY_BYTES)
            if replay:
                _, pool = self._market_sample(market)
                rows = snapshot.get("bars", {})
                if not rows or not snapshot.get("as_of"):
                    raise ValueError("请先刷新日选，取得本市场样本日线")
                first = min(bars[0]["date"] for bars in rows.values() if bars)
                last = min(snapshot["as_of"], cutoff.isoformat())
                days = [day.date().isoformat() for day in schedule.loc[first:last].index]
                report = historical_replay(market, rows, pool, days, _ranking)
                report.update(source=source, as_of=last, generated_at=now.isoformat(),
                              input_updated_at=snapshot.get("updated_at"), sample_size=len(pool))
                self._save(market, "validation-replay", report, _HISTORY_BYTES)
            return {
                "version": MODEL_VERSION, "market": market, "replay": report or None,
                "replay_current": bool(
                    report and report["version"] == MODEL_VERSION
                    and report.get("input_updated_at") == snapshot.get("updated_at")
                ),
                "observations": observation_summary(ledger, cutoff.isoformat()),
                "frozen_reports": frozen_observation_report(ledger, cutoff.isoformat()),
                "observation_notice": self.observation_errors.get(market),
            }

    def _advance_validation(
        self, market: str, snapshot: dict, pool: dict, ranks: list[dict],
        cutoff: str, schedule: pd.DataFrame, now: datetime, *, sample: dict,
    ) -> None:
        as_of = snapshot.get("as_of")
        try:
            ledger = self._load(market, "observations", _OBSERVATION_BYTES)
            sessions = [day.date().isoformat() for day in schedule.index]
            updated, changed = advance_observations(
                market, ledger, ranks=ranks, rows=snapshot.get("bars", {}), sessions=sessions,
                as_of=as_of or "", expected=cutoff,
                source=snapshot.get("source", MARKET_META[market]["source"]),
                pool=pool, now=now, opens=dict(zip(sessions, schedule["open"], strict=True)),
                track_gaps=True,
                input_evidence=lambda: observation_input(
                    market, self._catalog(market), snapshot, sample, ranks, now,
                ),
            )
            if changed:
                self._save(market, "observations", updated, _OBSERVATION_BYTES)
            self.observation_errors.pop(market, None)
        except (OSError, ValueError, KeyError, TypeError):
            self.observation_errors[market] = "前瞻记录暂时无法更新，请检查本地记录文件"

    def _validation_loop(self) -> None:
        while not self.stop.is_set():
            for market in MARKET_META:
                try:
                    self._validation_tick(market, datetime.now(timezone.utc))
                except (OSError, TypeError, ValueError, KeyError):
                    self.observation_errors[market] = "前瞻输入暂不可用，等待下次检查"
            self.stop.wait(45)

    def _validation_tick(self, market: str, now: datetime) -> None:
        if self.allow_network:
            self.refresh_catalog(market)
        with self.locks[market]:
            snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
            source = snapshot.get("source", MARKET_META[market]["source"])
            session, cutoff, next_day, schedule = market_session(
                market, now, vendor_day_bar=source == ALPACA_SOURCE,
            )
            key = (snapshot.get("updated_at"), cutoff, session)
            if self.observed_snapshots.get(market) == key:
                return
            sample, pool = self._market_sample(market)
            dates = [stamp.date().isoformat() for stamp in schedule.loc[:str(cutoff)].index[-61:]]
            ranks = _ranking(snapshot.get("bars", {}), pool, dates, str(next_day))
            accepted = ranks if len(ranks) * 5 >= len(UNIVERSES[market]) * 4 else []
            self._advance_validation(
                market, snapshot, pool, accepted, str(cutoff), schedule, now, sample=sample,
            )
            if market not in self.observation_errors:
                self.observed_snapshots[market] = key

    def state(
        self, market: str, *, now: datetime | None = None, track: bool = True,
    ) -> dict:
        self.refresh_catalog(market)
        clock = now or datetime.now(timezone.utc)
        workflow = self.daily_workflows.get(market)
        refresh_status = workflow.snapshot() if workflow is not None else {}
        with self.locks[market]:
            snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
            favorites = self._favorites(market)
            pool, active_pool = self._market_sample(market)
            configured = market == "US" and bool(alpaca_credentials(self.root))
            preferred = ALPACA_SOURCE if configured else MARKET_META[market]["source"]
            source = snapshot.get("source", preferred)
            session, cutoff, next_day, schedule = market_session(
                market, clock, vendor_day_bar=source == ALPACA_SOURCE
            )
            as_of = snapshot.get("as_of")
            fresh = as_of == cutoff.isoformat()
            recent = [] if not as_of else [
                day.date().isoformat() for day in schedule.loc[:as_of].index[-61:]
            ]
            rank_session = next_day
            if as_of and not fresh:
                following = schedule.index[schedule.index > pd.Timestamp(as_of)]
                if len(following):
                    rank_session = following[0].date()
            ranks = _ranking(
                snapshot.get("bars", {}), active_pool, recent, rank_session.isoformat()
            )
            eligible = {row["symbol"] for row in ranks}
            monitored = []
            favorited = []
            for saved in favorites:
                row, active = self._lookup(market, saved["symbol"], saved["listing_id"])
                row = row or saved
                bars = self._history(market, row, snapshot).get("bars", [])
                favorited.append({**public_security(row), "active": active,
                                  "bar": bars[-1] if bars else None})
                if active:
                    monitored.append(row)
            candidates = ranks if fresh and len(ranks) * 5 >= len(pool) * 4 else []
            if candidates:
                reference_key = (snapshot.get("updated_at"), as_of, source, str(rank_session),
                                 self._catalog(market).get("as_of"),
                                 tuple((row["symbol"], row.get("spread_table"))
                                       for row in candidates))
                if self.references.get(market, (None, {}))[0] != reference_key:
                    self.references[market] = (reference_key, {
                        row["symbol"]: daily_price_reference(
                            market, row, snapshot["bars"][row["symbol"]], recent,
                            source=source, next_day=str(rank_session),
                        ) for row in candidates
                    })
                for row in candidates:
                    row["price_guidance"] = self.references[market][1][row["symbol"]]
            priority = {row["listing_id"]: row for row in [*candidates[:5], *monitored[:7]]}
            levels = {row["listing_id"]: self.disclosures.request(market, row)["level"]
                      for row in list(priority.values())[:8]} if track else {}
            for row in [*candidates, *favorited]:
                row["risk_level"] = levels.get(row["listing_id"]) or self.disclosures.read(
                    market, row["listing_id"],
                )["level"]
            return {
                **MARKET_META[market], "market": market, "alpaca_configured": configured,
                "source": source, "next_source": preferred,
                "network": self.allow_network, "session": session, "expected": cutoff.isoformat(),
                "as_of": as_of, "fresh": fresh, "updated_at": snapshot.get("updated_at"),
                "running": refresh_status.get("status") == "RUNNING",
                "error": (
                    refresh_status.get("notice_zh") if refresh_status.get("error_code") else None
                ),
                "refresh": refresh_status,
                "pool": [{**item, "eligible": symbol in eligible} for symbol, item in pool.items()],
                "favorites": favorited, "coverage": len(ranks),
                "candidates": candidates,
                "historical_candidates": (
                    ranks if as_of and as_of < cutoff.isoformat()
                    and len(ranks) * 5 >= len(pool) * 4 else []
                ),
                "symbol_errors": snapshot.get("symbol_errors", {}),
            }

    def security(
        self, market: str, symbol: str, listing_id: str = "", *, force: bool = False,
        request_history: bool = True,
    ) -> dict:
        symbol = normalize_code(market, symbol)
        with self.locks[market]:
            row, active = self._lookup(market, symbol, listing_id)
            if row is None:
                raise ValueError("未在本市场证券名录中找到该股票")
            snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
            history = self._history(market, row, snapshot)
            source = history.get("source", MARKET_META[market]["source"])
            bars = history.get("bars", [])
            _, cutoff, next_day, schedule = market_session(
                market, datetime.now(timezone.utc), vendor_day_bar=source == ALPACA_SOURCE
            )
            fresh = bool(bars and bars[-1]["date"] == str(cutoff))
            status = "ready" if fresh else "missing"
            notice = ""
            if not active:
                status, notice = "inactive", "该证券已移出当前名录，可查看原证券的本地记录"
            elif not self.allow_network:
                if not fresh:
                    status, notice = "offline", "当前为离线模式，暂不能更新该股票的日线"
            elif request_history:
                status, notice = self._request_history(market, row, force=force, fresh=fresh)
            sessions = [day.date().isoformat() for day in schedule.loc[:str(cutoff)].index[-61:]]
            return {
                **MARKET_META[market], **public_security(row), "market": market, "active": active,
                "source": source, "bars": bars, "status": status, "notice": notice,
                "next_session": str(next_day),
                "quote": (
                    self.cached_quote(market, symbol, row["listing_id"]) if active else None
                ),
                "price_guidance": daily_price_reference(
                    market, {**MARKET_META[market], **row}, bars, sessions,
                    source=source, next_day=str(next_day), active=active,
                ),
                "expected": str(cutoff), "research_sample": (
                    symbol in UNIVERSES[market]
                    and row["listing_id"] == legacy_listing_id(market, symbol)
                ),
                **self._security_rules(market, row, snapshot),
            }

    def announcement_check(self, market: str, symbol: str, listing_id: str = "", *,
                           force: bool = False, request: bool = True) -> dict:
        with self.locks[market]:
            row, active = self._lookup(market, normalize_code(market, symbol), listing_id)
            if row is None:
                raise ValueError("未在本市场证券名录中找到该股票")
            if request and active:
                return self.disclosures.request(market, row, force=force)
            return self.disclosures.read(market, row["listing_id"])

    def _request_history(
        self, market: str, row: dict, *, force: bool, fresh: bool
    ) -> tuple[str, str]:
        listing_id = row["listing_id"]
        with self.history_lock:
            if listing_id in self.history_pending:
                return "loading", "正在下载该股票的日线"
            prior = self.history_results.get(listing_id)
            if not force and prior and monotonic() - prior[0] < 120:
                return prior[1], prior[2]
            if fresh and not force:
                return "ready", ""
            if self.stop.is_set() or len(self.history_pending) >= 16:
                return "busy", "日线下载任务较多，请稍后重试"
            self.history_pending.add(listing_id)
            if len(self.history_results) >= 256:
                self.history_results.pop(next(iter(self.history_results)))
            self.history_executor.submit(self._download_history, market, row)
        return "loading", "正在下载该股票的日线"

    def _download_history(self, market: str, row: dict) -> None:
        symbol, listing_id = row["symbol"], row["listing_id"]
        status, notice = "error", "暂时无法取得该股票的日线，请稍后重试"
        try:
            credentials = alpaca_credentials(self.root) if market == "US" else {}
            source = ALPACA_SOURCE if credentials else MARKET_META[market]["source"]
            now = datetime.now(timezone.utc)
            _, cutoff, _, schedule = market_session(
                market, now, vendor_day_bar=bool(credentials)
            )
            start = cutoff - timedelta(days=370)
            if row.get("history_from"):
                start = max(start, datetime.fromisoformat(row["history_from"]).date())
            if start > cutoff:
                raise ForeignDataError("该证券尚无符合当前上市身份的完整交易日")
            allowed = {
                day.date().isoformat() for day in schedule.loc[str(start):str(cutoff)].index
            }
            if credentials:
                rows = alpaca_daily([symbol], start, cutoff, credentials).get(symbol, [])
            else:
                rows = sina_daily(symbol, start, cutoff, market=market)
            bars, rejected = _checked_bars(rows, allowed)
            if not bars:
                raise ForeignDataError("免费行情源暂无该证券的有效日线")
            with self.locks[market]:
                if self.stop.is_set():
                    return
                snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
                previous = self._history(market, row, snapshot).get("bars", [])
                if not previous or previous[-1]["date"] <= bars[-1]["date"]:
                    self._save(market, f"history/{listing_id}", {
                        "source": source, "adjustment": "raw-ohlc-adjusted-close",
                        "market": market, "listing_id": listing_id, "bars": bars,
                    }, _HISTORY_BYTES)
            status, notice = "ready", ""
            if bars[-1]["date"] < str(cutoff):
                status, notice = "stale", "当前来源尚无最近交易日日线，显示已有数据"
            if rejected:
                notice = (notice + " · " if notice else "") + f"已排除 {rejected} 个异常交易日"
        except ForeignDataError as exc:
            notice = str(exc)
        except Exception:
            pass
        finally:
            with self.history_lock:
                self.history_pending.discard(listing_id)
                self.history_results[listing_id] = (monotonic(), status, notice)

    @staticmethod
    def _security_rules(market: str, row: dict, snapshot: dict) -> dict:
        if market == "US":
            return {"board_lot": 1}
        metadata = snapshot.get("exchange_metadata", {})
        official = {key: row[key] for key in ("board_lot", "board_lot_as_of", "stamp_duty")
                    if key in row}
        if official:
            return official
        if row["listing_id"] != legacy_listing_id(market, row["symbol"]):
            return {}
        return {
            "board_lot_as_of": metadata.get("as_of"),
            **metadata.get("items", {}).get(row["symbol"], {}),
        }

    def account(self, market: str) -> dict:
        now = datetime.now(timezone.utc)
        with self.locks[market]:
            ledger = self._load(market, "ledger", _LEDGER_BYTES)
            return self._account_view(market, ledger, now)

    @staticmethod
    def _settlement_record(market: str, event: dict, amendments: dict) -> dict:
        if event["action"] != "sell":
            return event
        amendment = amendments.get(event["id"])
        if amendment:
            return {
                **event, "settles_on": amendment["date"], "settlement_status": amendment["mode"],
            }
        estimate = equity_settlement_date(market, date.fromisoformat(event["date"]))
        legacy_difference = (
            "settlement_status" not in event and event.get("settles_on") != estimate
        )
        return {
            **event, "settles_on": None if legacy_difference else estimate,
            "settlement_estimate": estimate,
            "settlement_status": "ESTIMATED" if estimate and not legacy_difference else
            "NEEDS_REVIEW",
        }

    def _account_view(
        self, market: str, ledger: dict, now: datetime, *, existing_count: int | None = None,
    ) -> dict:
        today = now.astimezone(ZoneInfo(TIMEZONES[market])).date().isoformat()
        events = ledger.get("events", [])
        amendments = {entry["event_id"]: entry for entry in ledger.get("settlements", [])}
        corrections = {entry["event_id"]: entry for entry in ledger.get("corrections", [])}
        effective = [
            {**event, **corrections[event["id"]]["replacement"],
             "correction": {
                 "reason": corrections[event["id"]]["reason"],
                 "recorded_at": corrections[event["id"]]["recorded_at"],
             }}
            if event["id"] in corrections else event for event in events
        ]
        records = [
            dict(self._settlement_record(market, event, amendments),
                 listing_id=event.get("listing_id", legacy_listing_id(market, event["symbol"])),
                 )
            if "symbol" in event else event for event in effective
        ]
        result = account_snapshot(
            records, today, intraday=True,
            existing_count=len(records) if existing_count is None else existing_count,
        )
        snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
        for index, holding in enumerate(result["positions"]):
            symbol = holding["symbol"]
            listing_id = holding["listing_id"]
            row, active = self._lookup(market, symbol, listing_id)
            if row is None:
                row = next(
                    (record["security"] for record in reversed(records)
                     if record.get("listing_id") == listing_id and record.get("security")),
                    {"symbol": symbol, "name": symbol, "listing_id": listing_id,
                     "currency": MARKET_META[market]["currency"]},
                )
            history = self._history(market, row, snapshot)
            rows = history.get("bars", [])
            holding.update(public_security(row), active=active, bar=rows[-1] if rows else None)
            risk = (
                self.disclosures.request(market, row) if active and index < 5
                else self.disclosures.read(market, listing_id)
            )
            holding["risk_level"] = risk["level"]
            source = history.get("source", MARKET_META[market]["source"])
            _, cutoff, next_day, schedule = market_session(
                market, now, vendor_day_bar=source == ALPACA_SOURCE,
            )
            sessions = [day.date().isoformat() for day in schedule.loc[:str(cutoff)].index[-61:]]
            holding["price_guidance"] = daily_price_reference(
                market, {**MARKET_META[market], **row}, rows, sessions,
                source=source, next_day=str(next_day), active=active,
            )
            holding["expected"] = str(cutoff)
        review = [
            {"id": original["id"], "symbol": original["symbol"], "date": original["date"],
             "original": original.get("settles_on"), "estimate": updated["settlement_estimate"]}
            for original, updated in zip(events, records, strict=True)
            if original["action"] == "sell" and original["id"] not in amendments
            and (updated["settles_on"] is None or original["settles_on"] != updated["settles_on"])
        ]
        return {**result, "today": today, "history": records[-20:][::-1],
                "settlement_review": review[-100:][::-1],
                "settlement_review_count": len(review)}

    def revise_settlement(self, market: str, data: dict, *, commit: bool) -> dict:
        keys = {"event_id", "date"}
        if not isinstance(data, dict) or set(data) != (keys | ({"token"} if commit else set())):
            raise ValueError("交收复核请求格式无效")
        if not all(isinstance(value, str) for value in data.values()):
            raise ValueError("交收复核值无效")
        now = datetime.now(timezone.utc)
        today = now.astimezone(ZoneInfo(TIMEZONES[market])).date()
        with self.locks[market]:
            ledger = self._load(market, "ledger", _LEDGER_BYTES)
            event = next((row for row in ledger.get("events", [])
                          if row["id"] == data["event_id"] and row["action"] == "sell"), None)
            if not event:
                raise ValueError("找不到对应的卖出记录")
            if data["date"]:
                confirmed = date.fromisoformat(data["date"])
                if not event["date"] < confirmed.isoformat() <= today.isoformat():
                    raise ValueError("实际交收日须晚于成交日且不晚于市场当地今天")
                settlement = confirmed.isoformat()
                mode = "CONFIRMED"
            else:
                settlement = equity_settlement_date(market, date.fromisoformat(event["date"]))
                if settlement is None:
                    raise ValueError("该日期无可用交收估算，请填写券商确认日期")
                mode = "ESTIMATED"
            anchor = json.dumps([market, ledger, data["event_id"], settlement, mode],
                                sort_keys=True, ensure_ascii=False).encode("utf-8")
            token = hmac.new(self.settlement_token_key, anchor, hashlib.sha256).hexdigest()
            updated = {**ledger, "settlements": [*ledger.get("settlements", []), {
                "event_id": event["id"], "date": settlement, "mode": mode,
                "recorded_at": now.isoformat(),
            }]}
            before = self._account_view(market, ledger, now)
            after = self._account_view(market, updated, now)
            preview = {
                "token": token, "original": event["settles_on"], "settles_on": settlement,
                "settlement_status": mode, "before_cash": before["cash"], "cash": after["cash"],
                "before_pending": before["pending"], "pending": after["pending"],
            }
            if not commit:
                return preview
            if not hmac.compare_digest(token, data["token"]):
                raise ValueError("交收复核已失效，请重新预览")
            self._save(market, "ledger", updated, _LEDGER_BYTES)
            return after

    def record(self, market: str, data: dict, *, commit: bool) -> dict:
        now = datetime.now(timezone.utc)
        with self.locks[market]:
            ledger = self._load(market, "ledger", _LEDGER_BYTES)
            events = ledger.get("events", [])
            event, row = self._record_event(market, data, now)
            existing = next((item for item in events if item["id"] == event["id"]), None)
            if existing is not None:
                self._assert_same_event(market, existing, event)
            updated = {**ledger, "events": events if existing else [*events, event]}
            result = self._account_view(market, updated, now, existing_count=len(events))
            if commit and existing is None:
                self._save(market, "ledger", updated, _LEDGER_BYTES)
            if event["action"] != "deposit":
                snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
                rules = self._security_rules(market, row, snapshot)
                result.update(rules)
                if market == "HK" and rules.get("board_lot_as_of") == result["today"]:
                    result["levies"] = estimated_hk_levies(event, rules)
            return {**result, "event": event, "committed": commit}

    def _record_event(self, market: str, data: dict, now: datetime) -> tuple[dict, dict | None]:
        if not isinstance(data, dict):
            raise ValueError("账本记录格式无效")
        symbol = data.get("symbol", "")
        requested_id = data.get("listing_id", "")
        if not isinstance(symbol, str) or not isinstance(requested_id, str):
            raise ValueError("股票代码或证券标识无效")
        symbol = normalize_code(market, symbol)
        row, active = self._lookup(market, symbol, requested_id)
        if row and row["currency"] != MARKET_META[market]["currency"]:
            raise ValueError("证券柜台币种与本市场账本币种不同")
        fields = {key: value for key, value in data.items() if key != "listing_id"}
        if "symbol" in fields:
            fields["symbol"] = symbol
        event = prepare_event(market, fields, {symbol: row} if row and active else {}, now)
        if "symbol" in event:
            event.update(listing_id=row["listing_id"], security=public_security(row))
        return event, row

    @staticmethod
    def _assert_same_event(market: str, existing: dict, incoming: dict) -> None:
        ignored = {"settles_on", "settlement_status", "security", "listing_id"}
        if any(existing.get(key) != value for key, value in incoming.items() if key not in ignored):
            raise ValueError("该记录编号已用于另一笔交易")
        if incoming.get("listing_id") and existing.get(
            "listing_id", legacy_listing_id(market, incoming["symbol"]),
        ) != incoming["listing_id"]:
            raise ValueError("该记录编号关联的上市证券已变化")

    def revise_trade(self, market: str, data: dict, *, commit: bool) -> dict:
        keys = {"event_id", "reason", "values"}
        if not isinstance(data, dict) or set(data) != keys | ({"token"} if commit else set()):
            raise ValueError("账本更正请求格式无效")
        reason = data["reason"]
        token = data.get("token", "")
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 120:
            raise ValueError("请填写 1 到 120 字的更正原因")
        if commit and (not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{64}", token)):
            raise ValueError("请在预览后确认更正")
        now = datetime.now(timezone.utc)
        with self.locks[market]:
            ledger = self._load(market, "ledger", _LEDGER_BYTES)
            events = ledger.get("events", [])
            target = next(((i, row) for i, row in enumerate(events)
                           if row["id"] == data["event_id"]), None)
            if target is None:
                raise ValueError("未找到待更正的交易记录")
            index, event = target
            action = event["action"]
            expected_fields = {"amount"} if action == "deposit" else {"quantity", "price", "fee"}
            values = data["values"]
            if not isinstance(values, dict) or set(values) != expected_fields:
                raise ValueError("只可更正该记录类型的金额、数量或费用")
            symbol = event.get("symbol", "")
            request = {
                "id": event["id"], "action": action, "date": event["date"], "symbol": symbol,
                "quantity": "", "price": "", "fee": "", "amount": "", **values,
            }
            revised = prepare_event(market, request, {symbol: {}}, now)
            if action != "deposit":
                expected_fields.add("notional")
            replacement = {key: revised[key] for key in expected_fields}
            edits = ledger.get("corrections", [])
            previous = next((row["replacement"] for row in reversed(edits)
                             if row["event_id"] == event["id"]), event)
            if all(previous.get(key) == value for key, value in replacement.items()):
                raise ValueError("更正值与当前记录一致")
            audit = {
                "event_id": event["id"], "reason": reason.strip(), "replacement": replacement,
            }
            anchor = canonical_bytes([market, ledger, audit])
            expected = hmac.new(self.settlement_token_key, anchor, hashlib.sha256).hexdigest()
            if commit and not hmac.compare_digest(expected, token):
                raise ValueError("账本已变化，更正预览已失效")
            candidate = {**ledger, "corrections": [
                *edits, {**audit, "recorded_at": now.isoformat()},
            ]}
            result = self._account_view(market, candidate, now, existing_count=index)
            if commit:
                self._save(market, "ledger", candidate, _LEDGER_BYTES)
                return result
            return {"token": expected, "account": result}

    def import_ledger(self, market: str, data: dict, *, commit: bool) -> dict:
        expected_fields = {"csv", "token"} if commit else {"csv"}
        if not isinstance(data, dict) or set(data) != expected_fields:
            raise ValueError("账本导入请求格式无效")
        token = data.get("token", "")
        if commit and (not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{64}", token)):
            raise ValueError("请在预览后确认导入")
        rows = ledger_csv_rows(market, data["csv"])
        now = datetime.now(timezone.utc)
        with self.locks[market]:
            ledger = self._load(market, "ledger", _LEDGER_BYTES)
            prior = ledger.get("events", [])
            seen = {event["id"]: event for event in prior}
            added = []
            for csv_row in rows:
                event, _ = self._record_event(market, csv_row, now)
                existing = seen.get(event["id"])
                if existing is None:
                    added.append(event)
                    seen[event["id"]] = event
                else:
                    self._assert_same_event(market, existing, event)
            added.sort(key=lambda event: event["date"])
            updated = {**ledger, "events": [*prior, *added]}
            result = self._account_view(market, updated, now, existing_count=len(prior))
            anchor = canonical_bytes([market, ledger, added])
            expected = hmac.new(self.settlement_token_key, anchor, hashlib.sha256).hexdigest()
            if commit and added:
                if not hmac.compare_digest(expected, token):
                    raise ValueError("账本已变化或导入预览已失效，请重新预览")
                self._save(market, "ledger", updated, _LEDGER_BYTES)
            return {
                "account": result, "added": len(added), "duplicates": len(rows) - len(added),
                "token": expected if not commit else "", "committed": commit,
            }

    def favorite(self, market: str, symbol: str, action: str, listing_id: str = "") -> None:
        symbol = normalize_code(market, symbol)
        if action not in {"add", "remove"}:
            raise ValueError("自选操作或股票代码无效")
        with self.locks[market]:
            row, active = self._lookup(market, symbol, listing_id)
            if action == "add" and not active:
                raise ValueError("请从当前市场证券名录中选择股票")
            target_id = listing_id or (
                row["listing_id"] if row else legacy_listing_id(market, symbol)
            )
            items = [item for item in self._favorites(market) if item["listing_id"] != target_id]
            if action == "add":
                if len(items) >= 200:
                    raise ValueError("自选已达 200 只，请先移除部分股票")
                items.append(public_security(row))
            self._save(market, "favorites", {"items": items}, _FAVORITES_BYTES)
        if action == "add" and self.allow_network:
            try:
                self.security(market, symbol, target_id)
            except (OSError, ValueError):
                # A cache problem must not invalidate a favorite already saved.
                pass

    def quotes(self, market: str) -> dict:
        source = "Alpaca IEX 单交易所成交" if market == "US" else "新浪财经港股快照"
        with self.locks[market]:
            identities = tuple(
                (item["symbol"], item["listing_id"]) for item in self._favorites(market)
                if self._lookup(market, item["symbol"], item["listing_id"])[1]
            )
        favorites = tuple(symbol for symbol, _ in identities)
        cohort = hashlib.sha256(canonical_bytes(sorted(identities))).hexdigest()
        empty = {"source": source, "quotes": {}, "requested": len(favorites),
                 "runtime_version": __version__, "priority_cohort": cohort,
                 "fresh_count": 0, "maximum_age_seconds": 90,
                 "coverage": "IEX 单交易所" if market == "US" else "公开快照"}
        if not self.allow_network:
            return {**empty, "status": "OFFLINE"}
        if not favorites:
            return {**empty, "status": "NO_SYMBOLS"}
        with self.quote_locks[market]:
            now = datetime.now(timezone.utc)
            status, _, _, _ = market_session(market, now)
            if status != "常规交易时段":
                return {**empty, "status": "MARKET_CLOSED",
                        "notice_zh": status + "，显示最近日线收盘"}
            cached = self.quote_cache.get(market)
            if cached and cached[1] == identities and (now - cached[0]).total_seconds() < 15:
                return self._age_quotes(cached[2], now)
            credentials = alpaca_credentials(self.root) if market == "US" else {}
            if market == "US" and not credentials:
                return {**empty, "status": "NOT_CONFIGURED",
                        "notice_zh": "配置 Alpaca Basic 密钥后可查看 IEX 单交易所成交"}
            started = monotonic()
            try:
                ticks = {}
                for start in range(0, len(favorites), 30):
                    batch = list(favorites[start:start + 30])
                    try:
                        ticks.update(alpaca_iex_trades(batch, credentials) if credentials
                                     else sina_hk_trades(batch))
                    except ForeignDataError:
                        if len(favorites) <= 30:
                            raise
                result = {**empty, "quotes": {}, "status": "OK"}
                received = datetime.now(timezone.utc)
                for symbol in favorites:
                    tick = ticks.get(symbol)
                    if not tick:
                        continue
                    value, raw_time = tick
                    event = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                    age = (received - event).total_seconds()
                    if math.isfinite(float(value)) and float(value) > 0 and -3 <= age:
                        result["quotes"][symbol] = {
                            "price": float(value), "timestamp": event.isoformat(),
                            "fresh": age <= 90,
                        }
                result["fresh_count"] = sum(quote["fresh"] for quote in result["quotes"].values())
            except ForeignDataError as error:
                result = {**empty, "status": "PROVIDER_ERROR", "notice_zh": str(error)}
            except (ValueError, KeyError, TypeError):
                result = {**empty, "status": "INVALID_DATA", "notice_zh": "盘中快照字段无效"}
            result["request_elapsed_ms"] = round((monotonic() - started) * 1000)
            result = self._age_quotes(result, datetime.now(timezone.utc))
            self.quote_cache[market] = (now, identities, result)
            return result

    @staticmethod
    def _age_quotes(result: dict, now: datetime) -> dict:
        maximum = result["maximum_age_seconds"]
        ages = {symbol: (now - datetime.fromisoformat(quote["timestamp"])).total_seconds()
                for symbol, quote in result["quotes"].items()}
        quotes = {
            symbol: {**quote, "fresh": -3 <= ages[symbol] <= maximum}
            for symbol, quote in result["quotes"].items()
        }
        fresh = sum(row["fresh"] for row in quotes.values())
        status = result["status"]
        if status in {"OK", "DEGRADED"}:
            status = "OK" if fresh * 100 >= result["requested"] * 95 else "DEGRADED"
        return {**result, "quotes": quotes, "fresh_count": fresh, "status": status,
                "oldest_fresh_seconds": max(
                    (round(ages[symbol], 2) for symbol, row in quotes.items() if row["fresh"]),
                    default=None,
                )}

    def cached_quote(self, market: str, symbol: str, listing_id: str) -> dict | None:
        cached = self.quote_cache.get(market)
        if not cached or (symbol, listing_id) not in cached[1]:
            return None
        now = datetime.now(timezone.utc)
        session, _, _, _ = market_session(market, now)
        if session != "常规交易时段":
            return None
        quote = self._age_quotes(cached[2], now)["quotes"].get(symbol)
        if quote and quote["fresh"]:
            return {**quote, "source": cached[2]["source"], "coverage": cached[2]["coverage"]}
        return None

    def refresh(self, market: str) -> None:
        if not self.allow_network:
            raise ValueError("当前工作台以离线模式运行")
        self.daily_workflows[market].retry_after_review()
        self.daily_workflows[market].start()

    def _target_session(self, market: str, now: datetime) -> date:
        preferred = market == "US" and bool(alpaca_credentials(self.root))
        return market_session(market, now, vendor_day_bar=preferred)[1]

    def _daily_complete(self, market: str, day: date) -> bool:
        with self.locks[market]:
            snapshot = self._load(market, "daily", _SNAPSHOT_BYTES)
            return self._batch_coverage(market, snapshot, day)["eligible"] * 5 >= (
                len(UNIVERSES[market]) * 4
            )

    def _batch_coverage(self, market: str, snapshot: dict, day: date) -> dict:
        _, _, _, schedule = market_session(market, datetime.now(timezone.utc))
        dates = [stamp.date().isoformat() for stamp in schedule.loc[:str(day)].index[-61:]]
        _, active = self._market_sample(market)
        eligible = _ranking(snapshot.get("bars", {}), active, dates, "")
        return {
            "eligible": len(eligible), "sample_size": len(UNIVERSES[market]),
            "symbol_errors": snapshot.get("symbol_errors", {}),
        }

    def _refresh(self, market: str, day: date) -> EODRefreshResult:
        credentials = alpaca_credentials(self.root) if market == "US" else {}
        try:
            coverage = self._download(market, credentials, day)
        except ForeignDataError as exc:
            return EODRefreshResult(False, "PROVIDER_ERROR", str(exc))
        if coverage["eligible"] * 5 < coverage["sample_size"] * 4:
            return EODRefreshResult(False, "STALE_DATA", "目标交易日覆盖率不足 80%", coverage)
        if not self.stop.is_set():
            self._validation_tick(market, datetime.now(timezone.utc))
        return EODRefreshResult(True, "FRESH", f"日线已更新至 {day}", coverage)

    def _download(self, market: str, credentials: dict, cutoff: date) -> dict:
        now = datetime.now(timezone.utc)
        source = ALPACA_SOURCE if credentials else MARKET_META[market]["source"]
        _, _, _, schedule = market_session(market, now, vendor_day_bar=source == ALPACA_SOURCE)
        start = cutoff - timedelta(days=370)
        allowed = {day.date().isoformat() for day in schedule.loc[str(start):str(cutoff)].index}
        with self.locks[market]:
            symbols = [
                symbol for symbol in UNIVERSES[market]
                if self._lookup(market, symbol, legacy_listing_id(market, symbol))[1]
            ]
        errors, bars = {}, {}

        def validate(rows: list[dict]) -> tuple[list[dict], str | None]:
            clean, rejected = _checked_bars(rows, allowed)
            notice = f"已排除 {rejected} 个异常交易日" if rejected else None
            return clean, notice

        def read_sina(symbol: str) -> tuple[str, list[dict], str | None]:
            if self.stop.is_set():
                return symbol, [], "刷新已停止"
            try:
                clean, notice = validate(sina_daily(symbol, start, cutoff, market=market))
                return symbol, clean, notice
            except ForeignDataError as exc:
                return symbol, [], str(exc)
            except Exception:
                return symbol, [], "新浪日线或复权格式异常"

        if source != ALPACA_SOURCE:
            with ThreadPoolExecutor(max_workers=4) as executor:
                for symbol, rows, error in executor.map(read_sina, symbols):
                    if rows:
                        bars[symbol] = rows
                    if error:
                        errors[symbol] = error
        else:
            for symbol, rows in alpaca_daily(symbols, start, cutoff, credentials).items():
                try:
                    clean, notice = validate(rows)
                    if clean:
                        bars[symbol] = clean
                    if notice:
                        errors[symbol] = notice
                except (ValueError, TypeError, KeyError):
                    errors[symbol] = "日线数值或复权配对无效"
        for symbol in symbols:
            if symbol not in bars or bars[symbol][-1]["date"] != cutoff.isoformat():
                errors.setdefault(symbol, "目标交易日日线尚未到齐")
        if not bars:
            raise ForeignDataError("本次没有通过校验的日线")
        exchange_metadata = None
        if market == "HK" and not self.stop.is_set():
            try:
                exchange_metadata = hkex_board_lots(symbols)
            except (ForeignDataError, OSError, ValueError, KeyError):
                pass  # The quotes remain usable and an older metadata timestamp remains visible.
        with self.locks[market]:
            if self.stop.is_set():
                raise ForeignDataError("刷新已停止")
            previous = self._load(market, "daily", _SNAPSHOT_BYTES)
            if previous.get("source", MARKET_META[market]["source"]) == source:
                for symbol, prior in previous.get("bars", {}).items():
                    rows = [row for row in prior if row["date"] <= str(cutoff)]
                    if rows and (symbol not in bars or rows[-1]["date"] > bars[symbol][-1]["date"]):
                        bars[symbol] = rows
            as_of = max(rows[-1]["date"] for rows in bars.values())
            snapshot = {
                "as_of": as_of, "updated_at": now.isoformat(), "bars": bars,
                "symbol_errors": errors,
                "source": source,
                "exchange_metadata": exchange_metadata or previous.get("exchange_metadata", {}),
            }
            coverage = self._batch_coverage(market, snapshot, cutoff)
            if as_of == cutoff.isoformat() and coverage["eligible"] * 5 >= (
                coverage["sample_size"] * 4
            ):
                self._save(market, "daily", snapshot, _SNAPSHOT_BYTES)
            return coverage
