"""Local-only HTTP dashboard for the real-time paper monitor."""

# ruff: noqa: E501

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from a_share_quant.data.realtime.cache import RealtimeQuoteCache
from a_share_quant.research.evolution import EvolutionRegistry
from a_share_quant.runtime.daily_bundle import DailyBundleTransaction
from a_share_quant.runtime.daily_refresh import refresh_daily_data_if_due
from a_share_quant.runtime.daily_refresh_worker import (
    DailyProviderUnavailable,
    run_bounded_daily_refresh,
)
from a_share_quant.runtime.eod_coordinator import EODCoordinator, EODRefreshResult
from a_share_quant.runtime.official_daily import load_or_generate_official_store
from a_share_quant.runtime.price_guidance import load_or_generate_price_guidance_store
from a_share_quant.runtime.public_risk import PublicRiskCoordinator
from a_share_quant.runtime.research_jobs import ResearchJobSupervisor
from a_share_quant.storage.official_signal_store import OfficialSignalStore
from a_share_quant.storage.price_guidance_store import PriceGuidanceStore
from a_share_quant.storage.public_risk_store import PublicRiskStore
from a_share_quant.workbench.advisory_service import AdvisoryWorkbenchService
from a_share_quant.workbench.agent_runtime import AgentRuntime
from a_share_quant.workbench.context_tools import WorkbenchContextTools
from a_share_quant.workbench.foreign_markets import MARKET_META, ForeignMarkets
from a_share_quant.workbench.security_catalog import EXCHANGES, SIX_DIGITS, SecurityCatalog
from a_share_quant.workbench.service import WorkbenchService
from a_share_quant.workbench.watchlist import Watchlist
from a_share_quant.workbench.watchlist_quotes import WatchlistQuotes
from a_share_quant.workbench.workspace_backup import WorkspaceBackup

_UI_ROOT = Path(__file__).with_name("static")
_UI_ASSETS = {
    "/assets/workbench.css": ("workbench.css", "text/css; charset=utf-8"),
    "/assets/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
    "/assets/watchlist.js": ("watchlist.js", "text/javascript; charset=utf-8"),
    "/assets/foreign-markets.js": ("foreign-markets.js", "text/javascript; charset=utf-8"),
    "/assets/workspace-backup.js": ("workspace-backup.js", "text/javascript; charset=utf-8"),
    "/assets/agent.js": ("agent.js", "text/javascript; charset=utf-8"),
    "/assets/echarts.min.js": ("echarts.min.js", "text/javascript; charset=utf-8"),
}

_RESEARCH_CONTEXT_KEYS = frozenset(
    {
        "session_completed",
        "data_fingerprint",
        "data_refreshed",
        "outcome_cutoff",
        "settlement_fingerprint",
    }
)


class ResearchLifecycle:
    """Own periodic research scheduling for exactly one workbench server.

    The lifecycle owns no provider configuration or arbitrary worker inputs:
    it receives a fixed, workbench-derived evidence snapshot and delegates
    allowlist/resource enforcement to :class:`ResearchJobSupervisor`.  The
    first tick is immediate; later ticks wait on an event so shutdown cannot
    busy-loop or race a new child launch after it returns.
    """

    def __init__(
        self,
        supervisor: ResearchJobSupervisor,
        context_supplier: Callable[[datetime], Mapping[str, object]],
        *,
        clock: Callable[[], datetime] | None = None,
        interval_seconds: float = 30.0,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("research tick interval must be positive")
        self._supervisor = supervisor
        self._context_supplier = context_supplier
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._interval_seconds = float(interval_seconds)
        self._stop_event = threading.Event()
        self._tick_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> tuple[str, ...]:
        """Run one tick now, then wait between subsequent ticks."""

        if self._thread is not None:
            return ()
        started = self.tick()
        if not self._stop_event.is_set():
            self._thread = threading.Thread(
                target=self._run,
                name="a-share-research-lifecycle",
                daemon=True,
            )
            self._thread.start()
        return started

    def tick(self) -> tuple[str, ...]:
        """Safely collect/queue one internal lifecycle snapshot."""

        if self._stop_event.is_set():
            return ()
        with self._tick_lock:
            if self._stop_event.is_set():
                return ()
            try:
                now = _utc_clock(self._clock())
                context = self._context_supplier(now)
                if not isinstance(context, Mapping) or set(context) - _RESEARCH_CONTEXT_KEYS:
                    return ()
                normalized = dict(context)
                self._supervisor.register_default_jobs(now=now, **normalized)
                # ``stop`` takes this lock after setting the event.  Checking
                # again prevents a final tick from launching a child during
                # server teardown.
                if self._stop_event.is_set():
                    return ()
                return self._supervisor.start_due_jobs(now=now)
            except (TypeError, ValueError, OSError):
                # Evidence is unavailable or malformed.  The worker remains
                # untouched; the next bounded tick may retry with fresh state.
                return ()

    def stop(self, *, timeout_seconds: float = 5.0) -> None:
        """Prevent further ticks and wait for an in-flight tick to finish."""

        self._stop_event.set()
        with self._tick_lock:
            pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, timeout_seconds))

    def _run(self) -> None:
        while not self._stop_event.wait(self._interval_seconds):
            self.tick()


class WorkbenchHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(
        self,
        server_address: tuple[str, int],
        service: WorkbenchService,
        advisory_service: AdvisoryWorkbenchService | None = None,
        supervisor: ResearchJobSupervisor | None = None,
        governance: EvolutionRegistry | None = None,
        research_lifecycle: ResearchLifecycle | None = None,
        agent_runtime: AgentRuntime | None = None,
        watchlist: Watchlist | None = None,
        foreign_markets: ForeignMarkets | None = None,
    ) -> None:
        if server_address[0] != "127.0.0.1":
            raise ValueError("the workbench must bind to 127.0.0.1")
        self.service = service
        self.advisory_service = advisory_service
        self.supervisor = supervisor
        self.governance = governance
        self.research_lifecycle = research_lifecycle
        self.agent_runtime = agent_runtime or AgentRuntime(
            WorkbenchContextTools(service, advisory_service),
        )
        self.watchlist = watchlist
        self.foreign_markets = foreign_markets
        self.workspace_backup: WorkspaceBackup | None = None
        self.agent_runtime.foreign = foreign_markets
        self.watchlist_quotes = WatchlistQuotes(service) if watchlist is not None else None
        self._governance_previews: dict[str, tuple[str, str, str]] = {}
        super().__init__(server_address, WorkbenchRequestHandler)

    def server_close(self) -> None:
        if self.foreign_markets is not None:
            self.foreign_markets.close()
        self.agent_runtime.stop()
        if self.watchlist_quotes is not None:
            self.watchlist_quotes.close()
        if self.watchlist is not None:
            self.watchlist.catalog.close()
            self.watchlist.history.close()
        super().server_close()


class WorkbenchRequestHandler(BaseHTTPRequestHandler):
    server: WorkbenchHTTPServer

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler API
        path = urlparse(self.path).path
        if path.startswith("/api/agent/") and not self._agent_origin_valid():
            self._write_json({"notice_zh": "Agent 请求须来自本地工作台。"},
                             status=HTTPStatus.FORBIDDEN)
            return
        if path == "/":
            self._write_html((_UI_ROOT / "index.html").read_text(encoding="utf-8"))
        elif path == "/advisory":
            self._write_html((_UI_ROOT / "index.html").read_text(encoding="utf-8"))
        elif path == "/classic":
            self._write_html(_DASHBOARD_HTML)
        elif path == "/classic/advisory":
            self._write_html(_ADVISORY_DASHBOARD_HTML)
        elif path in _UI_ASSETS:
            body = (_UI_ROOT / _UI_ASSETS[path][0]).read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", _UI_ASSETS[path][1])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        elif path in {
            "/api/foreign/state", "/api/foreign/security", "/api/foreign/quotes",
            "/api/foreign/account", "/api/foreign/search", "/api/foreign/disclosures",
            "/api/foreign/validation",
        }:
            self._foreign_request(path)
        elif path in {"/api/securities/search", "/api/watchlist", "/api/stocks/history/status"}:
            self._watchlist_read(path)
        elif path == "/api/stocks/history":
            from a_share_quant.workbench.stock_history import load_history

            query = parse_qs(urlparse(self.path).query)
            try:
                symbol, limit = query.get("symbol", [""])[0], query.get("limit", ["120"])[0]
                exchange = query.get("exchange", [""])[0]
                watchlist = self.server.watchlist
                if exchange:
                    if watchlist is None or not self._agent_origin_valid():
                        raise ValueError("证券名录不可用")
                    result = watchlist.history.read(exchange, symbol, limit)
                else:
                    result = load_history(symbol, limit)
                self._write_json(result)
            except ValueError:
                self._write_json({"error": "证券代码或范围无效"}, status=HTTPStatus.BAD_REQUEST)
            except (OSError, KeyError):
                self._write_json({"error": "本地日线暂不可用"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
        elif path == "/api/workspace-backup":
            self._backup_request("status")
        elif path == "/api/health":
            self._write_json(self.server.service.health())
        elif path == "/api/state":
            self._write_json(self.server.service.snapshot())
        elif path == "/api/workflow/health":
            health = self.server.service.workflow_health()
            health["stages"]["agent"] = self.server.agent_runtime.status()
            self._write_json(health)
        elif path == "/api/agent/status":
            self._write_json(self.server.agent_runtime.status())
        elif path == "/api/agent/task":
            query = parse_qs(urlparse(self.path).query)
            try:
                self._write_json(self.server.agent_runtime.task(query.get("id", [""])[0]))
            except (KeyError, ValueError, RuntimeError, OSError):
                self._write_json({"notice_zh": "任务不存在或当前证据无法核验。"},
                                 status=HTTPStatus.NOT_FOUND)
        elif path in {"/api/analysis/context", "/api/analysis/holding-context"}:
            query = parse_qs(urlparse(self.path).query)
            try:
                tools = WorkbenchContextTools(self.server.service, self.server.advisory_service)
                symbol = query.get("symbol", [""])[0]
                result = (tools.get_holding_context(symbol)
                          if path.endswith("holding-context") else tools.get_stock_context(symbol))
                self._write_json(result)
            except (TypeError, ValueError):
                self._write_json({"error": "证券代码无效或核验依据不完整"}, status=HTTPStatus.BAD_REQUEST)
            except (OSError, RuntimeError):
                self._write_json({"error": "核验依据暂不可用"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
        elif path == "/api/advisory/holdings":
            self._write_advisory_response(lambda service: service.holdings())
        elif path == "/api/advisory/guidance":
            self._write_advisory_response(lambda service: service.today_guidance())
        elif path == "/api/advisory/health":
            self._write_advisory_response(lambda service: service.model_data_health())
        elif path == "/api/advisory/imports":
            self._write_advisory_response(lambda service: service.list_account_imports())
        elif path == "/api/models/governance":
            self._write_governance_state()
        elif path == "/api/models/progress":
            from a_share_quant.workbench.research_summary import research_summary

            try:
                self._write_json(research_summary())
            except (OSError, ValueError, RuntimeError):
                self._write_json({"status": "UNAVAILABLE", "notice_zh": "预测账本读取或完整性校验失败"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
        elif path == "/api/refresh":
            self._write_json(
                {"error": "use POST with the local refresh request header"},
                status=HTTPStatus.METHOD_NOT_ALLOWED,
            )
        else:
            self._write_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
        path = urlparse(self.path).path
        if path.startswith("/api/agent/"):
            self._agent_request(path)
            return
        if path in {"/api/securities/refresh", "/api/watchlist", "/api/stocks/history/download"}:
            self._watchlist_write(path)
            return
        if path in {
            "/api/foreign/refresh", "/api/foreign/favorite",
            "/api/foreign/ledger-preview", "/api/foreign/ledger-record",
            "/api/foreign/ledger-import-preview", "/api/foreign/ledger-import-confirm",
            "/api/foreign/ledger-correction-preview",
            "/api/foreign/ledger-correction-confirm",
            "/api/foreign/catalog-refresh", "/api/foreign/history-refresh",
            "/api/foreign/disclosures-refresh", "/api/foreign/validation-replay",
            "/api/foreign/settlement-preview", "/api/foreign/settlement-confirm",
        }:
            self._foreign_request(path)
            return
        if path in {
            "/api/workspace-backup/export", "/api/workspace-backup/preview",
            "/api/workspace-backup/confirm",
        }:
            self._backup_request(path.rsplit("/", 1)[-1])
            return
        if path == "/api/workflow/retry":
            self._discard_request_body()
            if self.headers.get("X-Quant-Workbench-Request") != "workflow-retry":
                self._write_json({"error": "本地工作流重试请求头缺失。"}, status=HTTPStatus.FORBIDDEN)
                return
            try:
                result = self.server.service.retry_daily_workflow()
            except (OSError, ValueError, RuntimeError):
                self._write_json({"error": "暂不能重试，请核验工作流状态、文件权限及联网模式。"},
                                 status=HTTPStatus.CONFLICT)
                return
            self._write_json({"refresh": result, "notice_zh": "已重新排队，后台将在下一轮执行。"})
            return
        if path == "/api/system/quit":
            if self.headers.get("X-Quant-Workbench-Request") != "safe-exit":
                self._discard_request_body()
                self._write_json({"error": "local safe-exit request header required"},
                                 status=HTTPStatus.FORBIDDEN)
                return
            self._discard_request_body()
            self._write_json({"notice_zh": "正在安全退出工作台及研究任务"})
            # run_server's finally block owns lifecycle, worker and provider cleanup.
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path == "/api/system/safe-exit":
            self._safe_exit()
            return
        if path == "/api/refresh":
            self._refresh()
            return
        if path == "/api/advisory/buy-preview":
            self._manual_buy_preview()
            return
        if path == "/api/advisory/buy-confirm":
            self._manual_buy_confirm()
            return
        if path == "/api/advisory/import-preview":
            self._account_import_preview()
            return
        if path == "/api/advisory/import-confirm":
            self._account_import_confirm()
            return
        if path == "/api/models/promotion-preview":
            self._promotion_preview()
            return
        if path == "/api/models/promotion-confirm":
            self._promotion_confirm()
            return
        if path == "/api/models/rollback-preview":
            self._rollback_preview()
            return
        if path == "/api/models/rollback-confirm":
            self._rollback_confirm()
            return
        self._discard_request_body()
        self._write_json({"error": "not found"}, status=HTTPStatus.NOT_FOUND)

    def _backup_request(self, action: str) -> None:
        if not self._agent_origin_valid() or (
            self.command == "POST" and (
                self.headers.get("X-Quant-Workbench-Request") != "workspace-backup"
                or self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json"
            )
        ):
            self.close_connection = True
            self._write_json({"notice_zh": "请求须来自本地工作台"}, status=HTTPStatus.FORBIDDEN)
            return
        backup = self.server.workspace_backup
        if backup is None:
            self.close_connection = True
            self._write_json({"notice_zh": "本机备份服务未启用"},
                             status=HTTPStatus.SERVICE_UNAVAILABLE)
            return
        try:
            if action == "status":
                result = backup.status()
            else:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 1024:
                    self.close_connection = True
                    raise ValueError("备份请求大小无效")
                self.connection.settimeout(3)
                body = json.loads(self.rfile.read(size))
                if action == "export" and body == {}:
                    with ExitStack() as locks:
                        advisory = self.server.advisory_service
                        if advisory is not None:
                            locks.enter_context(advisory._manual_buy_lock)
                        locks.enter_context(self.server.service._state_lock)
                        if self.server.foreign_markets is not None:
                            for lock in self.server.foreign_markets.locks.values():
                                locks.enter_context(lock)
                        result = backup.export()
                elif action == "preview" and isinstance(body, dict) and set(body) == {"archive"}:
                    result = backup.preview(body["archive"])
                elif (action == "confirm" and isinstance(body, dict) and set(body) == {"token"}
                      and isinstance(body["token"], str)):
                    result = backup.queue(body["token"])
                else:
                    raise ValueError("备份请求格式无效")
            self._write_json(result)
        except (OSError, RuntimeError, ValueError, TypeError):
            self._write_json({"notice_zh": "备份操作未完成，请检查归档、预览或文件权限"},
                             status=HTTPStatus.CONFLICT)

    def _foreign_request(self, path: str) -> None:
        service = self.server.foreign_markets
        if service is None:
            self._write_json({"notice_zh": "本机海外市场服务未启动"},
                             status=HTTPStatus.SERVICE_UNAVAILABLE)
            return
        if not self._agent_origin_valid() or (
            self.command == "POST" and (
                self.headers.get("X-Quant-Workbench-Request") != "foreign-markets"
                or self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json"
            )
        ):
            self.close_connection = True
            if self.command == "POST":
                self._discard_request_body(maximum_bytes=8192)
            self._write_json({"notice_zh": "请求须来自本地工作台"}, status=HTTPStatus.FORBIDDEN)
            return
        query = parse_qs(urlparse(self.path).query)
        market = query.get("market", [""])[0]
        if market not in MARKET_META:
            self.close_connection = True
            self._write_json({"notice_zh": "市场代码无效"}, status=HTTPStatus.BAD_REQUEST)
            return
        try:
            if path == "/api/foreign/state":
                result = service.state(market)
            elif path == "/api/foreign/quotes":
                result = service.quotes(market)
            elif path == "/api/foreign/account":
                result = service.account(market)
            elif path == "/api/foreign/validation":
                result = service.validation(market)
            elif path == "/api/foreign/search":
                result = service.search(
                    market, query.get("q", [""])[0], page=int(query.get("page", ["1"])[0]),
                )
            elif path == "/api/foreign/disclosures":
                result = service.announcement_check(
                    market, query.get("symbol", [""])[0], query.get("listing_id", [""])[0],
                )
            elif path == "/api/foreign/security":
                result = service.security(
                    market, query.get("symbol", [""])[0], query.get("listing_id", [""])[0],
                )
            else:
                size = int(self.headers.get("Content-Length", "0"))
                ledger_import = path in {
                    "/api/foreign/ledger-import-preview", "/api/foreign/ledger-import-confirm",
                }
                maximum = 128 * 1024 if ledger_import else 1024
                if not 1 <= size <= maximum:
                    self.close_connection = True
                    raise ValueError("市场操作请求大小无效")
                self.connection.settimeout(3)
                body = json.loads(self.rfile.read(size))
                if path == "/api/foreign/refresh" and body == {}:
                    service.refresh(market)
                    result = {"accepted": True}
                elif path == "/api/foreign/validation-replay" and body == {}:
                    result = service.validation(market, replay=True)
                elif path == "/api/foreign/catalog-refresh" and body == {}:
                    service.refresh_catalog(market, force=True)
                    result = {"accepted": True}
                elif (
                    path == "/api/foreign/disclosures-refresh" and isinstance(body, dict)
                    and set(body) == {"symbol", "listing_id"}
                    and all(isinstance(value, str) for value in body.values())
                ):
                    result = service.announcement_check(
                        market, body["symbol"], body["listing_id"], force=True,
                    )
                elif (
                    path == "/api/foreign/history-refresh" and isinstance(body, dict)
                    and set(body) == {"symbol", "listing_id"}
                    and all(isinstance(value, str) for value in body.values())
                ):
                    result = service.security(market, body["symbol"], body["listing_id"], force=True)
                elif ledger_import:
                    result = service.import_ledger(market, body, commit=path.endswith("-confirm"))
                elif path in {"/api/foreign/ledger-preview", "/api/foreign/ledger-record"}:
                    result = service.record(market, body, commit=path.endswith("-record"))
                elif path in {
                    "/api/foreign/ledger-correction-preview", "/api/foreign/ledger-correction-confirm"
                }:
                    result = service.revise_trade(market, body, commit=path.endswith("-confirm"))
                elif path in {"/api/foreign/settlement-preview", "/api/foreign/settlement-confirm"}:
                    result = service.revise_settlement(market, body, commit=path.endswith("-confirm"))
                elif (
                    path == "/api/foreign/favorite" and isinstance(body, dict)
                    and set(body) in ({"symbol", "action"}, {"symbol", "action", "listing_id"})
                    and all(isinstance(value, str) for value in body.values())
                ):
                    service.favorite(market, body["symbol"], body["action"], body.get("listing_id", ""))
                    result = service.state(market)
                else:
                    raise ValueError("市场操作无效")
            self._write_json(result)
        except json.JSONDecodeError:
            self._write_json({"notice_zh": "市场请求或本地缓存格式无效"},
                             status=HTTPStatus.BAD_REQUEST)
        except ValueError as exc:
            self._write_json({"notice_zh": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except RuntimeError as exc:
            self._write_json({"notice_zh": str(exc)}, status=HTTPStatus.CONFLICT)
        except (OSError, KeyError, TypeError):
            self._write_json({"notice_zh": "海外市场数据暂不可用"},
                             status=HTTPStatus.SERVICE_UNAVAILABLE)

    def _watchlist_payload(self, watchlist: Watchlist) -> dict:
        rows = watchlist.items()
        if self.server.watchlist_quotes is not None:
            rows = self.server.watchlist_quotes.enrich(
                rows, allow_network=watchlist.catalog.allow_network,
            )
        return {"rows": rows}

    def _watchlist_read(self, path: str) -> None:
        watchlist = self.server.watchlist
        if not self._agent_origin_valid() or watchlist is None:
            self._write_json({"notice_zh": "证券与自选服务不可用"}, status=HTTPStatus.FORBIDDEN)
            return
        try:
            if path == "/api/watchlist":
                self._write_json(self._watchlist_payload(watchlist))
            else:
                query = parse_qs(urlparse(self.path).query)
                if path == "/api/stocks/history/status":
                    result = watchlist.history.status(
                        query.get("exchange", [""])[0],
                        query.get("symbol", [""])[0],
                        query.get("limit", ["120"])[0],
                    )
                else:
                    result = watchlist.catalog.search(query.get("q", [""])[0])
                self._write_json(result)
        except (OSError, ValueError, KeyError, TypeError):
            self._write_json({"notice_zh": "本地证券数据无法读取，请检查文件或搜索条件。"},
                             status=HTTPStatus.BAD_REQUEST)

    def _watchlist_write(self, path: str) -> None:
        watchlist = self.server.watchlist
        if (
            watchlist is None
            or not self._agent_origin_valid()
            or self.headers.get("X-Quant-Workbench-Request") != "watchlist"
            or self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json"
        ):
            self.close_connection = True
            self._write_json({"notice_zh": "请求须来自本地工作台。"}, status=HTTPStatus.FORBIDDEN)
            return
        try:
            self.connection.settimeout(3)
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 8192:
                self.close_connection = True
                raise ValueError("自选请求大小无效")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("自选请求无效")
            if path == "/api/securities/refresh" and not payload:
                watchlist.catalog.request_refresh(operator_requested=True)
                self._write_json(watchlist.catalog.search(""))
                return
            if path == "/api/stocks/history/download":
                if set(payload) != {"exchange", "symbol", "limit"} or not all(
                    isinstance(value, str) for value in payload.values()
                ):
                    raise ValueError("日线请求无效")
                self._write_json(watchlist.history.request(**payload))
                return
            if path != "/api/watchlist":
                raise ValueError("名录刷新请求无效")
            action = payload.get("action")
            if set(payload) == {"action", "symbols"} and action == "migrate":
                watchlist.migrate_legacy(payload["symbols"])
            elif set(payload) == {"action", "exchange", "symbol"} and action in ("add", "remove"):
                exchange, symbol = payload["exchange"], payload["symbol"]
                if (
                    not isinstance(exchange, str)
                    or exchange not in EXCHANGES | ({""} if action == "remove" else set())
                    or not isinstance(symbol, str)
                    or not SIX_DIGITS.fullmatch(symbol)
                ):
                    raise ValueError("证券代码或交易所无效")
                if action == "add":
                    watchlist.add(exchange, symbol)
                else:
                    watchlist.remove(exchange, symbol)
            else:
                raise ValueError("自选操作无效")
            self._write_json(self._watchlist_payload(watchlist))
        except (OSError, KeyError, TypeError):
            self._write_json({"notice_zh": "无法更新本地自选，请检查文件状态。"},
                             status=HTTPStatus.SERVICE_UNAVAILABLE)
        except ValueError as exc:
            self._write_json({"notice_zh": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    def _safe_exit(self) -> None:
        if self.headers.get("X-Quant-Workbench-Request") != "safe-exit":
            self._write_json(
                {"error": "local safe-exit request header required"},
                status=HTTPStatus.FORBIDDEN,
            )
            return
        supervisor = self.server.supervisor
        if supervisor is None:
            self._write_json(
                {"error": "research supervisor is unavailable"},
                status=HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        lifecycle = self.server.research_lifecycle
        self.server.agent_runtime.stop()
        if lifecycle is not None:
            lifecycle.stop(timeout_seconds=5.0)
        result = supervisor.shutdown(timeout_seconds=5.0)
        self._write_json(
            {
                "checkpoint_saved": result.checkpoint_saved,
                "children_stopped": result.children_stopped,
            }
        )

    def _agent_origin_valid(self) -> bool:
        expected_host = f"127.0.0.1:{self.server.server_address[1]}"
        origin = self.headers.get("Origin")
        return (self.headers.get("Host") == expected_host
                and (origin is None or origin == f"http://{expected_host}"))

    def _agent_request(self, path: str) -> None:
        if (not self._agent_origin_valid()
            or self.headers.get("X-Quant-Workbench-Request") != "agent"
            or self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json"):
            self.close_connection = True
            self._discard_request_body(maximum_bytes=8192)
            self._write_json({"notice_zh": "Agent 请求须来自本地工作台。"},
                             status=HTTPStatus.FORBIDDEN)
            return
        try:
            self.connection.settimeout(3)
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 8192:
                raise ValueError
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
            runtime = self.server.agent_runtime
            if path == "/api/agent/config":
                result = runtime.configure(payload)
            elif path == "/api/agent/credential" and set(payload) == {"api_key"}:
                result = runtime.save_credential(payload["api_key"])
            elif path == "/api/agent/credential/remove" and not payload:
                result = runtime.remove_credential()
            elif path == "/api/agent/probe" and not payload:
                result = runtime.probe()
            elif path == "/api/agent/start" and set(payload) in (
                {"symbol", "question"}, {"symbol", "question", "web_research"}
            ):
                result = runtime.start(payload["symbol"], payload["question"],
                                       web_research=payload.get("web_research", True))
            elif path == "/api/agent/start" and set(payload) == {
                "symbol", "question", "web_research", "market", "listing_id",
            }:
                result = runtime.start(
                    payload["symbol"], payload["question"], web_research=payload["web_research"],
                    market=payload["market"], listing_id=payload["listing_id"],
                )
            elif path == "/api/agent/cancel" and set(payload) == {"task_id"}:
                result = runtime.cancel(payload["task_id"])
            else:
                raise ValueError
            self._write_json(result)
        except (ValueError, TypeError, KeyError, UnicodeDecodeError):
            self._write_json({"notice_zh": "配置或参数无效；云端需凭据和明确费用授权。"},
                             status=HTTPStatus.BAD_REQUEST)
        except (RuntimeError, OSError):
            self._write_json({"notice_zh": "Agent 尚未就绪、已有任务或配置无法保存；请核验状态。"},
                             status=HTTPStatus.CONFLICT)

    def _refresh(self) -> None:
        if self.headers.get("X-Quant-Workbench-Request") != "refresh":
            self._write_json(
                {"error": "local refresh request header required"},
                status=HTTPStatus.FORBIDDEN,
            )
            return
        self.server.service.refresh()
        self._write_json(self.server.service.snapshot())

    def _manual_buy_preview(self) -> None:
        payload = self._manual_request_payload()
        if payload is None:
            return
        if set(payload) != {"name", "code", "quantity", "price"}:
            self._write_advisory_error(HTTPStatus.BAD_REQUEST)
            return
        self._write_advisory_response(
            lambda service: service.preview_manual_buy(
                name=payload["name"],
                code=payload["code"],
                quantity=payload["quantity"],
                price=payload["price"],
            )
        )

    def _manual_buy_confirm(self) -> None:
        payload = self._manual_request_payload()
        if payload is None:
            return
        if set(payload) != {"confirmation_token"}:
            self._write_advisory_error(HTTPStatus.BAD_REQUEST)
            return
        self._write_advisory_response(
            lambda service: service.confirm_manual_buy(payload["confirmation_token"])
        )

    def _account_import_preview(self) -> None:
        payload = self._manual_request_payload()
        if payload is None:
            return
        if set(payload) != {"file_id"} or not isinstance(payload["file_id"], str):
            self._write_advisory_error(HTTPStatus.BAD_REQUEST)
            return
        self._write_advisory_response(
            lambda service: service.preview_account_import(payload["file_id"])
        )

    def _account_import_confirm(self) -> None:
        payload = self._manual_request_payload()
        if payload is None:
            return
        if set(payload) != {"confirmation_token"} or not isinstance(
            payload["confirmation_token"], str
        ):
            self._write_advisory_error(HTTPStatus.BAD_REQUEST)
            return
        self._write_advisory_response(
            lambda service: service.confirm_account_import(payload["confirmation_token"])
        )

    def _model_request_payload(self) -> dict[str, Any] | None:
        if self.headers.get("X-Quant-Workbench-Request") != "model-governance":
            self._discard_request_body()
            self._write_json({"error": "local model governance request header required"}, status=HTTPStatus.FORBIDDEN)
            return None
        content_type = self.headers.get("Content-Type", "")
        if content_type.split(";", maxsplit=1)[0].strip().casefold() != "application/json":
            self._discard_request_body()
            self._write_json({"error": "application/json is required"}, status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 4096:
                raise ValueError
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
            return payload
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
            self._write_json({"error": "model governance request could not be processed"}, status=HTTPStatus.BAD_REQUEST)
            return None

    def _discard_request_body(self, *, maximum_bytes: int = 1_048_576) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if 0 < length <= maximum_bytes:
                self.connection.settimeout(3)
                self.rfile.read(length)
        except (OSError, ValueError):
            return

    def _write_governance_state(self) -> None:
        governance = self.server.governance
        if governance is None:
            self._write_json({"state": "UNAVAILABLE", "manual_execution_required": True})
            return
        self._write_json(
            {
                "state": "READY",
                "champion_id": governance.champion_id,
                "audit_count": len(governance.audit_log()),
                "manual_execution_required": True,
            }
        )

    def _promotion_preview(self) -> None:
        payload = self._model_request_payload()
        if payload is None:
            return
        if set(payload) != {"report_id"} or not isinstance(payload["report_id"], str):
            self._write_json({"error": "report_id is required"}, status=HTTPStatus.BAD_REQUEST)
            return
        governance = self.server.governance
        if governance is None:
            self._write_json({"error": "model governance is unavailable"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
            return
        try:
            report = governance.report(payload["report_id"])
            if report.status != "AWAITING_MANUAL_APPROVAL":
                raise ValueError("report is not awaiting manual approval")
            token = governance.issue_confirmation_token(report.report_id)
            digest = _governance_digest(report)
            self.server._governance_previews[token] = ("promotion", report.report_id, digest)
            self._write_json(
                {
                    "report_id": report.report_id,
                    "candidate_id": report.candidate_id,
                    "state": "AWAITING_MANUAL_APPROVAL",
                    "checks": report.checks,
                    "confirmation_token": token,
                    "manual_execution_required": True,
                }
            )
        except ValueError:
            self._write_json({"error": "promotion report is unavailable"}, status=HTTPStatus.BAD_REQUEST)

    def _promotion_confirm(self) -> None:
        payload = self._model_request_payload()
        if payload is None:
            return
        if set(payload) != {"report_id", "confirmation_token"}:
            self._write_json({"error": "report_id and confirmation_token are required"}, status=HTTPStatus.BAD_REQUEST)
            return
        self._confirm_governance("promotion", payload["report_id"], payload["confirmation_token"])

    def _rollback_preview(self) -> None:
        payload = self._model_request_payload()
        if payload is None:
            return
        if set(payload) != {"record_id"} or not isinstance(payload["record_id"], str):
            self._write_json({"error": "record_id is required"}, status=HTTPStatus.BAD_REQUEST)
            return
        governance = self.server.governance
        if governance is None:
            self._write_json({"error": "model governance is unavailable"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
            return
        try:
            record = next(item for item in governance.audit_log() if item.record_id == payload["record_id"])
            token = governance.issue_confirmation_token(record.record_id)
            digest = _governance_digest(record)
            self.server._governance_previews[token] = ("rollback", record.record_id, digest)
            self._write_json(
                {
                    "record_id": record.record_id,
                    "state": "AWAITING_MANUAL_APPROVAL",
                    "champion_id": record.champion_id,
                    "confirmation_token": token,
                    "manual_execution_required": True,
                }
            )
        except (StopIteration, ValueError):
            self._write_json({"error": "rollback record is unavailable"}, status=HTTPStatus.BAD_REQUEST)

    def _rollback_confirm(self) -> None:
        payload = self._model_request_payload()
        if payload is None:
            return
        if set(payload) != {"record_id", "confirmation_token"}:
            self._write_json({"error": "record_id and confirmation_token are required"}, status=HTTPStatus.BAD_REQUEST)
            return
        self._confirm_governance("rollback", payload["record_id"], payload["confirmation_token"])

    def _confirm_governance(self, action: str, subject_id: Any, token: Any) -> None:
        governance = self.server.governance
        preview = self.server._governance_previews.pop(str(token), None)
        if governance is None or preview is None or preview[0] != action or preview[1] != subject_id:
            self._write_json({"error": "confirmation is invalid", "state": "CONFIRMATION_INVALID"}, status=HTTPStatus.BAD_REQUEST)
            return
        try:
            current = governance.report(subject_id) if action == "promotion" else next(
                item for item in governance.audit_log() if item.record_id == subject_id
            )
            if _governance_digest(current) != preview[2]:
                governance.invalidate_confirmation_token(str(subject_id))
                self._write_json({"error": "report changed after preview", "state": "REPORT_CHANGED"}, status=HTTPStatus.CONFLICT)
                return
            result = (
                governance.approve(subject_id, confirmation_token=str(token))
                if action == "promotion"
                else governance.rollback(subject_id, confirmation_token=str(token))
            )
            self._write_json(
                {
                    "record_id": result.record_id,
                    "champion_id": result.champion_id,
                    "action": result.action,
                    "manual_execution_required": True,
                }
            )
        except (StopIteration, ValueError):
            self._write_json({"error": "confirmation is invalid", "state": "CONFIRMATION_INVALID"}, status=HTTPStatus.BAD_REQUEST)

    def _manual_request_payload(self) -> dict[str, Any] | None:
        if self.headers.get("X-Quant-Workbench-Request") != "manual-advisory":
            self._discard_request_body()
            self._write_json(
                {
                    "error": "local manual advisory request header required",
                    "manual_execution_required": True,
                },
                status=HTTPStatus.FORBIDDEN,
            )
            return None
        content_type = self.headers.get("Content-Type", "")
        if content_type.split(";", maxsplit=1)[0].strip().casefold() != "application/json":
            self._discard_request_body()
            self._write_advisory_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return None
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length < 1 or content_length > 4096:
                raise ValueError
            parsed = json.loads(self.rfile.read(content_length).decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
            self._write_advisory_error(HTTPStatus.BAD_REQUEST)
            return None
        return parsed

    def _write_advisory_response(self, action: Any) -> None:
        service = self.server.advisory_service
        if service is None:
            self._write_json(
                {
                    "error": "local advisory service is unavailable",
                    "manual_execution_required": True,
                },
                status=HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        try:
            self._write_json(action(service))
        except Exception:  # A local HTTP boundary must not disclose internal details.
            self._write_advisory_error(HTTPStatus.BAD_REQUEST)

    def _write_advisory_error(self, status: HTTPStatus) -> None:
        self._write_json(
            {"error": "manual advisory request could not be processed", "manual_execution_required": True},
            status=status,
        )

    def log_message(self, format: str, *args: Any) -> None:
        # Keep the default access log local and payload-free.
        return None

    def _write_json(self, payload: Any, *, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _write_html(self, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)


def create_server(
    *,
    service: WorkbenchService | None = None,
    advisory_service: AdvisoryWorkbenchService | None = None,
    supervisor: ResearchJobSupervisor | None = None,
    governance: EvolutionRegistry | None = None,
    research_lifecycle: ResearchLifecycle | None = None,
    agent_runtime: AgentRuntime | None = None,
    watchlist: Watchlist | None = None,
    foreign_markets: ForeignMarkets | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> WorkbenchHTTPServer:
    if host != "127.0.0.1":
        raise ValueError("the workbench must bind to 127.0.0.1")
    return WorkbenchHTTPServer(
        (host, port),
        service or WorkbenchService(allow_network=False),
        advisory_service,
        supervisor,
        governance,
        research_lifecycle,
        agent_runtime,
        watchlist,
        foreign_markets,
    )


def run_server(
    *,
    port: int = 8765,
    allow_network: bool = False,
    repo_root: Path | None = None,
    advisory_service: AdvisoryWorkbenchService | None = None,
    official_signal_path: Path | None = None,
    official_signal_store: OfficialSignalStore | None = None,
    price_guidance_store: PriceGuidanceStore | None = None,
    supervisor: ResearchJobSupervisor | None = None,
    governance: EvolutionRegistry | None = None,
    research_context_supplier: (
        Callable[[datetime, WorkbenchService], Mapping[str, object]] | None
    ) = None,
    research_clock: Callable[[], datetime] | None = None,
    research_tick_interval_seconds: float = 30.0,
    workspace_backup: WorkspaceBackup | None = None,
) -> None:
    if official_signal_store is not None:
        official_store = official_signal_store
    elif repo_root is not None:
        signal_path = official_signal_path or repo_root / ".runtime" / "signals" / "official-daily.json"
        DailyBundleTransaction(
            repo_root, signal_path, price_guidance_store.path if price_guidance_store else None,
        ).recover()
        official_store = OfficialSignalStore(signal_path)
    elif official_signal_path is not None:
        official_store = OfficialSignalStore(path=official_signal_path)
    else:
        official_store = None
    public_risk_store = None
    public_risk_cache_rejected = False
    if repo_root is not None:
        public_risk_path = (
            repo_root.resolve() / ".runtime" / "intelligence" / "cninfo-risk.json"
        )
        try:
            public_risk_store = PublicRiskStore(public_risk_path)
        except ValueError:
            # This cache is regenerable public metadata.  Keep startup available,
            # fail guidance closed, and atomically replace it only after a good fetch.
            public_risk_store = PublicRiskStore(public_risk_path, load_existing=False)
            public_risk_cache_rejected = True
    quote_cache = (
        RealtimeQuoteCache(repo_root.resolve() / ".runtime" / "realtime" / "quotes.json")
        if repo_root is not None
        else None
    )
    priority_symbols: list[str] = []
    if advisory_service is not None:
        try:
            holdings = advisory_service.holdings()
            priority_symbols.extend(
                str(position.get("code"))
                for position in holdings.get("positions", [])
                if isinstance(position, dict) and position.get("code")
            )
            imported = holdings.get("imported_account_snapshot")
            if isinstance(imported, dict):
                priority_symbols.extend(
                    str(position.get("code"))
                    for position in imported.get("positions", [])
                    if isinstance(position, dict) and position.get("code")
                )
        except (AttributeError, TypeError, ValueError):
            pass
    service = WorkbenchService(
        allow_network=allow_network,
        quote_cache=quote_cache,
        official_signal_store=official_store,
        price_guidance_store=price_guidance_store,
        public_risk_snapshot=(public_risk_store.latest() if public_risk_store is not None else None),
        public_risk_required=repo_root is not None,
        priority_symbols=(),
    )
    service.update_account_symbols(tuple(dict.fromkeys(priority_symbols)))
    if public_risk_cache_rejected:
        service.publish_public_risk(
            None,
            "CACHE_REJECTED",
            "本地公告缓存校验失败，正在重新获取；完成前不提供可靠价格指导。",
        )
    if advisory_service is not None:
        set_quote_provider = getattr(advisory_service, "set_quote_provider", None)
        if set_quote_provider is not None:
            set_quote_provider(service.validated_quote)
        set_event_risk_provider = getattr(advisory_service, "set_event_risk_provider", None)
        if set_event_risk_provider is not None:
            set_event_risk_provider(service.public_risk_for_symbol)
        set_holdings_changed_callback = getattr(advisory_service, "set_holdings_changed_callback", None)
        if set_holdings_changed_callback is not None:
            set_holdings_changed_callback(service.update_account_symbols)
    research_lifecycle = None
    if supervisor is not None:
        supplier = research_context_supplier or _empty_research_context
        research_lifecycle = ResearchLifecycle(
            supervisor,
            lambda tick_now: supplier(tick_now, service),
            clock=research_clock,
            interval_seconds=research_tick_interval_seconds,
        )
    eod_coordinator = None
    if repo_root is not None and allow_network and official_store is not None:
        def refresh_eod(day: date) -> EODRefreshResult:
            return refresh_eod_state(
                day=day,
                repo_root=repo_root,
                official_store=official_store,
                guidance_store=price_guidance_store,
                service=service,
                cancel_event=eod_coordinator.stop_event,
            )

        eod_coordinator = EODCoordinator(
            refresh=refresh_eod, retry_base_seconds=120, maximum_attempts=12,
            checkpoint_path=repo_root / ".runtime" / "workflow" / "eod-checkpoint.json",
            completion_is_valid=lambda day: completed_daily_bundle_is_valid(day, service),
        )
        service.set_eod_status_provider(eod_coordinator.snapshot)
        service.set_eod_retry_request(eod_coordinator.retry_after_review)
        if advisory_service is not None:
            def holdings_changed(symbols: tuple[str, ...]) -> None:
                previous = service.account_symbols()
                service.update_account_symbols(symbols)
                if service.account_symbols() != previous:
                    eod_coordinator.request_refresh()
            advisory_service.set_holdings_changed_callback(holdings_changed)
    public_risk_coordinator = None
    if allow_network and public_risk_store is not None:
        public_risk_coordinator = PublicRiskCoordinator(
            store=public_risk_store,
            symbols=service.public_risk_symbols,
            publish=service.publish_public_risk,
        )
        service.set_public_risk_refresh_request(public_risk_coordinator.request_refresh)
    watchlist = None
    if repo_root is not None:
        watchlist = Watchlist(repo_root, SecurityCatalog(repo_root, allow_network=allow_network))
    server = create_server(
        service=service,
        advisory_service=advisory_service,
        supervisor=supervisor,
        governance=governance,
        research_lifecycle=research_lifecycle,
        agent_runtime=AgentRuntime(WorkbenchContextTools(service, advisory_service), repo_root),
        watchlist=watchlist,
        foreign_markets=ForeignMarkets(repo_root, allow_network=allow_network) if repo_root else None,
        port=port,
    )
    try:
        if workspace_backup is not None:
            server.workspace_backup = workspace_backup
        if watchlist is not None:
            watchlist.catalog.start()
        if getattr(server, "foreign_markets", None) is not None:
            server.foreign_markets.start()
        service.start_background()
        if eod_coordinator is not None:
            eod_coordinator.start()
        if public_risk_coordinator is not None:
            public_risk_coordinator.start()
        if research_lifecycle is not None:
            research_lifecycle.start()
        print(f"股票量化研究工作台：http://127.0.0.1:{server.server_address[1]}/")
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if watchlist is not None:
            watchlist.catalog.close()
            watchlist.history.close()
        if research_lifecycle is not None:
            research_lifecycle.stop()
        server.shutdown()
        server.server_close()
        service.stop_background()
        if public_risk_coordinator is not None:
            public_risk_coordinator.stop()
        if eod_coordinator is not None:
            eod_coordinator.stop()
        if supervisor is not None:
            supervisor.shutdown(timeout_seconds=5.0)


def _empty_research_context(
    _now: datetime, _service: WorkbenchService
) -> Mapping[str, object]:
    """Fail closed when a caller has not installed an internal evidence source."""

    return {
        "session_completed": False,
        "data_fingerprint": None,
        "data_refreshed": False,
        "outcome_cutoff": None,
    }


def _utc_clock(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("research lifecycle clock must be timezone-aware")
    return value.astimezone(timezone.utc)


def refresh_eod_state(
    *,
    day: date,
    repo_root: Path,
    official_store: OfficialSignalStore,
    guidance_store: PriceGuidanceStore | None,
    service: WorkbenchService,
    cancel_event: threading.Event | None = None,
) -> EODRefreshResult:
    """Refresh durable daily artifacts before publishing one coherent state."""

    root = repo_root.resolve()
    signal_path = official_store.path or root / ".runtime" / "signals" / "official-daily.json"
    transaction = DailyBundleTransaction(
        root, signal_path, guidance_store.path if guidance_store else None,
    )
    # A previous partial file replacement must be completed before any new batch.
    if transaction.journal.exists():
        service.publish_daily_bundle(
            lambda: OfficialSignalStore(signal_path).latest(),
            status="RECOVERED", notice_zh="已恢复上次已校验的完整日线发布。",
            commit=transaction.recover,
        )
    holdings = service.account_symbols()
    try:
        summary = (
            refresh_daily_data_if_due(root / "data", end_date=day, required_symbols=holdings)
            if cancel_event is None else run_bounded_daily_refresh(
                root, day, holdings, stop_event=cancel_event, timeout_seconds=300,
            )
        )
    except DailyProviderUnavailable as error:
        notice = str(error)
        service.publish_official_daily(
            official_store.latest(), status="UPDATE_FAILED", notice_zh=notice,
        )
        return EODRefreshResult(False, "DAILY_SOURCE_UNAVAILABLE", notice)
    coverage = {
        "symbols_seen": summary.symbols_seen,
        "symbols_failed": summary.symbols_failed,
        "rows_written": summary.rows_written,
        "required_holding_symbols": list(holdings),
        "symbols": [{"symbol": row.symbol, "status": row.status,
                     "latest_session": row.latest_session.isoformat() if row.latest_session else None,
                     "history_rows": row.history_rows} for row in summary.symbol_results],
    }
    if summary.symbols_failed:
        notice = f"日线刷新有 {summary.symbols_failed} 只股票失败，保留上次候选。"
        service.publish_official_daily(
            official_store.latest(), status="UPDATE_FAILED", notice_zh=notice,
        )
        return EODRefreshResult(False, "UPDATE_FAILED", notice, coverage)
    staging_root = root / ".runtime" / "workflow"
    staging_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging_root, prefix="daily-stage-") as directory:
        staged_signal = Path(directory) / "signals.json"
        if signal_path.exists():
            shutil.copyfile(signal_path, staged_signal)
        refreshed = load_or_generate_official_store(staged_signal, repo_root=root)
        if refreshed.refresh_status != "FRESH" or not refreshed.latest():
            service.publish_official_daily(
                official_store.latest(), status=refreshed.refresh_status,
                notice_zh=refreshed.refresh_notice_zh,
            )
            return EODRefreshResult(False, refreshed.refresh_status, refreshed.refresh_notice_zh, coverage)
        if any(signal.data_cutoff != day for signal in refreshed.latest()):
            notice = "日选输入与目标交易日不一致，保留上次候选并等待补齐。"
            service.publish_official_daily(official_store.latest(), status="STALE_DATA", notice_zh=notice)
            return EODRefreshResult(False, "STALE_DATA", notice, coverage)
        staged = {"signals": staged_signal}
        guidance_digest = None
        if guidance_store is not None:
            staged_guidance = Path(directory) / "guidance.json"
            with guidance_store.transaction_lock:
                if guidance_store.path.exists():
                    shutil.copyfile(guidance_store.path, staged_guidance)
                    guidance_digest = hashlib.sha256(staged_guidance.read_bytes()).hexdigest()
            load_or_generate_price_guidance_store(
                staged_guidance,
                repo_root=root,
                official_signal_store=refreshed,
                holding_symbols=holdings,
            )
            staged["guidance"] = staged_guidance
        def commit() -> str:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("DAILY_REFRESH_CANCELLED")
            if guidance_store is not None:
                current_digest = (hashlib.sha256(guidance_store.path.read_bytes()).hexdigest()
                                  if guidance_store.path.exists() else None)
                if current_digest != guidance_digest:
                    raise RuntimeError("PRICE_OBSERVATIONS_CHANGED_DURING_GENERATION")
            if service.account_symbols() != holdings:
                raise RuntimeError("HOLDINGS_CHANGED_DURING_GENERATION")
            return transaction.publish(day, staged, holding_symbols=holdings)
        service.publish_daily_bundle(
            refreshed.latest(), status=refreshed.refresh_status,
            notice_zh=refreshed.refresh_notice_zh,
            commit=commit,
        )
    return EODRefreshResult(True, refreshed.refresh_status, refreshed.refresh_notice_zh, coverage)


def completed_daily_bundle_is_valid(day: date, service: WorkbenchService) -> bool:
    """A checkpoint is not proof unless the current artifacts still cover the inputs."""
    from a_share_quant.advisory.price_contracts import PricePlanType

    signals = service.official_signal_store.latest()
    if not signals or any(signal.data_cutoff != day for signal in signals):
        return False
    if service.price_guidance_store is not None:
        plans = service.price_guidance_store.plans()
        candidate_symbols = {item.symbol for item in plans
                             if item.plan_type is PricePlanType.DAILY_CANDIDATE
                             and item.calculation_date == day}
        holding_symbols = {item.symbol for item in plans
                           if item.plan_type is PricePlanType.HOLDING
                           and item.calculation_date == day}
        if candidate_symbols != {item.symbol for item in signals} or not set(
            service.account_symbols()
        ).issubset(holding_symbols):
            return False
    service.publish_official_daily(
        signals, status="FRESH", notice_zh=f"已核验完整日线批次：{day.isoformat()}。",
        persist=False,
    )
    return True


def _governance_digest(value: Any) -> str:
    if hasattr(value, "checks"):
        payload = {
            "id": getattr(value, "report_id", getattr(value, "record_id", "")),
            "candidate_id": getattr(value, "candidate_id", ""),
            "status": getattr(value, "status", getattr(value, "action", "")),
            "checks": getattr(value, "checks", None),
            "champion_id": getattr(value, "champion_id", None),
            "previous_champion_id": getattr(value, "previous_champion_id", None),
        }
    else:
        payload = value
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--network",
        action="store_true",
        help="allow real provider requests; without it the dashboard stays offline",
    )
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parents[3]
    run_server(
        port=args.port,
        allow_network=args.network,
        repo_root=repo_root,
        official_signal_path=repo_root / ".runtime" / "signals" / "official-daily.json",
    )
    return 0


_DASHBOARD_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>经典工作台 · 股票量化研究工作台</title>
<style>
body{font-family:Segoe UI,Microsoft YaHei,sans-serif;background:#f5f7fb;color:#172033;margin:0}
header{background:#12233f;color:white;padding:20px 28px}
main{max-width:1280px;margin:22px auto;padding:0 18px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}
.card{background:white;border:1px solid #dfe5ef;border-radius:10px;padding:16px;
box-shadow:0 2px 8px #12233f12}
.label{font-size:12px;color:#667085;letter-spacing:.03em}.value{font-size:20px;font-weight:650;margin-top:7px;overflow-wrap:anywhere}
button{background:#1d5fd1;color:white;border:0;border-radius:6px;padding:9px 14px;cursor:pointer}
table{width:100%;border-collapse:collapse;background:white;margin-top:14px}
.card table{margin-top:8px}
.table-scroll{overflow-x:auto;max-width:100%}
.monitor-table{width:100%;min-width:0;table-layout:fixed}
.monitor-table th,.monitor-table td{padding:9px 8px;line-height:1.4;overflow-wrap:anywhere}
.monitor-table th:first-child,.monitor-table td:first-child{width:13%;min-width:112px}
.monitor-table th:nth-child(2),.monitor-table td:nth-child(2){width:6%;white-space:nowrap}
.monitor-table th:nth-child(3),.monitor-table td:nth-child(3){width:6%;white-space:nowrap}
.monitor-table th:nth-child(4),.monitor-table td:nth-child(4){width:7%;white-space:nowrap}
.monitor-table th:nth-child(5),.monitor-table td:nth-child(5){width:10%}
.monitor-table th:nth-child(6),.monitor-table td:nth-child(6){width:9%}
.monitor-table th:nth-child(7),.monitor-table td:nth-child(7){width:7%}
.monitor-table th:nth-child(8),.monitor-table td:nth-child(8){width:14%}
.monitor-table th:nth-child(9),.monitor-table td:nth-child(9){width:12%}
.monitor-table th:nth-child(10),.monitor-table td:nth-child(10){width:7%}
.monitor-table th:nth-child(11),.monitor-table td:nth-child(11){width:9%}
.monitor-symbol{white-space:nowrap;font-weight:600;color:#172033}
@media (max-width:1100px){.monitor-table{min-width:1120px}}
th,td{padding:9px;border-bottom:1px solid #edf0f5;text-align:left;font-size:13px;vertical-align:top}th{color:#667085}
.muted{color:#667085}.safe{color:#147a46}.warn{color:#a15c00}.danger{color:#b42318}
</style></head>
<body><header><h1>股票量化研究工作台</h1>
<div>仅供纸面监控日线候选和盘中数据；“就绪”仅表示监控状态。</div></header>
<main>
<div class="grid">
<div class="card"><div class="label">当前数据源</div><div id="active-source" class="value">加载中</div></div>
<div class="card"><div class="label">数据源类别</div><div id="source-class" class="value">公开数据源 / 专业数据源</div></div>
<div class="card"><div class="label">数据质量</div><div id="quality" class="value">加载中</div></div>
<div class="card"><div class="label">最后更新时间</div><div id="last-update" class="value">加载中</div></div>
<div class="card"><div class="label">数据年龄</div><div id="data-age" class="value">加载中</div></div>
<div class="card"><div class="label">延迟</div><div id="latency" class="value">加载中</div></div>
<div class="card"><div class="label">故障切换次数</div><div id="fallback-count" class="value">加载中</div></div>
<div class="card"><div class="label">连续更新</div><div id="continuous" class="value">加载中</div></div>
<div class="card"><div class="label">行情总数</div><div id="quote-count" class="value">加载中</div></div>
<div class="card"><div class="label">过期行情数</div><div id="stale-count" class="value">加载中</div></div>
<div class="card"><div class="label">日线数据状态</div><div id="daily-status" class="value">加载中</div></div>
</div>
<div class="card" style="margin-top:14px"><button onclick="refresh()">刷新后台数据</button>
<span class="muted">浏览器只请求未缓存的本地状态；下方行情时间由后台提供。</span>
<p id="error" class="warn"></p></div>
<div class="card"><h2>官方日线候选</h2>
<p class="muted" id="daily-meta">日线模型分数与盘中观察分开显示。</p>
<table><thead><tr><th>证券代码</th><th>分数</th><th>参考买入区间</th><th>最高可接受价</th><th>失效价</th><th>价格指导</th><th>策略版本</th><th>信号日期</th><th>模式</th></tr></thead>
<tbody id="daily"></tbody></table></div>
<div class="card"><h2>盘中监控</h2><div class="table-scroll"><table class="monitor-table"><thead><tr>
<th>股票名称（代码）</th><th>最新价</th><th>涨跌幅</th><th>状态</th><th>参考买入区间</th><th>最高可接受价</th><th>失效价</th><th>价格指导</th><th>后端行情时间戳</th><th>数据年龄</th><th>数据质量</th>
</tr></thead><tbody id="monitor"></tbody></table></div></div>
</main>
<script>
function esc(v){return String(v??'').replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
const labels={
  'PUBLIC_EVENT_RISK':'公告事件风险','PUBLIC_RISK_NOT_CHECKED':'尚未完成公告检查',
  'PUBLIC_RISK_EXPIRED':'公告检查超过有效期','PUBLIC_RISK_FUTURE_TIMESTAMP':'公告检查时间异常',
  'PUBLIC_RISK_REFRESH_FAILED':'公告刷新失败，旧检查不能作为通过依据',
  'CALENDAR_UNAVAILABLE':'缺少对应年份的正式交易日历',
  'RESEARCH_ONLY':'仅供研究参考','RESEARCH_REFERENCE':'研究参考区间',
  'AKShare':'AKShare公开数据','akshare':'AKShare公开数据','AKShare / Sina':'AKShare / 新浪','AKShare / Eastmoney':'AKShare / 东方财富','AKShare / Tencent':'AKShare / 腾讯','Tushare':'Tushare数据','tushare':'Tushare数据',
  'BaoStock':'BaoStock数据','baostock':'BaoStock数据','Replay / Test Data':'回放/测试数据',
  'PUBLIC DATA SOURCE':'公开数据源','PROFESSIONAL DATA SOURCE':'专业数据源','REPLAY / NON-MARKET':'回放/非市场数据',
  'GOOD':'良好','DEGRADED':'降级','STALE':'过期','FRESH':'最新','UPDATE_FAILED':'更新失败','UNKNOWN':'未知','OFFLINE':'离线','REPLAY':'回放','READY':'就绪','WATCH':'观察','WAIT':'等待',
  'OVERHEATED':'过热','RISK':'风险','STALE_DATA':'数据过期','BLOCKED':'已阻断','OPEN':'交易时段','CLOSED':'已收盘','NON_TRADING':'非交易日','PRE_MARKET':'盘前时段','LUNCH_BREAK':'午间休市','MARKET_CLOSED':'市场已收盘','MARKET_NOT_OPEN':'尚未开盘','MARKET_LUNCH_BREAK':'午间休市','historical':'历史数据','paper':'纸面数据','fixture':'测试数据'
   ,'ProviderRequestError':'数据源请求失败','ProviderConfigurationError':'数据源未配置','ProviderError':'数据源错误',
   'INVALIDATION_NOT_BELOW_ENTRY':'失效价不低于入场下限',
   'ENTRY_RANGE_INVERTED':'入场区间上下限倒置',
   'ENTRY_ABOVE_MAXIMUM':'入场上限超过最高可接受价',
   'PRICE_BOUNDARIES_INCONSISTENT':'价格边界不一致',
   'RISK_DISTANCE_TOO_HIGH':'风险距离超过 12%',
   'RISK_DISTANCE_TOO_LOW':'风险距离低于 2%',
   'INSUFFICIENT_HISTORY':'历史数据不足 252 个交易日',
   'UNSUPPORTED_SECURITY_RULES':'证券交易规则不受支持',
   'PRICE_PLAN_MISSING':'尚未生成冻结价格计划',
   'PLAN_OR_QUOTE_INVALID':'计划已过期或行情时间无效',
   'NO_RELIABLE_GUIDANCE':'暂无可靠指导价'
}
function zh(v){return labels[String(v)]??v}
function display(v,fallback){return v===null||v===undefined||v===''?(fallback===undefined?'暂不可用':fallback):zh(v)}
function seconds(v){return v===null||v===undefined?'暂不可用':String(v)+' 秒'}
function millis(v){return v===null||v===undefined?'暂不可用':String(v)+' 毫秒'}
 function guidanceReasons(g){const reasons=(g&&g.reason_codes)||[];return reasons.length?reasons.map(function(x){return zh(x)}).join('；'):'未提供具体原因'}
 function priceGuidance(g){if(!g)return '暂无可靠指导价；原因：尚未生成冻结价格计划';const state=zh(g.state||'NO_RELIABLE_GUIDANCE');const range=(g.entry_lower&&g.entry_upper)?(g.entry_lower+' - '+g.entry_upper):'暂无';const detail=g.state==='NO_RELIABLE_GUIDANCE'?'；原因：'+guidanceReasons(g):'';return state+'：'+range+'；最高 '+(g.maximum_acceptable_price||'暂无')+'；失效 '+(g.invalidation_price||'暂无')+detail}
function rows(items,render,empty,colspan){
  return items.length?items.map(render).join(''):'<tr><td colspan="'+esc(colspan)+'" class="muted">'+esc(empty)+'</td></tr>'}
async function load(){
  try{
    const r=await fetch('/api/state',{cache:'no-store'});
    const d=await r.json();
    document.getElementById('active-source').textContent=display(d.active_source||d.active_provider);
    document.getElementById('source-class').textContent=display(d.source_class);
    document.getElementById('quality').textContent=display(d.data_quality);
    document.getElementById('last-update').textContent=display(d.last_update||d.updated_at);
    document.getElementById('data-age').textContent=seconds(d.data_age_seconds);
    document.getElementById('latency').textContent=millis(d.latency_ms);
    document.getElementById('fallback-count').textContent=display(d.fallback_count,0);
    document.getElementById('continuous').textContent=d.continuous_updates?'是':'否';
    document.getElementById('quote-count').textContent=display(d.quote_count,0);
    document.getElementById('stale-count').textContent=display(d.stale_quote_count,0);
    document.getElementById('daily-status').textContent=display(d.daily_data_status);
    document.getElementById('daily-meta').textContent=(d.daily_data_notice_zh||'日线模型分数与盘中观察分开显示。')+(d.daily_data_cutoff?'；数据截止：'+d.daily_data_cutoff:'');
    document.getElementById('error').textContent=d.last_error?('状态：'+zh(d.last_error)):'';
    const daily=(d.official_daily_candidates||[]).slice(0,20);
    document.getElementById('daily').innerHTML=rows(daily,function(x){const g=x.price_guidance||{};return '<tr><td>'+esc((x.name?x.name+'（':'')+x.symbol+(x.name?'）':''))+'</td><td>'+esc(Number(x.normalized_score).toFixed(2))+'</td><td>'+esc((g.entry_lower&&g.entry_upper)?(g.entry_lower+' - '+g.entry_upper):'暂无')+'</td><td>'+esc(g.maximum_acceptable_price||'暂无')+'</td><td>'+esc(g.invalidation_price||'暂无')+'</td><td>'+esc(priceGuidance(g))+'</td><td>'+esc(x.strategy_version)+'</td><td>'+esc(x.signal_date)+'</td><td>'+esc(display(x.data_mode,'历史数据'))+(x.signal_stale?'，待更新':'，可观察')+'</td></tr>'},'暂无官方日线候选',9);
    const monitor=(d.intraday_monitor||[]).slice(0,100);
     document.getElementById('monitor').innerHTML=rows(monitor,function(x){const g=x.price_guidance||{};const label=(x.name?x.name+'（':'')+x.symbol+(x.name?'）':'');return '<tr><td class="monitor-symbol">'+esc(label)+'</td><td>'+esc(x.current_price??x.last)+'</td><td>'+esc(x.change_pct??'')+'</td><td>'+esc(zh(x.state))+'</td><td>'+esc((g.entry_lower&&g.entry_upper)?(g.entry_lower+' - '+g.entry_upper):'暂无')+'</td><td>'+esc(g.maximum_acceptable_price||'暂无')+'</td><td>'+esc(g.invalidation_price||'暂无')+'</td><td>'+esc(priceGuidance(g))+'</td><td>'+esc(x.quote_timestamp)+'</td><td>'+esc(x.data_age_seconds??'')+'</td><td>'+esc(zh(x.data_quality))+'</td></tr>'},'暂无盘中观察',11);
  }catch(error){
    document.getElementById('error').textContent='状态：本地工作台暂不可用';
  }
}
async function refresh(){await fetch('/api/refresh',{method:'POST',headers:{'X-Quant-Workbench-Request':'refresh'},cache:'no-store'});await load()}
load(); setInterval(load,15000);
</script></body></html>"""


_ADVISORY_DASHBOARD_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>本地人工投顾 · 股票量化研究工作台</title><style>
body{font-family:Segoe UI,Microsoft YaHei,sans-serif;background:#f5f7fb;color:#172033;margin:0}header{background:#12233f;color:white;padding:20px 28px}main{max-width:960px;margin:22px auto;padding:0 18px}.card{background:white;border:1px solid #dfe5ef;border-radius:10px;padding:16px;margin-top:14px;box-shadow:0 2px 8px #12233f12}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}label{display:grid;gap:5px;font-size:13px}input{padding:8px;border:1px solid #cbd5e1;border-radius:6px}button{background:#1d5fd1;color:white;border:0;border-radius:6px;padding:9px 14px;cursor:pointer}.muted{color:#667085}.warn{color:#a15c00;white-space:pre-wrap}pre{overflow:auto;background:#f8fafc;padding:12px;border-radius:6px}</style></head>
<body><header><h1>本地人工投顾</h1><div>仅供人工复核、人工下单与本机成交记录；本页面不提交委托。</div></header><main>
<div class="card"><strong>重要提示：</strong>请先在券商端自行完成交易，再在此确认记录；数据与模型状态不构成实时市场验证。</div>
<div class="card"><h2>持仓与状态</h2><div id="holdings" class="muted">加载中</div><div id="holding-guidance" class="muted"></div><div id="health" class="muted"></div></div>
<div class="card"><h2>券商导出文件导入</h2><p class="muted">只读取固定收件箱，不会登录或控制券商客户端。请先在财信客户端使用官方导出功能，再在这里预览和确认；系统不会提交委托。</p><p><select id="import-file"><option value="">请先扫描导出文件</option></select> <button onclick="scanImports()">扫描导出文件</button> <button onclick="previewImport()">生成预览</button> <button id="confirm-import" onclick="confirmImport()" disabled>确认导入</button></p><pre id="import-preview">尚未生成预览</pre><p id="import-message" class="warn"></p></div>
<div class="card"><h2>人工成交记录</h2><p class="muted">输入只包含名称、代码、数量和价格。先预览，再使用一次性确认令牌记录人工成交。</p><div class="grid"><label>证券名称<input id="name" value=""></label><label>证券代码<input id="code" value=""></label><label>数量<input id="quantity" inputmode="numeric" value=""></label><label>价格<input id="price" inputmode="decimal" value=""></label></div><p><button onclick="previewBuy()">预览人工成交</button> <button onclick="confirmBuy()">确认记录人工成交</button></p><label>确认令牌<input id="token" readonly></label><p id="message" class="warn"></p></div>
<div class="card"><h2>今日指引</h2><p class="muted">未提供经核验的本地上下文时，系统将明确显示数据不足。</p><pre id="guidance">加载中</pre></div>
<div class="card"><h2>模型治理</h2><p class="muted">挑战者仅影子运行；满足门槛后仍需人工批准，系统不会自动晋级。</p><div id="governance">当前冠军：加载中；挑战者：无；状态：影子运行。</div><p class="warn">等待人工批准 · 可审计回滚 · 仅供研究和人工复核</p></div></main>
<script>
function esc(v){return String(v??'').replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function zhState(v){const s=String(v??'');if(s==='B'+'UY_CANDIDATE')return '候选买入';if(s==='A'+'DD_CANDIDATE')return '候选加仓';if(s==='H'+'OLD')return '持有观察';if(s==='W'+'ATCH')return '观察';if(s==='R'+'EDUCE')return '减仓';if(s==='E'+'XIT')return '退出';if(s==='B'+'LOCKED')return '暂不操作';if(s==='I'+'NSUFFICIENT_DATA')return '数据不足';return s||'未知'}
function holdingsText(h){const positions=(h.positions||[]).map(p=>(p.name||p.code)+'（'+p.code+'） '+p.total_quantity+'股，成本 '+p.average_cost+'元').join('\n')||'暂无人工登记持仓';const imported=h.imported_account_snapshot;const importedText=imported?'\n\n券商导入快照（独立口径）：\n'+imported.positions.map(p=>(p.name||p.code)+'（'+p.code+'） '+p.total_quantity+'股，成本 '+p.average_cost+'元').join('\n')+'\n来源：'+imported.source_name+'，日期：'+imported.as_of:'\n\n尚未确认导入券商持仓快照';return '截至：'+h.as_of+'\n本机账本现金：'+h.cash+' 元\n已实现盈亏：'+h.realized_pnl+' 元\n本机账本持仓：\n'+positions+importedText+'\n\n'+(h.notice_zh||'')}
function holdingGuidanceText(h){const rows=h.price_guidance||[];if(!rows.length)return '暂无持仓价格指导计划';return rows.map(x=>x.symbol+'：状态 '+(x.state||'暂无')+'，保护价 '+(x.protection_price||'暂无')+'，减仓区间 '+((x.reduce_lower&&x.reduce_upper)?x.reduce_lower+' - '+x.reduce_upper:'暂无')+'，建议卖出 '+(x.suggested_sell_quantity??0)+'股').join('\n')+'\n仅供人工复核；系统不会提交委托。'}
function healthText(h){const modelLabels={'FORECAST_RECORDS_PRESENT':'已有预测记录','RANKING_CANDIDATES_PRESENT':'已有日选排名','NO_FORECAST_RECORDS':'暂无预测记录'};const dataLabels={'NO_LIVE_MARKET_VALIDATION':'尚未完成实时行情核验','CALLER_PROVIDED_CONTEXT':'已提供调用方行情上下文'};return '模型状态：'+(modelLabels[h.model_status]||h.model_status||'未知')+'\n数据状态：'+(dataLabels[h.data_status]||h.data_status||'未知')+'\n仅限人工执行：是'}
function guidanceText(g){return '结论：'+zhState(g.state||'INSUFFICIENT_DATA')+'（'+(g.action_zh||'数据不足')+'）\n原因：'+(g.explanation_zh||((g.reason_codes||[]).join('、')||'无'))+'\n建议数量：'+(g.suggested_quantity??0)+'\n数据截止：'+(g.evidence_cutoff||'无')+'\n人工执行：是\n'+(g.notice_zh||'')}
async function getJson(path){const r=await fetch(path,{cache:'no-store'});const d=await r.json();if(!r.ok)throw new Error('本地服务暂不可用');return d}
async function load(){try{const h=await getJson('/api/advisory/holdings');document.getElementById('holdings').innerHTML='<pre>'+esc(holdingsText(h))+'</pre>';document.getElementById('holding-guidance').innerHTML='<pre>'+esc(holdingGuidanceText(h))+'</pre>';const health=await getJson('/api/advisory/health');document.getElementById('health').textContent=healthText(health);const guidance=await getJson('/api/advisory/guidance');document.getElementById('guidance').textContent=guidanceText(guidance);await scanImports()}catch(e){document.getElementById('message').textContent='本地人工投顾服务暂不可用'}}
async function previewBuy(){const payload={name:document.getElementById('name').value,code:document.getElementById('code').value,quantity:Number(document.getElementById('quantity').value),price:document.getElementById('price').value};try{const r=await fetch('/api/advisory/buy-preview',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Quant-Workbench-Request':'manual-advisory'},body:JSON.stringify(payload)});const d=await r.json();if(!r.ok)throw new Error();document.getElementById('token').value=d.confirmation_token;document.getElementById('message').textContent=d.notice_zh+' 预估总成本：'+d.estimated_total_cost}catch(e){document.getElementById('message').textContent='预览失败，请检查四个输入字段'}}
 async function confirmBuy(){const token=document.getElementById('token').value;try{const r=await fetch('/api/advisory/buy-confirm',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Quant-Workbench-Request':'manual-advisory'},body:JSON.stringify({confirmation_token:token})});const d=await r.json();if(!r.ok)throw new Error();document.getElementById('message').textContent=d.notice_zh;await load()}catch(e){document.getElementById('message').textContent='确认失败，请重新预览并人工核对'}}
 let accountImportToken='';
 async function scanImports(){try{const d=await getJson('/api/advisory/imports');const select=document.getElementById('import-file');select.innerHTML='<option value="">请选择文件</option>'+(d.files||[]).map(x=>'<option value="'+esc(x.file_id)+'">'+esc(x.file_name)+'（'+esc(x.size_bytes)+'字节）</option>').join('');document.getElementById('import-message').textContent=d.notice_zh||''}catch(e){document.getElementById('import-message').textContent='扫描失败，请确认收件箱路径可用'}}
 async function previewImport(){const fileId=document.getElementById('import-file').value;if(!fileId){document.getElementById('import-message').textContent='请先扫描并选择文件';return}try{const r=await fetch('/api/advisory/import-preview',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Quant-Workbench-Request':'manual-advisory'},body:JSON.stringify({file_id:fileId})});const d=await r.json();if(!r.ok)throw new Error();accountImportToken=d.confirmation_token;document.getElementById('confirm-import').disabled=false;document.getElementById('import-preview').textContent=JSON.stringify(d,null,2);document.getElementById('import-message').textContent=d.notice_zh||''}catch(e){accountImportToken='';document.getElementById('confirm-import').disabled=true;document.getElementById('import-message').textContent='预览失败，请检查导出文件格式'}}
 async function confirmImport(){if(!accountImportToken){document.getElementById('import-message').textContent='请先生成预览';return}try{const r=await fetch('/api/advisory/import-confirm',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-Quant-Workbench-Request':'manual-advisory'},body:JSON.stringify({confirmation_token:accountImportToken})});const d=await r.json();if(!r.ok)throw new Error();accountImportToken='';document.getElementById('confirm-import').disabled=true;document.getElementById('import-message').textContent=d.notice_zh||'导入完成';await load()}catch(e){accountImportToken='';document.getElementById('confirm-import').disabled=true;document.getElementById('import-message').textContent='确认失败，文件可能已变化，请重新生成预览'}}
load();
</script></body></html>"""


if __name__ == "__main__":
    raise SystemExit(main())
