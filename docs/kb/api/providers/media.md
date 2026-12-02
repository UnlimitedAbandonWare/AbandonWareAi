# 이미지, 음성 및 디스플레이

기준일 2026-11-28 KST. 항목의 상태는 [API 색인](../API_INDEX.md), 비용은 [한도](../API_LIMITS.md), 요청 예제는 [레시피](../API_RECIPES.md)에서 확인한다. 기재된 기능은 소스·공식 계약이며 운영 실행 관측은 [조사 기록](../AUDIT.md)을 따른다.

## openai-image

`POST /v1/images/generations` · chat · `wired` · 설정 `OPENAI_API_KEY`

공식 POST `/v1/images/generations`, Bearer. `prompt`, 모델을 명시하고 선택 크기·품질·수·출력 형식은 모델별 확인. 성공 `data[].b64_json` 또는 지원되는 모델의 `url`. `OpenAiImageService`의 실제 설정 endpoint/업무 큐, 사용 예산 및 저장 가드가 우선이다. 소스의 빈 설정 fallback `/v1/images` 문자열만 보고 공식 생성 경로로 판단하지 않는다.

[프로젝트 소스](../../../../main/java/com/example/lms/plugin/image/OpenAiImageService.java#L76) · [공식 참조](https://developers.openai.com/api/reference/resources/images/methods/generate) · 2026-11-28

## gemini-vision

`POST /v1beta/models/{model}:generateContent` · chat · `wired` · 설정 `GEMINI_API_KEY`

Native `contents[].parts`로 텍스트와 `inline_data` 또는 파일 참조를 전송하며 MIME·이미지 크기·해상도 제한은 모델별 확인. 시스템에서는 FastVisionService와 이미지 가드가 책임 경계다. 생성 이미지와 분석 출력을 서로 대체하지 않는다.

[프로젝트 소스](../../../../main/java/com/example/lms/assist/FastVisionService.java#L1) · [공식 참조](https://ai.google.dev/gemini-api/docs/image-understanding) · 2026-11-28

## soniox-stt

`WSS /transcribe-websocket; GET usage summary` · chat · `wired` · 설정 `SONIOX_API_KEY`

WSS 초기 JSON에 `api_key,model` 및 포맷/언어 조건, 뒤이어 binary audio. 정상 `tokens[]`와 final/종료 상태. 오류 `error_type` 및 문서화된 코드. Java/Node sidecar, `SONIOX_STT_ENABLED`, 모델, region 및 budget 고려. 별도 usage summary는 Bearer 및 UTC 반열린 기간, `total.total_cost_usd` decimal string을 취급한다. [usage](https://docs.soniox.com/console/usage-summary) · [WebSocket 한도](https://docs.soniox.com/stt/rt/limits-and-quotas)

[프로젝트 소스](../../../../main/java/com/example/lms/assist/SonioxAsrTransport.java#L1) · [공식 참조](https://docs.soniox.com/api-reference/stt/websocket-api) · 2026-11-28

## deepgram-stt

`WSS /v1/listen; GET project balances` · chat · `wired` · 설정 `DEEPGRAM_API_KEY`, `DEEPGRAM_API_KEY_SECONDARY`

WSS `/v1/listen`, `Authorization: Token` 및 모델·언어·인코딩·샘플링·채널 값, binary audio. 정상 Transcript `channel.alternatives[].transcript`; close/error 메시지와 조용한 구간을 구분한다. 잔액 API는 `GET /v1/projects/{project_id}/balances`와 `balances[].amount`; 조회 권한을 별도 확인한다. [잔액 API](https://developers.deepgram.com/reference/manage/billing/list)

[프로젝트 소스](../../../../main/java/com/example/lms/assist/DeepgramAsrTransport.java#L1) · [공식 참조](https://developers.deepgram.com/reference/speech-to-text/listen-streaming) · 2026-11-28

## groq-stt

프로젝트에서 퇴역한 경로다. 이전 설정으로 복원하거나 폴백으로 사용하지 않는다.

## openai-stt

`POST /v1/audio/transcriptions` · conditional · `unconnected` · 설정 `OPENAI_API_KEY`

공식 Bearer + multipart `file,model`, `text` 응답. Conversate economy 경로는 예약 예산을 확보한 Gemini 완료 발화를 사용한다. OpenAI Images나 Responses와 동일 키일 수 있어도 이 audio route 활성화 증거가 아니다.

[프로젝트 소스](../../../../main/java/com/example/lms/assist/ConversateCloudStt.java#L280) · [공식 참조](https://developers.openai.com/api/docs/guides/speech-to-text) · 2026-11-28

## meta-display

`Project Display bridge and receiver` · chat · `wired`

프로젝트 디스플레이 bridge/receiver 계약과 Meta Wearables SDK는 별개다. OAuth 카드 수명·동기화 및 600×600 렌더 기준은 해당 내부 문서에서 확인한다. SDK 경로·access는 제공자/기기 개발 등록에 의존한다. [프로젝트 명세](../../2026-11-13-meta-rayban-display-spec-ssot.md)

[프로젝트 소스](../../../../main/java/com/example/lms/assist/DisplayConversateController.java#L1) · [공식 참조](https://github.com/meta/meta-wearables-dat-android) · 2026-11-28

## even-g2

`Project G2 bridge` · chat · `wired`

프로젝트 G2 에이전트·장치 큐·렌즈 출력은 로컬 bridge를 사용한다. API 사용량과 기기 응답 시간을 LLM 호출량과 혼동하지 않는다. [프로젝트 디스플레이 규격](../../g2-display-specs.md)

[프로젝트 소스](../../../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L1) · [공식 참조](https://hub.evenrealities.com/docs/getting-started/overview) · 2026-11-28

## gemini-stt

`POST /v1beta/models/{model}:generateContent` · chat · `wired` · 설정 `GEMINI_API_KEY`

Native gateway가 원 오디오 입력을 처리하며, 완료된 발화용 fallback이다. `transcribeAudio`에서 단일 후보·`STOP` 및 비-thought text를 점검한다. Soniox/Deepgram WS의 연속 전사를 대체하려면 UX와 계약을 다시 검증한다.

[프로젝트 소스](../../../../main/java/com/example/lms/learning/gemini/GeminiGateway.java#L74) · [공식 참조](https://ai.google.dev/gemini-api/docs/audio) · 2026-11-28
