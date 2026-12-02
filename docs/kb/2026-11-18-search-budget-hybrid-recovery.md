# 검색 예산 방어 및 폴백 복구 자동화 지침서

- 작성: 2026-11-18 · 레인: devin · 태스크: `PASTE_DEVIN_7x-d5-search-budget-hybrid_20261118-1033` → `-1034` 런에서 서버 체인 검증·§7 추가
- 기계판 규격: `data/agent-handoff/search-recovery-rules.json` (`awx.search-recovery-rules.v1`) — 본 문서와 충돌 시 코드가 정본, 그다음 JSON 규격.
- 대상 코드: `scripts/devin_search_plugin.py`, `scripts/gemini_search_worker.py`, `main/java/com/example/lms/agent/search/SearchFallbackChain.java`, `main/java/com/example/lms/search/provider/HybridWebSearchProvider.java`, `main/java/ai/abandonware/nova/orch/web/brave/BraveRateLimitState.java`

## 1. 폴백 계층 — 개념 4계층 vs 실제 구현

목표 계층은 `Brave Search API → Exa → Gemini Grounding → Ollama`이나, 현재 코드가 구현한 계층은 다음과 같다. 규격서는 개념 계층을 구현 계층에 정규화한다.

| 순서 | 개념 계층 | 구현 | 키 환경변수 | 타임아웃 | 근거 |
|---|---|---|---|---|---|
| 1 | Brave Search API | 플러그인에선 **planned** — 1차 유료 웹검색은 Exa 담당. **서버 체인에선 실구현**(§7) | `BRAVE_API_KEY_FREE`→`BRAVE_API_KEY` | — | 규격 `tiers[0]`, `serverChain` |
| 2 | Exa | `exa_api` (POST `https://api.exa.ai/search`) | `EXA_API_KEY` | 20s | `devin_search_plugin.py:52-53,173-243` |
| 3 | Gemini Grounding | `gemini_google_search` (서브프로세스 `gemini_search_worker.py`) | `GEMINI_API_KEY` | 45s | `devin_search_plugin.py:48,54,245-304` |
| 4 | Ollama/로컬 | `local_only`(W4_LOCAL)·`offline_fallback` 종단 | — | — | `devin_search_plugin.py:362-371,455-463` |

플레이트 라우팅(UAW §1730): `W1_AUTH`(공식 힌트) > `W2_FRESH`(Exa 365일 창 + changelog 힌트) > `W3_TECH`(Exa `category=github`, Gemini `site:github.com OR site:stackoverflow.com`) > `W4_LOCAL`(아웃바운드 0). `AUTO`는 `devin_agy.classify_plate`로 해석.

## 2. 오류 분류표 (단일 진실)

| 분류 | HTTP | 플러그인 클래스 | 워커 verdict | 조치 | 즉시 재시도 |
|---|---|---|---|---|---|
| 인증 실패 | 401/403 | `auth` | `AUTH_FAIL` | fail-soft, 런 동안 provider disabled | 0 |
| 할당량 | 429 | `rate_limited` | `RATE_LIMITED`, `BRIEF_CAP_EXCEEDED` | 쿨다운 후 1회 | 0 |
| 타임아웃/네트워크 | — | `timeout`, `network` | `NET_FAIL` | 전송 계층 1회 재시도 → 다음 계층 | 1(전송) |
| 서버 오류 | 5xx | `http_5xx` | `HTTP_ERROR` | 1회 재시도 → 다음 계층 | 1 |
| 키 없음 | — | `missing_key` | `KEY_MISSING` | 계층 스킵, `disabledReason` 표면화 | 0 |
| 스크립트 없음 | — | `script_missing` | — | 계층 스킵 | 0 |
| 제로 결과 | 200 | `empty` | `NO_GROUNDING`, `EMPTY_RESPONSE` | 쿼리 확장 체인(§3) | 0 |
| 절단/차단 | 200 | — | `FINISH_TRUNCATED`, `BLOCKED_SAFETY`, `MODEL_*` | fail-soft, 캐시 금지 | 0 |

근거: `_classify_http_error`(`devin_search_plugin.py:163-170`), 워커 재시도 루프(`gemini_search_worker.py:491-513`, 401/403/429 break = 재시도 0, 5xx·전송 1회).

## 3. 규칙 요약 (search-recovery-rules.json R1~R7)

- **R1 인증 fail-soft**: 401/403/AUTH_FAIL은 재시도 0. `providerErrors.<provider>=auth`와 `disabledReason`을 결과 JSON에 남기고 다음 계층으로. 키 재확인·시크릿 열람·재시도 금지.
- **R2 429 쿨다운**: 즉시 재시도 0. per-provider 쿨다운 `base 300s × 2^n (max 1800s, jitter 0–30s)`, `Retry-After` 헤더가 있으면 그 값 우선. 쿨다운 후 1회만 재시도; 재실패 시 런 동안 disabled. 전 계층이 쿨다운이면 `offline_fallback` + PARTIAL 보고.
- **R3 타임아웃/네트워크**: 전송 계층 1회 재시도(워커 `range(2)`와 동일). 플러그인 계층은 재시도 대신 다음 계층으로 즉시 진행.
- **R4 제로 결과 자가 복구**: 최대 3라운드 확장 — ① 캐시 확인(성공 verdict만 캐시됨) ② 같은 쿼리 다음 계층 failover ③ 플레이트 인지 확장(W3_TECH site 필터 해제 / W2_FRESH 365일 창 해제 / W1_AUTH 힌트 유지·쿼리 축약) ④ 쿼리 광역화(고유명사·버전 핀 제거, 핵심어 3~5개, Gemini depth L1→L2→L3) ⑤ 종단: `empty`/`offline_fallback` 반환. **가짜 결과·가짜 출처 생성 절대 금지.**
- **R5 예산 방어**: 디스패치 읽기전용 런은 실호출 0. 워커 상한 `--brief-cap` 기본 10, 월 `FREE_WARN_AT=4000` 경고·`FREE_QUOTA_AT=5000` 초과 경고(차단 아님, `quotaWarn` 카드 필드). 캐시 우선 — 24h TTL, 성공 verdict만, `--no-cache`로 우회.
- **R6 시크릿 위생**: 환경변수 이름만 참조. 워커 `scrub()`이 키 값·`AIza…` 패턴을 마스킹. 로그·카드·커밋 어디에도 값 금지.
- **R7 검증**: `status`/`--dry-run`은 아웃바운드 0 — 실호출 없이 경로 계획·provider 상태 확인 가능. 증적은 `data/agent-handoff/devin-search/<ts>_<q>/result.json`.

## 4. 제로 결과 복구 플로우 (운용 순서)

```
query → cache_read → miss
  → tier1 provider 호출 → (성공|실패분류)
      실패: auth→disabled / 429→cooldown 기록→다음 계층 / timeout·5xx→전송1회→다음 계층
      empty/NO_GROUNDING → R4 확장 라운드(최대 3)
  → 전 계층 소진 → offline_fallback {providerErrors: {...}} 반환
  → 결과는 항상 JSON; DONE 주장 불가 시 PARTIAL
```

## 5. 운용 명령 (아웃바운드 0 확인 수단)

```powershell
python -B scripts/devin_search_plugin.py status --json
python -B scripts/devin_search_plugin.py search "<q>" --plate W3_TECH --dry-run --json
python -B scripts/devin_search_plugin.py code-search "<q>" --dry-run --json
```

실제 recover 경로는 모의 주입(테스트에서 `_http_json`/HTTP 계층 패치)으로만 검증한다 — 라이브 키로 429/401을 유발해 검증하는 것은 예산 규칙 위반.

## 6. 한계 · 미구현

- Brave API·Ollama 종단 계층은 **플러그인 규격상** `planned`(서버 체인의 Brave는 실구현, §7 참조).
- 쿨다운 타이머 자체는 플러그인에 미구현(재시도 0 + 즉시 다음 계층). R2의 쿨도운 수치는 도입 권고 기본값이며, 서버측 실제 쿨다운은 `BraveRateLimitState`의 `X-RateLimit-Reset` 헤더/월 경계 래치가 담당한다.
- 본 문서는 코드 분석 기반 규격 수립이며, 라이브 429/empty 주입 검증은 수행하지 않았다(NOT_RUN).

## 7. 서버 라이브 체인 (18180 `/chat`, main/java)

'개념 4계층'의 Brave·Ollama 자리에 대응하는 **실제 운영 구현**. 플러그인 규격과 병행해 읽는다.

- **체인 순서**: `SearchFallbackChain.search` — `gemini-grounded` → `brave` → `hybrid-naver` → `cli` (SearchFallbackChain.java:54-86). 요청 예산 상한 45초(56-58).
- **Fail-soft**: auth·quota·rate_limited·provider_not_configured 계열은 `retryBlocked=true`로 즉시 차단(206-210). Brave 스킵 사유는 호출 전 판정 — `brave_disabled/quota_exhausted/cooldown/lane_blocked/request_budget`(213-221).
- **오류 분류**: `braveOutcome` — 401/403·DISABLED→`AUTH_OR_CONFIG`, 408/504·timeout→`TIMEOUT_OR_BUDGET`, OK+0건→`TRUE_ZERO`, HTTP_429/RATE_LIMIT_LOCAL→`RATE_LIMIT`, COOLDOWN→`BREAKER_OR_COOLDOWN`(HybridWebSearchProvider.java:473-488).
- **쿨다운 상태**: `BraveRateLimitState` — free/base 레인 분리, `cooldownUntil`+`quotaExhaustedUntil` 단조 래치(bumpMax), `X-RateLimit-Reset` 초/월 창 파싱(delta·epoch 휴리스틱), 헤더 없으면 다음 UTC 월 경계(BraveRateLimitState.java:34-141).
- **제로 결과 자가 복구**: `searchBoundedFallback` — `TRUE_ZERO`면 공백 정규화 → `geminiGateway.expandSearchQueryOnce` 1회(경계된 대기) → `preservesResearchQuery` 가드(SearchQueryConstraints + 원본 전 토큰 보존) → 두 번째 Brave 패스. providerCycles ≤ 2. 종단 사유: `initial-hit`/`research-hit`/`research-empty`/`gemini-expansion-*`/`query-constraints-changed`(381-454).
- **듀얼키**: `BRAVE_API_KEY_FREE` → `BRAVE_API_KEY` 동일 호스트 승격, `BRAVE_SUBSCRIPTION_TOKEN` 폐기 환경변수(읽기·별칭 금지) — `docs/agents-rules/DEMO1-BRAVE-DUAL-KEY.md`.
- **증적**: 모든 단계는 `stages[]`(stage·reasonCode·latencyMs·attempted)로 기록되고 예외 메시지는 trace에 들어가지 않는다.
