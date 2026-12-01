# JEV, MCP 및 에이전트 제어

기준일 2026-11-28 KST. 항목의 상태는 [API 색인](../API_INDEX.md), 비용은 [한도](../API_LIMITS.md), 요청 예제는 [레시피](../API_RECIPES.md)에서 확인한다. 기재된 기능은 소스·공식 계약이며 운영 실행 관측은 [조사 기록](../AUDIT.md)을 따른다.

## exa-mcp

`MCP tool calls` · tools · `wired`

공식 호스트 `https://mcp.exa.ai/mcp`. host tool의 `tools/list` 스키마로 최신 검색과 기술 문서용 도구를 찾는다. CLI의 tool-picker는 추천 정보를 반환하며 자체 execute 경로는 REST 또는 Gemini를 사용한다. hosted tool의 계정 정책은 직접 REST quota와 동일하다고 가정하지 않는다.

[프로젝트 소스](../../../../scripts/devin_search_plugin.py#L161) · [공식 참조](https://exa.ai/mcp) · 2026-11-28

## jev-gateway-evaluate

`POST /v1/evaluate` · chat · `wired` · 설정 `AI_GATEWAY_API_KEY`

Vercel AI Gateway native `typesafe-ai/jev`, Bearer. 프로젝트가 보내는 `state` 객체, 이름으로 키를 지정한 `questions`, Choice의 `type/instructions/criteria`, `providerOptions.gateway.only`를 기존 Java 클라이언트에 맞춘다. 정상 `model`과 keyed `answers`, 선택 label·확률 검사. 이상 모델·확률·answer, 예산 소진, timeout은 기존 heuristic 결정 유지. Java runtime은 선택된 표면·입력 크기·외부 전송·ZDR·신뢰도 게이트를 지킨다. [변경과 migration](../API_CHANGELOG.md)

[프로젝트 소스](../../../../main/java/com/example/lms/assist/JevGatewayClient.java#L52) · [공식 참조](https://vercel.com/docs/ai-gateway/modalities/decision#v1evaluate-deprecated) · 2026-11-28

## jev-gateway-decisions

`POST /v1/decisions` · conditional · `unconnected` · 설정 `AI_GATEWAY_API_KEY`

공식 신규 `input`, `questions[]`의 `name`, 결과의 named `answers[]`. Boolean 판단의 wire type은 `predicate`, `choice`는 `choices[]`의 `value/description`, `score`는 `levels[]`의 `label`을 사용한다. 현재 Java 클라이언트는 `/v1/evaluate` 형식으로 구현되어 있다. 직접 TypeSafe API는 별도 서버·버전 및 인증 계약이다.

[프로젝트 소스](../../../../main/java/com/example/lms/assist/JevEvaluationRuntime.java#L266) · [공식 참조](https://vercel.com/docs/ai-gateway/modalities/decision) · 2026-11-28

## mcp-awx-stdio

`JSON-RPC stdio` · tools · `wired`

AWX Python stdio 구현은 2024-11-05를 알린다. 줄 단위 JSON-RPC 2.0, `initialize`, `tools/list`, `tools/call`. 정상 result의 `content`와 tool 오류의 `isError`, 프로토콜 `error`를 구분한다. 서버 출력에서 stdout은 프로토콜 프레임에만 사용한다. [로컬 도구 manifest](../../../../main/resources/mcp/awx-control-tower-tools.json)

[프로젝트 소스](../../../../scripts/awx_mcp_stdio_server.py#L921) · [공식 참조](https://modelcontextprotocol.io/specification/2024-11-05) · 2026-11-28

## mcp-awx-http

`JSON-RPC /mcp` · tools · `wired`

OAuth 보호된 Streamable HTTP `/mcp`. 도구 호출과 세션 관리, HTTP 오류·JSON-RPC 오류를 구분한다. 로컬 stdio와 인증/와이어 배치 방식이 다르다. 401은 OAuth 설정 확인 대상으로 기록한다.

[프로젝트 소스](../../../../scripts/awx_mcp_http_server.py#L263) · [공식 참조](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports) · 2026-11-28

## mcp-glm

`JSON-RPC stdio` · tools · `wired` · 설정 `AI_GATEWAY_API_KEY`

별도 Java stdio launcher와 MCP Java SDK 2.0.0. 2025-11-25 세대의 프로토콜을 적용한다. 모델 준비 상태 및 로컬/외부 fallback 증거는 프로토콜 연결과 구분한다. [Java SDK 릴리스](https://github.com/modelcontextprotocol/java-sdk/releases)

[프로젝트 소스](../../../../src/glmAgentMcp/java/ai/abandonware/subagent/mcp/GlmAgentMcpServer.java#L79) · [공식 참조](https://modelcontextprotocol.io/specification/2025-11-25) · 2026-11-28

## mcp-java-tool-shim

`POST /tools/{tool}` · conditional · `unconnected`

프로젝트 고유 JSON REST shim. `POST /tools/{tool}` 형태만 포함하며 `initialize`·`tools/list` handshake 구현이나 활성 Java 생성자 호출은 확인되지 않았다.

[프로젝트 소스](../../../../main/java/integrations/mcp/McpClient.java#L14)

## devin-desktop

`Managed native CLI; no cloud session API` · tools · `wired`

관리형 dispatcher가 native CLI를 실행한다. 작업 입력은 goal, bounded evidence, access, acceptance. 영수증은 exact run ID, 요청/실제 모델, native start, result 및 acceptance를 보존한다. `PENDING`은 큐에 등록됐다는 뜻이다. 계정 모델 카탈로그의 Free 자격과 가격을 먼저 확인한다.

[프로젝트 소스](../../../../scripts/devin_fleet_orchestrate.py#L395) · [공식 참조](https://docs.devin.ai/desktop/models) · 2026-11-28

## devin-cloud

`Cloud sessions REST on separate route` · conditional · `unconnected`

공식 v3 조직 세션 API는 Bearer service-user 권한과 세션 객체가 별도다. 현 작업에서 사용한 managed Desktop CLI와 청구 정책이 다르다. URL과 입력은 공식 API 버전의 세션 레퍼런스를 읽는다.

[프로젝트 소스](../../../../scripts/devin_fleet_orchestrate.py#L395) · [공식 참조](https://docs.devin.ai/api-reference/overview) · 2026-11-28

## codex-cli

`CLI process/local managed dispatch` · tools · `wired`

로컬 Codex dispatch는 OAuth 사용자 인증과 CLI 작업 입력, 레지스트리·run receipt를 사용한다. CLI 프로세스의 stdout/exit를 외부 API 응답으로 기록하지 않는다. 모델·effort와 과금 자격은 실행 환경에서 확인한다.

[프로젝트 소스](../../../../scripts/agy_fleet_mcp.py#L1) · [공식 참조](https://learn.chatgpt.com/docs/codex/cli) · 2026-11-28

## antigravity

`Desktop/CLI with local managed handoff` · tools · `wired`

Antigravity host 작업은 이 저장소의 managed handoff와 queue hook에 연결된다. 제품 생성 API와 독립이며 host CLI/계정 버전과 실제 dispatch receipt로 확인한다.

[프로젝트 소스](../../../../scripts/agy_fleet_hook.py#L1) · [공식 참조](https://antigravity.google/docs/overview) · 2026-11-28

## openai-docs-mcp

`MCP hosted docs` · tools · `wired`

호스트 `https://developers.openai.com/mcp`. OpenAI 공식 API·Codex 문서를 찾는 도구다. 도구 이름과 입력은 등록된 host의 `tools/list`에서 읽는다. 이 실행 흐름에서 검색 wrapper는 추천만 한다. 생성 API 키나 chat completion과 별도다.

[프로젝트 소스](../../../../scripts/devin_search_plugin.py#L206) · [공식 참조](https://developers.openai.com/learn/docs-mcp) · 2026-11-28

## deepwiki-mcp

`MCP hosted docs` · tools · `wired`

호스트 `https://mcp.deepwiki.com/mcp`. 공개 저장소 문서·질문 도구다. 실제 API 계약은 해당 공급자의 공식 레퍼런스와 저장소를 직접 대조한다. 개발 조사 CLI는 이 MCP를 추천한다.

[프로젝트 소스](../../../../scripts/devin_search_plugin.py#L217) · [공식 참조](https://docs.devin.ai/work-with-devin/deepwiki-mcp) · 2026-11-28

## agy-fleet-mcp

`Local MCP fleet validate/launch/pulse/evidence` · tools · `wired`

공식 vendor API와 무관한 저장소 MCP. `agy_fleet_validate/launch/pulse`와 배치 evidence 도구를 발견하고 manifest/run IDs로 확인한다. `requested/registered/queued/started/returned/accepted`의 의미는 각기 다르다. 이번 조사에서 `pulse` 응답을 관측했다.

[프로젝트 소스](../../../../scripts/agy_fleet_mcp.py#L165)

## devin-sub-mcp

`Managed delegation, exact-ID batched status/results` · tools · `wired`

호스트의 managed bridge. 정확한 `run_id`를 유지하고 상태·결과를 배치 조회한다. 제출 JSON은 scope, access, acceptance를 제한한다. 이번 조사에서 도구의 spec template 및 관리형 제출 경로를 확인했다.

[프로젝트 소스](../../../../scripts/devin_offload_cli.py#L1)
