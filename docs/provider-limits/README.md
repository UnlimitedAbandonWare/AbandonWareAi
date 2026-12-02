# Provider Limits & Performance Catalog (SSOT)

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://console.groq.com/docs/rate-limits
  - https://ai.google.dev/pricing
  - https://developers.openai.com/docs/rate-limits
  - https://brave.com/search/api/
  - https://docs.tavily.com
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 개요 (Overview)
본 디렉터리는 demo-1 애플리케이션 및 에이전트 오케스트레이션에서 사용하는 주요 외부 AI/검색/인프라 API의 정량적 한도(Rate Limits, Quotas), 실시간 벤치마크 지연시간/처리량(Latency/Throughput), 비용 구조, 그리고 성능 우선순위 순위를 유지 관리하는 정본(SSOT) 문서 집합입니다.

## 90-day expiry auto-refresh protocol
- 검증 도구: `python -B scripts/verify_provider_limits_freshness.py --check`
- 검증 기준: `capturedAt` 또는 `reviewedAt` 기준 90일 TTL 경과 시 갱신 필요 보고.
- 자동 갱신 절차: 공식 `sourceUrls`를 웹서치하여 가격·쿼터 변동 사항을 확인하고 문서 본문 및 메타데이터를 갱신합니다.

## 등록된 프로바이더 목록
1. [Groq Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/groq-limits.md) (`groq-limits.md`): 초저지연 LPU 추론 한도 및 성능
2. [Groq Free Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/groq-free-limits.md) (`groq-free-limits.md`): 무료 티어 및 Spend Guard 경계
3. [Gemini Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/gemini-limits.md) (`gemini-limits.md`): Gemini 2.0/2.5/3.x Flash & Pro 한도
4. [OpenAI API Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/openai-api-limits.md) (`openai-api-limits.md`): GPT-5.6/6.1 및 임베딩 쿼터
5. [Brave Search Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/brave-search-limits.md) (`brave-search-limits.md`): 고속 독립 웹 서치 API 한도
6. [Tavily Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/tavily-limits.md) (`tavily-limits.md`): LLM 에이전트 전용 심층 검색 한도
7. [Naver Search Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/naver-search-limits.md) (`naver-search-limits.md`): 국내 로컬 검색 쿼터
8. [Vercel AI Gateway Limits](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/vercel-ai-gateway-limits.md) (`vercel-ai-gateway-limits.md`): AI Gateway 라우팅
9. [OpenRouter Desktop Routing](file:///C:/AbandonWare/demo-1/demo-1/src/docs/provider-limits/openrouter-desktop-routing.md) (`openrouter-desktop-routing.md`): 데스크톱 통합 라우팅
