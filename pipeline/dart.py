"""국내 공시: 금융감독원 오픈DART (무료, 인증키 DART_API_KEY).

- 상장사 목록(corpCode.xml) → 한글 종목 검색용 목록
- 공시 목록(list.json) → 주가에 영향 줄 만한 공시만 골라 RawItem으로
- 공시 원문(document.xml) → 요약 입력용 본문
"""
from __future__ import annotations

import io
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import requests

from pipeline.sources import RawItem, _html_text, make_id

API = "https://opendart.fss.or.kr/api"
KST = timezone(timedelta(hours=9))


def api_key() -> str:
    return os.environ.get("DART_API_KEY", "").strip()


# 투자 판단에 영향이 큰 공시만 (보고서명에 포함된 단어 기준)
_IMPORTANT = re.compile(
    "단일판매|공급계약|유상증자|무상증자|감자|합병|분할|영업양수|영업양도|자산양수|자산양도|자기주식|"
    "전환사채|신주인수권|교환사채|잠정|매출액또는손익|손익구조|최대주주변경|소송|상장폐지|관리종목|"
    "매매거래정지|횡령|배임|현금ㆍ현물배당|현금배당|타법인주식|투자판단|조회공시|풍문|생산중단|영업정지|"
    "부도|회생절차|파산|임상|품목허가|기술이전|기술도입|신규시설투자|유형자산|공개매수|주식소각"
)
# 같은 공시의 정정·첨부·발행 실무 서류는 제외
_SKIP = re.compile("기재정정|첨부정정|첨부추가|증권발행실적|투자설명서|증권신고서|일괄신고")


def listed_companies(timeout: int = 60) -> list[dict]:
    """상장사 [{code(6자리), name, corp_code}]."""
    r = requests.get(f"{API}/corpCode.xml", params={"crtfc_key": api_key()}, timeout=timeout)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    root = ET.fromstring(z.read(z.namelist()[0]))
    out = []
    for el in root.iter("list"):
        code = (el.findtext("stock_code") or "").strip()
        if code:
            out.append({"code": code, "name": (el.findtext("corp_name") or "").strip(),
                        "corp_code": el.findtext("corp_code")})
    return out


def fetch_disclosures(now: datetime | None = None, pages: int = 3) -> list[RawItem]:
    """오늘(KST) 접수된 코스피·코스닥 공시 중 중요한 것."""
    if not api_key():
        return []
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(KST).strftime("%Y%m%d")
    stamp = now.isoformat().replace("+00:00", "Z")  # 목록에 접수 시각이 없어 처음 본 시각을 쓴다
    items: list[RawItem] = []
    for cls in ("Y", "K"):  # Y=코스피, K=코스닥
        for page in range(1, pages + 1):
            try:
                r = requests.get(f"{API}/list.json", timeout=20, params={
                    "crtfc_key": api_key(), "bgn_de": today, "end_de": today,
                    "corp_cls": cls, "page_no": page, "page_count": 100})
                r.raise_for_status()
                j = r.json()
            except Exception as exc:
                print(f"[warn] dart list {cls}{page}: {exc}")
                break
            if j.get("status") != "000":
                if j.get("status") != "013":  # 013 = 조회 결과 없음
                    print(f"[warn] dart list {cls}: {j.get('status')} {j.get('message')}")
                break
            for d in j.get("list", []):
                name = re.sub(r"\s+", " ", d.get("report_nm", "")).strip()
                code = (d.get("stock_code") or "").strip()
                if not code or _SKIP.search(name) or not _IMPORTANT.search(name):
                    continue
                url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={d['rcept_no']}"
                title = f"{d.get('corp_name', '')} {name}"
                items.append(RawItem(
                    id=make_id(url, title), source_id="dart", source_name="DART 전자공시",
                    kind="kr_filing", trust=3, title=title, text=d["rcept_no"], url=url,
                    published_at=stamp, tickers=[code], rank=500 if cls == "Y" else 1500,
                ))
            if page >= int(j.get("total_page", 1)):
                break
            time.sleep(0.2)
    return items


def enrich_disclosure(item: dict, max_chars: int = 4000) -> None:
    """공시 원문 앞부분을 item['text']로. 실패하면 보고서명만으로 요약된다."""
    rcept_no = item["text"]
    item["text"] = ""
    try:
        r = requests.get(f"{API}/document.xml", params={"crtfc_key": api_key(), "rcept_no": rcept_no}, timeout=30)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        main = max(z.namelist(), key=lambda n: z.getinfo(n).file_size)
        raw = z.read(main)
        for enc in ("utf-8", "euc-kr", "cp949"):
            try:
                html = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            html = raw.decode("utf-8", "ignore")
        item["text"] = _html_text(html)[:max_chars]
    except Exception as exc:
        print(f"[warn] dart doc {rcept_no}: {exc}")
    time.sleep(0.2)
