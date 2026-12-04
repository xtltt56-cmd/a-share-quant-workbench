"""Exercise the same three-market navigation and backup flow as the local launcher."""

import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from a_share_quant.storage.atomic_json import write_checked_json
from a_share_quant.workbench.app import create_server
from a_share_quant.workbench.foreign_markets import ForeignMarkets
from a_share_quant.workbench.workspace_backup import WorkspaceBackup


def test_revision_browser():
    with TemporaryDirectory(prefix="quant-browser-revision-") as directory:
        root = Path(directory)
        service = ForeignMarkets(root, allow_network=False)
        server = create_server(port=0, foreign_markets=service)
        server.workspace_backup = WorkspaceBackup(root, {})
        write_checked_json(
            root / ".runtime/foreign-markets/US/observations.json",
            {"observations": {}, "gaps": {"2026-11-25": {"entry": "2026-11-27"}}},
            maximum_bytes=8192,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    channel=os.getenv("A_SHARE_QUANT_BROWSER_CHANNEL"),
                )
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(base + "/?market=CN#system")
                expect(page.locator("#system-data-coverage")).to_contain_text("BaoStock")
                expect(page.get_by_role("heading", name="本地备份与恢复")).to_be_visible()
                page.get_by_role("button", name="导出三地备份").click()
                expect(page.locator("#workspace-backup-message")).to_contain_text("已导出")
                page.get_by_role("button", name="预览恢复").click()
                expect(page.locator("#workspace-backup-message")).to_contain_text("us-observations.json")
                page.get_by_role("button", name="确认下次启动时恢复").click()
                expect(page.locator("#workspace-backup-message")).to_contain_text("恢复已排队")
                page.locator("#market-switch").select_option("US")
                expect(page.get_by_role("heading", name="免费数据覆盖")).to_be_visible()
                expect(page.locator("#foreign-view")).to_contain_text("仅覆盖 IEX")
                page.get_by_role("link", name="模型观察", exact=True).click()
                expect(page.get_by_text("近期缺口 2026-11-25")).to_be_visible()
                expect(page.get_by_role("heading", name="有同期名录证据的前瞻结果")).to_be_visible()
                page.set_viewport_size({"width": 390, "height": 844})
                page.locator("#market-switch").select_option("HK")
                page.get_by_role("link", name="数据与系统", exact=True).click()
                expect(page.locator("#foreign-view")).to_contain_text("港交所免费公开证券名录")
                page.get_by_role("link", name="我的持仓", exact=True).click()
                expect(page.get_by_text("已结算可用资金")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth") == 390
                assert errors == []
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    test_revision_browser()
