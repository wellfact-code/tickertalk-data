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
    rank: int = 99999  # SEC 목록상 시가총액 순위(작을수록 대형주). 공시 외에는 미상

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
_cik_map: dict[int, tuple[str, int]] | None = None


def cik_to_ticker(cik: int) -> tuple[str, int] | None:
    """SEC company_tickers.json으로 CIK → (티커, 순위). 이 파일은 대략 시가총액 순으로 정렬돼 있다."""
    global _cik_map
    if _cik_map is None:
        try:
            r = requests.get("https://www.sec.gov/files/company_tickers.json",
                             headers={"User-Agent": USER_AGENT}, timeout=20)
            r.raise_for_status()
            _cik_map = {}
            for v in r.json().values():  # 키 "0","1",… 순서 = 순위
                _cik_map.setdefault(int(v["cik_str"]), (v["ticker"], len(_cik_map)))
        except Exception as exc:
            print(f"[warn] cik map: {exc}")
            _cik_map = {}
    return _cik_map.get(cik)


# 보도자료 와이어에 넘치는 로펌 '주주 조사·집단소송 모집' 광고
_SPAM_RE = re.compile(r"(?i)(shareholder (alert|investigation|rights)|investor alert|class action|securities fraud|"
                      r"law firm|investigat(es|ion) (on behalf|of)|monteverde|rosen law|pomerantz|levi & korsinsky|"
                      r"bragar|kahn swick|halper sadeh|bronstein|glancy|faruqi|schall law)")


def is_spam(title: str) -> bool:
    return bool(_SPAM_RE.search(title))


def norm_title(title: str) -> str:
    """같은 보도자료가 여러 피드·언어판으로 들어오는 것을 걸러내기 위한 키."""
    return re.sub(r"[^a-z0-9]", "", title.lower())[:60]


# 8-K 항목 중 주가와 거의 무관한 것 (이것만 있는 공시는 건너뜀)
_ROUTINE_ITEMS = {"5.03", "5.07", "5.08", "9.01"}
_ITEM_RE = re.compile(r"Item (\d\.\d\d)")


def parse_feed(src: Source, content: bytes) -> list[RawItem]:
    feed = feedparser.parse(content)
    items = []
    for e in feed.entries:
        title = _clean(e.get("title"))
        url = e.get("link", "")
        if not title or not url:
            continue
        if is_spam(title):
            continue
        text = _clean(e.get("summary") or e.get("description"))
        if not src.full_text_ok:
            text = ""  # 언론 기사: 제목만 사용
        tickers = extract_tickers(f"{title} {text}")
        rank = 99999
        if src.kind == "filing":
            m = _CIK_RE.search(title)
            hit = cik_to_ticker(int(m.group(1))) if m else None
            if not hit:
                continue  # 상장 종목이 아닌 공시는 버린다
            items_found = set(_ITEM_RE.findall(text))
            if items_found and items_found <= _ROUTINE_ITEMS:
                continue  # 주총 결과·정관 변경·첨부만 있는 공시는 버린다
            tickers, rank = [hit[0]], hit[1]
        items.append(RawItem(
            id=make_id(url, title), source_id=src.id, source_name=src.name,
            kind=src.kind, trust=src.trust, title=title, text=text[:2000],
            url=url, published_at=_when(e), tickers=tickers, rank=rank,
        ))
    return items


def fetch_all(sources: list[Source] = SOURCES, timeout: int = 20) -> list[RawItem]:
    from pipeline.dart import fetch_disclosures  # 순환 import 방지
    out: list[RawItem] = fetch_disclosures()
    for src in sources:
        try:
            r = requests.get(src.url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
            r.raise_for_status()
            out.extend(parse_feed(src, r.content))
        except Exception as exc:  # 한 소스가 죽어도 나머지는 진행
            print(f"[warn] {src.id}: {exc}")
        time.sleep(0.3)  # SEC 초당 10회 제한 여유
    return out


def _html_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    text = _TAG_RE.sub(" ", html)
    text = re.sub(r"&nbsp;|&#160;|&#xa0;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    return re.sub(r"\s+", " ", text).strip()


def enrich_filing(item: dict, max_chars: int = 4000) -> None:
    """8-K 본문을 가져와 item["text"]에 붙인다. 보도자료(Exhibit 99.x)가 있으면 그것을 우선."""
    m = re.search(r"/Archives/edgar/data/(\d+)/(\d{18})/", item["url"])
    if not m:
        return
    base = f"https://www.sec.gov/Archives/edgar/data/{m.group(1)}/{m.group(2)}/"
    try:
        r = requests.get(base + "index.json", headers={"User-Agent": USER_AGENT}, timeout=15)
        r.raise_for_status()
        files = [f["name"] for f in r.json()["directory"]["item"]
                 if f["name"].lower().endswith((".htm", ".html")) and "index" not in f["name"].lower()]
        ex99 = [f for f in files if re.search(r"ex-?99", f, re.I)]
        pick = (ex99 or files)[:1]
        if not pick:
            return
        time.sleep(0.15)
        d = requests.get(base + pick[0], headers={"User-Agent": USER_AGENT}, timeout=20)
        d.raise_for_status()
        body = _html_text(d.text)[:max_chars]
        item["text"] = f"{item['text']} | 본문: {body}"
    except Exception as exc:
        print(f"[warn] enrich {item['id']}: {exc}")
    time.sleep(0.15)
