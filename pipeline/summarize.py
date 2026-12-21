"""Gemini로 여러 건을 한 번에 한국어 번역·요약한다 (무료 등급 호출 수 절약)."""
from __future__ import annotations

import json
import os
import time

from google import genai
from google.genai import types

MODEL = os.environ.get("GEMINI_MODEL", "").strip()
# 지정 모델이 없거나 사라졌을 때 쓸 후보 (앞쪽 우선)
_PREFER = ("flash-lite", "flash")
BATCH = int(os.environ.get("GEMINI_BATCH", "12"))

SYSTEM = """너는 한국 개인 투자자를 위한 해외 증시 속보 편집자다.
입력은 해외 공시·보도자료·중앙은행 발표·기사 제목 목록이다. 각 항목마다:
- title_ko: 자연스러운 한국어 제목 (40자 이내, 회사명은 한국에서 통용되는 표기, 티커는 괄호)
- summary_ko: 핵심 사실 2~3문장. 숫자·날짜·회사명은 원문 그대로 정확히. 입력에 없는 내용은 절대 지어내지 않는다.
- explain_ko: 초보 투자자를 위한 배경 설명 3~5문장 (용어 풀이, 이 발표가 보통 어떤 의미로 받아들여지는지). 매수·매도 권유, 주가 방향 예측, '호재/악재' 단정은 하지 않는다.
- category: earnings | filing | macro | m&a | product | guidance | other 중 하나
- importance: 1(참고)~3(시장 영향 큼). 대형주·연준·실적 서프라이즈·인수합병은 높게.
- tickers: 관련 미국 티커 배열 (입력에 주어진 것 우선, 확실할 때만 추가)
제목만 있는 항목(text가 빈 문자열)은 제목만 번역하고 summary_ko는 한 문장, explain_ko는 빈 문자열로 둔다.
반드시 입력과 같은 id로, 입력 순서대로 JSON 배열만 출력한다."""

SCHEMA = types.Schema(
    type=types.Type.ARRAY,
    items=types.Schema(
        type=types.Type.OBJECT,
        properties={
            "id": types.Schema(type=types.Type.STRING),
            "title_ko": types.Schema(type=types.Type.STRING),
            "summary_ko": types.Schema(type=types.Type.STRING),
            "explain_ko": types.Schema(type=types.Type.STRING),
            "category": types.Schema(type=types.Type.STRING),
            "importance": types.Schema(type=types.Type.INTEGER),
            "tickers": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
        },
        required=["id", "title_ko", "summary_ko", "explain_ko", "category", "importance", "tickers"],
    ),
)


def _client() -> genai.Client:
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"].strip())


def resolve_model(client: genai.Client) -> str:
    """사용 가능한 모델 중 GEMINI_MODEL, 없으면 가장 최신 Flash 계열을 고른다."""
    names = []
    for m in client.models.list():
        acts = getattr(m, "supported_actions", None) or []
        if "generateContent" in acts:
            names.append(m.name.removeprefix("models/"))
    if MODEL and MODEL in names:
        return MODEL
    stable = [n for n in names if "flash" in n and not any(x in n for x in ("preview", "exp", "image", "tts", "audio", "live", "thinking"))]
    for key in _PREFER:
        cands = sorted((n for n in stable if key in n and (key != "flash" or "lite" not in n)), reverse=True)
        if cands:
            print(f"[info] gemini model: {cands[0]} (사용 가능: {', '.join(sorted(stable))})")
            return cands[0]
    raise RuntimeError(f"Flash 모델을 찾지 못함: {names}")


def summarize(items: list[dict], client: genai.Client | None = None) -> dict[str, dict]:
    """items: RawItem dict 목록 → {id: 요약 dict}. 실패한 배치는 건너뛰고 다음 실행 때 재시도."""
    client = client or _client()
    model = resolve_model(client)
    out: dict[str, dict] = {}
    for i in range(0, len(items), BATCH):
        chunk = [{"id": it["id"], "source": it["source_name"], "title": it["title"],
                  "text": it["text"][:1200], "tickers": it["tickers"]} for it in items[i:i + BATCH]]
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=json.dumps(chunk, ensure_ascii=False),
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM,
                        response_mime_type="application/json",
                        response_schema=SCHEMA,
                        temperature=0.2,
                    ),
                )
                for r in json.loads(resp.text):
                    out[r["id"]] = r
                break
            except Exception as exc:
                print(f"[warn] gemini batch {i // BATCH} attempt {attempt + 1}: {exc}")
                time.sleep(10 * (attempt + 1))  # 분당 요청 한도(429) 대비
    return out
