"""Workspace archives and restart-bound restore for the local workbench."""

from __future__ import annotations

import hashlib
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from a_share_quant.storage.atomic_json import read_checked_json, write_checked_json
from a_share_quant.storage.project_storage import ProjectStoragePolicy
from a_share_quant.storage.prospective_ledger_store import _lock_file, _unlock_file
from a_share_quant.workbench.backup import LocalBackupManager

_ARCHIVE = re.compile(r"workbench-[a-z0-9-]{8,75}\.zip")
_MANAGED = {
    "cn-favorites.json": "watchlist/favorites.json",
    "cn-securities.json": "watchlist/catalog.json",
    "cn-prospective.json": "research/prospective-contest.json",
    "cn-prospective-ledger.jsonl": "research/prospective/predictions.jsonl",
    "cn-evolution.json": "research/evolution-registry.json",
    "cn-settlement-summary.json": "research/settlement-summary.json",
    "cn-eod-checkpoint.json": "workflow/eod-checkpoint.json",
    "agent-budget.json": "agent/budget.json",
}
for _market in ("HK", "US"):
    for _file in ("catalog", "favorites", "ledger", "observations", "daily-checkpoint"):
        _MANAGED[f"{_market.lower()}-{_file}.json"] = f"foreign-markets/{_market}/{_file}.json"


class WorkspaceBackup:
    def __init__(self, root: Path, account_files: dict[str, Path]) -> None:
        self.policy = ProjectStoragePolicy(root)
        self.root = root
        self.lock = threading.RLock()
        self.tokens: dict[str, tuple[str, str]] = {}
        self.unmanaged: list[str] = []
        files = {
            key: self.policy.authorize(f".runtime/{path}") for key, path in _MANAGED.items()
        }
        for key, path in account_files.items():
            try:
                files[key] = self.policy.authorize(path)
            except ValueError:
                self.unmanaged.append(key)
        account = ("account-ledger.jsonl", "account-ledger.jsonl.initialization.json")
        groups = {"account-state": account} if all(key in files for key in account) else {}
        self.manager = LocalBackupManager(
            managed_files=files, audit_path=self._path("restore-audit.jsonl"),
            consistency_groups=groups,
        )

    def _path(self, name: str) -> Path:
        return self.policy.revalidate(f".runtime/workbench-backups/{name}")

    def _archive(self, name: str) -> Path:
        if not isinstance(name, str) or not _ARCHIVE.fullmatch(name):
            raise ValueError("请选择工作台备份目录中的 ZIP 文件")
        return self._path(name)

    @staticmethod
    def _digest(archive: Path) -> str:
        with archive.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def _pending(self) -> dict:
        path = self._path("restore-status.json")
        return read_checked_json(path, maximum_bytes=8192) if path.exists() else {}

    def status(self) -> dict:
        with self.lock:
            directory = self._path("placeholder").parent
            names = sorted(
                (item.name for item in directory.glob("workbench-*.zip")
                 if _ARCHIVE.fullmatch(item.name)), reverse=True,
            )[:100]
            return {"archives": names, "restore": self._pending(),
                    "directory": ".runtime/workbench-backups", "unmanaged": self.unmanaged}

    def export(self) -> dict:
        with self.lock:
            name = (
                f"workbench-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.zip"
            )
            with self._prospective_guard():
                manifest = self.manager.create_backup(self._archive(name))
            return {"archive": name, "files": len(manifest.files)}

    @contextmanager
    def _prospective_guard(self):
        path = self.policy.revalidate(".runtime/research/prospective/predictions.jsonl.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as handle:
            _lock_file(handle, timeout_seconds=6)
            try:
                yield
            finally:
                _unlock_file(handle)

    def preview(self, name: str) -> dict:
        with self.lock:
            archive = self._archive(name)
            digest = self._digest(archive)
            result = self.manager.preflight_restore(archive)
            if digest != self._digest(archive):
                raise ValueError("预览期间备份已变化")
            token = uuid4().hex
            self.tokens.clear()
            self.tokens[token] = (name, digest)
            return {"archive": name, "token": token, "files": list(result.files)}

    def queue(self, token: str) -> dict:
        with self.lock:
            if token not in self.tokens:
                raise ValueError("恢复预览已失效")
            name, digest = self.tokens.pop(token)
            if self._digest(self._archive(name)) != digest:
                raise ValueError("备份已变化，请重新预览")
            if self._pending().get("status") == "QUEUED":
                raise ValueError("已有一项恢复等待启动")
            result = {"status": "QUEUED", "archive": name, "sha256": digest}
            write_checked_json(self._path("restore-status.json"), result, maximum_bytes=8192)
            return result

    def apply_queued(self) -> dict:
        """Run before loading any runtime stores or background writers."""
        with self.lock:
            result = self._pending()
            if result.get("status") != "QUEUED":
                return result
            archive = self._archive(result["archive"])
            try:
                if self._digest(archive) != result["sha256"]:
                    raise ValueError("备份摘要已变化")
                preflight = self.manager.preflight_restore(archive)
                if not result.get("before"):
                    result["before"] = self.export()["archive"]
                    write_checked_json(
                        self._path("restore-status.json"), result, maximum_bytes=8192,
                    )
                self.manager.restore(archive, confirmation_token=preflight.confirmation_token)
                result["status"] = "RESTORED"
            except (OSError, RuntimeError, ValueError):
                result["status"] = "FAILED"
                result["notice"] = "恢复未确认完成，请检查归档和恢复日志"
            write_checked_json(self._path("restore-status.json"), result, maximum_bytes=8192)
            return result
