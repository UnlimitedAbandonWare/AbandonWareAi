# Vercel AI Gateway Limits & Credit Routing Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://vercel.com/docs/ai/ai-gateway
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 라우팅
- **역할:** 통합 모델 프록시, 캐싱, 레이트 리밋 완충 및 멀티 프로바이더 폴백 게이트웨이
- **크레딧 보호 규정:** `docs/agents-rules/DEMO1-VERCEL-AI-GATEWAY-CREDIT.md` 준수
- **한도:** 계정 티어 및 프로바이더별 한도 상속, 자동 재시도 및 로드 밸런싱

## 2. demo-1 연동
- **환경변수:** `VERCEL_AI_GATEWAY_TOKEN`, `VERCEL_AI_GATEWAY_URL`
- **모니터링:** 401/403/429 발생 시 즉시 로컬 에이전트 채널에 알림 및 회로 차단기(Circuit Breaker) 동작.

## 3. Parallel Fast 웹 검색과 /chat 적용 조건

- Vercel은 2027-01-31까지 AI Gateway의 Parallel `fast` 검색 도구 호출료를 $0으로 안내합니다. 이 검색에는 Parallel의 데이터 미보관 정책이 적용됩니다. 무료 검색은 공유 용량을 사용하므로 속도 제한을 받을 수 있습니다. 모델의 입력·출력 토큰은 모델 요율을 따릅니다. [검색 도구 명세](https://vercel.com/docs/ai-gateway/models-and-providers/web-search#free-parallel-searches-in-fast-mode) · [Gateway 모델 과금](https://vercel.com/docs/ai-gateway/pricing)
- Gateway의 Chat Completions는 `vercel:parallel_search`를 서버에서 실행하고 최종 응답을 반환합니다. 이 응답에는 원본 검색 결과 배열이 없으며, 무료 검색은 `gatewayToolCalls`의 과금 호출 수에 포함되지 않습니다. AI SDK의 `gateway.tools.parallelSearch()`는 모델을 동반해 실행하며, 도구 결과의 `results[]`에서 URL과 `excerpts[]`를 읽을 수 있습니다. [Chat Completions와 Parallel 결과 스키마](https://vercel.com/docs/ai-gateway/models-and-providers/web-search#using-ai-gateway-search-tools-with-chat-completions)
- 2026-11-22 공개 질의로 AI SDK 7.0.179를 점검했습니다. `providerOptions.gateway.zeroDataRetention=true`를 적용한 `reflection/beam-free`와 `recursive/flint-v1.0`는 각각 HTTP 400 `no_zdr_providers_available`을 반환했습니다. 검색 결과와 성공 지연시간은 측정되지 않았습니다. 공개 카탈로그의 입력·출력 $0 도구 지원 언어 모델 6개 중 5개는 ZDR 제공자가 없었고, 나머지 표준 Beam의 무료 요율은 Reflection 공급자에 한정되었습니다. [모델 ZDR 라우팅](https://vercel.com/changelog/zero-data-retention-no-prompt-training-on-ai-gateway)
- 제품 연동 재개 기준은 현재 계정에서 모델과 검색 모두 $0 및 ZDR 조건을 충족하고, 공개 테스트 질의에서 AI SDK 도구 결과의 URL과 발췌가 수집되는 것입니다. 이후 `/chat`의 기존 검색 예산과 인용 경로를 사용해 결과와 실패 시 폴백을 확인합니다.
