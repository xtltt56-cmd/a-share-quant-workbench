"""Verify archive contents and exercise each installed Windows distribution on loopback."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile


def verify_packages(directory: Path, version: str, revision: str, channel: str) -> None:
    expected_names = [
        f"Stock-Quant-Workbench-v{version}-Windows-x64-{flavor}.zip"
        for flavor in ("Online", "Portable")
    ]
    manifest = (directory / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    hashes = {name: checksum for checksum, name in (line.split() for line in manifest)}
    if set(hashes) != set(expected_names):
        raise ValueError("release checksum manifest must describe both Windows packages")
    with tempfile.TemporaryDirectory(prefix="qw-smoke-", dir=directory.parent) as scratch:
        for name in expected_names:
            target = directory / name
            with target.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != hashes[name]:
                    raise ValueError(f"invalid ZIP checksum: {name}")
            portable = name.endswith("-Portable.zip")
            flavor = "portable" if portable else "online"
            root = Path(scratch) / f"工作台 {flavor}"
            with ZipFile(target) as package:
                metadata = json.loads(package.read("VERSION.json"))
                if (
                    metadata.get("version") != version or metadata.get("git_commit") != revision
                    or metadata.get("channel") != flavor
                    or metadata.get("release_channel") != channel
                    or metadata.get("source_dirty") is not False
                ):
                    raise ValueError(f"incorrect package source metadata: {name}")
                for member in package.namelist():
                    path = Path(member)
                    if path.anchor or ".." in path.parts or any(
                        part in {".env", ".runtime", ".git"} for part in path.parts
                    ):
                        raise ValueError(f"unexpected entry in {name}: {member}")
                package.extractall(root)
            if not portable:
                subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                     str(root / "scripts" / "install_release.ps1"), "-NonInteractive",
                     "-AllowSystemDrive", "-SkipShortcut", "-SkipLaunch"],
                    cwd=root, check=True, timeout=600,
                )
            smoke_workbench(root, version)
            print(f"Verified {name}: checksum, source, offline API and safe exit", flush=True)


def smoke_workbench(root: Path, version: str) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    client = build_opener(ProxyHandler({}))
    with (root / "smoke.log").open("wb") as log:
        worker = subprocess.Popen(
            [str(root / "runtime" / "python.exe"), "-X", "utf8", "-u",
             str(root / "scripts" / "quant_cli.py"), "workbench", "--offline", "--port", str(port),
             "--advisory-ledger", ".runtime/advisory/account-ledger.jsonl",
             "--advisory-initial-cash", "0"],
            cwd=root, env={**os.environ, "PYTHONPATH": str(root / "src")},
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
        )
        try:
            # A clean Windows extraction can spend tens of seconds loading
            # scientific libraries before the loopback server is reachable.
            deadline = time.monotonic() + 120
            while True:
                try:
                    with client.open(base + "/api/workflow/health", timeout=2) as response:
                        health = json.load(response)
                    break
                except (TimeoutError, URLError):
                    if worker.poll() is not None or time.monotonic() > deadline:
                        log.flush()
                        detail = (root / "smoke.log").read_text(
                            encoding="utf-8", errors="replace",
                        )
                        raise RuntimeError(
                            f"packaged workbench startup failed (exit={worker.poll()}): {detail}"
                        )
                    time.sleep(0.2)
            if not (health["process_ready"] and health["paper_only"]
                    and health["runtime_version"] == version
                    and health["live_trading_enabled"] is False):
                raise RuntimeError("packaged workbench version or offline mode is incorrect")
            with client.open(base + "/", timeout=5) as response:
                if b'id="market-switch"' not in response.read():
                    raise RuntimeError("packaged workbench did not render its market selector")
            for market in ("US", "HK"):
                state_url = base + f"/api/foreign/state?market={market}"
                with client.open(state_url, timeout=5) as response:
                    if json.load(response)["network"] is not False:
                        raise RuntimeError(f"{market}: offline workbench permits provider requests")
            with client.open(base + "/api/workspace-backup", timeout=5) as response:
                if "archives" not in json.load(response):
                    raise RuntimeError("packaged workbench backup API is unavailable")
            stop = Request(base + "/api/system/quit", data=b"",
                           headers={"X-Quant-Workbench-Request": "safe-exit"})
            with client.open(stop, timeout=8):
                pass
            if worker.wait(timeout=15) != 0:
                raise RuntimeError("packaged workbench exited with failure")
        finally:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--channel", choices=("preview", "stable"), required=True)
    args = parser.parse_args()
    verify_packages(args.directory.resolve(), args.version, args.revision, args.channel)


if __name__ == "__main__":
    main()
