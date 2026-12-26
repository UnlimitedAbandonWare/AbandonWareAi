# Even G2 Add Agent 신호와 점검 방법

> DOC-TIER: T3 · device=even-g1 · MRBD 범위 및 geometry/hardware 적용 금지 · SSOT docs/agents-rules/DEMO1-DOC-TIER.md

확인일 2026-11-14 KST. 연결 후 답변 길이를 바꾸는 절차는 [사용자 가이드](even-g2-add-agent-guide-ko.md)에서 먼저 확인한다.

## 안경에서 서버로 전달되는 신호

| 순서 | 보내는 쪽 → 받는 쪽 | 확인할 값 |
| --- | --- | --- |
| 연결 준비 | 연결 페이지 → 서버 | `GET /api/public/g2/even-agent-connection`. 메타데이터의 `endpointPath`는 `/api/chat/sync`다. `settingsPath`는 브라우저에 이름·URL 초안을 저장하는 화면을 가리킨다. [연결 로직](../../main/resources/static/assets/g2-connect/app.js#L48) · [초안 저장](../../main/resources/static/assets/g2-agent/app.js#L61) |
| 등록 | 사용자 → Even 앱 | Name, URL, Token을 등록하고 활성화한다. 이름은 앱에서 구분하는 라벨이다. 기본 등록 주소는 `https://abandonwareai.kro.kr/api/chat/sync`다. 발급된 기존 토큰을 계속 쓸 수 있다. [연결 화면](../../main/resources/static/assets/g2-connect/index.html#L63) · [Even 공식 등록 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent) |
| 질문 | Even 앱 → demo-1 | 소유자 Bearer 토큰으로 `POST /api/chat/sync`. 일반적인 요청 예시는 `{"messages":[{"role":"user","content":"방금 질문을 한 문장으로 정리해줘"}],"stream":false}`다. `model`도 허용되지만 제품 경로에서 서버의 명시적 모델 설정이 우선한다. [호환 요청 프로브 설명](../../scripts/g2_agent_probe.ps1#L49) · [생성 요청](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L301) |
| 검증·생성 | demo-1 입구 → 검색·생성 | 서버가 토큰이 유효한 G2 요청인지 판정한다. `chatSync`는 요청 예산·소유자·세션·동시 요청을 검사한 뒤 Native 변환에 넘긴다. 확인된 G2 경로는 웹·그래프 근거와 제한된 최근 문맥을 사용해 답변을 생성한다. 전송 분류와 토큰 검증은 각각 확인한다. [HTTP 진입점](../../main/java/com/example/lms/api/ChatApiController.java#L1475) · [전송 분류](../../main/java/com/example/lms/api/even/G2TomcatProxyTransport.java#L62) · [답변 파이프라인](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L163) |
| 응답 | demo-1 → Even 앱 → G2 | 앱으로 OpenAI 호환 JSON 한 건을 반환한다. 표시할 본문은 `choices[0].message.content`에 있다. 모델 완료 영수증과 앱·안경의 표시 여부는 별도 증거로 확인한다. [응답 파서](../../main/resources/static/assets/g2-connect/even-agent-test.js#L108) · [완료 상태 분기](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L264) |

발급과 설정은 브라우저의 관리자 세션을 사용한다. 기존 토큰으로 채팅할 때는 Bearer 인증을 사용한다. 브라우저의 길이 저장 POST에는 CSRF 검사가 추가된다. 소유자 토큰은 채팅 POST 범위다. 공식 Even AI의 밝기·내비게이션 같은 안경 제어는 Even 앱이 지원하는 별도 기능이다. 이 G2 응답 경로에서 도구 호출이나 개발 에이전트에 대한 작업 배정이 연결된 근거는 발견되지 않았다. [관리자 발급과 길이 설정](../../main/java/com/example/lms/api/even/G2LocalOwnerTokenController.java#L163) · [Even AI 공식 조작 안내](https://support.evenrealities.com/hc/ko-kr/articles/14274515708559-Even-AI)

## 이상할 때 어디를 볼까

| 관찰 | 먼저 확인할 곳 |
| --- | --- |
| 준비 버튼까지 성공 | 연결 메타데이터와 경로를 읽은 상태다. 앱에 활성화한 항목의 URL을 확인한다. |
| 채팅 401·403·429 | 401은 토큰 거절, 403은 채팅 접근 거절, 429는 요청 한도다. 원인 구분에는 응답의 상태와 확인 가능한 오류 코드를 사용한다. 길이 설정에서의 403은 관리자 로그인과 접속 경로를 확인한다. |
| 502 또는 지연 안내 | `native_completion_unavailable`과 생성 시간 초과를 구별한다. HTTP 200이나 `finish_reason: stop`만으로 모델 성공을 판정하기 어렵다. 배포된 Native 변환은 서버의 대체 문장에도 완료 형태를 씌울 수 있다. |
| 연결 테스트가 200인데 답변이 비어 있음 | 연결 화면의 테스트는 본문이 비어 있어도 HTTP 200이면 연결 확인을 표시한다. 같은 요청의 응답 본문 유무, 실제 모델, 공급자 완료 여부를 확인한다. 테스트 화면의 25초는 브라우저 테스트 자체의 한도다. Even 앱의 커스텀 HTTP 대기 시간은 공식 자료에서 확인하지 못했다. |
| 답변이 늦거나 길이가 다름 | 저장값과 HTTP 본문의 코드포인트·줄 수를 확인한다. 검색·생성·폰·렌즈 소요 시간은 각각 측정한다. 검색이 성공했다는 기록과 답변의 문장별 근거 일치는 별도로 확인한다. |

같은 요청의 시각, 요청 또는 추적 ID가 있는 경우 해당 ID, HTTP 상태, 생성 종료 상태, 실제 모델, 응답 길이, 폰 수신·렌즈 표시를 묶어 기록한다. 모델이나 오류 코드가 관찰되지 않았으면 미확인으로 남긴다. 토큰, 인증 헤더, 사적인 질문과 답변은 인계에 넣지 않는다. [연결 테스트의 판정](../../main/resources/static/assets/g2-connect/even-agent-test.js#L103) · [기존 재현과 합격 기준](2026-11-14-even-ai-add-agent-role-guide-ko.md)

## 개발 에이전트가 주고받는 신호

이 경로는 사람과 작업 에이전트가 G2의 문제를 조사하고 결과를 공유할 때 사용한다.

1. 상위 Codex가 역할별 JSON을 준비한다. 같은 작업에는 같은 `scopeId`, 각 작업자에는 다른 `laneId`를 지정한다. `assignment`에 역할과 검증 조건, `files`에 자료 경로를 적는다. `C:\Users\nninn\grokbot-tools\auto-route\auto_route.cmd route --text-file <원문> --handoff-file <역할JSON> --scope-only --lane codex|devin --access read-only|edit`에서 역할에 해당하는 값을 하나씩 선택한다. 수정 역할은 `--allow`와 `VERIFY:` 검증 명령을 명시한다. [CLI 빠른 시작](SESSION-CLI-QUICKSTART.md)
2. 자동 배정의 `route_id`로 `status` 또는 `wait`를 실행한다. 접수·실행·결과 수신·검수는 서로 다른 상태다. Devin의 `result.md`/`result.json` 또는 Codex의 `last_message.md`와 종료 코드를 읽고, 결과에 연결된 파일·검증을 다시 확인한다. 이 작업에서 Devin은 HTTP·설정 조사, SOL 6.1은 문서와 소스의 정확도를 맡았다.
3. Dot–Grok 간 지속 메모가 필요하면 정해진 `DOT_OUTBOX.md`와 `GROK_INBOX_FOR_DOT.md` 또는 `memsync.py`를 쓴다. `print --agent dot`으로 요약을 조회할 수 있고, `tick --agent dot --print`는 병합·자동 ACK를 동반한다. ACK는 읽었다는 신호다. 채널 로그는 Windows 로컬 운영 환경의 `chan.py tail`에서 확인한다. [메모 동기화 구현](../../scripts/memsync.py#L998)

| 자료 | 적합한 용도 |
| --- | --- |
| [사용자 가이드](even-g2-add-agent-guide-ko.md) | 설정 순서, 답변을 바꿀 수 있는 범위 |
| [11월 14일 역할 지침](2026-11-14-even-ai-add-agent-role-guide-ko.md) | 검색·지연·완료 변환의 기존 진단, 회귀 재현 기준. 날짜가 찍힌 모델·로그·수치는 새 실행에서 재확인 |
| [CLI 빠른 시작](SESSION-CLI-QUICKSTART.md) | 실제 개발 워커 배정 명령과 결과 해석 |
| [Dot–Codex 시그널 규격](../agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md) | 에이전트 운영 설계 참고. 예시 JSON이 G2 API 필드나 실제 배정 CLI 형식으로 사용된다는 근거는 이번 실행에서 확인되지 않음 |

## 이번에 확인한 증거

- 로컬 18180에서 연결 페이지와 공개 메타데이터가 200, 인증 없는 길이 설정 요청이 403이었다. 403 하나로 로그인과 전송 조건 중 어느 검사에서 거절됐는지 판정하지 않았다.
- 체크아웃의 Controller·파이프라인·설정 UI를 확인했다. Native 변환·호환 응답 소스 일부는 작업 트리에 없어 승격된 로컬 G2 릴리스의 클래스 `javap`로 확인했다. 릴리스와 체크아웃의 G2 기본 설정 파일은 SHA-256이 일치했다.
- 토큰 발급 UI의 합성 Node 테스트 12건과 근거 집계기 단위 테스트 19건이 통과했다. 실제 관리자 저장, 모델 호출, 개인 Even 앱과 안경 표시는 이번 문서 작업에서 실행하지 않았다.
