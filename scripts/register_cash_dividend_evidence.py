"""Register independently checked SSE cash dividend disclosures for outcome reconciliation."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from a_share_quant.runtime.cash_dividend_evidence import register_dividends
from a_share_quant.storage.project_storage import ProjectStoragePolicy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    with args.csv.open(encoding="utf-8-sig", newline="") as stream:
        records = list(csv.DictReader(stream))
    artifacts = register_dividends(ProjectStoragePolicy(args.root), records)
    for artifact in artifacts:
        print(f"{artifact.key} {artifact.data_version} {artifact.sha256}")


if __name__ == "__main__":
    main()
