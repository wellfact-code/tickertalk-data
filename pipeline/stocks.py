"""앱의 종목 검색용 목록 v1/stocks.json (하루 1회 갱신).

kr: 코스피·코스닥 상장사 [종목코드, 한글명]  (오픈DART)
us: 미국 상장사 시총 상위 [티커, 영문명, 한글명]  (SEC 목록 + Gemini로 한글명 번역, 캐시)
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import requests

from pipeline import dart
from pipeline.sources import USER_AGENT

US_TOP = int(os.environ.get("US_STOCKS_TOP", "3000"))
KO_BATCH = 300  # 실행당 한글명 번역 수 (무료 한도 보호)


def sec_companies(top: int = US_TOP) -> list[dict]:
    r = requests.get("https://www.sec.gov/files/company_tickers.json",
                     headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    out, seen = [], set()
    for v in r.json().values():  # 대략 시가총액 순
        cik = int(v["cik_str"])
        if cik in seen:  # 같은 회사의 다른 주식 클래스는 첫 번째만
            continue
        seen.add(cik)
        out.append({"ticker": v["ticker"], "name": v["title"]})
        if len(out) >= top:
            break
    return out


def translate_names(names: list[dict]) -> dict[str, str]:
    """[{ticker,name}] → {ticker: 한국에서 통용되는 회사명}."""
    from google.genai import types
    from pipeline.summarize import _client, resolve_model

    client = _client()
    prompt = ("다음 미국 상장사들의 한국어 이름을 한국 증권 앱·언론에서 통용되는 표기로 써라. "
              "예: Apple Inc→애플, Alphabet Inc.→알파벳, Berkshire Hathaway→버크셔 해서웨이, "
              "NVIDIA CORP→엔비디아. 법인 접미사(Inc, Corp, Ltd)는 빼라. "
              "입력과 같은 순서로 {ticker, ko} JSON 배열만 출력.\n"
              + json.dumps(names, ensure_ascii=False))
    resp = client.models.generate_content(
        model=resolve_model(client), contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
    return {d["ticker"]: d["ko"].strip() for d in json.loads(resp.text) if d.get("ko")}


def update(feed_dir: Path, state_dir: Path, now: datetime | None = None, force: bool = False) -> bool:
    """필요할 때만 stocks.json을 다시 만든다. 반환: 갱신 여부."""
    now = now or datetime.now(timezone.utc)
    out_path = feed_dir / "stocks.json"
    ko_path = state_dir / "us_ko.json"
    ko: dict[str, str] = json.loads(ko_path.read_text()) if ko_path.exists() else {}
    old = json.loads(out_path.read_text()) if out_path.exists() else {}
    age_h = 999.0
    if old.get("generated_at"):
        age_h = (now - datetime.fromisoformat(old["generated_at"].replace("Z", "+00:00"))).total_seconds() / 3600
    missing_kr = bool(dart.api_key()) and not old.get("kr")
    if not (force or age_h > 20 or missing_kr or len(ko) < min(US_TOP, len(old.get("us", [])) or US_TOP)):
        return False
    try:
        us = sec_companies()
    except Exception as exc:
        print(f"[warn] stocks sec: {exc}")
        return False
    todo = [c for c in us if c["ticker"] not in ko][:KO_BATCH]
    if todo and os.environ.get("GEMINI_API_KEY"):
        try:
            ko.update(translate_names(todo))
            state_dir.mkdir(parents=True, exist_ok=True)
            ko_path.write_text(json.dumps(ko, ensure_ascii=False))
        except Exception as exc:
            print(f"[warn] stocks ko names: {exc}")
    kr = old.get("kr", [])
    if dart.api_key() and (age_h > 20 or not kr or force):
        try:
            kr = [[c["code"], c["name"]] for c in dart.listed_companies()]
        except Exception as exc:
            print(f"[warn] stocks dart: {exc}")
    data = {"schema": 1, "generated_at": now.isoformat().replace("+00:00", "Z"),
            "kr": kr, "us": [[c["ticker"], c["name"], ko.get(c["ticker"], "")] for c in us]}
    feed_dir.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"[info] stocks.json kr={len(kr)} us={len(us)} ko_names={sum(1 for c in us if ko.get(c['ticker']))}")
    return True
