# DEMO1-API-ERROR-RETRY-TAXONOMY — 실사용 provider 에러·재시도 분류표

대상 태그: [Codex] [GrokBot] [GrokCLI] [Devin] [Antigravity] · 확인일: 2026-10-13 (Asia/Seoul) · 주요 출처: https://developers.openai.com/api/docs/guides/error-codes , https://ai.google.dev/gemini-api/docs/troubleshooting , https://ai.google.dev/gemini-api/docs/rate-limits , https://console.groq.com/docs/models , https://vercel.com/docs/ai-gateway/observability/errors , https://developers.openai.com/api/docs/deprecations

범위: `DEMO1-ACTUAL-API-INVENTORY.md`의 live/후보 provider만(OpenAI Responses, Gemini OpenAI-호환, Groq, Vercel AI Gateway, Cohere Rerank, Ollama). `확인 필요` = 공식 문서 미확인.

## 0. 리포 공통 분류(SSOT)

- Vercel/Jev + `VERCEL_API_KEY` 경로 SSOT(`docs/agents-rules/DEMO1-VERCEL-AI-GATEWAY-CREDIT.md:9`, `docs/API_ROUTING_SPEC.md:237`): `401`→`auth_invalid`, `403`+`plan`/`Pro`/`ZDR` 본문→`plan_gate`, 그 외 `403`→`permission_denied`, `402`→`billing-blocked`, `429`→`rate_limited`, `5xx`→`upstream_error`. `401/403`을 `auth-blocked`로 합쳐 판정 금지.
- `docs/API_ROUTING_SPEC.md` "External API failure classification" 규칙: `401`→`KEY_INVALID_OR_EXPIRED`; `403`은 본문에서 `upgrade`/`plan`/`credit`/`ZDR` 패턴이면 `PLAN_GATE`, 아니면 `FORBIDDEN_REGION_OR_IP`.
- **이 리포 자체 서버의 `401/403`은 auth-blocked이지 provider DOWN이 아님** — DOWN 판정 전 정적+라이브 증거 필요(검증 규칙).

## 1. OpenAI — `api.openai.com/v1` Responses (메인 채팅 클라우드, live)

공식 표 https://developers.openai.com/api/docs/guides/error-codes :

| code | 분류 | 재시도 |
|---|---|---|
| 400 `service_tier` 미허용 | 요청/설정 오류 | 재시도 무의미 — `service_tier` 또는 프로젝트 허용 tier 수정 |
| 401 Invalid Authentication / Incorrect API key / 조직 미가입 / IP allowlist 불일치 | `KEY_INVALID_OR_EXPIRED`(auth_invalid) | 재시도 금지 — 키·조직·IP allowlist 수정 |
| 403 Country/region 미지원 | `FORBIDDEN_REGION_OR_IP` | 재시도 금지 |
| 429 rate limit reached / `slow_down` | `rate_limited` | `Retry-After` 헤더 따라 백오프 후 재시도 |
| 429 `credit_balance_exhausted` / `organization_spend_limit_exceeded` / `project_spend_limit_exceeded` / `organization_usage_limit_exceeded` | billing/quota | **재시도로 복구 안 됨** — 크레딧·한도 조정 후만 |
| 500 server error | `upstream_error` | 짧은 대기 후 재시도 |
| 503 `server_is_overloaded` | `upstream_error` | `Retry-After` 따라 재시도 |
| 404 model not found(종료된 모델 요청 시) | `stale-model` — shutdown일 경과 여부 대조(https://developers.openai.com/api/docs/deprecations) | 재시도 무의미 — 모델 교체 |

## 2. Google Gemini — `generativelanguage.googleapis.com/v1beta/openai` (live)

공식 https://ai.google.dev/gemini-api/docs/troubleshooting , https://ai.google.dev/gemini-api/docs/rate-limits :

| code | 분류 | 재시도 |
|---|---|---|
| 400/403 | 요청·권한 오류(잘못된 키·파라미터) | **재시도 금지**(공식 명시) |
| 402 | Prepay 크레딧 소진 | 재시도 금지 — 결제 선충전 |
| 408 / 429 `RESOURCE_EXHAUSTED` | `rate_limited`(RPM·TPM·RPD, 프로젝트 단위; spend-based limit은 tier당 10분 윈도우) | 지수 백오프(예: 1s→2s→4s→8s)+jitter |
| 5xx / 503 `UNAVAILABLE` | `upstream_error` | 지수 백오프+jitter, 최대 재시도 상한 설정 |
| 404/"no longer available"(종료·미지원 모델 문자열) | `stale-model` — DEMO1-MODEL-DEPRECATION-CALENDAR 대조 | 재시도 무의미 — 모델 교체. 접근 제한된 2.5 계열은 신규 프로젝트에서 실패 가능(2026-09-18~) |
| 3.x deprecated alias(3.5-flash→3.6, 3.7-flash→3.8) | 에러 아님 — 공급자 측 자동 라우팅 | https://ai.google.dev/gemini-api/docs/changelog |

## 3. Groq — `api.groq.com/openai/v1` (live, 가드된 fallback)

| code | 분류 | 재시도 |
|---|---|---|
| 429 | `rate_limited` — gpt-oss-120b/20b 기준 TPM 250K·RPM 1K 한도(https://console.groq.com/docs/models) | 백오프 후 재시도 |
| 401/403 | auth_invalid / permission_denied | 확인 필요(Groq 공식 에러 표 미확인 — https://console.groq.com/docs/error-codes 404) |
| 402/5xx | billing / upstream | 확인 필요(동일 페이지 미확인) |
| 404 model | `stale-model` 가능성 — Groq 모델 표 대조 | 확인 필요 |

## 4. Vercel AI Gateway — Jev `ai-gateway.vercel.sh/v1/evaluate`, Embed 후보 `/v1/embeddings`

| code | 분류 | 재시도 |
|---|---|---|
| 401 | `auth_invalid` | 재시도 금지 |
| 402 | `billing-blocked` — 잔액 소진은 크레딧 충전 전 복구 불가 | 재시도 금지 |
| 403 (+`plan`/`Pro`/`ZDR`) | `plan_gate` — ZDR 옵트인 조직은 공급자별 ZDR 정책 적용(https://vercel.com/docs/ai-gateway/observability/errors 의 `zero_retention` 계열) | 재시도 금지 — 플랜/설정 변경 |
| 그 외 403 | `permission_denied` | 재시도 금지 |
| 429 | `rate_limited` | 백오프 후 재시도 |
| 5xx | `upstream_error` | 백오프 후 재시도 |

## 5. Cohere Rerank — `api.cohere.com/v2/rerank` (기본 OFF; `rerank.api.enabled=true` 시만)

| code | 분류 | 재시도 |
|---|---|---|
| 401/402/403/429/5xx | 확인 필요(Cohere 공식 에러 표 미열람 — `rerank.api.key`/`AI_GATEWAY_API_KEY` 경로 별도 존재) | 확인 필요 — 확정 전까지 401/403 계열 재시도 금지, 429/5xx는 `max_classified_retries` 가드 내 백오프 |

## 6. Ollama 로컬 — `127.0.0.1:11434/11435` `/v1`, `/api/embed` (live fallback)

| 현상 | 분류 | 재시도 |
|---|---|---|
| connection refused/timeout | 로컬 프로세스 down | provider 실패가 아니라 서비스 상태 — 재기동 절차 확인 |
| HTTP 404 | 확인 필요(모델 미설치 추정) | 확인 필요 — `ollama list`로 모델 존재 확인 |
| HTTP 4xx/5xx | 확인 필요 | 확인 필요 — OpenAI-호환 경유 시 `api-key: ollama` 더미 값이 기본 |
