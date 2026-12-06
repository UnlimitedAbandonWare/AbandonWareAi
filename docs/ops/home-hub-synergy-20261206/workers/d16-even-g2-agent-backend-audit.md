# d16 — Even G2 백엔드 에이전트 연동 감사

작성: 2026-12-06 KST · 대상: `G2AgentAnswerPipeline`, `EvenAgentChatContract`, `G2LocalOwnerTokenController`/상태·ingress, `G2ConversationManager` CLI 체인
방법: 공식 문서와 정적 소스 대조, 인증 없는 읽기 전용 HTTP GET만 추가. 소스 수정·재시작·유료 호출·비밀값 접근 없음.

## 결론(3줄)

1. `/api/chat/sync`에는 OpenAI형 단일 메시지 봉투, owner bearer 인증, 서버 메모리, 근거 수집·생성·텍스트 정제 체인이 구현되어 있다.
2. 현행 공식 Custom Agent가 요구하는 같은 토큰의 `GET /v1/models`와 `POST /v1/chat/completions`는 서버에 없고, 연결별 토큰 분리와 네이티브 CLI 세션 재개도 구현되지 않았다.
3. 최신 공식 안내에서 SSE 스트리밍 필수 근거는 확인되지 않았다. 현행 앱 저장·실기기 표시·인증 생성은 NOT_RUN이며 코드상 정합성과 운영 호환을 구분해야 한다.

## 공식 기준

| 출처 | 감사에 사용한 요구·사실 |
|---|---|
| Custom Agent Setup Guide, support article 18505639031055, updated 2026-12-04 | 같은 host/port/token의 `GET /v1/models`와 `POST /v1/chat/completions`; Save 시 `/v1/models` 확인; 앱은 현재 메시지만 보내므로 연결별 같은 에이전트 세션 재개 필요; 강하고 고유한 토큰, 로컬/Tailscale 권고 |
| 같은 안내의 요청 예시 | 앱은 항상 `model:"openclaw"`와 `x-openclaw-agent-id: main` 전송, 단일 에이전트 어댑터는 둘을 무시 가능 |
| Even Hub Display & UI System, updated 2026-11-20 | 눈당 576×288 캔버스, 4-bit/16단계 녹색, 고정 container 합성, 임의 HTML 아님 |
| Even Hub Architecture/Overview, updated 2026-11-28 | Plugin은 폰 WebView의 Even Hub SDK로 동작하고 안경은 표시·입력만 담당; network whitelist는 CORS 우회가 아님. Custom Agent는 Hub 개발자 승인 없이 사용 가능 |

## 판정표

| ID | 판정 | 근거 요약 |
|---|---|---|
| BYOA-1 `GET /v1/models` | UNIMPLEMENTED | 백엔드 매핑·경로 리터럴 검색이 exit 1. `/api/chat/models`는 별도 카탈로그이며 같은 bearer 계약이 아니다(`main/java/com/example/lms/api/ChatModelCatalogController.java:28`). |
| BYOA-2 `POST /v1/chat/completions` | UNIMPLEMENTED | 백엔드 매핑·경로 리터럴 검색이 exit 1. 실제 매핑은 `/api/chat` + `/sync`다(`ChatApiController.java:108`, `:2680`). |
| BYOA-3 OpenAI형 요청 제한 | IMPLEMENTED(legacy path) | 허용 필드는 `model/messages/stream` 뿐이고 user/assistant만 허용, 마지막은 user, `stream:true`는 거부한다(`EvenAgentChatContract.java:23`, `:70-95`). |
| BYOA-4 현재 메시지만 수용 | IMPLEMENTED(legacy path) | native 변환기는 non-empty history를 즉시 invalid로 거부한다(`NativeSyncChatRepresentation.java:120-123`). |
| BYOA-5 비어 있지 않은 `choices[0].message.content` | IMPLEMENTED(static) | blank content는 응답 계약에서 거부하고 OpenAI형 choices/message/finish_reason을 만든다(`EvenAgentChatContract.java:113`, `:124`; `NativeSyncChatRepresentation.java:261-264`). 실제 200 생성은 NOT_RUN. |
| BYOA-6 `openclaw`/`x-openclaw-agent-id` 수용 | IMPLEMENTED | 계약은 model을 routing이 아니라 label로만 검증하고, ingress는 중복 agent-id header만 거부한다(`EvenAgentChatContract.java:65-68`; `NativeSyncChatRepresentation.java:217-221`). 연결 테스트 JS도 같은 값을 보낸다(`even-agent-test.js:182`, `:185`). |
| TOK-1 강한 토큰·scope·rate limit | IMPLEMENTED | `SecureRandom` 32바이트 기반 `awxe_` 토큰, scope `POST /api/chat/sync`, 분당 10회다(`G2LocalOwnerConfiguration.java:46`, `:83`, `:91-92`; `G2LocalOwnerTokenState.java:41`, `:394`, `:527`). |
| TOK-2 owner-session 발급 경계 | IMPLEMENTED | 발급은 trusted HTTPS, 관리자 폼 로그인 owner session, CSRF header를 요구한다(`G2LocalOwnerTokenController.java:166-170`, `:223-241`, `:243-248`). |
| TOK-3 같은 토큰을 두 공식 라우트에 요구 | UNIMPLEMENTED | 상태 scope와 ingress hard check가 `POST /api/chat/sync` 하나로 고정되어 있다(`G2LocalOwnerTokenState.java:41`, `:527`; `G2OwnerTokenIngress.java:85`, `:163`). |
| TOK-4 연결별 토큰/세션 | UNIMPLEMENTED | 현재 설계는 전역 active credential 하나를 rotate하며 이전 토큰을 폐기한다(`G2LocalOwnerTokenState.java:317`, `:365-372`). 여러 saved connection의 개별 토큰 격리는 없다. |
| SES-1 서버 메모리 기반 후속 질문 | PARTIAL | credential id를 해시한 session key로 최근 turn을 읽고 commit한다(`G2ConversationMemory.java:51-68`, `:83`; `G2ConversationManager.java:103-106`, `:151`). |
| SES-2 공식 의미의 네이티브 세션 재개 | UNIMPLEMENTED | Codex는 매번 `codex exec --ephemeral` 새 workspace를 쓰고 `resume`/`thread_id`/`session_id` 검색은 exit 1이다(`CodexCliBackend.java:72-79`). Devin backend도 production unavailable이며 turn마다 명령을 만든다(`DevinCliBackend.java:15`, `:49`). |
| CLI-1 Codex/Devin failover chain | PARTIAL/INACTIVE | manager는 codex/devin을 configured 순서로 두고 api를 마지막에 강제하지만(`G2ConversationManager.java:188-195`), 배포 설정은 CLI 비활성이다(`main/resources/config/g2-agent.properties:4`). |
| PIPE-1 근거·생성·예산 | IMPLEMENTED | Brave/Graph-RAG 실패를 개별 fail-soft로 모으고 strict model·검색 모드로 생성하며 24/7/14초 예산을 쓴다(`G2AgentAnswerPipeline.java:209`, `:227`, `:234-236`, `:432-439`; `G2AnswerBudget.java:25-27`). |
| PIPE-2 실제 생성 모델·메모리 설정 | IMPLEMENTED(static) | 현재 설정은 `chatgpt-oauth:gpt-6-luna`, 답변 600자, 메모리 12턴이다(`g2-agent.properties:8`, `:13`, `:16`). 운영 응답 품질은 NOT_RUN. |
| OUT-1 안경 텍스트 정제 | IMPLEMENTED | URL·도메인·markdown link·각주·source block을 제거하고 최대 10줄/기본 600자로 맞춘다(`G2CitationFormatter.java:14-18`, `:119`, `:135`). |
| HUB-1 576×288 논리 캔버스 | IMPLEMENTED(aligns) | JVM layout 상수가 공식 Hub canvas와 같은 576×288이다(`G2TextLayout.java:23-24`). 다만 이것은 BYOA 응답 경로의 앱 표시 보증이 아니다. |
| HUB-2 Even Hub plugin/package 통합 | NOT_IN_AUDITED_BACKEND | Hub 공식 구조는 phone WebView SDK와 `.ehpk` 패키지다. 이번 백엔드 chain은 BYOA adapter이며 plugin packaging/SDK 입력 이벤트 구현 근거를 만들지 않는다. |
| NET-1 로컬/Tailscale 권고 | PARTIAL/DEVIATION | 공식 권고는 사설망이지만 구현은 공개 HTTPS `https://abandonwareai.kro.kr`를 전제로 하고 single-hop Caddy 경계와 bearer/rate limit로 보호한다(`G2LocalOwnerConfiguration.java:28-29`; `G2TomcatProxyTransport.java:66-75`, `:115-118`). |
| STREAM-1 SSE/실시간 스트리밍 | SPEC_UNVERIFIED | 코드는 `stream:true`를 거부하지만 최신 Custom Agent 공식 안내의 요청 예시와 필수 조건에는 stream 요구가 없다. 구형 내부 문서의 SSE 필수 주장을 공식 요구로 판정하지 않았다. |
| LIVE-1 현행 앱 저장·실기기 | NOT_RUN | 실 Even App, 안경, 유효 owner token을 사용하지 않았다. 인증 생성·Save·표시·세션 연속성은 이번 run에서 검증하지 않았다. |

## 런타임 읽기 전용 관측

| 명령 | 결과 | 해석 |
|---|---:|---|
| `curl.exe -sS --max-time 8 -o NUL -w '%{http_code}' http://127.0.0.1:18180/v1/models` | exit 0, HTTP 403 | 무인증 empty 403. 공식 성공 형태가 아니지만 인증된 route 존재 여부 판정에는 쓰지 않았다. |
| 같은 방식 `/api/public/g2/even-agent-connection` | exit 0, HTTP 200 | 응답 metadata는 `endpointPath:"/api/chat/sync"`, `answerBudgetMs:24000`을 반환했다. |
| 같은 방식 `/api/chat/models` | exit 0, HTTP 200 | 별도 공개 카탈로그가 살아 있지만 공식 `/v1/models` 대체가 아니다. |

## 구현된 것(요약)

- `/api/chat/sync` native 경계는 verified G2 credential이 있을 때만 G2 pipeline을 붙이고, 미부착 native completion은 502/일반 응답으로 분리한다(`NativeSyncChatRepresentation.java:132-139`, `ChatApiController.java:2729-2738`).
- 서버 메모리는 credential 소유 namespace를 해시하고 revocation epoch 이후 stale in-flight commit을 버린다(`G2ConversationMemory.java:56-61`, `:83-96`).
- API backend는 서버 메모리를 `ChatRequestDto.history`로 pipeline에 전달한다(`ApiPipelineBackend.java:27-30`).
- 생성 프롬프트는 한국어·핵심 우선·URL/source 목록 금지를 지시하고, 실제 출력도 citation formatter가 정제한다(`G2ConversationManager.java:30-32`; `G2CitationFormatter.java:112-135`).

## 미구현·불일치(요약)

1. 공식 BYOA 필수 두 라우트 부재: 같은 host/port/token의 `/v1/models`와 `/v1/chat/completions`가 없다. metadata와 발급 화면이 안내하는 값도 `/api/chat/sync`다(`DeviceSurfaceGatewayService.java:134`; `G2LocalOwnerTokenController.java:315`).
2. 연결별 토큰 격리 부재: 하나의 전역 active credential만 유지하므로 여러 saved connection이 각자 토큰과 세션을 갖는 공식 권고를 만족하지 못한다.
3. 네이티브 agent session resume 부재: 서버 메모리가 대화 맥락을 재주입하지만 Codex `thread_id` 재개나 CLI 세션 상태 보존은 아니다. CLI chain은 현재 설정에서 비활성이다.
4. 노출 모델 차이: 공식은 로컬/Tailscale을 권고하지만 현재 설계는 공개 HTTPS + reverse-proxy 신뢰 경계다. 의도된 제품 선택일 수 있으나 공식 권고와 다르다.

## NOT_RUN / 확인 필요

- 실 Even App Save 시 `/v1/models` 검사 통과 여부와 `/api/chat/sync` 호환 여부.
- 유효 owner token을 사용한 `/v1/models`, `/v1/chat/completions`, `/api/chat/sync` 인증 응답.
- 실제 G2 안경의 Even AI 세션 timeout, 줄/문자 표시, 후속 질문 연속성.
- Hub `.ehpk` packaging, network whitelist/CORS, SDK 입력 이벤트. 백엔드 감사 범위 밖.
- SSE 스트리밍이 실제 앱에서 선택적/필수인지 여부. 현재 공식 문서만으로는 SPEC_UNVERIFIED.

## 문서 drift 메모

- d15가 지적한 대로 기존 OpenClaw 중심 안내와 현재 `/api/chat/sync` 안내가 섞여 있다. 이번 백엔드 대조 결과 `/v1/chat/completions`를 프런트가 수용한다는 테스트(`src/test/js/g2-agent-draft.test.cjs:22`, `:46`)는 서버 구현 증거가 아니다.
- 최신 Hub 문서의 576×288은 논리 canvas다. support hardware page의 물리 해상도 표기와 혼동하지 않았다.

검증: 본 파일의 repo anchors는 UTF-8 소스를 직접 읽어 line/substring으로 확인했다. JSON mirror는 `var/home-hub-synergy-20261206/workers/d16-even-g2-agent-backend-audit/summary.json`에 있다.
