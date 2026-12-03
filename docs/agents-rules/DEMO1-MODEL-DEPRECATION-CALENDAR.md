# DEMO1-MODEL-DEPRECATION-CALENDAR — 사용 중 모델 폐기·종료 일정표

대상 태그: [Codex] [GrokBot] [GrokCLI] [Devin] [Antigravity] · 확인일: 2026-10-13 (Asia/Seoul) · 주요 출처: https://developers.openai.com/api/docs/deprecations , https://docs.anthropic.com/en/docs/resources/model-deprecations , https://ai.google.dev/gemini-api/docs/deprecations , https://ai.google.dev/gemini-api/docs/changelog , https://console.groq.com/docs/models , https://vercel.com/ai-gateway/models/embed-v5.0-pro , https://blog.modelcontextprotocol.io/posts/2026-07-28/

범위: `DEMO1-ACTUAL-API-INVENTORY.md` 표 안의 모델만. 날짜는 공식 문서 확인값.

| 모델 | 이 리포 위치 | 상태 | 종료/제한일 | 공식 권장 대체 | 출처 |
|---|---|---|---|---|---|
| `gpt-4` (=gpt-4-0613, gpt-4-completions 포함) | `LangChainConfig.java:194`(moe 기본값), `configs/models.manifest.yaml:6,10`(dormant) | shutdown 예정 | **2026-10-23** | `gpt-5.6-sol` | https://developers.openai.com/api/docs/deprecations |
| `gpt-3.5-turbo` (gpt-3.5-turbo-0125 포함) | `ChatOrchestrator.java:329`(기본값) | shutdown 예정 | **2026-10-23** | `gpt-5.6-terra` | https://developers.openai.com/api/docs/deprecations |
| `gpt-4-turbo` / `gpt-4o-2024-05-13` / `o1` / `o4-mini` 계열 | `configs/agent-api-spend-guard.yaml:52-53`(denylist, 호출 없음) | shutdown 예정 | 2026-10-23 | `gpt-5.6-sol` 계열 | https://developers.openai.com/api/docs/deprecations |
| `gpt-5-2025-08-07` / `gpt-5-mini-2025-08-07` 스냅샷 | `configs/agent-api-spend-guard.yaml:54-55`(denylist) | shutdown 예정 | 2026-12-11 | `gpt-5.6-sol` / `gpt-5.6-terra` | https://developers.openai.com/api/docs/deprecations |
| `claude-3-5-sonnet-20240620` / `claude-3-5-sonnet-20241022` | `configs/models.manifest.yaml:7`(dormant moe) | **retired(이미 종료)** | 2025-10-28 | `claude-sonnet-5-5` | https://docs.anthropic.com/en/docs/resources/model-deprecations |
| `gemini-2.0-flash-lite` (+`-001`) | `configs/decision-combo.yaml:55`(3순위 fallback) | **shutdown(이미 종료)** | 2026-06-01 | `gemini-3.1-flash-lite` | https://ai.google.dev/gemini-api/docs/deprecations |
| `gemini-2.0-flash` (+`-001`) | (manifest/레거시 문자열만) | **shutdown(이미 종료)** | 2026-06-01 | `gemini-3.6-flash` | https://ai.google.dev/gemini-api/docs/deprecations |
| `gemini-2.5-flash` / `gemini-2.5-pro` / `gemini-2.5-flash-lite` | `main/resources/application.yml:449-456`(기본값), `configs/decision-combo.yaml:55` | **deprecated 아님** — shutdown date 없음. 단 2026-09-18부터 과거 사용 프로젝트만 접근(신규 프로젝트 차단) | 접근 제한 2026-09-18~, 종료일 미발표 | 신규는 `gemini-3.5-flash-lite` / `gemini-3.8-flash` 권장 | https://ai.google.dev/gemini-api/docs/deprecations , https://ai.google.dev/gemini-api/docs/changelog |
| `gemini-3.5-flash` | `main/java` 모델 세트 상수 2회(보호 대상 — 미수정) | deprecated — API 요청이 `gemini-3.6-flash`로 자동 라우팅 | 공지 2026-10-08, endpoint 유지 | `gemini-3.6-flash`(또는 `gemini-3.8-flash`) | https://ai.google.dev/gemini-api/docs/changelog |
| `gemini-3.7-flash` | `main/java` 모델 세트 상수 2회(보호 대상 — 미수정) | deprecated — API 요청이 `gemini-3.8-flash`로 자동 라우팅 | 공지 2026-10-08, endpoint 유지 | `gemini-3.8-flash` | https://ai.google.dev/gemini-api/docs/changelog , https://ai.google.dev/gemini-api/docs/deprecations |
| `gemini-3.8-flash` / `gemini-3.5-flash-lite` | `application.yml:457`, `application-meta-display.yml:100,107,251` | active(권장 대체로 지목된 쪽) | - | - | https://ai.google.dev/gemini-api/docs/deprecations |
| `openai/gpt-oss-120b` / `openai/gpt-oss-20b` (Groq) | `application-meta-display.yml:116,124` (과거 위치) | [RETIRED/HISTORICAL] demo-1 등록·라우팅 종료 (`AGENTS.md`) | - | - | https://console.groq.com/docs/models |
| `cohere/embed-v5.0-pro` | `LangChainConfig.java:241`(후보, 기본 아님) | active | - | - | https://vercel.com/ai-gateway/models/embed-v5.0-pro |
| `text-embedding-3-small` | `application-local.yml:171`, `LangChainConfig.java:114` | **폐기 아님** — OpenAI가 2026-04 폐기 안내를 정정(공식 폐기 표에서 제외됨) | - | - | https://community.openai.com/t/open-sourcing-text-embedding-3-small-after-deprecation/1379551 , https://developers.openai.com/api/docs/deprecations |
| Ollama 로컬 모델(gemma4:26b, smtek/Qwen3.8-27B, qwen3.5:9b, qwen3-vl:8b, gemma4:12b, qwen3-embedding:4b) | `application-local.yml:98-126`, `application-local-llm.yml:34-96` | 로컬 — 벤더 폐기 일정 없음 | - | - | 로컬 프로필 파일 |
| MCP 스펙 `2026-07-28` | 에이전트(Codex/GrokBot/Antigravity) MCP 연결 | 최신 스펙: `initialize`/`Mcp-Session-Id` 폐지, `server/discover` 추가, DCR→CIMD 이동, Roots/Sampling/Logging + legacy HTTP+SSE deprecated(12개월 오프램프) | - | - | https://blog.modelcontextprotocol.io/posts/2026-07-28/ |

메모: Vertex/Enterprise 쪽 `gemini-2.5-*` 2026-10-20 퇴역 표기는 Vertex 문서 기준이며 이 리포는 `generativelanguage.googleapis.com` 엔드포인트를 쓰므로 직접 해당 없음(참고: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/model-versions — 세부 표기 확인 필요).
