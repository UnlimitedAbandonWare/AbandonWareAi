# Tavily Search API Limits & Agent Integration Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://docs.tavily.com/documentation/api-credits
  - https://docs.tavily.com/documentation/rate-limits
  - https://tavily.com/pricing
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 성능 특성
- **설계 목적:** LLM 및 자율 AI 에이전트(Devin, Codex)를 위한 통합 컨텍스트 검색 & 추출
- **평균 지연시간:** ~950ms ~ 1,000ms (내부 파싱 및 LLM 요약 포함; 공식 미공표 — 내부 측정 추정치)
- **요금 체계:**
  - 무료 티어: 월 1,000 크레딧 (신용카드 등록 불필요)
  - 종량제: 크레딧당 $0.008 (기본 검색 1 크레딧, 심층 검색 2 크레딧)

## 2. 한도 (Rate Limits)
| 플랜 | 분당 요청 수 (RPM) | 월간 크레딧 |
|---|---|---|
| Researcher (무료) | 100 RPM | 1,000 credits |
| PAYGO / Project / Bootstrap / Startup | 1,000 RPM | 종량제 / 4,000 ~ 38,000 |
| Growth / Scale | 1,500 RPM | 100,000+ |
| Enterprise | Custom | Custom |
| 엔드포인트별 하한 (전 플랜 공통) | `/crawl` 100 · `/map` 100 · `/research` 20 RPM | — |

## 3. demo-1 연동 규칙
- **환경변수:** `TAVILY_API_KEY`
- **주요 용도:** 심층 웹 리서치(WB_BRAVE/WB_DEEP) 및 다중 출처 본문 교차검증 파이프라인.
