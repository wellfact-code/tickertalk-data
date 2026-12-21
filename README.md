# 티커톡 데이터 파이프라인 (tickertalk-data)

해외 증시 속보를 10분마다 모아 Gemini로 한국어 번역·요약하고, 정적 JSON으로 배포한 뒤 FCM으로 알림을 보냅니다. 서버·DB 없음, 운영비 0원이 목표입니다.

```
GitHub Actions(10분 크론)
  → 수집: SEC 8-K · 연준 · GlobeNewswire · PR Newswire · CNBC(제목만)
  → 신규만 골라 Gemini 배치 요약 (12건을 한 번에 → 무료 한도 절약)
  → gh-pages 브랜치에 JSON 덮어쓰기 → GitHub Pages로 서빙
  → FCM 토픽 푸시 (t_<티커>, market_high)
Flutter 앱: JSON만 읽음, 포트폴리오는 기기 안에 저장
```

## 처음 설정 (한 번만)

1. GitHub에 **공개(public)** 저장소 `tickertalk-data`를 만들고 이 폴더를 올립니다. 공개 저장소는 Actions 사용 시간이 무료·무제한이고, 비공개는 월 2,000분이라 10분 크론이면 초과합니다. 비밀값은 코드에 없고 Secrets에만 들어갑니다.
2. Settings → Secrets and variables → Actions 에 추가:
   - `GEMINI_API_KEY`: Google AI Studio에서 발급
   - `SEC_USER_AGENT`: `TickerTalk 연락용이메일` 형식 (SEC 규칙상 필수)
   - `FCM_SERVICE_ACCOUNT_JSON`: Firebase 프로젝트 → 서비스 계정 → 새 비공개 키(JSON 전체). 없으면 푸시만 생략됩니다.
3. Actions 탭에서 `collect` 워크플로를 수동 실행(Run workflow) → `gh-pages` 브랜치가 생깁니다.
4. Settings → Pages → Source: `gh-pages` 브랜치 `/ (root)`.
5. 확인: `https://<계정>.github.io/tickertalk-data/v1/latest.json`

## JSON 구조 (schema 1)

| 경로 | 내용 |
|---|---|
| `v1/latest.json` | 최신 300건 (홈 피드) |
| `v1/tickers/<티커>.json` | 종목별 최신 50건 (내 종목 탭) |
| `v1/days/<YYYY-MM-DD>.json` | 날짜별 보관함 (무료 7일 / Pro 전체) |
| `v1/meta.json` | 생성 시각, 기사가 있는 티커 목록 |

기사 한 건:
```json
{"id":"…","source":"SEC EDGAR 8-K","kind":"filing","trust":3,"url":"…",
 "published_at":"2026-12-21T06:40:00Z","collected_at":"…",
 "title_en":"…","title_ko":"…","summary_ko":"…","explain_ko":"…(Pro 심층 설명)",
 "category":"earnings","importance":3,"tickers":["AAPL"]}
```
무료 15~30분 지연, 심층 설명 잠금 같은 Pro 구분은 앱에서 `published_at`/`explain_ko`로 처리합니다. JSON은 공개 URL이라 기술적으로 우회는 가능하지만, 수익 모델상 감수할 수준으로 봅니다.

## 알아둘 한계

- **속도**: 깃허브 크론은 혼잡하면 몇 분씩 늦고, GitHub Pages는 약 10분 캐시가 걸립니다. 푸시는 Actions에서 바로 나가므로 푸시가 가장 빠릅니다. 더 빨라야 하면 Cloudflare R2(무료 한도 안)로 옮길 수 있습니다.
- **Gemini 무료 등급**: 하루 요청 수가 작고 자주 바뀝니다. 한 번에 최대 48건, 12건씩 묶어 실행당 최대 4번 호출합니다(`MAX_NEW_PER_RUN`, `GEMINI_BATCH`). 무료 등급 입력은 Google 제품 개선에 쓰일 수 있습니다(공개 기사라 문제 적음).
- **저작권**: 언론 기사(CNBC)는 제목만 번역하고 원문 링크로 보냅니다. 공시·보도자료·연준 발표는 설명문까지 요약에 씁니다.
- **투자자문 회피**: 프롬프트에서 매수·매도 권유, 호재·악재 단정을 금지했습니다.

## 로컬 확인

```
pip install -r requirements.txt
python -m unittest tests.test_run      # 네트워크·키 없이 흐름 검증
GEMINI_API_KEY=… SEC_USER_AGENT="TickerTalk me@example.com" python -m pipeline.run
```
