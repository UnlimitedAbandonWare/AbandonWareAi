# Even Realities G2 Add Agent 연결 가이드

> DOC-TIER: T3 · device=even-g2 · MRBD 범위 밖(geometry/hardware 적용 금지) · SSOT docs/agents-rules/DEMO1-DOC-TIER.md

2026-11-14 KST 확인 · 2026-11-16 KST 메커니즘·신호 문서 통합 · 2026-11-24 KST 공식 기기 사양과 자동 종료 범위 재확인

이 문서는 Even G2의 Add Agent 등록·설정·HTTP 흐름을 설명한다. 제조사 가이드는 G2의 Even AI에서 외부 에이전트를 등록하는 방법을 안내한다. [Even 공식 Add Agent 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent)

## 이미 연결했다면 답변 설정부터

1. [G2 연결 홈](https://abandonwareai.kro.kr/assets/g2-connect/index.html)을 열고 **답변 설정**으로 이동합니다.
2. 관리자 로그인 후 **답변 최대 글자 수**에 60~600 사이의 정수를 넣고 **저장**을 누릅니다. 예를 들어 120을 입력하면 이후 질문의 생성 지시와 서버의 최종 출력에 120자 상한을 적용합니다. 이 값은 해당 서버의 G2 응답에 공통 적용됩니다.
3. 페이지를 다시 열어 저장값을 확인합니다. 실제 반영을 확인할 때는 등록해 둔 Even 앱 에이전트로 같은 질문을 한 번 해 보고, 폰에서 받은 본문과 안경에서 읽히는 내용을 각각 확인합니다.

| 조정할 것 | 어디서 바꾸나 |
| --- | --- |
| 답변 최대 글자 수 | G2 연결 홈의 **답변 설정**. 설정 파일 기본값은 600자이며 서버는 짧은 줄을 최대 10줄로 설정합니다. 연결 화면에 남아 있는 «최대 7줄»은 이 서버 기본 설정과 값이 다릅니다. 600자는 서버 상한일 뿐 렌즈 가독성 권장치가 아니며, 실제 안경 표시 권장값은 120~250자(3~5줄)입니다. 실제 렌즈 줄 수는 기기에서 확인합니다. |
| 이번 질문의 말투나 구성 | 질문에 «결론부터 두 문장으로 답해줘»나 «차이를 세 항목으로 정리해줘»를 덧붙일 수 있습니다. 질문 단위 요청이며 출력 상한과 서버의 기본 지시가 함께 적용됩니다. |
| 항상 적용할 말투·구성, 검색 여부, 모델 | 서버 설정을 따릅니다. 파이프라인은 한국어 존댓말, 핵심부터, 복합 질문은 짧은 항목, 링크·출처 목록 생략을 지시합니다. 로컬 후보의 검색 기본값은 `AUTO`입니다. [G2 검색 설정과 Knowledge Base](even-g2-search-knowledge-ko.md) |
| 음성 호출·연속 듣기·답변 스크롤 | Even 앱의 **Even AI 설정**에서 조정합니다. 이는 앱의 조작과 표시 방식에 적용됩니다. 안경 본체에는 스피커·골전도 오디오가 없어 답변은 소리가 아니라 렌즈 텍스트 HUD로만 전달됩니다. |

지속적으로 답변 구성을 바꾸고 싶다면, 다음 기능의 설정 위치는 기존 **답변 설정**이 적합합니다. 예를 들어 **짧게**, **핵심만 항목으로**, **설명형** 같은 프리셋을 관리자 서버 설정에 두고 현재 답변 파이프라인이 읽도록 설계할 수 있습니다. 이 프리셋은 설계 제안입니다. [답변 지시 소스](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L55) · [서버 생성 옵션](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L301) · [Even AI 공식 조작 안내](https://support.evenrealities.com/hc/ko-kr/articles/14274515708559-Even-AI)

## 처음 등록하거나 토큰을 갱신할 때

1. G2 연결 홈을 열고 **Even AI에 에이전트 추가**에서 이름과 주소를 확인합니다. 유효한 토큰이 있으면 그대로 사용합니다. 발급이 필요하면 **브라우저에서 바로 토큰 받기 → 로그인하고 토큰 받기**에서 관리자 로그인 후 표시되는 토큰을 복사합니다. [G2 연결 홈](https://abandonwareai.kro.kr/assets/g2-connect/index.html) · [연결 홈 소스](../../main/resources/static/assets/g2-connect/index.html#L63)
2. Even 앱에서 **Settings → Even AI → Agent Configuration → Add agent**를 엽니다. **Name**은 `AbandonWare AI`, **URL**은 `https://abandonwareai.kro.kr/api/chat/sync`, **Token**은 직접 발급받은 `awxe_…` 값을 입력합니다. 저장 후 등록한 에이전트를 선택합니다. 앱 메뉴 표기는 연결 홈 소스에서 확인했습니다. [Even 공식 Add Agent 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent)
3. 선택적으로, 토큰이 표시된 동안 연결 홈에서 **연결 테스트**를 한 번 실행합니다. **HTTP 200**과 **답변 본문 수신**을 함께 확인합니다. **401**은 토큰, **403**은 접근·범위, **429**는 요청 한도, **502**는 서버의 Native 완료 경로를 확인할 신호입니다. Even 앱 응답과 안경 표시는 등록한 에이전트에 직접 질문해 확인합니다. [연결 테스트 판정 소스](../../main/resources/static/assets/g2-connect/even-agent-test.js#L110)

| 하려는 일 | 열 곳 |
| --- | --- |
| 실제 에이전트 등록, 토큰 발급, 답변 길이 저장 | [G2 연결 홈](https://abandonwareai.kro.kr/assets/g2-connect/index.html) |
| 이 브라우저에 이름과 주소 초안 보관 | [초안 화면 소스](../../main/resources/static/assets/g2-agent/index.html#L15) |
| 이 문서로 통합된 신호·점검의 원본 기록, 개발 에이전트 인계 상세 | [신호와 점검 가이드](even-g2-add-agent-signals-ko.md) |
| 이 문서로 통합된 메커니즘의 원본 기록 | [핵심 메커니즘 정리](even-g2-agent-mechanism-core.md) |
| Even G2 팩트체크 및 신호 정제 매트릭스 | [G2 팩트체크 매트릭스](even-ai-g1-signal-correction-matrix.md) |
| 이전 지연·검색·완료 변환 사례의 재현 기준 확인 | [2026-11-14 Even AI Add Agent 역할별 지침](2026-11-14-even-ai-add-agent-role-guide-ko.md) |
| Even 앱 설정 안내 확인 | [Even 공식 Add Agent 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent) |
| Even Search·Perplexity 선택과 자료 추가 | [G2 검색 설정과 Knowledge Base](even-g2-search-knowledge-ko.md) |

## Native 주소와 브라우저 초안

- **Native Add Agent** 등록 주소는 `https://abandonwareai.kro.kr/api/chat/sync`입니다. 연결 홈의 **연결 준비**는 공개 연결 메타데이터에서 후보 주소를 가져옵니다. 프런트엔드는 `/api/chat/sync`와 `/v1/chat/completions`를 모두 허용하므로 표시된 후보를 위 Native 주소와 대조한 뒤 등록합니다. [연결 홈 표시](../../main/resources/static/assets/g2-connect/index.html#L67) · [연결 준비 소스](../../main/resources/static/assets/g2-connect/app.js#L46)
- **G2 에이전트 설정** 링크가 여는 `/assets/g2-agent/index.html`은 이름과 URL의 브라우저 저장 화면입니다. 화면 안내와 입력 예시는 `/v1/chat/completions`를 표시하지만 **현재 사이트로 초안 만들기** 버튼은 현재 사이트 origin에 `/api/chat/sync`를 붙입니다. **이 브라우저에 저장**은 이름과 URL만 `localStorage`에 저장합니다. 앱 등록과 서버 답변 설정은 각각 위 절차에서 수행합니다. [초안 화면](../../main/resources/static/assets/g2-agent/index.html#L16) · [초안 생성](../../main/resources/static/assets/g2-agent/config.js#L43) · [브라우저 저장](../../main/resources/static/assets/g2-agent/app.js#L61)

## 아키텍처와 데이터 흐름

Even G2의 공식 사양은 양안 640×350 녹색 Micro LED, 마이크 4개, BLE 5.4입니다. Even AI에서 외부 에이전트를 선택하면 Even 앱이 지정한 엔드포인트에 질문을 보내고 안경에는 응답 텍스트가 표시됩니다. [Even G2 공식 사양](https://support.evenrealities.com/hc/en-us/articles/13499229138959-Specs)

```
[사용자 음성 발화]
       │ (안경 내장 마이크)
       ▼
[Even G2 안경]
       │ (BLE 실시간 음성 스트림)
       ▼
[스마트폰 Even 앱 (iOS/Android)]
       │ (ASR 음성인식 → 텍스트 변환)
       │ (HTTP POST /api/chat/sync + Bearer awxe_...)
       ▼
[demo-1 백엔드 (ChatApiController)]
       │ (토큰 검증 및 G2 요청 판정)
       ▼
[G2AgentAnswerPipeline]
       ├─ [RAG/Brave 웹검색 (7초 예산)]
       └─ [LLM 답변 생성 (14초 예산, 서버 설정 모델)]
       ▼
[OpenAI 호환 JSON 완성]
       │ (HTTP 200 OK, choices[0].message.content)
       ▼
[스마트폰 Even 앱]
       │ (BLE 렌더링 패킷 분할)
       ▼
[Even G2 안경 Micro LED 화면 표시]
```

`G2TomcatProxyTransport`(Tomcat Valve)가 로컬 TLS 단일 홉과 `awxe_` Bearer 형태를 확인해 출처(provenance)를 부여하고, `G2OwnerTokenIngress`의 early/late 필터가 `/api/chat/sync`에서 토큰을 검증합니다. `NativeSyncChatRepresentation`(ControllerAdvice)은 `EvenAgentChatContract`로 검증된 본문을 변환해 `G2AgentAnswerPipeline`으로 보냅니다. `G2ConversationManager`(CLI 백엔드 체인, `awx.g2.agent.cli`)가 활성이면 백엔드 순서에 따라 분기합니다. [전송 필터](../../main/java/com/example/lms/api/even/G2TomcatProxyTransport.java#L62) · [Native 요청 변환](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java#L123) · [이전 배포 클래스 조사 기록](2026-11-14-even-ai-add-agent-role-guide-ko.md)

## 안경에서 서버로 전달되는 신호

| 순서 | 보내는 쪽 → 받는 쪽 | 확인할 값 |
| --- | --- | --- |
| 연결 준비 | 연결 페이지 → 서버 | `GET /api/public/g2/even-agent-connection`. 메타데이터의 `endpointPath`는 `/api/chat/sync`다. `settingsPath`는 브라우저에 이름·URL 초안을 저장하는 화면을 가리킨다. 반환에는 `schemaVersion:"awx.g2.even-agent-connection.v1"`, `suggestedName`, `groundingSources`, `answerBudgetMs`도 포함된다. [연결 로직](../../main/resources/static/assets/g2-connect/app.js#L48) · [초안 저장](../../main/resources/static/assets/g2-agent/app.js#L61) |
| 등록 | 사용자 → Even 앱 | Name, URL, Token을 등록하고 활성화한다. 이름은 앱에서 구분하는 라벨이다. 기본 등록 주소는 `https://abandonwareai.kro.kr/api/chat/sync`다. 발급된 기존 토큰을 계속 쓸 수 있다. [연결 화면](../../main/resources/static/assets/g2-connect/index.html#L63) · [Even 공식 등록 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent) |
| 질문 | Even 앱 → demo-1 | 소유자 Bearer 토큰으로 `POST /api/chat/sync`. 일반적인 요청 예시는 `{"messages":[{"role":"user","content":"방금 질문을 한 문장으로 정리해줘"}],"stream":false}`다. `model`도 허용되지만 제품 경로에서 서버의 명시적 모델 설정이 우선한다. [호환 요청 프로브 설명](../../scripts/g2_agent_probe.ps1#L49) · [생성 요청](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L301) |
| 검증·생성 | demo-1 입구 → 검색·생성 | 서버가 토큰이 유효한 G2 요청인지 판정한다. `chatSync`는 요청 예산·소유자·세션·동시 요청을 검사한 뒤 Native 변환에 넘긴다. 확인된 G2 경로는 웹·그래프 근거와 제한된 최근 문맥을 사용해 답변을 생성한다. 전송 분류와 토큰 검증은 각각 확인한다. [HTTP 진입점](../../main/java/com/example/lms/api/ChatApiController.java#L1475) · [전송 분류](../../main/java/com/example/lms/api/even/G2TomcatProxyTransport.java#L62) · [답변 파이프라인](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L163) |
| 응답 | demo-1 → Even 앱 → G2 | 앱으로 OpenAI 호환 JSON 한 건을 반환한다. 표시할 본문은 `choices[0].message.content`에 있다. 모델 완료 영수증과 앱·안경의 표시 여부는 별도 증거로 확인한다. [응답 파서](../../main/resources/static/assets/g2-connect/even-agent-test.js#L108) · [완료 상태 분기](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L264) |

발급과 설정은 브라우저의 관리자 세션을 사용한다. 기존 토큰으로 채팅할 때는 Bearer 인증을 사용한다. 브라우저의 길이 저장 POST에는 CSRF 검사가 추가된다. 소유자 토큰은 채팅 POST 범위다. 공식 Even AI의 밝기·내비게이션 같은 안경 제어는 Even 앱이 지원하는 별도 기능이다. 이 G2 응답 경로에서 도구 호출이나 개발 에이전트에 대한 작업 배정이 연결된 근거는 발견되지 않았다. [관리자 발급과 길이 설정](../../main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java#L163) · [Even AI 공식 조작 안내](https://support.evenrealities.com/hc/ko-kr/articles/14274515708559-Even-AI)

## HTTP와 토큰

AbandonWare G2 연결 페이지가 안내하는 에이전트 주소는 `/api/chat/sync`입니다. 서버는 이 주소에서 OpenAI 호환 요청과 응답 형식을 처리합니다. Even 앱에 연결 페이지의 전체 URL을 입력합니다. [연결 화면](../../main/resources/static/assets/g2-connect/index.html#L63) · [Native 요청 변환](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java)

연결 테스트는 `POST /api/chat/sync`에 `Content-Type: application/json`, `Accept: application/json`, 발급받은 토큰을 담은 Bearer 인증 헤더, `x-openclaw-agent-id: main`을 사용합니다. 본문 예시는 `{"model":"openclaw","messages":[{"role":"user","content":"연결 테스트입니다. 한 줄로만 답해 주세요."}]}`입니다. `openclaw`는 테스트 요청의 `model` 값입니다. G2 생성에 사용하는 모델 선택은 아래 서버 설정을 따릅니다. [테스트 요청 소스](../../main/resources/static/assets/g2-connect/even-agent-test.js#L164) · [서버 생성 요청](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L301)

요청 본문은 `model`·`messages`·`stream` 필드를 허용합니다. `stream`은 생략하거나 `false`를 보내야 하며 `true`는 `UNSUPPORTED_STREAM`을 반환합니다. 허용 role은 `user`·`assistant`이며 마지막 메시지는 `role:"user"`여야 합니다. `model`은 에이전트 라벨로 처리되고 실제 생성 모델은 서버 설정이 정합니다. `X-Budget-Ms` 헤더가 없으면 서버 기본 예산은 24000ms입니다. [요청 계약](../../main/java/com/example/lms/api/even/EvenAgentChatContract.java#L59) · [시간 예산](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java#L189)

응답은 OpenAI 호환 JSON 한 건입니다. 본문은 `choices[0].message.content`이고 `finish_reason`은 `stop` 같은 완료 형태를 가집니다. 서버는 대체 문장에도 완료 형태를 씌울 수 있으므로 `finish_reason`만으로 모델 생성 성공을 판정하지 않습니다.

```json
{
  "id": "chatcmpl-g2-...",
  "object": "chat.completion",
  "created": 1731543200,
  "model": "openclaw",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "Even G2의 Even AI 답변은 안경 화면에 표시됩니다."
      },
      "finish_reason": "stop"
    }
  ],
  "usage": { "prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165 }
}
```

토큰의 허용 범위는 `POST /api/chat/sync`입니다. 발급 화면에서 유효 시간을 확인하며, UI와 서버 발급 메타데이터는 분당 10회의 채팅 한도를 표시합니다. 토큰을 발급하는 브라우저 경로는 관리자 로그인 세션과 CSRF 검증을 사용합니다. 토큰은 화면에 한 번 표시되므로 Even 앱의 **Token** 칸에 직접 붙여 넣고 복사 기록을 지웁니다. 화면을 지우면 표시가 사라지며, 서버에서의 폐기는 폐기 결과로 확인합니다. [토큰 발급 화면](../../main/resources/static/assets/g2-connect/index.html#L104) · [발급 검증](../../main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java#L162) · [발급 메타데이터](../../main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java#L311)

| 신호 | 확인할 내용 |
| --- | --- |
| `200` | 정상 생성·완료. 응답 JSON의 `choices[0].message.content`에서 본문을 확인합니다. 연결 테스트는 본문이 비거나 JSON을 해석할 수 없어도 HTTP 연결 성공을 표시합니다. |
| `400` | 컨트롤러의 `bad_request` 분기나 계약 위반(`UNSUPPORTED_STREAM`, role·필드 형식)에서 요청을 거절할 수 있습니다. JSON 형식과 메시지 값을 확인합니다. |
| `401` | 테스트 화면의 토큰 거절 신호입니다. 토큰 누락·오타·만료·폐기를 확인하고, 연결 홈에서 `awxe_` 토큰을 재발급해 Even 앱에 갱신 등록합니다. |
| `403` | 테스트 화면의 접근 거절 신호입니다. 발급 상태와 토큰 범위를 확인합니다. 답변 설정 API의 `403`이면 관리자 세션, HTTPS 접속 및 저장 요청의 Origin·CSRF 조건을 확인합니다. |
| `409` | 동기 컨트롤러가 취소를 `run_active` 또는 `request_cancelled`로 반환할 수 있습니다. |
| `429` | 테스트 화면의 요청 한도 신호입니다. 분당 10회 한도이므로 안경 연속 호출 간격과 쿨다운을 확인합니다. |
| `502` | 동기 컨트롤러는 Native 응답을 요구받고 Native 완료 응답을 만들지 못하면 `native_completion_unavailable`을 반환합니다. 모델 파이프라인 가용 상태와 Start-RAG 백엔드 상태를 점검합니다. |
| 응답 없음 | 연결 홈 테스트의 대기 한도는 25초입니다. Even 앱 자체의 HTTP 대기 한도는 이 테스트에서 확인할 수 없습니다. 검색 단계 지연 여부와 모델 레이턴시를 조사합니다. |

토큰 발급·관리자 설정 API는 `awx.g2.pc-owner.enabled`가 켜진 서버에서만 동작하며, 꺼진 배포에서는 발급 경로가 비활성(503 계열)으로 응답할 수 있습니다. [소유자 게이트 구성](../../main/java/com/example/lms/api/even/G2LocalOwnerConfiguration.java#L20)

[동기 컨트롤러](../../main/java/com/example/lms/api/ChatApiController.java#L1475) · [연결 테스트 상태 분기와 시간 제한](../../main/resources/static/assets/g2-connect/even-agent-test.js#L127) · [설정 접근 검증](../../main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java#L213)

## 이상할 때 어디를 볼까

| 관찰 | 먼저 확인할 곳 |
| --- | --- |
| 준비 버튼까지 성공 | 연결 메타데이터와 경로를 읽은 상태다. 앱에 활성화한 항목의 URL을 확인한다. |
| 생각중 표시 후 서버 응답없음·꺼짐 | Even AI의 **Automatic Time Out**은 무조작 시 자동 종료 설정이다. 앱에서 `Settings → Features → Even AI`를 열면 **10초, 20초, 30초, Never** 중에서 선택할 수 있다. `Never`에서도 같은 증상이 나타나면 같은 요청의 서버 응답 코드, 모델 완료 여부, 완결 응답 시간을 확인한다. 앱의 종료 설정이 HTTP 소켓 제한을 결정하는지는 확인되지 않았다. [Even AI 공식 안내](https://support.evenrealities.com/hc/en-us/articles/14274515708559-Even-AI) |
| 채팅 401·403·429 | 401은 토큰 거절, 403은 채팅 접근 거절, 429는 요청 한도다. 원인 구분에는 응답의 상태와 확인 가능한 오류 코드를 사용한다. 길이 설정에서의 403은 관리자 로그인과 접속 경로를 확인한다. |
| 502 또는 지연 안내 | `native_completion_unavailable`과 생성 시간 초과를 구별한다. HTTP 200이나 `finish_reason: stop`만으로 모델 성공을 판정하기 어렵다. 배포된 Native 변환은 서버의 대체 문장에도 완료 형태를 씌울 수 있다. |
| 연결 테스트가 200인데 답변이 비어 있음 | 연결 화면의 테스트는 본문이 비어 있어도 HTTP 200이면 연결 확인을 표시한다. 같은 요청의 응답 본문 유무, 실제 모델, 공급자 완료 여부를 확인한다. 테스트 화면의 25초는 브라우저 테스트 자체의 한도다. Even 앱의 커스텀 HTTP 대기 시간은 공식 자료에서 확인하지 못했다. |
| 답변이 늦거나 길이가 다름 | 저장값과 HTTP 본문의 코드포인트·줄 수를 확인한다. 검색·생성·폰·렌즈 소요 시간은 각각 측정한다. 검색이 성공했다는 기록과 답변의 문장별 근거 일치는 별도로 확인한다. |

같은 요청의 시각, 요청 또는 추적 ID가 있는 경우 해당 ID, HTTP 상태, 생성 종료 상태, 실제 모델, 응답 길이, 폰 수신·렌즈 표시를 묶어 기록한다. 모델이나 오류 코드가 관찰되지 않았으면 미확인으로 남긴다. 토큰, 인증 헤더, 사적인 질문과 답변은 인계에 넣지 않는다. [연결 테스트의 판정](../../main/resources/static/assets/g2-connect/even-agent-test.js#L103) · [기존 재현과 합격 기준](2026-11-14-even-ai-add-agent-role-guide-ko.md)

## 표시·줄 예산 (HUD 렌더링 제약)

스마트 안경은 일반 화면과 다른 표시 제약이 있습니다.

- **물리 디스플레이:** 양안 640×350 물리 모노크롬 녹색 MicroLED 디스플레이이며, Even Hub SDK 앱/UI 표준 캔버스는 **576×288**(4-bit 16계조 그레이스케일)입니다. 스피커·골전도 출력이 없어 이 텍스트 HUD가 유일한 출력 채널이므로 «듣기 좋은» 청각 전제 지시는 무의미하며, 한눈에 읽히는 시각 포맷만 유효합니다. (참고: 640×200은 구형 Even G1 레거시 규격입니다.)
- **글자 수·줄 수 상한**의 서버 기본값은 최대 600자·10줄입니다. `G2AnswerLengthSettings` 저장 범위는 60~600자입니다. 렌즈에서 짧게 읽도록 120~250자를 권장합니다. [G2 설정 파일](../../main/resources/config/g2-agent.properties#L1) · [서버 설정과 범위](../../main/java/com/example/lms/g2/agent/G2AnswerLengthSettings.java#L8)
- **0 URLs:** 안경 렌즈에서는 하이퍼링크를 열 수 없으므로 URL 출력을 일체 배제합니다. 표·이미지·인라인 HTML 같은 마크다운 요소는 마이크로LED 폰트 깨짐을 유발해 순수 텍스트 줄바꿈 중심으로 정리합니다.
- **답변 우선 배치:** 결론을 첫 문장에 둬 사용자가 고개를 들고 있는 짧은 시간에 핵심을 읽게 합니다. 현재 파이프라인의 «핵심부터» 지시와 같은 방향입니다.

## 지연 시간 예산

단계별 기본 상한은 `G2AnswerBudget`과 연결 메타데이터(`answerBudgetMs=24000`)에서 확인할 수 있습니다. [서버 예산 소스](../../main/java/com/example/lms/g2/agent/G2AnswerBudget.java)

| 단계 | 할당 시간 | 동작 및 방어 기제 |
| :--- | :--- | :--- |
| **총 예산 (Total)** | **24.0초** | 백엔드 진입부터 응답 반환까지의 상한선. `X-Budget-Ms` 헤더로 요청별 조정 가능. |
| **검색/근거 수집** | **최대 7.0초** | 로컬 후보의 `AUTO` 설정은 최신·공식 출처·검색 의도가 있을 때 근거를 수집합니다. 선택된 검색은 기존 `FORCE_LIGHT`로 수행하며, 검색 결과가 없으면 근거 확인 상태를 유지합니다. |
| **LLM 생성 (Completion)** | **최대 14.0초** | 서버에서 설정한 모델로 생성하되, 실제 가용 시간은 이 단계에 진입할 때 남은 요청 예산에 따라 달라짐 |
| **응답 변환 및 네트워크** | **잔여 ~3.0초** | OpenAI 호환 JSON 직렬화 및 HTTPS 응답 반환 |

체크아웃 설정은 CLI 체인을 끄고 API 파이프라인을 사용합니다. 서버 기본 상한과 브라우저 연결 테스트의 25초 상한을 각각 확인할 수 있습니다. Even AI의 무조작 자동 종료 옵션은 앱 설정에서 관리합니다. [서버 설정](../../main/resources/config/g2-agent.properties) · [Even AI 공식 안내](https://support.evenrealities.com/hc/en-us/articles/14274515708559-Even-AI)

Native Add Agent는 `stream:true`를 `UNSUPPORTED_STREAM`으로 거절합니다. 성능은 모델이 완결한 단일 JSON을 수신한 시점까지 측정하고, 검색이 필요한 질문은 근거 유지와 함께 확인합니다. 2026-11-24 사용자 목표는 가능한 한 1~20초의 완료 시간입니다. [Native 요청 계약 소스](../../main/java/com/example/lms/api/NativeSyncChatRepresentation.java)

## 개발 에이전트가 주고받는 신호

이 경로는 사람과 작업 에이전트가 G2 문제를 조사하고 결과를 공유할 때 사용한다. 상위 Codex가 역할별 JSON을 준비하고 `C:\Users\nninn\grokbot-tools\auto-route\auto_route.cmd route --text-file <원문> --handoff-file <역할JSON> --scope-only --lane codex|devin --access read-only|edit`로 배정한 뒤, `route_id`로 `status`·`wait`를 실행해 `result.md`/`result.json` 또는 `last_message.md`와 종료 코드를 읽는다. 지속 메모는 `DOT_OUTBOX.md`·`GROK_INBOX_FOR_DOT.md` 또는 `memsync.py`, 채널 로그는 `chan.py tail`로 확인한다. [CLI 빠른 시작](SESSION-CLI-QUICKSTART.md) · [메모 동기화 구현](../../scripts/memsync.py#L998)

| 자료 | 적합한 용도 |
| --- | --- |
| 이 문서(연결 가이드) | 등록·설정 순서, 신호·아키텍처, 답변을 바꿀 수 있는 범위의 단일 기준 |
| [11월 14일 역할 지침](2026-11-14-even-ai-add-agent-role-guide-ko.md) | 검색·지연·완료 변환의 기존 진단, 회귀 재현 기준. 날짜가 찍힌 모델·로그·수치는 새 실행에서 재확인 |
| [CLI 빠른 시작](SESSION-CLI-QUICKSTART.md) | 실제 개발 워커 배정 명령과 결과 해석 |
| [Dot–Codex 시그널 규격](../agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md) | 에이전트 운영 설계 참고. 예시 JSON이 G2 API 필드나 실제 배정 CLI 형식으로 사용된다는 근거는 확인되지 않음 |

## 답변 설정과 확인 범위

- **답변 설정 → 답변 최대 글자 수 → 저장**에서 60~600 사이의 정수를 입력합니다. `GET /api/public/g2/owner-token/answer-length`가 현재 값과 범위를 반환합니다. 같은 주소로 보내는 `POST`에는 관리자 세션, CSRF 헤더, 문자열 `maxChars`가 필요합니다. 화면에서 저장한 글자 수가 확인되면 이후 답변 요청에 적용됩니다. 파이프라인은 요청 시작 시 이 값을 읽어 생성 요청과 답변 정리에 사용합니다. [화면의 저장 처리](../../main/resources/static/assets/g2-connect/answer-length.js#L47) · [서버 설정과 범위](../../main/java/com/example/lms/g2/agent/G2AnswerLengthSettings.java#L8) · [답변 적용](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L163)
- 2026-11-24 로컬 후보는 검증된 G2 소유자 토큰 요청의 생성 모델로 `chatgpt-oauth:gpt-6-luna`를 지정합니다. 검색은 `AUTO`, CLI는 비활성화, 최근 대화는 12턴으로 설정합니다. 실제로 사용한 공급자 모델은 같은 요청의 완료 기록으로 확인합니다. [G2 설정 파일](../../main/resources/config/g2-agent.properties) · [G2 검색 설정과 Knowledge Base](even-g2-search-knowledge-ko.md)
- 같은 로컬 후보에서 발급 기록을 복원한 뒤에도 기존 토큰을 쓸 수 있음을 합성 자격증명으로 검증했습니다. 관리자 화면에서 현재 상태를 볼 수 있고, 명시적으로 교체하면 이전 토큰이 폐기됩니다. 실기기 연결 상태와 새 모델의 Native 완료 시간은 물리 검증이 필요합니다. [발급 정책 소스](../../main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java)
