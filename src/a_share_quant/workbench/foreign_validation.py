"""Foreign-market historical comparisons and forward observation records."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from statistics import fmean
from typing import Any

MODEL_VERSION = "foreign-rule-v1"
TOP_K = 5
_DEFAULT_COST_BPS = {"HK": 30, "US": 15}
_HORIZONS = (5, 20)


def _indices(rows: dict) -> dict[str, dict[str, dict]]:
    return {symbol: {bar["date"]: bar for bar in data} for symbol, data in rows.items()}


def _block_return(series: dict, sessions: list[str], cost_bps: int) -> float | None:
    if not sessions or any(day not in series for day in sessions):
        return None
    first, last = series[sessions[0]], series[sessions[-1]]
    open_adjusted = first["adjusted_close"] * first["open"] / first["close"]
    cost = cost_bps / 10_000
    return last["adjusted_close"] * (1 - cost) / (open_adjusted * (1 + cost)) - 1


def _baskets(ranks: list[dict]) -> dict[str, list[str]]:
    momentum = sorted(ranks, key=lambda row: (-row["ret60"], row["symbol"]))
    return {
        "score": [row["symbol"] for row in ranks[:TOP_K]],
        "equal": [row["symbol"] for row in ranks],
        "momentum": [row["symbol"] for row in momentum[:TOP_K]],
    }


def _outcomes(baskets: dict, series: dict, sessions: list[str], cost_bps: int) -> dict | None:
    result = {}
    for name, basket in baskets.items():
        returns = [_block_return(series.get(symbol, {}), sessions, cost_bps) for symbol in basket]
        if not returns or any(value is None for value in returns):
            return None
        result[name] = fmean(returns)
    return result


def _summary(blocks: list[dict]) -> dict:
    result = {}
    for name in ("score", "equal", "momentum"):
        if not blocks:
            result[name] = {"net_return": None, "max_drawdown": None, "up_windows": 0}
            continue
        nav = peak = 1.0
        drawdown = 0.0
        for block in blocks:
            nav *= 1 + block[name]
            peak = max(peak, nav)
            drawdown = min(drawdown, nav / peak - 1)
        result[name] = {
            "net_return": nav - 1,
            "max_drawdown": drawdown,
            "up_windows": sum(block[name] > 0 for block in blocks),
        }
    return result


def historical_replay(
    market: str,
    rows: dict,
    pool: dict,
    sessions: list[str],
    ranking: Callable[..., list[dict]],
) -> dict:
    """Compare frozen rules on contiguous dates in the currently selected sample."""
    cost = _DEFAULT_COST_BPS[market]
    series = _indices(rows)
    reports = {}
    for horizon in _HORIZONS:
        blocks = []
        missing = 0
        for i in range(60, len(sessions) - horizon, horizon):
            before = sessions[i - 60 : i + 1]
            after = sessions[i + 1 : i + 1 + horizon]
            available = {
                symbol: [bars[day] for day in before]
                for symbol, bars in series.items()
                if symbol in pool and all(day in bars for day in before)
            }
            if len(available) < max(TOP_K, len(pool) * 4 / 5):
                missing += 1
                continue
            ranks = ranking(available, pool, before, after[0])
            result = _outcomes(_baskets(ranks), series, after, cost)
            if result is None:
                missing += 1
                continue
            blocks.append(
                {"signal_date": before[-1], "entry": after[0], "exit": after[-1], **result}
            )
        reports[str(horizon)] = {
            "tested": len(blocks),
            "skipped": missing,
            "summary": _summary(blocks),
            "first": blocks[0]["signal_date"] if blocks else None,
            "last": blocks[-1]["exit"] if blocks else None,
        }
    return {
        "market": market,
        "version": MODEL_VERSION,
        "cost_bps_per_side": cost,
        "top_k": TOP_K,
        "reports": reports,
        "scope": "当前样本历史回放",
        "execution": "次交易日开盘进场，期末收盘退出",
    }


def advance_observations(
    market: str,
    ledger: dict,
    *,
    ranks: list[dict],
    rows: dict,
    sessions: list[str],
    as_of: str,
    expected: str,
    source: str,
    pool: dict,
    now: datetime,
    opens: dict[str, datetime],
    track_gaps: bool = False,
) -> tuple[dict, bool]:
    records = dict(ledger.get("observations", {}))
    series = _indices(rows)
    dates = {day: i for i, day in enumerate(sessions)}
    changed = False
    for record_id, row in list(records.items()):
        if row.get("outcomes") is not None or row["exit"] > expected:
            continue
        portfolio_changed = any(
            pool.get(symbol, {}).get("listing_id") != identity
            for symbol, identity in row["listing_ids"].items()
        )
        start, end = dates.get(row["entry"]), dates.get(row["exit"])
        reason = (
            "DATA_SOURCE_CHANGED" if row["source"] != source else
            "LISTING_CHANGED" if portfolio_changed else
            "CALENDAR_UNAVAILABLE" if start is None or end is None else None
        )
        if reason and not track_gaps:
            continue
        if reason:
            if row.get("pending_reason") != reason:
                records[record_id] = {**row, "pending_reason": reason}
                changed = True
            continue
        result = _outcomes(
            row["baskets"], series, sessions[start : end + 1], row["cost_bps_per_side"]
        )
        if result is not None:
            records[record_id] = {
                **row, "outcomes": result, "observed_at": now.isoformat(), "pending_reason": None,
            }
            changed = True
        elif track_gaps and row.get("pending_reason") != "MISSING_OUTCOME_BARS":
            records[record_id] = {**row, "pending_reason": "MISSING_OUTCOME_BARS"}
            changed = True

    document = {**ledger, "observations": records}
    if track_gaps:
        first_seen = ledger.get("tracking_started_at")
        tracked_from = datetime.fromisoformat(first_seen) if first_seen else min(
            (datetime.fromisoformat(item["recorded_at"]) for item in records.values()),
            default=now,
        )
        gaps = dict(ledger.get("gaps", {}))
        locked = {row["as_of"] for row in records.values() if row["model_version"] == MODEL_VERSION}
        for day, following in zip(sessions, sessions[1:], strict=False):
            if (tracked_from < opens[following] <= now and day not in locked and day not in gaps):
                gaps[day] = {"entry": following, "reason": "MISSED_BEFORE_OPEN"}
                changed = True
        document.update(tracking_started_at=tracked_from.isoformat(), gaps=gaps)
        changed = changed or not first_seen

    if len(ranks) < TOP_K or as_of != expected or as_of not in dates:
        return document, changed
    signal_index = dates[as_of]
    next_sessions = sessions[signal_index + 1 : signal_index + 1 + max(_HORIZONS)]
    if len(next_sessions) < max(_HORIZONS) or now >= opens[next_sessions[0]]:
        return document, changed
    baskets = _baskets(ranks)
    for horizon in _HORIZONS:
        record_id = f"{MODEL_VERSION}/{as_of}/{horizon}"
        if record_id in records:
            continue
        records[record_id] = {
            "market": market,
            "as_of": as_of,
            "recorded_at": now.isoformat(),
            "entry": next_sessions[0],
            "exit": next_sessions[horizon - 1],
            "horizon": horizon,
            "model_version": MODEL_VERSION,
            "source": source,
            "cost_bps_per_side": _DEFAULT_COST_BPS[market],
            "listing_ids": {row["symbol"]: row["listing_id"] for row in ranks},
            "scores": {row["symbol"]: row["score"] for row in ranks},
            "baskets": baskets,
            "outcomes": None,
        }
        changed = True
    return document, changed


def observation_summary(ledger: dict, expected: str) -> dict[str, Any]:
    rows = list(ledger.get("observations", {}).values())
    return {
        "recorded": len(rows),
        "settled": sum(row["outcomes"] is not None for row in rows),
        "waiting": sum(row["outcomes"] is None and row["exit"] > expected for row in rows),
        "needs_review": sum(row["outcomes"] is None and row["exit"] <= expected for row in rows),
        "missed_sessions": len(ledger.get("gaps", {})),
        "recent_gaps": sorted(ledger.get("gaps", {}), reverse=True)[:10],
        "latest": sorted(rows, key=lambda row: (row["as_of"], row["horizon"]), reverse=True)[:12],
    }
