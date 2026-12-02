# DEMO1-ACTUAL-API-INVENTORY — 실사용 API 인벤토리 (live/dead)

> 2026-10-13 시점의 근거 기록. 새 작업의 제공자·인증·운영 상태는 [현재 API 색인](../kb/api/API_INDEX.md)에서 확인한다. 일반 공개 `/chat`의 OAuth 전용 생성과 기본 비활성 JEV의 현재 상태는 [현재 라우팅](../kb/api/API_ROUTING.md)을 적용한다.

대상 태그: [Codex] [GrokBot] [GrokCLI] [Devin] [Antigravity] · 확인일: 2026-10-13 (Asia/Seoul) · 주요 출처: https://developers.openai.com/api/docs/deprecations , https://ai.google.dev/gemini-api/docs/deprecations , https://ai.google.dev/gemini-api/docs/changelog , https://console.groq.com/docs/models , https://vercel.com/ai-gateway/models/embed-v5.0-pro

판정 기준: **live** = 기본 부팅 프로필(`local`; 런처는 `local,meta-display`)로 호출 경로에 걸림. **dead** = 런타임이 안 읽거나 기본 OFF·env 미설정 시 안 탐. 부팅 프로필 근거: `main/resources/application.yml:5` `SPRING_PROFILES_DEFAULT:local`, `scripts/start_rag_stack.ps1:360` `-SpringProfile local,meta-display`.

| provider | model id | endpoint | 참조 위치 | 상태(2026-10-13) |
|---|---|---|---|---|
| OpenAI (메인 채팅 클라우드) | gpt-5.6-sol / gpt-5.6-terra / gpt-5.6-luna, gpt-5.5, gpt-5.4-mini | `https://api.openai.com/v1` Responses surface (`OpenAiResponsesChatModel`, `apiSurface: "responses"`) | `main/resources/application-meta-display.yml:78-96`, `main/resources/configs/cloud-models.manifest.yaml:6,25` | live |
| Codex (ChatGPT OAuth) | `chatgpt-oauth:gpt-6-astra`, `chatgpt-oauth:gpt-5.6-sol/terra/luna`, `chatgpt-oauth:gpt-5.5` | ChatGPT OAuth (제품 API 아님) | `configs/agent-test-model-policy.yaml:41-55` | live(에이전트 전용) |
| Google Gemini (OpenAI 호환) | gemini-2.5-flash(기본·search-expansion·long-input 등), gemini-2.5-pro(curation·router, purpose 기본 OFF), gemini-3.8-flash(transcript-correction 기본 ON + meta-display gemini-pro), gemini-3.5-flash-lite(meta-display gemini-cue) | `https://generativelanguage.googleapis.com/v1beta/openai` | `main/resources/application.yml:434-472`, `main/resources/application-meta-display.yml:100,107,246-252` | live — 단, gemini-2.5-*는 2026-09-18부터 과거 사용 프로젝트만 접근(종료일 미발표) https://ai.google.dev/gemini-api/docs/changelog |
| Groq API | 퇴역 | — | AGENTS.md | 등록·라우팅·폴백 사용 금지 (2026-11-30) |
| Vercel AI Gateway — Jev | typesafe-ai/jev | `https://ai-gateway.vercel.sh/v1/evaluate` | `main/resources/application-meta-display.yml:183-186` | live(meta-display 프로필; `DEMO_JEV_MODE` 기본 `off`) |
| Vercel AI Gateway — Embed | cohere/embed-v5.0-pro (후보) | `https://ai-gateway.vercel.sh/v1` OpenAI-compatible `POST /embeddings` | `main/java/com/example/lms/config/LangChainConfig.java:128-131,240-258` | 후보(기본 아님 — `embedding.provider=gateway`일 때만) https://vercel.com/docs/ai-gateway/sdks-and-apis/openai-chat-completions/embeddings |
| 임베딩 기본값 | text-embedding-3-small | OpenAI `/v1/embeddings` | `main/resources/application-local.yml:170-173` (`EMBED_PROVIDER` 기본 `openai`), `LangChainConfig.java:114-123` (코드 폴백 `ollama`/`http://localhost:11434/api/embed`), `main/resources/application-local-llm.yml:105-106` (`EMBED_PROVIDER` 기본 `ollama`) | live — 부팅 기본 프로필 `local`은 OpenAI embed가 기본; `local-llm` 프로필과 코드 폴백은 ollama |
| Cohere Rerank | 모델 id 미설정 기본값(`rerank.api.model:` 빈 값) | `https://api.cohere.com/v2/rerank` (코드 기본값) | `main/java/com/example/lms/service/rag/BiEncoderReranker.java:57-62` (`rerank.api.enabled` 기본 `false`, `AI_GATEWAY_API_KEY` gateway-key 대체 경로 있음) | dead by default — env로 켤 때만 호출 |
| Ollama (마지막 fallback) | gemma4:26b(chat·warmup), smtek/Qwen3.8-27B:Q3_K_XL(judge·coder), qwen3.5:9b(fast), qwen3-vl:8b(vision), gemma4:12b, qwen3-embedding:4b(embed) | `http://127.0.0.1:11435/v1`(local 프로필 3090), `http://127.0.0.1:11434/v1`(local-llm), `/api/embed` | `main/resources/application-local.yml:44,97-126`, `main/resources/application-local-llm.yml:16,34-49`, `main/resources/application.yml:256-265` | live(로컬 최후 fallback) |
| 레거시 기본값 (dormant) | gpt-4(moe·default·vision), anthropic/claude-3.5-sonnet(moe), gpt-3.5-turbo | api.openai.com / openrouter 참조 문자열 | `LangChainConfig.java:194` `openai.chat.model.moe:gpt-4`, `ChatOrchestrator.java:329` `openai.api.model:gpt-3.5-turbo`, `configs/models.manifest.yaml:6-10` | dormant — manifest는 `ModelManifestConfig.java:17`로 로드되나 `ModelPropertiesBridge.java:33-37`이 `ModelProperties` 비어 있을 때만 주입하고, 두 필드 기본값이 `gemma4:26b`(비어 있지 않음, `ModelCapabilities.java:22`, `ModelProperties.java:25,32`)이므로 기본 프로필에서 주입되지 않음. STALE 주석 처리됨(2026-10-13) |

- 범위 제외(실코드 참조 없음): Anthropic Claude API(manifest 문자열만), xAI Grok API.
- live/dead 변경 이력: 2026-10-13 최초 작성 — `configs/models.manifest.yaml` 바인딩을 `ModelPropertiesBridge` 경로까지 추적해 dormant로 재분류(기존 "live-binding" 추정 정정). 근거: `ModelProperties.java:25,32` + `ModelPropertiesBridge.java:33-37`.
