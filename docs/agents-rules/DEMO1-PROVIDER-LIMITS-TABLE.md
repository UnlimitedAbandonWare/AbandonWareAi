# DEMO1-PROVIDER-LIMITS-TABLE — 실사용 provider 한도·가격표

대상 태그: [Codex] [GrokBot] [GrokCLI] [Devin] [Antigravity] · 확인일: 2026-10-13 (Asia/Seoul) · 주요 출처: https://console.groq.com/docs/models , https://vercel.com/ai-gateway/models/embed-v5.0-pro , https://ai.google.dev/gemini-api/docs/rate-limits , https://ai.google.dev/gemini-api/docs/pricing , https://developers.openai.com/api/docs/guides/rate-limits

범위: `DEMO1-ACTUAL-API-INVENTORY.md`의 live/후보 provider 및 별도 표시한 역사 기록. 값은 공식 문서 확인분 — 없으면 `확인 필요`. 에이전트 비용 순서(`devin_subscription`→`external_paid_api`→`codex_credits`→`free_tier`→`local_ollama`)와 분류 재시도 상한은 `configs/agent-api-spend-guard.yaml`이 SSOT.

## 1. 공식 확인값

| provider | model | 한도 | 가격 | 출처(확인 2026-10-13) |
|---|---|---|---|---|
| Groq [RETIRED/HISTORICAL] | `openai/gpt-oss-120b` | Developer tier: **250K TPM / 1K RPM**; context 131,072; max output 65,536 | $0.15 / $0.60 per 1M (input/output) | https://console.groq.com/docs/models |
| Groq [RETIRED/HISTORICAL] | `openai/gpt-oss-20b` | Developer tier: **250K TPM / 1K RPM**; context 131,072; max output 32,768(확인 필요 — 표 상세) | $0.075 / $0.30 per 1M (input/output) | https://console.groq.com/docs/models |
| Vercel AI Gateway | `cohere/embed-v5.0-pro` | context 128K tokens; 출력 차원 256–2048 | **$0.12 / 1M input tokens** | https://vercel.com/ai-gateway/models/embed-v5.0-pro |
| Google Gemini | (tier 공통) | RPM·TPM·RPD 세 축, **프로젝트 단위**; RPD는 태평양 자정 리셋; spend-based limit은 10분 롤링 윈도우로 Free N/A / Tier1 $10 / Tier2 $50 / Tier3 $200 초과 시 `429 RESOURCE_EXHAUSTED` | 모델별 단가는 pricing 페이지 기준 | https://ai.google.dev/gemini-api/docs/rate-limits , https://ai.google.dev/gemini-api/docs/pricing |
| OpenAI | (org/tier 공통) | 조직·프로젝트별 사용 한도 + `Retry-After` 헤더 제공; 429 유형: rate limit, `slow_down`, `credit_balance_exhausted`, `organization_spend_limit_exceeded`, `project_spend_limit_exceeded`, `organization_usage_limit_exceeded` | 모델별 단가는 pricing 페이지 기준 | https://developers.openai.com/api/docs/guides/error-codes , https://developers.openai.com/api/docs/guides/rate-limits |
| Ollama | 로컬 모델 전체 | 로컬 프로세스 — 벤더 공표 한도 없음 | $0 | 로컬 프로필(`application-local.yml:97-126`, `application-local-llm.yml:34-96`) |

## 2. 확인 필요(공식 페이지 미확인 또는 값 범위 미확정)

Groq 행은 2026-10-13 기록이며 현재 등록·검증·라우팅 대상에서 제외한다 (`AGENTS.md`, Prompt, Search, And Provider Hygiene).

| provider | model | 확인 필요 항목 |
|---|---|---|
| Groq [RETIRED/HISTORICAL] | `openai/gpt-oss-20b` max output·일일 한도 | 표 상세값 확인 필요 — https://console.groq.com/docs/models |
| OpenAI | `gpt-5.6-sol/terra/luna`, `gpt-5.5`, `gpt-5.4-mini` RPM/TPM·단가 | tier별 수치 확인 필요 — https://developers.openai.com/api/docs/guides/rate-limits , https://developers.openai.com/api/docs/pricing |
| OpenAI | `text-embedding-3-small` TPM·단가 | 확인 필요 — https://developers.openai.com/api/docs/pricing |
| Google Gemini | `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-3.8-flash`, `gemini-3.5-flash-lite` tier별 RPM/TPM/RPD·단가 | 모델별 표 확인 필요 — https://ai.google.dev/gemini-api/docs/rate-limits , https://ai.google.dev/gemini-api/docs/pricing |
| Vercel AI Gateway | `typesafe-ai/jev` `/v1/evaluate` 요금·한도 | 확인 필요 — https://vercel.com/ai-gateway/models (모델 페이지에서 jev 단가 미확인) |
| Vercel AI Gateway | 게이트웨이 공통 spend limit·월 한도 | 확인 필요 — https://vercel.com/docs/ai-gateway |
| Cohere | Rerank(`/v2/rerank`) 한도·단가 | 확인 필요(기본 OFF — https://docs.cohere.com/ 미열람) |

## 3. 리포 내부 가드(외부 한도 아님)

- `configs/agent-api-spend-guard.yaml`: `connectivity_max_tokens: 512`, `max_classified_retries: 1`, `max_probe_attempts: 3`, `max_calls_per_day: 0`(일일 호출 상한 미설정), `max_spend_usd_per_day: 0`(일일 비용 상한 미설정) — 2026-10-13 확인.
- `main/resources/application-meta-display.yml`: `maxOutputTokens` 8~256(모델별), `tokenCostPerMillion` 필드는 추정값(공식 단가 아님) — 실비용 판정은 §1 공식 표 우선.
