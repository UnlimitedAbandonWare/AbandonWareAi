<!-- BEGIN DEMO1-TRI-SYSTEM-SEAM-ISOLATION -->
## Tri-System Seam Isolation (Display / RAG / Main Chat)

- 삼중 시스템: (1) Meta Ray-Ban Display·Nova Focus (`/meta`, `assets/display/*`),
  (2) Dynamic RAG 플랫폼 (검색·임베딩·인용), (3) 메인 `/chat` 챗봇.
  상세 명세: `docs/design/TRI_SYSTEM_ISOLATION_SPEC.md`. 프로브:
  `python -B scripts/probe_tri_system_isolation.py --dry-run`.
- I1 Prompt: `focusAnswerLengthChars`/`DISPLAY FOCUS OUTPUT`는 Display 채널 전용.
  일반 `/chat`·RAG의 `minWordCount`·`sectionSpec`을 마스킹·제거 금지.
- I2 Search: Display Quick의 `useWebSearch=false`/`useRag=false`/`webTopK=0`은
  `NovaFocusAnswerService` 어댑터 경계 안에 국한 — `ChatWorkflow`·RAG 기본값 오염 금지.
- I3 Hardware: Display 요청의 자동 경로·폴백·스필오버는 로컬 Ollama/RTX 3090
  임베딩 레인 진입 금지 (라이브 `ExecutionTarget.LOCAL_ONLY` 사용자 옵션과의
  관계는 spec §5 미결 정책).
- I4 Surface: `js/chat.js`는 렌즈/디스플레이 셀렉터 0, `assets/display/*`는
  `sessionListRefresh`/`chatAccessState`/`strictBackendSessionId` 등 메인 챗봇
  상태 조작 0. `assets/interview/*`는 로컬 디버그 화면 — 그 실패는 메인 `/chat`
  판정에 섞지 않는다 (`docs/PRIMARY_SURFACE.md`).
- I5 Verification: 실물 안경·실물 OAuth는 `NOT_RUN_DEVICE`/`NOT_RUN_AUTH`로 분리
  표기. 이 부재를 이유로 한 무단 BLOCKED 루프 금지.
- 요청 분류는 `$demo1-core-request-router`의 Tri-System Disambiguation Matrix를
  따르고, 다중 seam은 `$demo1-devin-source-orchestrator`로 순차 분할한다.

## 요청 출처와 서버 역할

- Meta Nova Focus가 부여한 `META_FOCUS` 범위에서만 초점 답변 길이, 사진 지침,
  전용 검색 지침을 적용한다. Even G2의 코드 경로는 첫 답변부터 `G2` 범위와
  전용 출력 지침을 전달한다.
- 네이티브 동기 요청은 기존 소유자 검증을 거쳐 전용 파이프라인으로 진입한다.
  전용 파이프라인이 불가능하면 실패 상태를 반환한다. 다바크는 현재 질문만 보내고
  검증된 자격증명 내에서 Even G2와 별도의 서버 대화 이력을 사용한다.
- G2 가상 렌즈의 두 모드는 `g2-preview` 세션 범위를 요청한다. 서버는 기존
  브라우저 소유자로부터 별도 세션 소유자를 만들고, 가상 렌즈에 메인 채팅
  사용자 설정·세션·RAG를 섞지 않는다. 호출 제한은 원래 사용자 기준을 유지한다.
- 분리 구성에서 `llm-serving` 프로필은 `/chat`과 그 내부 검색을 제공한다.
  독립 RAG HTTP API는 별도 작업 디렉터리의 `local,standalone-rag` 프로세스에서 제공한다.
  이 프로세스의 기본 앱 주소는 `127.0.0.1:18193`이며 `/api/rag/query`,
  `/api/rag/probe` 및 헬스 경로를 허용한다. 분리 전환은 게이트웨이 라우트,
  프로세스별 데이터 저장소 및 기존 관리자 인증의 검증을 거친다. 메인 관리
  런처의 활성 프로필도 확인한다.
- 프롬프트와 HTTP 경계는 `chatUiTest`의 `SurfacePromptIsolationFocusedTest`,
  `NativeSurfaceIsolationFocusedTest`, `G2BrowserPreviewScopeTest`,
  `RagRuntimeIsolationFocusedTest`에서 확인한다.
<!-- END DEMO1-TRI-SYSTEM-SEAM-ISOLATION -->
