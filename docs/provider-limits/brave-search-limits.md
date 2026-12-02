# Brave Search API Limits & Performance Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://brave.com/search/api/
  - https://api-dashboard.search.brave.com/documentation/guides/rate-limiting
  - https://api-dashboard.search.brave.com/documentation/pricing
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 성능 특성
- **독립 인덱스:** 구글/빙에 의존하지 않는 독자적인 고속 웹 크롤러 및 인덱스
- **평균 지연시간:** ~650ms ~ 700ms (초고속 실시간 웹 검색; 공식 미공표 — 내부 측정 추정치)
- **요금 체계 (2026-02 플랜 개편 기준):**
  - 모든 플랜에 매월 $5.00 무료 크레딧 자동 적용 (~1,000건 검색 무료; 선불 $0 설정 시 카드 확인 필요)
  - Search 플랜: 1,000건당 $5.00 ($0.005/req) — Web/LLM Context/Images/News/Videos 통합
  - Answers 플랜: 1,000건당 $4.00 + 1M 입출력 토큰당 $5.00 (근거 답변 생성)

## 2. 한도 (Rate Limits)
- 적용 방식: 플랜별 **1초 슬라이딩 윈도우** + 월간 쿼터 병행; 초과 시 HTTP 429. `X-RateLimit-Limit/Policy/Remaining/Reset` 헤더로 실시간 추적 (성공 요청만 과금).
| 플랜 | 슬라이딩 윈도우 한도 | 과금 / 월간 허용량 |
|---|---|---|
| Search (prepaid) | 최대 50 QPS (초당 50회) | $5 / 1,000 req — 월 $5 무료 크레딧 포함 |
| Answers | 2 QPS (초당 2회) | $4 / 1,000 req + $5 / 1M tokens |

## 3. demo-1 연동
- **환경변수:** `BRAVE_SEARCH_API_KEY` (SSOT: `docs/kb/BRAVE_SEARCH_API_ENV.md`)
- **실시간 웹서치 라우팅:** RAG 파이프라인 및 에이전트 브릿지 1순위 실시간 검색 엔진.
