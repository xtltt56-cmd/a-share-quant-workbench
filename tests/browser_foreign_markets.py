"""Browser acceptance of the isolated multi-market research workflow."""

import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from a_share_quant.market.foreign_sessions import market_session
from a_share_quant.workbench.app import create_server
from a_share_quant.workbench.foreign_catalog import legacy_listing_id
from a_share_quant.workbench.foreign_markets import (
    _CATALOG_BYTES,
    _SNAPSHOT_BYTES,
    MARKET_META,
    UNIVERSES,
    ForeignMarkets,
)


def fixture_snapshot(market, now):
    _, cutoff, _, sessions = market_session(market, now)
    days = [day.date().isoformat() for day in sessions.loc[:cutoff.isoformat()].index[-61:]]
    bars = [
        {"date": day, "open": 300 + index, "high": 302 + index, "low": 299 + index,
         "close": 301 + index, "adjusted_close": 301 + index, "volume": 1000}
        for index, day in enumerate(days)
    ]
    return {
        "as_of": cutoff.isoformat(), "updated_at": now.isoformat(),
        "source": MARKET_META[market]["source"],
        "bars": {symbol: bars for symbol in UNIVERSES[market]},
        "exchange_metadata": {"as_of": cutoff.isoformat(), "items": {
            "00700": {"board_lot": 100, "stamp_duty": True},
        }} if market == "HK" else {},
    }


def test_market_switch_keeps_research_and_ledgers_isolated(tmp_path):
    source_root = os.getenv("A_SHARE_QUANT_FOREIGN_SNAPSHOT_ROOT")
    source = ForeignMarkets(Path(source_root), allow_network=False) if source_root else None
    service = ForeignMarkets(tmp_path, allow_network=False)
    now = datetime.now(timezone.utc)
    for market in ("US", "HK"):
        snapshot = (
            source._load(market, "daily", _SNAPSHOT_BYTES)
            if source else fixture_snapshot(market, now)
        )
        assert snapshot, f"Requested snapshot for {market} does not exist"
        service._save(market, "daily", snapshot, _SNAPSHOT_BYTES)
        assert service.state(market)["fresh"], f"{market} snapshot is stale"

    hk_listings = {
        symbol: dict(row, currency="HKD", listing_id=legacy_listing_id("HK", symbol),
                     keys=[row["name"].casefold()])
        for symbol, row in UNIVERSES["HK"].items()
    }
    hk_listings["01093"] = {
        "symbol": "01093", "name": "石藥集團", "exchange": "XHKG", "currency": "HKD",
        "listing_id": "test-outside-sample", "keys": ["石藥集團", "石药集团"],
    }
    hk_listings.update({
        f"{i:05d}": {
            "symbol": f"{i:05d}", "name": f"Sample Software {i}", "exchange": "XHKG",
            "currency": "HKD", "listing_id": f"browse-{i}", "keys": ["sample software"],
        } for i in range(150, 185)
    })
    service._save("HK", "catalog", {
        "rows": hk_listings, "archived": {}, "updated_at": now.isoformat(),
        "as_of": service.state("HK")["as_of"],
    }, _CATALOG_BYTES)
    service.catalogs.pop("HK", None)

    server = create_server(port=0, foreign_markets=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("A_SHARE_QUANT_BROWSER_CHANNEL"))
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base + "/?market=CN#daily", wait_until="networkidle")
            expect(page.locator('[data-view="daily"]')).to_be_visible()
            expect(page).to_have_title("日选研究 · A股 · 股票量化研究工作台")
            page.locator("#market-switch").select_option("HK")
            expect(page).to_have_title("日选研究 · 港股 · 股票量化研究工作台")
            expect(page.locator("#foreign-view table").first.locator("tbody tr")).to_have_count(
                service.state("HK")["coverage"]
            )
            page.locator("#open-security-search").click()
            page.locator("#security-query").fill("00700")
            page.locator("#security-results [data-foreign-add]").click()
            expect(page.locator("#security-results")).to_contain_text("已添加")
            page.locator("#security-results [data-foreign-symbol]").click()
            expect(page.locator("#foreign-stock-chart canvas").first).to_be_visible()
            page.get_by_text("查看研究评分依据", exact=True).click()
            expect(page.locator("#foreign-stock-score")).to_contain_text("45%")
            expect(page.locator("#foreign-stock-score")).to_contain_text("样本排名")
            board_lot = service.security("HK", "00700")["board_lot"]
            expect(page.locator("#foreign-stock-note")).to_contain_text(f"每手 {board_lot} 股")
            page.locator("#close-foreign-stock").click()

            page.locator("#open-security-search").click()
            page.locator("#security-query").fill("Sample Software")
            expect(page.locator("#foreign-search-page")).to_have_text("1 / 2")
            page.get_by_role("button", name="下一页").click()
            expect(page.locator("#foreign-search-page")).to_have_text("2 / 2")
            expect(page.locator("#security-results tbody tr")).to_have_count(5)
            page.locator("#security-query").fill("石药集团")
            page.locator('#security-results [data-foreign-add="01093"]').click()
            expect(page.locator("#security-results")).to_contain_text("已添加")
            page.locator("#close-security-search").click()

            us = context.new_page()
            us.goto(base + "/?market=US#watchlist")
            expect(us).to_have_title("我的自选 · 美股 · 股票量化研究工作台")
            expect(us.locator("#foreign-view")).to_contain_text("暂无美股自选")
            us.locator('[data-page="daily"]').click()
            expect(us.locator("#foreign-view table").first.locator("tbody tr")).to_have_count(
                service.state("US")["coverage"]
            )

            page.locator('[data-page="watchlist"]').click()
            expect(page.locator('#foreign-view [data-foreign-remove="00700"]')).to_be_visible()
            expect(page.locator('#foreign-view [data-foreign-remove="01093"]')).to_be_visible()
            page.locator('[data-page="holdings"]').click()
            form = page.locator("#foreign-ledger")
            expect(form.locator('[name="date"]')).not_to_have_value("")
            trade_day = service.state("HK")["as_of"]
            form.locator('[name="date"]').fill(trade_day)
            form.locator('[name="amount"]').fill("100000")
            form.locator('[type="submit"]').click()
            page.locator("#foreign-ledger-confirm").click()
            expect(page.locator("#foreign-account-summary")).to_contain_text("100,000.00 HKD")
            form.locator('[name="action"]').select_option("buy")
            form.locator('[name="symbol"]').select_option("00700")
            form.locator('[name="quantity"]').fill("100")
            form.locator('[name="price"]').fill("340.6")
            form.locator('[name="fee"]').fill("39.8")
            form.locator('[type="submit"]').click()
            expect(page.locator("#foreign-ledger-preview")).to_contain_text("预计交收日")
            page.locator("#foreign-ledger-confirm").click()
            expect(page.locator("#foreign-account-summary")).to_contain_text("65,900.20 HKD")
            us.locator('[data-page="holdings"]').click()
            expect(us.locator("#foreign-account-summary")).to_contain_text("0.00 USD")
            csv = ("external_id,action,date,symbol,quantity,price,fee,amount\n"
                   f"cash-wire,deposit,{service.state('US')['as_of']},,,,,500\n")
            us.locator('#foreign-ledger-import input[name="file"]').set_input_files({
                "name": "fills.csv", "mimeType": "text/csv", "buffer": csv.encode(),
            })
            us.get_by_role("button", name="预览 CSV").click()
            expect(us.locator("#foreign-ledger-import-status")).to_contain_text("新增 1 笔")
            us.get_by_role("button", name="确认导入").click()
            expect(us.locator("#foreign-account-summary")).to_contain_text("500.00 USD")
            us.get_by_role("button", name="更正记录").click()
            revise = us.locator("#foreign-correction-form")
            revise.locator('[name="amount"]').fill("550")
            revise.locator('[name="reason"]').fill("核对原始入金")
            revise.get_by_role("button", name="预览更正").click()
            expect(us.locator("#foreign-correction-status")).to_contain_text("550.00 USD")
            revise.get_by_role("button", name="确认更正").click()
            expect(us.locator("#foreign-account-summary")).to_contain_text("550.00 USD")
            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.locator("#market-switch")).to_be_visible()
            page.locator("#market-switch").select_option("CN")
            expect(page.locator('[data-view="holdings"]')).to_be_visible()
            assert not errors
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
