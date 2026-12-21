# Core `/chat` Priority, Modular Device Adapters & Central Orchestration

## 1. 작업 우선순위 (Focus & Investment Tiers)
1. **P0 — 핵심 `/chat` 웹 서비스 (`https://abandonwareai.kro.kr/chat`, `18180`)**
   - 채팅(`ChatApiController`, `ChatService`, `ChatWorkflow`), 검색/융합/재랭킹(`HybridRetriever`, `WeightedReciprocalRankFuser`), 컨텍스트 압축·프롬프트 조립(`ContextOrchestrator`, `DynamicContextCompressor`, `PromptBuilder`), 영속 메모리(`PersistentChatMemory`, `./var/meta-display-db/lmsdb`), 도구 호출(`AgentToolInvoker`), 답변 품질 및 `/api/chat/ui-heartbeat` 관측성을 최우선으로 개선한다.
2. **P1 — 외부 기기 모듈형 흡수 (`com.example.lms.device.*`)**
   - 기기별 백엔드를 새로 만들지 않고 `DeviceSurfaceAdapter` / `DeviceSurfaceRegistry` / `DeviceSurfaceGatewayService`(`/api/public/devices/surfaces`) 어댑터 계층으로 코어 `ChatService`·RAG·메모리 파이프라인을 재사용한다.
   - 기본 내장 어댑터: `web-chat` (`/api/chat`, SSE/Markdown), `meta-rayban-display` (`600x600`, `/api/display/conversate`, <=280자·0 URL), `smartphone-dabark` (`X-OpenClaw-Agent-Id: dabark` on `/api/chat/sync`, 확장 길이·URL 허용), `even-g2` (`/api/chat/sync`, <=250자·0 URL·G2 메모리), `wearable-generic` (`X-Awx-Surface: wearable|ai-glasses`, <=400자).
3. **P2 — 중앙 빌드·안전 재시작·자동 검증 파이프라인**
   - 소스 편집 통합 후 단일 중앙 진입점 `python -B scripts/chat_patch_verify_cycle.py --target main` 으로 writer/lease 확인 → 분리 빌드·집중 테스트(`gradlew.bat -Pawx.splitBuildOutputs=true`) → 포트 소유주 확인(`safe_service_port_ctl.py inspect`) → 격리 후보 검증(`19950`) → 소유 프로세스 정상 종료·포트 드레인 후 재기동(`run/g2-runtime/manage.py promote`) → `/actuator/health` & `/actuator/info` → `https://abandonwareai.kro.kr/chat` 브라우저 및 `runtimeRelease.buildId` 일치 검증을 일괄 수행한다.
   - 빌드나 필수 테스트가 실패하면 운영 중인 `main`(`18180`) 프로세스를 절대 종료하지 않으며, 배포 단계 실패 시 `manage.py`가 이전 검증 릴리스로 자동 롤백하고 `chat_patch_verify_cycle.py`가 redacted `failure-bundle.json`을 수집한다. `caddy.exe`는 절대 재시작하지 않는다.
4. **P3 — 보조/저빈도 표면 분리**
   - `/interview`(`18190`), 아카이브 스크립트, 레거시 직접 재기동 `.bat`(`ForceRestart-RAG.bat`, `Port-Aware-Reload.bat`)은 P0/P1 회귀 검증 외 코어 배팅 대상에서 분리한다.

## 2. 에이전트 역할 분담 (Codex Desktop · Antigravity ↔ Devin 20기)
- **상위 조율자 (Codex Desktop / Antigravity)**: 우선순위·인터페이스 설계, 파일 비겹침 20기 플랜 검증(`devin_fleet_orchestrate.py validate`), 최종 코드 통합, 유일한 중앙 포트 권한(`role=coordinator` / `AWX_PORT_AUTH_TOKEN`) 기반 재시작 및 라이브 `/chat` 검증.
- **Devin 20기 병렬 워커**: 선언된 파일 단위 비겹침 스코프(`agent_scope_lease.py` + `central_exec_coordinator.py claim-edit`) 안에서 분석·구현·집중 테스트만 분담한다.
  - **워커 포트 조작 금지**: Devin 워커는 서비스 포트(`18180-18182`, `18190-18192`, `19950`) 종료·재시작 및 `manage.py promote|dev|refresh-dev|candidate` / 재기동 BAT 실행을 `agent_work_guard.py`로 차단받는다.
  - **완료와 자동 반영**. Codex Desktop은 완료된 턴과 해제된 리스의 파일 해시를 남긴다. Antigravity의 직접 편집은 기존 리스 안에서 체크포인트를 검증하고 작업 저널을 `verified`로 닫는다. 관리형 Fleet의 종료 처리는 수락된 결과의 변경 경로를 완료 티켓으로 적재한 뒤 클레임을 해제한다. 기존 Windows 작업 `AWX-Chat-Source-Refresh`가 이 근거를 사용해 중앙 배포를 시작하고 성공한 배포에 포함된 티켓을 해소한다.
  - 자동 갱신은 종료된 턴 또는 편집 소유자의 검증 기록을 경로와 현재 해시로 대조한다. 완료 티켓에도 현재 해시와 일치하는 사후 이미지가 필요하다. 배포 대기 중에도 검증한 파일은 기준·현재 해시 쌍으로 저장하며 어느 쪽이 바뀌면 다시 확인한다.
  - 에이전트가 중단되면 정확한 실행 ID로 등록 원장과 전달 영수증을 비교한다. 결과를 채택하려면 실제 실행, 허용된 편집 범위, 자체 인수 결과, 독립 재검증을 확인한다. 손상된 원장에서 전달 증거를 찾을 수 없으면 미확인 상태를 남긴다.

## 3. 데이터·운영 환경 보존 규약
- `server.shutdown: graceful` 및 `spring.lifecycle.timeout-per-shutdown-phase: 20s`를 유지하되 `RuntimeConfigGuard` 허용 범위(`health,info`) 밖의 actuator 엔드포인트(`/actuator/shutdown` 등)는 절대 개방하지 않는다.
- 사용자 계정, 대화 이력, 메모리, H2 데이터베이스(`./var/meta-display-db/lmsdb`), 사용자 설정(`/api/settings/preferences`)은 재시작 과정에서 유지하며 후보(`19950`)·개발(`18190`)은 격리된 인메모리 DB를 사용해 메인 DB와 충돌하지 않는다.
- 자동 갱신(`vibe_chat_autorefresh.py`)은 소스 해시 및 현재 운영 릴리스와 일치하는 공개 검증 영수증으로 베이스라인을 동기화한다(`SYNCHRONIZED_FROM_CYCLE`). 중앙 배포는 정상 종료를 지원하는 운영 JVM에서 진행된다. 검증된 JAR의 Build ID가 로컬 Actuator와 공개 heartbeat에 일치하고, 공개 자산 해시가 일치하면 새 릴리스를 확정한다.
- `Start-RAG.bat`의 기본 운영 기동과 예약 복구는 `run/g2-runtime/manage.py ensure`로 검증된 운영 릴리스를 유지하거나 복구한다. `Start-RAG.bat -CheckOnly`는 관리자 영수증의 PID, 18180~18182의 리스너, Actuator 상태를 확인한다. 소스 반영과 운영 JVM의 정상 종료·교체는 중앙 검증 사이클로 실행한다. `Close-RAG.bat`는 레거시 실행용이다.
- 기존 레거시 실행이 18180~18182를 점유한 경우 최초 인계는 해당 프로세스의 시작 영수증과 종료 권한을 확인한 원래 실행 세션에서 정상 종료한 뒤 진행한다. 세 포트가 비면 중앙 배포 또는 관리형 복구를 재개한다. 강제 종료를 포함하는 `Demo1-ElevatedReload`는 이 인계 절차에 사용하지 않는다.
- 예약 복구와 중앙 배포는 빌드·배포 입력과 겹치는 편집 리스를 확인한다. 만료된 리스는 기존 복구 도구에서 소유 프로세스가 종료됐음을 다시 확인한 뒤 회수한다. 범위가 없거나 소유권을 확인할 수 없는 리스는 추가 증거가 필요하다.
- Windows 재부팅 전 작업 상태, 정확한 워커 실행 ID, 기준 소스 해시, 현재 릴리스를 체크포인트에 남긴다. 다시 로그인한 뒤 새 부팅 식별자, 프록시 `TLS_READY`, JVM 포트 소유권과 릴리스 일치, 공개 `/chat` 및 갱신·큐 예약 작업의 실행 시각을 확인한다.

## 4. 답변별 실행 트레이스 릴리스 조건

- 일반 세션 소유자는 답변마다 **응답 실행 지표**를 펼쳐 서버가 기록한 실행 정보를 확인할 수 있다. 공식 응답 완료 이벤트와 이력은 같은 허용 필드의 기록을 해당 답변에 귀속한다. 순서상 가까운 답변이나 이전 요청의 기록을 대신 붙이지 않는다.
- 백엔드는 실제 응답 메타데이터와 단계·호출 영수증에서 확인한 정보만 내보낸다. 같은 요청의 근거 출처는 기존 응답 근거와 함께 확인할 수 있어야 한다. 검색어는 허용된 식별값과 길이로 표시한다. 기억과 검색 문서 압축은 각각 활성 관측과 전후 문자 수 또는 문서 수로 표시한다. 운영자 HTML과 내보내기는 기존 인증 및 소유권 검사를 유지한다.
- 중복 또는 충돌 포인터, 타 세션, 모델·도구 미실행을 합성 테스트로 고정한다. 데스크톱과 모바일 폭에서 표시, 펼치기·접기, 두 응답 사이의 자료 분리, 이력 재열람을 확인한다. 기존에 기록되지 않은 답변은 보존된 정보 범위에서 표시한다.
- 완료된 답변마다 실행 지표의 제목과 관측된 핵심 배지를 자동으로 표시한다. 현재 응답의 폴백·근거만 반환·본문 보류는 한 번 자동으로 펼칠 수 있으며, 사용자가 접은 패널과 이력에서 복원한 패널은 이후 이벤트가 강제로 열지 않는다. 요청 전략, 실제 전략, 답변 경로를 각각 표시한다.
- 운영자 상세는 기존 권한 확인 및 정제를 거친다. 서버가 부여한 제한된 상태 클래스에만 색상과 자동 펼침을 연결한다. 포인터가 늦게 도착해도 이미 도착한 실시간 상세를 저장본 조회로 덮지 않는다. 화면 효과는 검색이나 모델 요청을 추가하지 않으며 움직임 감소 설정을 따른다.
- 중앙 배포의 공개 브라우저 검사에서 정상 자산과 트레이스 동작을 함께 검사한다. 실행 기록이 사라지거나 다른 답변에 붙거나 권한 경계를 넘는 회귀는 배포 실패로 취급한다. 공개 실제 답변 검증은 `chat_public_browser_verify.mjs`의 `--boot-jar`, `--expected-build-id`, `--trace-live-model`로 실행한다. 빌드와 트레이스 자산이 일치하면 정책에 따라 고른 모델로 세 번 연속 요청하고, 각 실행 기록과 390px 화면에서 서버 저장 이력을 다시 연 결과를 확인한다. 자동 펼침 조건이 관측되지 않은 실제 응답은 그 범위를 별도로 기록한다.

### 답변별 검색 상세 보존

- 추적 열람 권한과 답변 소유권이 확인되면 `chatTraceEnabled`에 별도 선택이 없는 경우 표시를 기본으로 켠다. 명시적 꺼짐에서는 보호된 상세를 요청하거나 노출하지 않는다. 같은 소유자·권한의 설정 재조회는 마지막 확인값과 기존 기록을 유지하며 지연이나 실패 사유를 표시한다. 소유권이 불확실하면 보호된 상세를 차단하고, 소유자·권한이 바뀌면 이전 상세와 대기 중인 반영을 폐기한다. 수동 펼침·접힘은 표시 선택과 별도로 존중한다.
- 표시가 켜진 각 답변에는 **이 답변 추적** 진입점 하나를 둔다. 검색 관련 답변에는 성공·부분 성공·실패·무결과·정책상 생략·미관측에서도 **검색 상세**와 확인된 상태를 남긴다. 상세가 부족하면 관측 범위와 사유를 그 자리에 표시하고, 확인되지 않은 사유는 원인 미확인으로 남긴다. 캐시·미호출·전송·응답·필터·컨텍스트·최종 인용과 기존 공급자 실패·보완 성공을 각각 구별한다. 서로 다른 시도는 보존하고 재전송만 중복 제거하며, 질의는 같은 단계에서 검증된 허용 지문과 길이만 사용한다.
- 완료 프레임과 저장본은 기존 권한·정제·전송 및 저장 한도를 적용한다. 잠정 상세는 최종 상세 수신이나 검증된 저장 연결의 복원을 막지 않는다. 용량·만료·누락으로 자세한 기록을 쓸 수 없으면 같은 답변에 확인된 요약과 관측된 사유를 보존한다. 새로고침·세션 재열람에서도 소유자·세션·답변 연결을 다시 검증한다. 전역 최근 기록이나 다른 답변으로 대체하거나 중단·취소를 정상 완료 또는 저장 성공으로 표시하지 않는다.
- 추적 표시와 `alwaysSearchNaverBrave` 및 검색 정책은 독립적으로 유지한다. 추적 표시 때문에 검색·모델 호출·완료 대기를 추가하지 않으며, 정상 본문과 기존 출처를 보존한다. 릴리스 검사에서는 권한 있는 데스크톱·모바일의 성공·부분 성공·실패·무결과·생략·미관측 답변 및 새로고침 복원에 대해 진입점 유무, 전체 상세 또는 확인 가능한 요약, 설명 없는 누락을 집계한다. 설정 지연·실패·소유자 변경, 전송 경계·재접속·취소 및 권한 위반 여부도 검증한다.

## 5. 모델 호출과 검색 예외

- 공개 `/chat` 브라우저의 일반 요청은 기본 경량 웹 검색을 실행한다. Naver와 Brave의 소량 웹 조회와 Exa Lite는 각각 기존 가용성·시간·크레딧 한도를 따른다. 사용자 검색 금지, 민감정보, 인증 실패 및 공급자 제한은 예외로 기록한다. 질문이 짧거나 모델이 답을 아는 경우에도 기본 경량 검색을 적용한다. 추가 검색과 검증은 현재 질문에 맞는 근거의 충분성에 따라 제한된 예산에서 수행한다.
- 사용자가 명시한 대상은 검색어, 후속 대화 및 답변 검증에 보존한다. 후보의 이름 유사도만으로 다른 대상을 확정하지 않는다. 검색 가능 요청의 회귀 검증은 실행 질의, 공급자 클라이언트 시도와 응답, 근거 반영, 공개 사유를 대조한다. 캐시 적중·공급자 메서드 진입·HTTP 예산 예약은 실제 외부 HTTP 호출과 구분한다.

- 공개 `/chat`의 자동 모델 선택과 질의 재작성, Self-Ask, 주장 판정, 검증, 요약, 압축 및 복구에는 사용 권한이 확인된 Auth 경로를 우선 적용한다. Auth 실패는 같은 요청의 남은 시간과 허용된 Auth 후보 안에서 처리한다. API 키 기반 생성은 사용자가 명시적으로 요청하고 정책이 허용하는 경로에서만 실행한다. 사용량 한도와 credential 오류를 보존한다.
- Gemini API의 허용 범위는 공식 등록명 `gemini-3.8-flash`의 Google Search grounding이다. 다른 Gemini 모델이나 도구 없는 생성으로 자동 대체하지 않는다. Google 표준 약관을 적용하는 검색 결과는 원래 요청자에게 Search Suggestions 및 출처와 함께 표시한다. 별도 사용 권한이 확보되기 전에는 이 자료를 다른 모델의 프롬프트나 학습·검색 색인으로 전달하지 않는다. RAG 본문의 근거는 기존 검색 전용 제공자 및 권한이 확인된 자료에서 확보한다. [Google 모델 문서](https://aistudio.google.com/docs/models/gemini-3.8-flash) · [Google Search grounding 약관](https://aistudio.google.com/docs/terms#grounding-with-google-search)
- 전환 검증에는 자동 모델 요청과 명시적 Auth 요청을 모두 포함한다. Auth 실패를 모의하는 검사에서 하위 역할의 API 키 호출은 0건이어야 한다. 검색·후속 대화·새로고침 검사는 같은 릴리스에서 답변별 모델, 출처 연결, 시도와 재시도, 결과를 확인한다. 호출량, 지연, 실패율과 비용은 동일 입력 및 설정의 관측값으로 보고한다. 기록이 없는 값은 미관측으로 남긴다.

### 2026-12-01 자동 검색 정책 개정

- 섹션 5의 일반 요청 경량 검색 기본 규칙을 공개 `/chat`의 자동 검색 경로에서 대체한다. `DynamicRagRoutePolicy.select`는 질문의 최신성, 출처 요구, 이전 대상 참조, 관계 구조를 보고 `DIRECT_ANSWER`, `LITE_RAG`, `WEB_SEARCH_RAG`, `GRAPH_RAG`, `HYBRID_AGENTIC_RAG` 중 필요한 경로를 선택한다. 시점과 무관한 개념 설명은 외부 근거가 필요 없으면 직접 답변한다. 명시적 검색 모드, 출처 범위, 안전 정책, 공급자 한도는 계속 적용한다.
- `ChatWorkflow.continueChatInRequestContext`는 같은 소유자와 세션의 유효한 근거를 후속 속성 질문에 재사용한다. 최신성 재확인은 새 검색을 검토한다. 경량 검색의 근거가 부족하면 남은 예산에서 웹 검색을 시도하고, 조건을 충족하면 복합 경로까지 확장한다. 자동 경로의 KG 검색은 그래프·복합 경로에서 요청별로 허용한다.
- 답변별 실행 트레이스는 관측된 경로와 선정 또는 확장 사유를 표시한다. 저장된 요약에도 같은 근거를 적용한다. 비교 벤치마크는 같은 시나리오에서 양쪽 모두 관측된 지표로 차이를 계산하며, 측정 기록이 없는 값은 `NOT_OBSERVED`로 남긴다.

### 2026-12-01 외부 10대 메커니즘 선별 흡수 및 /chat 실행 트레이스 최적화

- `NoEvidenceChatFallback.permitsDynamicDirectAnswer`는 `mode=FACT|STRICT`, `useVerification=true`, `/strict` 접두사를 `DIRECT_ANSWER` 후보에서 제외하되 공개 `/chat`의 `AUTO` + `useWebSearch=true` 개념 설명 질문은 직접 응답을 유지한다. `ChatWorkflow`는 `reusePriorWebEvidence`를 `dynamicDirectAnswer`보다 먼저 계산해 직전 웹 근거를 재사용하는 후속 질문의 검증·인용 게이트가 생략되지 않도록 보존한다.
- `NovaAnalyzeWebSearchRetriever`는 기본 타임아웃(`4500ms`, `search.analyze.timeout-ms`) 안에서 `routing_plan` 폴링을 `min(1500ms, opTimeout/2)`로 상한 분할해 후속 `planner_search`/원본 질의 폴백을 굶기지 않으며, `minCitations` 하한(최대 10)을 반영하고 정제된 `url`/`source`/`retrieval_lane=nova_analyze` 메타데이터를 `Content`에 보존한다.
- `chat.js`의 `rememberAssistantStreamText`는 SSE `token` 델타를 `{ delta: true }` 직결 모드로 누적해 분할 마크다운/반복 숫자 손실을 막고, `chat-answer-renderer.js`는 이미지 링크 대체 렌더링 전 `safeLink` 검증을 적용한다.
- `scripts/agy_codex_sol.py`는 `events.jsonl`에서 실제 관측된 모델만 `observedModel`/`actual_model`에 기록하며 요청 모델을 복사하지 않는다. `oh-my-openagent`(SUL-1.0)는 라이선스 분리 원칙에 따라 코드·정규식 반입 없이 0줄 격리를 유지한다.


### 2026-12-01 Codex OAuth 상시 웹 검색(live) 및 서브시스템 비은폐 트레이스

- **Codex OAuth `web_search = "live"` 상시 활성화**: `application-meta-display.yml`의 `chat.search.codex.enabled=true` 및 `default-mode=live` 기본값을 통해 공개 `/chat`의 ChatGPT OAuth 요청(`ChatGptOAuthRegistration.isChatOAuthSearchAdmitted`)에서 Codex CLI 웹 검색을 사실상 상시 가용 상태로 유지한다. `CodexWebSearchService`는 `%LOCALAPPDATA%\OpenAI\Codex\bin\*\codex.exe` 자동 탐색과 `%LOCALAPPDATA%\AbandonWareAi\codex-web-search-home` 격리 홈(소유자 전용 ACL, `~/.codex/config.toml`·`hooks`·`skills` 미복사)을 유지하며 `CodexResearchTask`는 2음절 이상 한국어 명사+조사(`헤비가` -> `헤비`)와 미정형 정의 질의를 보존한다.
- **한국어 고유명사·다의어·직답 경계**: `SearchDecisionService.classifyDefinition`은 기초 개념 화이트리스트(`재귀`, `다형성`, `삼투압` 등)와 자기완결 과제(인사·사칙연산·번역)를 `DIRECT_ANSWER`로 유지하면서 한국어 단일 고유명사·신조어(`헤비`, `스텔라이브`, `다박` 등)를 `LITE_RAG`로 라우팅한다. `NoEvidenceChatFallback.permitsDynamicDirectAnswer`는 `chatSettingsSnapshot.factory().useVerification` 기본값과 명시적 `request/user/admin` 검증 요청을 분리한다.
- **서브시스템 비은폐 7종 상태 & 요청 단위 격리 제어**: `HybridWebSearchProvider`는 Codex 실행 전 `chat.subsystem.legacyWebState`를 먼저 기록하며, `X-Awx-Codex-Web-Search: auto|live|off|only` 헤더로 운영 안전장치를 훼손하지 않고 요청 단위 6종 비교 검증을 수행한다. `ChatWorkflow`와 `AnswerExecutionTrace`, `chat-trace-ui.js`는 7종 정규 상태(`VERIFIED_OK`, `SKIPPED_BY_POLICY`, `EXECUTED_NO_EVIDENCE`, `EXECUTION_FAILED`, `AUTH_OR_QUOTA_LIMITED`, `RECOVERED_BY_FALLBACK`, `PARTIAL_WITH_RESIDUAL_FAILURE`)와 `rag.attribution.contributingLanes`, 질의 변환 해시를 답변 단위로 노출해 Codex 웹 검색 성공이 기존 RAG·검색 공급자 장애를 가리지 않도록 보장한다.

## 6. RAG 서버 재시작과 소스 반영 확인 (2026-12-02)

- Codex, Antigravity, Devin 및 오케스트레이터는 공용 재시작·반영 정책을 사용한다. `Start-RAG.bat`은 운영 시작, `Close-RAG.bat`은 사용자가 선택한 정지, `ForceRestart-RAG.bat`은 검증 릴리스 재시작의 진입점이다. `rag_bat_controller_bridge.py`는 생명주기 잠금, 포트 권한과 프로세스 소유권 확인, 준비 상태, 검증 릴리스 롤백을 담당한다. `ForceRestart-RAG.bat`의 Python 경로는 브리지를 호출하며, 나머지 기존 시작·정지 진입점은 현재 연결을 따르고 브리지 전환 시 같은 계약을 유지한다. 워커는 포트 제어 대신 중앙 코디네이터에 반영을 요청한다.
- `rag_restart_scanner.py`는 프로세스, 빌드와 소스, 에이전트, 활성 빌드, 진행 중 요청과 포트 권한, 재시작 예약과 수동 정지, 만료 잠금, 복구 준비도를 읽기 전용으로 관측한다. 무관한 문서·테스트 편집은 안전 창을 막지 않는다. 소유권이 모호한 잠금은 보류하고 종료가 입증된 소유자의 잠금만 회수한다.
- `rag_restart_policy.py`는 `MANUAL_STOP_ACTIVE`, `START_FAILED_ROLLBACK`, `BUILD_FAILED`, `RESTART_IN_PROGRESS`, `EXPIRED_LOCK_RECLAIMABLE`, `RELATED_WORK_IN_PROGRESS`, `TRANSIENT_CONFLICT`, `RESTART_READY`의 우선순위로 판정한다. 사용자 수동 정지는 명시적 사용자 시작 또는 정책상 허용된 해제까지 유지한다. 빌드·필수 테스트 실패 시 현재 서버를 유지하고 후보 기동 실패 시 검증된 직전 릴리스로 복구한다.
- `rag_reflection_queue.py`는 편집을 병합한다. `rag_reflect_orchestrator.py`는 (1) 편집 접수 (2) 변경 영향 분류 (3) 배치 병합 (4) 종료 전 빌드·집중 테스트 (5) 스캔·잠금 회수·재판정 (6) 기능 검증 가능한 핫 리로드 또는 브리지 재시작 (7) 빌드 지문·기능 검증 (8) 반영 확인 기록 또는 대기열 재개를 수행한다.
- `deploy_stage_report.py`, `task_completion_gate.py`, `agent_work_guard.py`는 `SOURCE_EDITED`, `BUILD_AND_TEST_PASSED`, `PENDING_SERVER_REFLECTION`, `SERVER_RESTARTED`, `SERVICE_REFLECTION_VERIFIED`를 구분한다. 마지막 단계는 `rag_reflection_verifier.py`의 현재 소스 사후 해시, 기대 빌드와 실행 빌드의 지문 일치, 변경 기능 프로브 성공이 필요하다. PID 생존·HTTP 200만 관측하면 `PID_OR_HTTP200_ONLY_INSUFFICIENT`로 기록한다. 작업 완료 판정은 검증기 JSON을 해시로 확인된 필수 산출물로 받는다.
- Codex Desktop 작업을 완료 게이트에 바인딩할 때 실제 런타임 입력을 `--source`로 등록한다. 로컬에서 검증한 소스·테스트 산출물의 필수 전달 증거에 현재 파일의 `sourcePostimages`를 기록하고 편집 리스를 반납한다. 브라우저 검증이 남아 있으면 Desktop Stop 훅이 해당 소스 증거를 기존 예약 갱신 작업에 먼저 넘긴다. 갱신 작업은 해당 스레드의 리스 전후 해시·현재 바이트·대상 런타임을 대조한 뒤 중앙 검증을 실행한다. 종료 시에는 검증기 영수증의 기능 결과와 현재 리스너의 PID·빌드를 다시 맞춘다.
- Desktop 자동 반영에 맡길 파일은 편집 전에 리스의 `--path`로 각각 지정하고 새 파일 경로는 `--reserve-path`로 지정한다. 디렉터리만 지정했던 기존 편집은 파일별 리스 해시가 비어 있을 수 있으므로, 현재 바이트에 일치하는 기존 중앙 검증 영수증을 확인하거나 포트 권한이 확보된 중앙 검증 사이클에서 새 영수증을 수집한다.
- 사용자 정지 표식이 켜지면 자동 갱신은 `WAITING_FOR_MANUAL_START`로 보류한다. 운영 관리자는 후보 검증 전과 기존 서버 종료 직전에 표식을 확인한다. 다른 중앙 사이클의 이전 성공을 채택할 때는 대상 런타임이 확인된 릴리스를 실제로 실행 중인지 확인한다.
- 로컬 `http://127.0.0.1:18180`의 반영과 공개 `https://abandonwareai.kro.kr/chat`의 반영은 각각 확인한다. 공개 응답 상태는 도달성 증거이며 공개 기능 반영에는 같은 기대 릴리스와 변경 기능의 공개 표면 증거가 필요하다. 기존 중앙 배포의 공개 검증 규칙을 적용한다.

## 7. 에이전트 중심 최상위 목적 재정립 및 기기 지침 조건부 격리 (2026-12-07)

- **에이전트 중심 P0~P3 계층화**: §1의 개발 우선순위를 에이전트 중심 목적 체계로 해석·운용한다 — **P0**: 통합 에이전트 플랫폼 목적 달성 및 홈페이지(`/chat`) 즉시 사용성(사용자 의도 이해·작업 계획·적합 모델/도구/전략 선택·안전한 실패 복구·결과 검증·후속 컨텍스트 연결; 단순 요청은 직접 응답 허용, 기기 페어링/토큰 설정 없이 개발자·면접관·일반 사용자 즉시 이용) → **P1**: 에이전트 목적 달성을 지원하는 공통 역량(RAG/GraphRAG·웹 검색·메모리·관계 그래프·MCP/도구 호출·코드 분석/실행·근거 검증·Self-Ask·멀티 에이전트 협업; 외부 웹 검색 금지 요청이 허용된 내부 RAG/GraphRAG나 에이전트 실행을 일괄 차단하지 않도록 분리 판단) → **P2**: 선택적 외부 기기 및 특수 입출력 어댑터(`DeviceSurfaceRegistry`: Even Realities G2·Meta Ray-Ban Display·Fold6·Smartphone Dabark·기타 웨어러블) → **P3**: 실험적 기능 및 보조 디버그 표면(`/interview` 등). 중앙 배포·검증 파이프라인(`chat_patch_verify_cycle.py --target main`)은 P0~P2 변경의 공통 릴리스 게이트로 유지한다.
- **기기 제약·지침의 조건부 활성화**: `DEMO1-MRBD-VISUAL-GATE`, `DEMO1-LENS-VISUAL-VERIFY`, `DEMO1-G2-EVEN-REALITIES-TIMEOUT-GUARD` 및 기기 전용 포매터(`G2CitationFormatter`, 안경용 0-URL/10줄/코드블록 제거 페르소나)는 해당 기기 경로(`even-g2`, `meta-rayban-display` 등)를 명시적으로 수정하거나 공용 경계가 해당 기기 출력에 영향을 줄 때만 적용한다. 일반 홈페이지 `/chat`·Dabark 스마트폰·공용 에이전트 작업이나 `"MRBD에서 홈페이지 에이전트로 전환"`·`"기기 제약이 전파되지 않게"` 같은 전환/배제 문장에서는 기기 전용 스킬·포매터·트레이스(`surface="display"`)를 전파하지 않는다.
