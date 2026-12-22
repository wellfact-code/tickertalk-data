"""한 번 실행: 수집 → 신규만 골라 요약 → 정적 JSON 갱신 → 푸시.

SITE_DIR(기본 ./site)는 gh-pages 브랜치 체크아웃 위치이고, 그대로 GitHub Pages로 서빙된다.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from pipeline.sources import fetch_all, enrich_filing, norm_title
from pipeline.dart import enrich_disclosure
from pipeline import stocks
from pipeline.summarize import summarize
from pipeline.push import notify

SITE = Path(os.environ.get("SITE_DIR", "site"))
FEED = SITE / "v1"
STATE = SITE / "_state" / "seen.json"
MAX_NEW = int(os.environ.get("MAX_NEW_PER_RUN", "48"))   # 무료 한도 보호
LATEST_KEEP = 300
TICKER_KEEP = 50
SCHEMA_VERSION = 1
# 첫 실행 때 과거 기사 폭탄 푸시를 막기 위해, 이보다 오래된 기사는 알림 생략
PUSH_MAX_AGE_MIN = int(os.environ.get("PUSH_MAX_AGE_MIN", "90"))


def _load(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def _save(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def _age_min(iso: str, now: datetime) -> float:
    return (now - datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds() / 60


def main(fetch=fetch_all, summarizer=summarize, notifier=notify, enrich=enrich_filing,
         enrich_kr=enrich_disclosure, update_stocks=stocks.update) -> dict:
    now = datetime.now(timezone.utc)
    if update_stocks:
        try:
            update_stocks(FEED, SITE / "_state", now)
        except Exception as exc:
            print(f"[warn] stocks: {exc}")
    seen: list[str] = _load(STATE, [])
    seen_set = set(seen)

    raw = [r.to_dict() for r in fetch()]
    recent_titles = {norm_title(x["title_en"]) for x in _load(FEED / "latest.json", {"items": []})["items"]}
    uniq: dict[str, dict] = {}
    for r in raw:
        key = norm_title(r["title"])
        if r["id"] in seen_set or key in recent_titles:
            continue
        recent_titles.add(key)
        uniq[r["id"]] = r
    # 공신력·최신순으로 골라 한도 안에서 처리 (남은 건 다음 실행에)
    # 우선순위: 공신력 → 대형주(시총 상위 1,000) → 최신
    todo = sorted(uniq.values(), key=lambda r: (r["trust"], r.get("rank", 99999) < 1000, r["published_at"]),
                  reverse=True)[:MAX_NEW]
    if not todo:
        print("[info] 새 항목 없음")
        return {"new": 0}
    for r in todo:
        if r["kind"] == "filing" and enrich:
            enrich(r)
        elif r["kind"] == "kr_filing" and enrich_kr:
            enrich_kr(r)

    sums = summarizer(todo)
    done = []
    for r in todo:
        s = sums.get(r["id"])
        if not s:
            continue  # 요약 실패: seen에 넣지 않아 다음에 재시도
        done.append({
            "id": r["id"], "source": r["source_name"], "kind": r["kind"], "trust": r["trust"],
            "url": r["url"], "published_at": r["published_at"],
            "collected_at": now.isoformat().replace("+00:00", "Z"),
            "title_en": r["title"], "title_ko": s["title_ko"], "summary_ko": s["summary_ko"],
            "explain_ko": s["explain_ko"], "category": s["category"],
            "importance": max(1, min(3, int(s["importance"]))),
            "market": "KR" if r["kind"] == "kr_filing" else "US",
            "tickers": (r["tickers"] if r["kind"] == "kr_filing"
                        else sorted(set(r["tickers"]) | {t.upper() for t in s["tickers"]
                                                          if not t.isdigit()}))[:5],
        })

    latest = _load(FEED / "latest.json", {"items": []})["items"]
    merged = sorted(done + latest, key=lambda x: x["published_at"], reverse=True)[:LATEST_KEEP]
    gen = now.isoformat().replace("+00:00", "Z")
    _save(FEED / "latest.json", {"schema": SCHEMA_VERSION, "generated_at": gen, "items": merged})

    by_day, by_ticker = defaultdict(list), defaultdict(list)
    for it in done:
        by_day[it["published_at"][:10]].append(it)
        for t in it["tickers"]:
            by_ticker[t].append(it)
    for day, items in by_day.items():
        p = FEED / "days" / f"{day}.json"
        old = _load(p, {"items": []})["items"]
        _save(p, {"schema": SCHEMA_VERSION, "date": day,
                  "items": sorted(items + old, key=lambda x: x["published_at"], reverse=True)})
    for t, items in by_ticker.items():
        p = FEED / "tickers" / f"{t}.json"
        old = _load(p, {"items": []})["items"]
        _save(p, {"schema": SCHEMA_VERSION, "ticker": t, "generated_at": gen,
                  "items": sorted(items + old, key=lambda x: x["published_at"], reverse=True)[:TICKER_KEEP]})

    _save(FEED / "meta.json", {"schema": SCHEMA_VERSION, "generated_at": gen,
                               "tickers": sorted(p.stem for p in (FEED / "tickers").glob("*.json"))})
    _save(STATE, (seen + [it["id"] for it in done])[-8000:])
    (SITE / ".nojekyll").touch()

    fresh = [it for it in done if _age_min(it["published_at"], now) <= PUSH_MAX_AGE_MIN]
    pushed = notifier(fresh)
    print(f"[info] fetched={len(raw)} new={len(uniq)} summarized={len(done)} pushed={pushed}")
    return {"new": len(done), "pushed": pushed}


if __name__ == "__main__":
    main()
