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
입력은 해외 공시(8-K 본문 포함)·보도자료·중앙은행 발표·기사 제목, 그리고 한국 DART 공시(이미 한국어, 원문 일부 포함) 목록이다.
한국 공시는 원문에서 금액·비율·상대방·기간을 찾아 제목에 넣는다(예: "에스오에스랩, 북미 빅테크와 86억원 라이다 공급계약…매출액 대비 40%").
한국 공시의 tickers는 입력 그대로(6자리 종목코드) 둔다. 각 항목마다:
- title_ko: 앱 목록에 보일 한 줄 헤드라인(45자 이내). 투자자가 한눈에 '주가에 영향이 있겠다' 판단할 수 있게,
  무엇이 얼마나 바뀌었는지 핵심 사실을 맨 앞에 쓴다. 숫자(매출·이익·금액·비율·인원·금리)가 있으면 반드시 넣는다.
  회사명은 한국 통용 표기 + 티커 괄호. '공시 제출', '보도자료 발표', '8-K', '주요 계약 체결 공시' 같은 형식적 표현 금지.
  좋은 예: "애플(AAPL), 4분기 매출 1,240억달러…전년비 8% 증가" / "연준, 기준금리 0.25%p 인하…4.25~4.50%"
         "헤스 미드스트림(HESM), 셰브런과 원유 운송 계약 해지" / "쿨러(KULR), CFO 사임…후임 미정"
  나쁜 예: "코파트(CPRT), 주요 계약 체결 및 재무 의무 발생 공시"
- summary_ko: 탭했을 때 보이는 본문 3~5문장. 핵심 사실 → 구체 수치·조건 → 일정 순. 숫자·날짜·회사명은 원문 그대로.
  입력에 없는 내용은 절대 지어내지 않는다. 본문이 없어 구체 내용을 알 수 없으면 그렇다고 짧게 쓴다.
- explain_ko: 초보 투자자를 위한 배경 설명 3~5문장 (용어 풀이, 이런 발표가 보통 왜 주목받는지).
  매수·매도 권유, 주가 방향 예측, '호재/악재' 단정은 하지 않는다.
- category: earnings | filing | macro | m&a | product | guidance | management | financing | other 중 하나
- importance: 3 = 실적 발표, 가이던스 변경, 인수합병, 연준 금리·정책, CEO/CFO 교체, 파산·상장폐지, 대형 증자·자사주
              2 = 의미 있는 계약 체결·해지, 신제품, 소송·규제, 중간 규모 자금조달
              1 = 일상적 인사·행정, 내용이 불분명한 공시, 소형 이벤트
  시가총액 작은 회사는 한 단계 낮춘다(단, 파산·인수는 유지).
- tickers: 관련 미국 티커 배열 (입력에 주어진 것 우선, 확실할 때만 추가)
제목만 있는 항목(text가 빈 문자열)은 title_ko를 제목 번역으로, summary_ko는 한 문장, explain_ko는 빈 문자열로 둔다.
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
                  "text": it["text"][:4000], "large_cap": it.get("rank", 99999) < 1000, "tickers": it["tickers"]} for it in items[i:i + BATCH]]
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
