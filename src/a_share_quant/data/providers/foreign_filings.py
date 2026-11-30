"""Public filing metadata for Hong Kong and US listed issuers."""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from urllib.parse import parse_qs, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from a_share_quant.data.providers.foreign_daily import ForeignDataError, _get

HKEX = "https://www1.hkexnews.hk"
SEC = "https://www.sec.gov"
SEC_DATA = "https://data.sec.gov"
NASDAQ = "https://api.nasdaq.com"
SEC_SOURCE = "SEC EDGAR"
HK_SOURCE = "港交所披露易"
NASDAQ_SOURCE = "Nasdaq 申报索引 / QuoteMedia"
_LOOKBACK_DAYS = 30
_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Accept": "application/json",
}
_SEC_LOCK = threading.Lock()
_HK_MAJOR = re.compile(
    r"winding[- ]up petition|bankruptcy|delisting determination|取消上市地位|清盤呈請|破產",
    re.I,
)
_HK_REVIEW = re.compile(
    r"trading halt|suspension of trading|profit warning|inside information|"
    r"disciplinary action|default|regulatory investigation|停牌|盈利警告|內幕消息|違約|調查",
    re.I,
)


def _event(title: str, when: str, source: str, url: str, level: str, category: str) -> dict:
    return {
        "title": title[:300],
        "announced_at": when,
        "source": source,
        "source_url": url,
        "level": level,
        "category": category,
        "precision": "timestamp" if "T" in when else "date",
    }


def hkex_filings(symbol: str, now: datetime) -> dict:
    lookup = _get(
        HKEX + "/search/prefix.do",
        params={
            "callback": "callback",
            "lang": "EN",
            "type": "A",
            "name": symbol,
            "market": "SEHK",
        },
    ).text
    match = re.fullmatch(r"callback\((.*)\);?\s*", lookup, re.S)
    if not match:
        raise ForeignDataError("披露易证券匹配响应格式异常")
    matches = {
        str(item["stockId"]) for item in json.loads(match[1])["stockInfo"] if item["code"] == symbol
    }
    if len(matches) != 1 or not next(iter(matches)).isascii() or not next(iter(matches)).isdigit():
        raise ForeignDataError("披露易未能唯一匹配该证券")
    local = now.astimezone(ZoneInfo("Asia/Hong_Kong"))
    start = local.date() - timedelta(days=_LOOKBACK_DAYS)
    response = _get(
        HKEX + "/search/titlesearch.xhtml",
        params={
            "lang": "EN",
            "market": "SEHK",
            "stockId": next(iter(matches)),
            "category": "0",
            "from": start.strftime("%Y%m%d"),
            "to": local.strftime("%Y%m%d"),
        },
    )
    soup = BeautifulSoup(response.content, "html.parser")
    count = soup.select_one(".total-records")
    total = (
        re.search(r"Total records found:\s*([\d,]+)", count.get_text(" ", strip=True), re.I)
        if count
        else None
    )
    stock = soup.select_one("#stockCode")
    if not total or stock is None or str(stock.get("value", "")).split()[:1] != [symbol]:
        raise ForeignDataError("披露易返回的证券或公告总数无法核对")
    events = []
    visited = 0
    for row in soup.select("tr"):
        document = row.select_one('a[href*="/listconews/"]')
        if not document:
            continue
        visited += 1
        when = row.select_one(".release-time")
        code = row.select_one(".stock-short-code")
        if not when or not code or symbol not in code.get_text(" ", strip=True).split():
            continue
        stamp = re.search(r"\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}", when.get_text(" ", strip=True))
        url = urljoin(HKEX, document["href"])
        if not stamp or urlsplit(url).hostname not in {"www1.hkexnews.hk", "www.hkexnews.hk"}:
            continue
        published = datetime.strptime(stamp[0], "%d/%m/%Y %H:%M").replace(tzinfo=local.tzinfo)
        title = document.get_text(" ", strip=True)
        category = row.select_one(".headline")
        headline = category.get_text(" ", strip=True) if category else title
        if not title or not start <= published.date() <= local.date() or published > local:
            continue
        level = (
            "RISK"
            if _HK_MAJOR.search(headline + " " + title)
            else ("REVIEW" if _HK_REVIEW.search(headline + " " + title) else "INFO")
        )
        events.append(_event(title, published.isoformat(), HK_SOURCE, url, level, headline[:100]))
    complete = visited == len(events) == int(total[1].replace(",", ""))
    return {
        "source": HK_SOURCE,
        "events": events,
        "complete": complete,
        "window_days": _LOOKBACK_DAYS,
    }


def _sec_json(url: str, contact: str) -> dict:
    with _SEC_LOCK:
        try:
            return _get(
                url,
                headers={"User-Agent": f"Quant Workbench {contact}", "Accept": "application/json"},
            ).json()
        finally:
            time.sleep(0.2)


@lru_cache(maxsize=4)
def _sec_tickers(contact: str, day: date) -> dict[str, set[int]]:
    data = _sec_json(SEC + "/files/company_tickers.json", contact)
    mapping: dict[str, set[int]] = {}
    for row in data.values():
        code = str(row["ticker"]).upper().replace("-", ".")
        mapping.setdefault(code, set()).add(int(row["cik_str"]))
    if len(mapping) < 1000:
        raise ForeignDataError("SEC 证券映射覆盖异常")
    return mapping


def sec_filings(symbol: str, now: datetime, contact: str) -> dict:
    local = now.astimezone(ZoneInfo("America/New_York"))
    ids = _sec_tickers(contact, local.date()).get(symbol, set())
    if len(ids) != 1:
        raise ForeignDataError("SEC 未能唯一匹配发行人 CIK")
    cik = next(iter(ids))
    payload = _sec_json(f"{SEC_DATA}/submissions/CIK{cik:010d}.json", contact)
    if int(payload["cik"]) != cik or symbol not in {
        str(ticker).upper().replace("-", ".") for ticker in payload["tickers"]
    }:
        raise ForeignDataError("SEC 返回的申报主体与证券目录不一致")
    recent = payload["filings"]["recent"]
    keys = (
        "form",
        "filingDate",
        "acceptanceDateTime",
        "accessionNumber",
        "primaryDocument",
        "items",
    )
    start = local.date() - timedelta(days=_LOOKBACK_DAYS)
    events = []
    complete = True
    for form, day, stamp, accession, document, items in zip(
        *(recent[key] for key in keys), strict=True
    ):
        filed = date.fromisoformat(day)
        if not start <= filed <= local.date():
            continue
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+\.(?:htm|html|txt|pdf)", document, re.I
        ):
            complete = False
            continue
        accepted = datetime.fromisoformat(stamp.replace("Z", "+00:00")) if stamp else None
        if accepted and (accepted.tzinfo is None or accepted > now):
            complete = False
            continue
        form_items = set(re.findall(r"\d+\.\d+", items))
        level = (
            "RISK"
            if form_items & {"1.03", "3.01"}
            else (
                "REVIEW"
                if form_items & {"2.04", "2.05", "2.06", "4.01", "4.02"}
                or not form_items
                and form in {"6-K", "8-K"}
                else "INFO"
            )
        )
        url = f"{SEC}/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{document}"
        title = f"{form} · {payload['name']}" + (f" · Item {items}" if items else "")
        events.append(
            _event(title, accepted.isoformat() if accepted else day, SEC_SOURCE, url, level, form)
        )
    older = payload["filings"].get("files", [])
    complete &= not any(entry.get("filingTo", "") >= start.isoformat() for entry in older)
    return {
        "source": SEC_SOURCE,
        "events": events,
        "complete": complete,
        "window_days": _LOOKBACK_DAYS,
    }


def nasdaq_filings(symbol: str, now: datetime) -> dict:
    response = _get(
        f"{NASDAQ}/api/company/{symbol.lower()}/sec-filings",
        params={
            "limit": 100,
            "sortColumn": "filed",
            "sortOrder": "desc",
        },
        headers=_BROWSER_HEADERS,
    ).json()
    data = response.get("data") or {}
    rows = data.get("rows")
    if str(data.get("symbol", "")).upper() != symbol or not isinstance(rows, list):
        raise ForeignDataError("Nasdaq 未返回与该证券匹配的申报索引")
    local = now.astimezone(ZoneInfo("America/New_York"))
    start = local.date() - timedelta(days=_LOOKBACK_DAYS)
    events = []
    for row in rows:
        filed = datetime.strptime(row["filed"], "%m/%d/%Y").date()
        if not start <= filed <= local.date():
            continue
        form, company = row["formType"], row["companyName"]
        url = (row.get("view") or {}).get("htmlLink", "")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc not in {"app.quotemedia.com", "www.sec.gov"}:
            continue
        category = parse_qs(parsed.query).get("formDescription", [form])[0]
        level = "REVIEW" if form in {"8-K", "8-K/A", "6-K", "6-K/A", "25", "25-NSE"} else "INFO"
        events.append(
            _event(
                f"{form} · {company} · {category}",
                filed.isoformat(),
                NASDAQ_SOURCE,
                url,
                level,
                form,
            )
        )
    return {
        "source": NASDAQ_SOURCE,
        "events": events,
        "complete": False,
        "window_days": _LOOKBACK_DAYS,
        "notice": "索引只提供申报日期和表单类别，重大事件需打开文件复核。",
    }


def load_foreign_filings(market: str, symbol: str, now: datetime, sec_contact: str = "") -> dict:
    if market == "HK":
        return hkex_filings(symbol, now)
    if sec_contact:
        try:
            return sec_filings(symbol, now, sec_contact)
        except (ForeignDataError, KeyError, ValueError, TypeError):
            data = nasdaq_filings(symbol, now)
            data["notice"] = "SEC EDGAR 暂不可用，" + data["notice"]
            return data
    return nasdaq_filings(symbol, now)
