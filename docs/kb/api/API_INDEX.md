# AbandonWareAi API 색인

기준일 2026-11-28 KST. API 이름을 알고 있으면 아래에서 해당 제공자 카드만 연다. 목적을 알고 있으면 [API 선택과 대체](API_ROUTING.md)를 먼저 연다. 에이전트는 [profiles.json](profiles.json)의 `id`, `scope`, `sourceState`, `officialCheckedAt`으로 필요한 행을 고른다.

| 필요한 것 | 읽을 파일 |
|---|---|
| 목적에 맞는 API와 대체 조건 | [API_ROUTING.md](API_ROUTING.md) |
| 무료 크레딧, 과금, 한도 | [API_LIMITS.md](API_LIMITS.md) |
| 합성 요청·응답 예제와 검증 명령 | [API_RECIPES.md](API_RECIPES.md) |
| Java 17, LangChain4j, 데이터·권한 호환 | [API_COMPATIBILITY.md](API_COMPATIBILITY.md) |
| 지원 종료 및 선택 갱신 | [API_CHANGELOG.md](API_CHANGELOG.md) |
| 공식 원본, 내부 발췌, 다운로드 증거 | [schemas/README.md](schemas/README.md) |
| 조사 범위, 런타임 관측, 작업 결과 | [AUDIT.md](AUDIT.md) |

## 상태 읽는 법

| 코드 | 의미 |
|---|---|
| `normal` | 동일 작업의 실제 성공이 날짜가 있는 런타임 증거로 확인됨 |
| `wired` | 호출 경로가 구현되어 있음. 게이트 통과 및 계정별 성공은 `runtime`에서 확인 |
| `config_only` | 카탈로그 또는 비활성 설정에만 기본적으로 노출됨 |
| `unconnected` | 어댑터나 공식 기능은 있으나 조사 대상 제품·도구 호출에 연결되지 않음 |
| `retired` | 프로젝트 별칭이나 경로 폐기 확인 |
| `verify_needed` | 소스 연결 또는 지원 계약 확인이 남음 |

`official_reference_opened`는 해당 날짜에 첫 번째 공식 참고 페이지를 확인했다는 뜻이다. 요금·버전·리밋은 각 항목의 직접 근거를 따른다. `official_reference_linked`는 후속 확인 대상이다. `not_observed`인 런타임을 승격하려면 해당 작업의 성공 상태와 실제 제공자 및 관측 시각이 담긴 가림 처리된 증거를 붙인다. 제품 페이지 HTTP 200 및 로컬 모의 응답은 제공자 성공에 포함하지 않는다.

## 작업별 목록

### 검색·추출

[제공자 카드](providers/search.md) · [exa-search](providers/search.md#exa-search) · [Exa Java 어댑터](providers/search.md#exa-java-adapter) · [brave-web](providers/search.md#brave-web) · [brave-context](providers/search.md#brave-context) · [naver-web](providers/search.md#naver-web) · [naver-apihub](providers/search.md#naver-apihub) · [tavily-search](providers/search.md#tavily-search) · [serpapi-google](providers/search.md#serpapi-google) · [gemini-grounding](providers/search.md#gemini-grounding) · [brave-retired-key-alias](providers/search.md#brave-retired-key-alias) · [mediawiki](providers/search.md#mediawiki) · [폐기된 Bing 검색](providers/search.md#bing-search-retired)

### LLM·추론

[제공자 카드](providers/models.md) · [google-grounding-direct](providers/models.md#google-grounding-direct) · [chatgpt-oauth](providers/models.md#chatgpt-oauth) · [openai-chat](providers/models.md#openai-chat) · [openai-responses](providers/models.md#openai-responses) · [gemini-generate](providers/models.md#gemini-generate) · [gemini-compat](providers/models.md#gemini-compat) · [cerebras-chat](providers/models.md#cerebras-chat) · [mistral-chat](providers/models.md#mistral-chat) · [openrouter-chat](providers/models.md#openrouter-chat) · [opencode-models](providers/models.md#opencode-models) · [anthropic-messages](providers/models.md#anthropic-messages) · [vercel-chat](providers/models.md#vercel-chat) · [ollama-chat](providers/models.md#ollama-chat) · [zai-diagnostic](providers/models.md#zai-diagnostic)

### 임베딩·벡터·재순위

[제공자 카드](providers/vector.md) · [vercel-embedding](providers/vector.md#vercel-embedding) · [openai-embedding](providers/vector.md#openai-embedding) · [ollama-embedding](providers/vector.md#ollama-embedding) · [hf-embedding](providers/vector.md#hf-embedding) · [cohere-rerank](providers/vector.md#cohere-rerank) · [onnx-rerank](providers/vector.md#onnx-rerank) · [pinecone-vector](providers/vector.md#pinecone-vector) · [upstash-vector](providers/vector.md#upstash-vector) · [qdrant-vector](providers/vector.md#qdrant-vector) · [그래프 저장소 Neo4j](providers/vector.md#neo4j-bolt)

### 이미지·음성·기기

[제공자 카드](providers/media.md) · [openai-image](providers/media.md#openai-image) · [gemini-vision](providers/media.md#gemini-vision) · [soniox-stt](providers/media.md#soniox-stt) · [deepgram-stt](providers/media.md#deepgram-stt) · [openai-stt](providers/media.md#openai-stt) · [meta-display](providers/media.md#meta-display) · [even-g2](providers/media.md#even-g2) · [gemini-stt](providers/media.md#gemini-stt)

### JEV·MCP·에이전트

[제공자 카드](providers/agents.md) · [exa-mcp](providers/agents.md#exa-mcp) · [jev-gateway-evaluate](providers/agents.md#jev-gateway-evaluate) · [jev-gateway-decisions](providers/agents.md#jev-gateway-decisions) · [mcp-awx-stdio](providers/agents.md#mcp-awx-stdio) · [mcp-awx-http](providers/agents.md#mcp-awx-http) · [mcp-glm](providers/agents.md#mcp-glm) · [mcp-java-tool-shim](providers/agents.md#mcp-java-tool-shim) · [devin-desktop](providers/agents.md#devin-desktop) · [devin-cloud](providers/agents.md#devin-cloud) · [codex-cli](providers/agents.md#codex-cli) · [antigravity](providers/agents.md#antigravity) · [openai-docs-mcp](providers/agents.md#openai-docs-mcp) · [deepwiki-mcp](providers/agents.md#deepwiki-mcp) · [AgY fleet MCP](providers/agents.md#agy-fleet-mcp) · [Devin managed bridge](providers/agents.md#devin-sub-mcp)

### 기타 서비스

[제공자 카드](providers/services.md) · [upstash-redis](providers/services.md#upstash-redis) · [hoyoverse-public](providers/services.md#hoyoverse-public) · [n8n-webhook](providers/services.md#n8n-webhook) · [telegram-bridge](providers/services.md#telegram-bridge)

소스 경계는 [활성 Gradle 소스셋](../../../build.gradle.kts#L903), [메인 Spring 애플리케이션](../../../main/java/com/example/lms/LmsApplication.java#L20), 별도 도구·테스트 소스셋과 실제 호출자를 함께 확인한다. UAW.txt는 탐색에 사용했다.
