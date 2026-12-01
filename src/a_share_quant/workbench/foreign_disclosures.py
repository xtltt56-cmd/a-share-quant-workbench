"""Bounded, persistent announcement checks by listing identity."""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import dotenv_values

from a_share_quant.data.providers.foreign_daily import ForeignDataError
from a_share_quant.data.providers.foreign_filings import load_foreign_filings
from a_share_quant.storage.atomic_json import read_checked_json, write_checked_json
from a_share_quant.storage.project_storage import ProjectStoragePolicy

_FRESH_FOR = timedelta(hours=6)
_RETRY_AFTER = timedelta(minutes=15)
_BYTES = 112 * 1024


class ForeignDisclosures:
    def __init__(self, root: Path, *, allow_network: bool) -> None:
        self.root, self.allow_network = root, allow_network
        self.policy = ProjectStoragePolicy(root)
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="disclosure")
        self.pending: set[tuple[str, str]] = set()
        self.closed = False

    def close(self) -> None:
        with self.lock:
            self.closed = True
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _path(self, market: str, listing_id: str) -> Path:
        return self.policy.revalidate(
            f".runtime/foreign-markets/{market}/disclosures/{listing_id}.json"
        )

    def _cached(self, market: str, listing_id: str) -> dict:
        try:
            path = self._path(market, listing_id)
            return read_checked_json(path, maximum_bytes=_BYTES) if path.exists() else {}
        except (OSError, ValueError):
            return {}

    def read(self, market: str, listing_id: str) -> dict:
        cached = self._cached(market, listing_id)
        now = datetime.now(timezone.utc)
        checked_at = cached.get("checked_at")
        fresh = bool(
            checked_at and timedelta(0) <= now - datetime.fromisoformat(checked_at) < _FRESH_FOR
        )
        events = cached.get("events", [])
        level = cached.get("level", "NOT_CHECKED")
        if level == "CHECKED" and (not fresh or cached.get("error")):
            level = "NOT_CHECKED"
        with self.lock:
            pending = (market, listing_id) in self.pending
        return {
            **cached,
            "events": events,
            "level": level,
            "fresh": fresh,
            "status": (
                "loading"
                if pending
                else "error"
                if cached.get("error")
                else "ready"
                if fresh
                else "stale"
                if checked_at
                else "unavailable"
                if not self.allow_network
                else "not_checked"
            ),
            "reason_codes": (
                ["FOREIGN_ANNOUNCEMENT_REVIEW"]
                if level in {"RISK", "REVIEW"}
                else []
                if level == "CHECKED"
                else ["FOREIGN_ANNOUNCEMENT_UNVERIFIED"]
            ),
        }

    def request(self, market: str, security: dict, *, force: bool = False) -> dict:
        listing_id = security["listing_id"]
        key = (market, listing_id)
        with self.lock:
            state = self.read(market, listing_id)
            if not self.allow_network or self.closed or key in self.pending:
                return state
            attempted = state.get("attempted_at")
            backoff = bool(
                attempted
                and datetime.now(timezone.utc) - datetime.fromisoformat(attempted) < _RETRY_AFTER
            )
            if not force and (state["status"] == "ready" or backoff):
                return state
            if len(self.pending) >= 12:
                return {**state, "status": "busy", "notice": "公告核验队列已满，请稍后重试"}
            self.pending.add(key)
            self.pool.submit(self._refresh, market, security["symbol"], listing_id)
            return {**state, "status": "loading"}

    def _refresh(self, market: str, symbol: str, listing_id: str) -> None:
        started = datetime.now(timezone.utc)
        previous = self._cached(market, listing_id)
        try:
            contact = ""
            if market == "US":
                contact = (
                    os.environ.get("QUANT_SEC_CONTACT")
                    or dotenv_values(self.root / ".env", interpolate=False).get("QUANT_SEC_CONTACT")
                    or ""
                ).strip()
                if len(contact) > 140 or any(ord(char) < 32 for char in contact):
                    contact = ""
            value = load_foreign_filings(market, symbol, started, contact)
            events = sorted(value["events"], key=lambda row: row["announced_at"], reverse=True)
            risky = [row for row in events if row["level"] in {"RISK", "REVIEW"}]
            recent = risky[:16] + [row for row in events if row["level"] == "INFO"][:16]
            level = (
                "RISK"
                if any(row["level"] == "RISK" for row in risky)
                else "REVIEW"
                if risky
                else "CHECKED"
                if value["complete"]
                else "PARTIAL"
            )
            # Partial coverage cannot silently discard a still-recent older risk finding.
            if (
                not value["complete"]
                and previous.get("level") in {"RISK", "REVIEW"}
            ):
                cutoff = (started - timedelta(days=value["window_days"])).date().isoformat()
                preserved = [
                    row
                    for row in previous.get("events", [])
                    if row["level"] in {"RISK", "REVIEW"} and row["announced_at"][:10] >= cutoff
                ]
                if preserved:
                    distinct = {
                        (row["announced_at"], row.get("source_url"), row["title"]): row
                        for row in preserved + recent
                    }
                    recent = list(distinct.values())[:32]
                    if any(row["level"] == "RISK" for row in preserved):
                        level = "RISK"
                    elif level not in {"RISK", "REVIEW"}:
                        level = "REVIEW"
            snapshot = {
                **value,
                "events": recent,
                "total": len(events),
                "level": level,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            }
        except ForeignDataError as exc:
            snapshot = {**previous, "error": str(exc)}
        except (OSError, ValueError, TypeError, KeyError):
            snapshot = {**previous, "error": "公告源返回的记录格式无法核验"}
        try:
            if not self.closed:
                write_checked_json(
                    self._path(market, listing_id),
                    {
                        **snapshot,
                        "attempted_at": started.isoformat(),
                    },
                    maximum_bytes=_BYTES,
                )
        finally:
            with self.lock:
                self.pending.discard((market, listing_id))
