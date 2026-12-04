"""Read bounded, market-specific broker CSV rows for the local overseas ledger."""

from __future__ import annotations

import csv
from io import StringIO
from uuid import NAMESPACE_URL, uuid5

MAX_IMPORT_BYTES = 64 * 1024
_COLUMNS = ("external_id", "action", "date", "symbol", "quantity", "price", "fee", "amount")


def ledger_csv_rows(market: str, text: str) -> list[dict[str, str]]:
    if not isinstance(text, str) or not 1 <= len(text.encode("utf-8")) <= MAX_IMPORT_BYTES:
        raise ValueError("账本导入文件须为 64 KB 内的 UTF-8 CSV")
    try:
        reader = csv.DictReader(StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        if tuple(reader.fieldnames or ()) != _COLUMNS:
            raise ValueError("CSV 表头须为 " + ",".join(_COLUMNS))
        rows = []
        for row in reader:
            if set(row) != set(_COLUMNS) or any(value is None for value in row.values()):
                raise ValueError(f"CSV 第 {reader.line_num} 行字段数量不符")
            if len(rows) >= 200:
                raise ValueError("一次最多导入 200 笔记录")
            record = {key: value.strip() for key, value in row.items()}
            external = record.pop("external_id")
            if not 1 <= len(external) <= 96 or not external.isprintable():
                raise ValueError(f"CSV 第 {reader.line_num} 行外部成交编号无效")
            record["id"] = str(uuid5(NAMESPACE_URL, f"stock-quant-workbench/{market}/{external}"))
            rows.append(record)
    except csv.Error as exc:
        raise ValueError("CSV 格式无效") from exc
    if not rows:
        raise ValueError("CSV 没有可导入的记录")
    return rows
