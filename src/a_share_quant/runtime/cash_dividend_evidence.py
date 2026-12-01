"""Verified cash-dividend inputs for A-share prospective outcome reconciliation."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from io import BytesIO
from urllib.parse import urlsplit

import pandas as pd

from a_share_quant.research.history_contracts import ResearchArtifact
from a_share_quant.storage.atomic_json import canonical_bytes
from a_share_quant.storage.project_storage import ProjectStoragePolicy
from a_share_quant.storage.prospective_ledger_store import _lock_file, _unlock_file
from a_share_quant.storage.research_data_store import ResearchDataset, ResearchDataStore

VERSION = "sse-cash-dividends-v1"
COLUMNS = ("symbol", "ex_date", "cash_per_share", "source_url")
_CENT = Decimal("0.01")
_DAILY_RETURN_TOLERANCE = Decimal("0.0001")
_OFFICIAL_HOSTS = {"www.sse.com.cn", "star.sse.com.cn", "static.sse.com.cn", "static.cninfo.com.cn"}


def normalize_dividends(records: list[dict]) -> list[dict]:
    normalized = {}
    for record in records:
        if set(record) != set(COLUMNS):
            raise ValueError("unexpected cash dividend fields")
        code = record["symbol"]
        if (
            not isinstance(code, str) or len(code) != 6 or not code.startswith("6")
            or not code.isascii() or not code.isdigit()
        ):
            raise ValueError("cash dividend review currently requires an SSE A-share code")
        day = date.fromisoformat(record["ex_date"]).isoformat()
        try:
            cash = Decimal(record["cash_per_share"])
        except (InvalidOperation, TypeError) as exc:
            raise ValueError("invalid cash dividend per share") from exc
        if not cash.is_finite() or cash <= 0:
            raise ValueError("invalid cash dividend per share")
        link = urlsplit(record["source_url"])
        if link.scheme != "https" or link.netloc not in _OFFICIAL_HOSTS or not link.path:
            raise ValueError("cash dividend evidence requires an official disclosure URL")
        row = dict(symbol=code, ex_date=day, cash_per_share=format(cash, "f"),
                   source_url=record["source_url"])
        key = (code, day)
        if key in normalized and normalized[key] != row:
            raise ValueError("conflicting cash dividend evidence for the same listing and date")
        normalized[key] = row
    return [normalized[key] for key in sorted(normalized)]


def _read_verified_rows(artifact: ResearchArtifact) -> list[dict]:
    if not artifact.data_version.startswith(VERSION + ":") or artifact.size_bytes > 1_048_576:
        raise ValueError("unsupported cash dividend evidence version")
    raw = artifact.path.read_bytes()
    if len(raw) != artifact.size_bytes or hashlib.sha256(raw).hexdigest() != artifact.sha256:
        raise ValueError("cash dividend evidence changed while being read")
    return normalize_dividends(pd.read_parquet(BytesIO(raw)).to_dict("records"))


def register_dividends(policy: ProjectStoragePolicy, records: list[dict]) -> list[ResearchArtifact]:
    """Publish operator-reviewed exchange disclosures through the research store."""
    inputs = normalize_dividends(records)
    if not inputs:
        raise ValueError("no reviewed cash dividend evidence was supplied")
    store = ResearchDataStore(policy)
    results = []
    for symbol in sorted({row["symbol"] for row in inputs}):
        updates = [row for row in inputs if row["symbol"] == symbol]
        lock = policy.revalidate(f".runtime/research/cash-dividend-{symbol}.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a+b") as handle:
            _lock_file(handle, timeout_seconds=10)
            try:
                results.append(_register_symbol(store, symbol, updates))
            finally:
                _unlock_file(handle)
    return results


def _register_symbol(
    store: ResearchDataStore, symbol: str, updates: list[dict],
) -> ResearchArtifact:
    try:
        previous = store.active_artifact(ResearchDataset.CORPORATE_ACTIONS, symbol)
    except KeyError:
        pass
    else:
        if not store.verify(previous):
            raise ValueError("existing cash dividend evidence is invalid")
        existing = _read_verified_rows(previous)
        updates = normalize_dividends(existing + updates)
        if updates == existing:
            return previous
    digest = hashlib.sha256(canonical_bytes(updates)).hexdigest()
    return store.replace_dataset(
        ResearchDataset.CORPORATE_ACTIONS, symbol, pd.DataFrame(updates), f"{VERSION}:{digest}",
    )


def reconcile_dividend_horizon(
    policy: ProjectStoragePolicy, *, symbol: str, as_of: date, maturity: date,
    reference: float, horizon: pd.DataFrame, dates: list[date], now: datetime,
) -> str:
    """Check each reported change against raw closes and disclosed cash actions."""
    store = ResearchDataStore(policy)
    artifact = store.active_artifact(ResearchDataset.CORPORATE_ACTIONS, symbol)
    if artifact.created_at > now or not store.verify(artifact):
        raise ValueError("cash dividend evidence could not be verified")
    actions = {
        date.fromisoformat(row["ex_date"]): Decimal(row["cash_per_share"])
        for row in _read_verified_rows(artifact)
        if row["symbol"] == symbol and as_of.isoformat() < row["ex_date"] <= maturity.isoformat()
    }
    if not actions or not set(actions).issubset(dates) or len(set(dates)) != len(dates):
        raise ValueError("cash dividend evidence does not cover the inconsistent session")
    previous = Decimal(str(reference))
    for day, row in zip(dates, horizon.itertuples(index=False), strict=True):
        close = Decimal(str(row.close))
        reported = Decimal(str(row.change_pct)) / 100
        ex_reference = previous
        if day in actions:
            ex_reference = (previous - actions[day]).quantize(_CENT, rounding=ROUND_HALF_UP)
        if (
            not close.is_finite() or close <= 0 or not reported.is_finite() or ex_reference <= 0
            or abs(close / ex_reference - 1 - reported) > _DAILY_RETURN_TOLERANCE
        ):
            raise ValueError("reported returns do not reconcile with reviewed cash dividends")
        previous = close
    return artifact.sha256
