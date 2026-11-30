"""Daily research price levels using the listing's actual trading currency."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from functools import partial

import pandas as pd

from a_share_quant.advisory.price_engine import candidate_price_bounds
from a_share_quant.features.price_guidance import build_price_features
from a_share_quant.workbench.foreign_catalog import normalize_code

_HK_PHASE2 = "2026-08-03"
_HK_PART_A = tuple(
    (Decimal(upper), Decimal(tick))
    for upper, tick in (
        ("0.25", "0.001"),
        ("10", "0.005"),
        ("20", "0.01"),
        ("50", "0.02"),
        ("100", "0.05"),
        ("200", "0.10"),
        ("500", "0.20"),
        ("1000", "0.50"),
        ("2000", "1"),
        ("5000", "2"),
        ("9995", "5"),
    )
)


def _grid_price(market: str, value: Decimal, rounding: str) -> Decimal:
    # A one-cent grid is valid for US prices at or above one dollar.
    if market == "US":
        if value < 1:
            raise ValueError("价格低于 USD 1，当前规则不生成价格参考")
        tick = Decimal("0.01")
    else:
        if not Decimal("0.01") <= value <= _HK_PART_A[-1][0]:
            raise ValueError("价格超出当前港股价位表范围")
        tick = next(tick for upper, tick in _HK_PART_A if value <= upper)
    return (value / tick).to_integral_value(rounding=rounding) * tick


def daily_price_reference(
    market: str,
    security: dict,
    bars: list[dict],
    sessions: list[str],
    *,
    source: str,
    next_day: str,
    active: bool = True,
) -> dict:
    expected = sessions[-1]
    unavailable = {"state": "NO_RELIABLE_GUIDANCE", "valid_for": next_day}
    if not active:
        return {**unavailable, "notice_zh": "已移出当前名录"}
    recent = bars[-61:]
    if len(sessions) != 61 or [row["date"] for row in recent] != sessions:
        notice = f"日线须连续覆盖截至 {expected} 的 61 个交易日"
        return {**unavailable, "notice_zh": notice}
    if market == "HK" and (
        security.get("spread_table") != 1
        or security.get("currency") != "HKD"
        or next_day < _HK_PHASE2
    ):
        return {**unavailable, "notice_zh": "当前仅支持已确认使用价位表 A 的港币柜台"}

    records = []
    for bar in recent:
        factor = bar["adjusted_close"] / bar["close"]
        records.append(
            {
                "date": bar["date"],
                "symbol": security["symbol"],
                "high": bar["high"] * factor,
                "low": bar["low"] * factor,
                "close": bar["adjusted_close"],
                "raw_close": bar["close"],
                "amount": bar["close"] * bar["volume"],
                "source": source,
            }
        )
    try:
        features = build_price_features(
            pd.DataFrame(records),
            cutoff=expected,
            minimum_history_days=61,
            symbol_normalizer=partial(normalize_code, market),
        )
    except (ValueError, ArithmeticError):
        return {**unavailable, "notice_zh": "复权数据或波动指标未通过校验"}
    close = features.raw_close
    factor = features.adjustment_factor
    lower, upper, maximum, invalidation = candidate_price_bounds(
        close,
        features.atr14 * factor,
        features.ma20 * factor,
        features.ma60 * factor,
        features.support20 * factor,
    )
    try:
        lower = _grid_price(market, lower, ROUND_CEILING)
        upper = _grid_price(market, min(upper, maximum), ROUND_FLOOR)
        invalidation = _grid_price(market, invalidation, ROUND_CEILING)
    except ValueError as error:
        return {**unavailable, "notice_zh": str(error)}
    distance = (close - invalidation) / close
    if not (invalidation < lower <= upper and Decimal("0.02") <= distance <= Decimal("0.12")):
        return {**unavailable, "notice_zh": "价格区间或 2%–12% 的失效距离未通过约束"}
    return {
        "state": "RESEARCH_REFERENCE",
        "guidance_level": "RESEARCH_REFERENCE",
        "calculation_date": expected,
        "valid_for": next_day,
        "currency": security["currency"],
        "source": source,
        "entry_lower": float(lower),
        "entry_upper": float(upper),
        "maximum_acceptable_price": float(upper),
        "invalidation_price": float(invalidation),
        "protection_price": float(invalidation),
        "data_version": features.data_version,
        "reason_codes": ["RESEARCH_ONLY"],
        "notice_zh": "日线研究参考，需结合公告和实际行情复核",
    }
