# Gemini Flash 검색 보강 및 2026-12-13 Grok CLI 자동 비활성화 (2026-12-02)

- **기준 일시**: 2026-12-02 KST
- **전환 기준 시각**: `2026-12-13T00:00:00+09:00` (Asia/Seoul, KST)

> **[2026-12-16 POST-CUTOFF CLARIFICATION]** 전환 기준 시각은 이미 지났습니다. 이 문서의 future-tense 전환 문구는 historical implementation note로 읽고, 현재 새 Grok CLI automatic execution은 default blocked 상태를 전제로 합니다. 재활성화는 명시적 override와 별도 승인 없이는 하지 않습니다.

## 1. Gemini Flash 검색 보강 체계
- `GeminiFlashSearchAugmenter`: 질의 확장(`SearchQueryConstraints.preserves` 보존 + 결정적 `AdaptiveSearchQueryVariants` 폴백), 정규화 URL·제목 기반 중복 제거(`dedupedCount`), 교차 근거 검증 및 호스트 상충 감지(`crossCheckedCount`, `conflictDetected`), 변동성·최신성 판별(`freshnessChecked`), 실패 시 1회 유한 재탐색(`shouldReexplore`, `401/403/429` 비재시도).
- `GeminiGateway`는 공식 Gemini API의 `google_search` grounding을 사용한다. 검색 폴백 모델은 실행 설정 `gemini.gateway.search-rescue.allowed-models`에서 확인한다. 질의 확장은 기본값이 꺼진 `gemini.search.augmentation.expansion-enabled`와 검색 확장 목적별 플래그가 모두 켜져야 한다.
- `AnswerExecutionTrace`: 요청 모델(`requestedModel`), 실제 응답 모델(`observedModel`/`actualModel`), 공급자(`provider`), 폴백 사유(`fallbackReason`), 전환 상태(`transitionState`)를 8,192 B 예산 내에서 기록.

## 2. 2026-12-13 KST Grok CLI 자동 비활성화 및 보존
- **제외 대상**: Grok CLI 실행·자동 라우팅·폴백(`GrokCliSunsetPolicy`, `GrokCliSearchBridge`, `SearchFallbackChain`, `ChatSearchRescueRouter`, `grok_cli_policy.py`, `grok_provider_adapter.py`, `awx_grok_review_fallback.py`, `orchestra_route.py`, 호스트 `provider_fallback.py`).
- **유지 대상**: `GrokPromotionDiscovery` 브랜드 질의 규칙, 기존 Grok CLI 소스·인증(`~/.grok`)·어댑터 구조, 이미 실행 중인(in-flight) 작업 완료·결과 회수.
- **재활성화 설정 스위치** (소스 삭제 없이 설정으로 복구 가능):
  - Java/Spring: `grok.cli.sunset-override-enabled: true` (또는 `GROK_CLI_SUNSET_OVERRIDE_ENABLED=true`), 기준 시각 변경 `grok.cli.auto-disable-after-kst`.
  - Python/오케스트레이션: `configs/agent-roles.yaml`의 `grok_subagent_sunset_override: true`, `grok_subagent_auto_disable_after_kst`.

기준 시각부터 새 Grok CLI 자동 실행을 차단한다. 두 재활성화 스위치의 기본값은 `false`다. `true`는 해당 경로의 시각 조건을 해제하며 기존 활성화 설정과 실행 조건은 계속 적용된다. Python 정책은 시각 조건으로 차단할 때 `grok_cli_auto_disabled_20261213`을 반환하고 설정된 대체 순서를 제공한다.
