"""티커톡 수집 소스 정의와 RSS/Atom 수집.

원칙: 공신력 있는 1차 원천(공시·보도자료·연준)을 우선한다.
언론 RSS는 제목+링크 중심으로만 쓰고 본문을 옮기지 않는다(저작권).
"""
from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone

import feedparser
import requests

# SEC는 연락처가 담긴 User-Agent를 요구한다. 깃허브 Secrets의 SEC_USER_AGENT로 넣는다.
USER_AGENT = os.environ.get("SEC_USER_AGENT", "").strip() or "TickerTalk contact@example.com"


@dataclass
class Source:
    id: str
    name: str
    url: str
    kind: str          # filing | press_release | central_bank | media
    trust: int         # 3=1차 원천, 2=와이어, 1=언론
    full_text_ok: bool  # 요약 입력에 본문(설명)을 써도 되는지


SOURCES: list[Source] = [
    Source("sec_8k", "SEC EDGAR 8-K",
           "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=40&output=atom",
           "filing", 3, True),
    Source("fed", "Federal Reserve",
           "https://www.federalreserve.gov/feeds/press_all.xml",
           "central_bank", 3, True),
    Source("globenewswire", "GlobeNewswire",
           "https://www.globenewswire.com/RssFeed/subjectcode/13-Earnings%20Releases%20And%20Operating%20Results/feedTitle/GlobeNewswire%20-%20Earnings%20Releases%20And%20Operating%20Results",
           "press_release", 2, True),
    Source("prnewswire", "PR Newswire",
           "https://www.prnewswire.com/rss/financial-services-latest-news/financial-services-latest-news-list.rss",
           "press_release", 2, True),
    Source("cnbc", "CNBC",
           "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
           "media", 1, False),
]


@dataclass
class RawItem:
    id: str
    source_id: str
    source_name: str
    kind: str
    trust: int
    title: str
    text: str
    url: str
    published_at: str
    tickers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_TAG_RE = re.compile(r"<[^>]+>")
# 보도자료에 흔한 표기: (NASDAQ: AAPL), (NYSE:XOM), (Nasdaq: MSFT)
_EXCH_TICKER_RE = re.compile(r"\((?:NASDAQ|NYSE|NYSE American|AMEX|Nasdaq|NYSE Arca)\s*:\s*([A-Z.]{1,6})\)")


def _clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", s or "")).strip()


def _when(entry) -> str:
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    dt = datetime(*t[:6], tzinfo=timezone.utc) if t else datetime.now(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def make_id(url: str, title: str) -> str:
    return hashlib.sha1(f"{url}|{title}".encode()).hexdigest()[:16]


def extract_tickers(text: str) -> list[str]:
    return sorted(set(_EXCH_TICKER_RE.findall(text)))


_CIK_RE = re.compile(r"\((\d{10})\)")
_cik_map: dict[int, str] | None = None


def cik_to_ticker(cik: int) -> str | None:
    """SEC company_tickers.json으로 CIK → 티커 변환 (실행당 한 번 내려받음)."""
    global _cik_map
    if _cik_map is None:
        try:
            r = requests.get("https://www.sec.gov/files/company_tickers.json",
                             headers={"User-Agent": USER_AGENT}, timeout=20)
            r.raise_for_status()
            _cik_map = {int(v["cik_str"]): v["ticker"] for v in r.json().values()}
        except Exception as exc:
            print(f"[warn] cik map: {exc}")
            _cik_map = {}
    return _cik_map.get(cik)


def parse_feed(src: Source, content: bytes) -> list[RawItem]:
    feed = feedparser.parse(content)
    items = []
    for e in feed.entries:
        title = _clean(e.get("title"))
        url = e.get("link", "")
        if not title or not url:
            continue
        text = _clean(e.get("summary") or e.get("description"))
        if not src.full_text_ok:
            text = ""  # 언론 기사: 제목만 사용
        tickers = extract_tickers(f"{title} {text}")
        if src.kind == "filing":
            m = _CIK_RE.search(title)
            t = cik_to_ticker(int(m.group(1))) if m else None
            if not t:
                continue  # 상장 종목이 아닌 공시는 버린다
            tickers = [t]
        items.append(RawItem(
            id=make_id(url, title), source_id=src.id, source_name=src.name,
            kind=src.kind, trust=src.trust, title=title, text=text[:2000],
            url=url, published_at=_when(e), tickers=tickers,
        ))
    return items


def fetch_all(sources: list[Source] = SOURCES, timeout: int = 20) -> list[RawItem]:
    out: list[RawItem] = []
    for src in sources:
        try:
            r = requests.get(src.url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
            r.raise_for_status()
            out.extend(parse_feed(src, r.content))
        except Exception as exc:  # 한 소스가 죽어도 나머지는 진행
            print(f"[warn] {src.id}: {exc}")
        time.sleep(0.3)  # SEC 초당 10회 제한 여유
    return out
