# 언어 모델과 추론

기준일 2026-11-28 KST. 항목의 상태는 [API 색인](../API_INDEX.md), 비용은 [한도](../API_LIMITS.md), 요청 예제는 [레시피](../API_RECIPES.md)에서 확인한다. 기재된 기능은 소스·공식 계약이며 운영 실행 관측은 [조사 기록](../AUDIT.md)을 따른다.

## google-grounding-direct

`POST :generateContent` · tools · `wired` · 설정 `GEMINI_API_KEY`

개발 조사 wrapper의 공개 웹 검색 폴백이다. Exa 직접 경로와 별도다. native JSON 계약은 [검색 Grounding](search.md#gemini-grounding)과 같지만 실행자가 개발 도구이며 서비스 요청의 실제 처리로 집계하지 않는다.

[프로젝트 소스](../../../../scripts/devin_search_plugin.py#L53) · [공식 참조](https://ai.google.dev/gemini-api/docs/grounding) · 2026-11-28

## chatgpt-oauth

`Codex OAuth backed route` · chat · `wired`

메인 `/chat`의 일반 브라우저 스트리밍·동기 실행은 OAuth 전용이며 실패 시 실패 상태를 반환한다. 다른 호출 표면과 검색·임베딩에는 각자 적용되는 계약이 있다. 연결 상태·갱신 작업은 `ChatGptOAuthConnectionStatus`, `ChatGptOAuthCliLoginFlow`로 확인한다. 호스트 도구의 사용자 인증과 OpenAI Platform의 API 키, 한도, 청구는 서로 독립이다. API 요청 예제가 필요한 경우 [openai-responses](#openai-responses)의 공개 계약을 사용한다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java#L274) · [공식 참조](https://learn.chatgpt.com/docs/codex/cli) · 2026-11-28

## openai-chat

`POST /v1/chat/completions` · chat · `wired` · 설정 `OPENAI_API_KEY`

Bearer API 키. 필수 `model,messages`, 선택 `tools,stream,max_completion_tokens,response_format` 등은 모델별 지원. 정상 `choices[].message`와 `usage`. 오류 `error.{message,type,param,code}`. 프로젝트 `DynamicChatModelFactory.buildOpenAiSdkModel`과 모델 제약 표를 사용한다. 신규 추론 모델에서 이전 sampling·토큰 필드 조합을 재사용하면 400이 날 수 있다.

[프로젝트 소스](../../../../main/java/com/example/lms/llm/DynamicChatModelFactory.java#L1214) · [공식 참조](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) · 2026-11-28

## openai-responses

`POST /v1/responses` · chat · `wired` · 설정 `OPENAI_API_KEY`

Bearer, 필수로 모델과 입력을 지정하는 예제 계약. `input`에 텍스트 또는 메시지 아이템, 선택 `tools,reasoning,max_output_tokens,stream,store`. 정상 `output[]` 아이템과 usage, 스크리밍은 이벤트별 파싱. Java의 `OpenAiResponsesChatModel`이 공급된 경로를 처리한다. `choices[0]` 전용 파서와 독립이다. 400·401·429의 공통 에러 envelope와 `incomplete_details`를 구분한다. [공식 OpenAPI](https://github.com/openai/openai-openapi)

[프로젝트 소스](../../../../main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java#L170) · [공식 참조](https://developers.openai.com/api/reference/resources/responses/methods/create) · 2026-11-28

## gemini-generate

`POST /v1beta/models/{model}:generateContent` · chat · `wired` · 설정 `GEMINI_API_KEY`

Native `generateContent`는 모델이 URL에 있고 `contents[].parts`에 입력을 담는다. API key용 공식 `x-goog-api-key`를 사용한다. 선택 `generationConfig,tools,systemInstruction` 및 모델별 텍스트·이미지·오디오 입력. `candidates[].content.parts`, `finishReason`, `promptFeedback`, `usageMetadata`; 오류 `error.code/message/status`. 안전 필터나 후보 없음은 인증 실패와 구분한다. native route 및 모델별 지원은 [모델 안내](https://ai.google.dev/gemini-api/docs/models)를 확인한다.

[프로젝트 소스](../../../../main/java/com/example/lms/learning/gemini/GeminiGateway.java#L501) · [공식 참조](https://ai.google.dev/api/generate-content) · 2026-11-28

## gemini-compat

`POST /v1beta/openai/chat/completions` · chat · `wired` · 설정 `GEMINI_API_KEY`

OpenAI 호환 모드에서는 Bearer, `model,messages`와 `choices` 형태를 사용한다. 지원 도구, 멀티모달, 추론 설정은 native와 다르며 공급자 모델별 표를 확인한다. 서버의 `GeminiGateway.buildOpenAiCompatibleChatModel`이 호환 객체를 구성한다.

[프로젝트 소스](../../../../main/java/com/example/lms/learning/gemini/GeminiGateway.java#L333) · [공식 참조](https://ai.google.dev/gemini-api/docs/openai) · 2026-11-28

## groq-chat

프로젝트에서 퇴역한 경로다. 이전 설정으로 복원하거나 폴백으로 사용하지 않는다.

## cerebras-chat

`POST /v1/chat/completions` · conditional · `verify_needed` · 설정 `CEREBRAS_API_KEY`

공식 Bearer와 `model,messages`, `choices` 호환. 키 해석이 소스에 있으며 shipped llmrouter route 및 실제 활성화는 근거가 필요하다. 모델별 reasoning, 출력 제한을 다시 확인한다.

[프로젝트 소스](../../../../main/java/com/example/lms/llm/DynamicChatModelFactory.java#L299) · [공식 참조](https://inference-docs.cerebras.ai/api-reference/chat-completions) · 2026-11-28

## mistral-chat

`POST /v1/chat/completions` · conditional · `config_only` · 설정 `MISTRAL_API_KEY`

Bearer, `model,messages` → `choices`. 기본 배포 설정에서 확인된 route는 비활성이다. 다른 OpenAI 계열과 코드 경로를 공유할 수 있어도 model ID, 지원 옵션, quota는 별도다.

[프로젝트 소스](../../../../main/resources/configs/cloud-models.manifest.yaml#L121) · [공식 참조](https://docs.mistral.ai/api/) · 2026-11-28

## openrouter-chat

`POST /api/v1/chat/completions` · conditional · `config_only` · 설정 `OPENROUTER_API_KEY`

Bearer, `model,messages` → `choices`. 경로의 공급자 및 free 모델은 모델 등록과 실제 계정 한도 확인이 필요하다. 현재 출고 manifest는 discovery 위주다. 라우터와 원 모델의 파라미터 호환을 각각 확인한다.

[프로젝트 소스](../../../../main/resources/configs/cloud-models.manifest.yaml#L159) · [공식 참조](https://openrouter.ai/docs/api/api-reference/chat/create-a-chat-completion) · 2026-11-28

## opencode-models

`Model-specific compatible endpoint` · conditional · `verify_needed` · 설정 `OPENCODE_API_KEY`

모델 표의 URL이 endpoint family를 결정한다. 키 해석과 gated compatible branch가 존재한다. /chat 기본 모델 및 모델별 과금은 관측되지 않았다. 기존 로컬 CLI OAuth와 OpenCode 모델 API는 독립이다.

[프로젝트 소스](../../../../main/java/com/example/lms/llm/DynamicChatModelFactory.java#L301) · [공식 참조](https://opencode.ai/docs/console/models/) · 2026-11-28

## anthropic-messages

`POST /v1/messages` · tools · `unconnected` · 설정 `ANTHROPIC_API_KEY`

공식 native 요청 `x-api-key`, `anthropic-version`; 필수 `model,max_tokens,messages`, 정상 `content[]`, 오류 `type,error`. 프로젝트의 native product route는 비연결 상태다. APIKit 진단이 있으며 이를 제품 지원으로 계산하지 않는다.

[프로젝트 소스](../../../../main/resources/configs/cloud-models.manifest.yaml#L140) · [공식 참조](https://platform.claude.com/docs/en/api/messages) · 2026-11-28

## vercel-chat

`POST /v1/chat/completions` · conditional · `config_only` · 설정 `AI_GATEWAY_API_KEY`

OpenAI 호환 `/v1/chat/completions` 및 catalog. Bearer, `model,messages` → `choices`. 해당 카탈로그의 기본 비활성 항목을 자동 선택하지 않는다. embedding, Responses, JEV native는 서로 다른 모달리티이며 본 카드의 호환 여부로 통합 판정하지 않는다.

[프로젝트 소스](../../../../main/resources/configs/cloud-models.manifest.yaml#L195) · [공식 참조](https://vercel.com/docs/ai-gateway/sdks-and-apis) · 2026-11-28

## ollama-chat

`POST /api/chat or /v1/chat/completions` · chat · `wired` · 설정 `LLM_BASE_URL`, `LLM_API_KEY`

LAN/loopback native `POST /api/chat`에 `model,messages`, 선택 `stream,options,think`. native 정상 `message,done`이며 streaming 기본 응답은 NDJSON이다. Ollama OpenAI 호환 모드는 `/v1/chat/completions`, `choices`다. 모델 설치, GPU 큐, 프로세스 용량을 독립 검증한다. 모델·포트 접근 가능 여부는 `GET /api/tags`가 증명하고 생성 성공은 별도다. [공식 저장소](https://github.com/ollama/ollama)

[프로젝트 소스](../../../../main/java/com/example/lms/llm/DynamicChatModelFactory.java#L144) · [공식 참조](https://docs.ollama.com/api/chat) · 2026-11-28

## zai-diagnostic

`Tooling probe; vendor Chat Completions` · tools · `wired` · 설정 `ZAI_API_KEY`

APIKit의 자격·모델 점검 경로다. 공급자 Chat Completions 기본 요청은 Bearer와 `model,messages`. 모델 가격 및 계정 상태는 후속 확인 대상이다. 제품 호출 증거와 독립이다.

[프로젝트 소스](../../../../scripts/apikit/providers/zai.py#L1) · [공식 참조](https://docs.z.ai/api-reference/llm/chat-completion) · 2026-11-28
