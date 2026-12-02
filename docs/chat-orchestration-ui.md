# AbandonWare AI `/chat` 동적 RAG 입체 큐브 및 답변 실행 지도 UI

- **계약 ID**: `DEMO1-DEVIN-CHAT-MECHANISM-20261201`
- **적용 대상**: 기본 `/chat` 표면 (`https://abandonwareai.kro.kr/chat`, 로컬 `http://127.0.0.1:18180/chat`)

## 1. 4상태 아키텍처와 모듈 분리

1. **초기 빈 화면 (`#chatEmptyState .rag-intro`)**
   - 정적 SVG([rag-orchestration.svg](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/assets/chat/rag-orchestration.svg)) + `구조 설명` 배지 + 5단계 흐름 + 접힌 `구조 자세히 보기`(`<details class="rag-intro__details">`)를 제공합니다.
   - 실시간 실행 수치(`100%`, `0건`)나 가짜 동작 표시 없이 구조 설명만 노출하며, 작성기(`#messageInput`)와 `.quick-prompts`가 항상 접근 가능하게 유지됩니다.
2. **질문·스트리밍 중 (`.chat-wait-cube`)**
   - [chat-mechanism-map.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-mechanism-map.js)의 `syncWaitCube()`가 [chat-progress-view.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-progress-view.js)의 실제 관측된 SSE 단계(`mount`/`show`/`updateStatus`/`retrieval_completed_skipped`)에 맞춰 활성 계층(`top`/`mid`/`bot`)과 단계 점을 갱신합니다. 타이머 기반 가짜 진행률이나 `%` 수치는 사용하지 않습니다.
3. **답변 완료 및 저장 복원 (`[data-chat-mechanism]`)**
   - Pure 프로젝션 계층([chat-mechanism-projection.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-mechanism-projection.js))이 4가지 인식 상태를 엄격히 구분해 `summary.mechanismProjection`을 생성합니다.
   - `<summary>` 내부 2번째 줄 `span.chat-mechanism-summary-flow`는 비대화형 `<span>`으로만 구성되며, 펼쳤을 때 `.chat-mechanism-map`의 7개 네이티브 `<button>` 노드가 `[이번 답변 관측]`과 `[아키텍처 구조 참고 (실행 여부와 별개)]`를 분리 표시합니다.
   - [chat.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat.js) `appendRestoredTranscriptMessage()`의 3줄 폴백 훅(F07)과 [chat-trace-ui.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-trace-ui.js) `restore()`가 과거 저장 답변에서도 실행 세부 정보 미관측 상태를 일관되게 복원합니다.

## 2. 정본 용어 교정 (섹션 3.11)

- `계획 선택`: 조건부 계획 분기 표기 (단순 참고 이미지를 정식 DSL 명칭으로 단정하지 않음).
- `Self-Ask (BQ · ER · RC)`: 조건부 배경·관계·반례 보조 질의.
- `동적 문맥 압축 (DynamicContextCompressor)`: 저장 벡터 검색 자체와 구분하여 조건부 실행/미실행을 별도 표기.
- `FinalSigmoidGate`: 내부 신호 게이트이며 답변 정확도 백분율(`100%`)이 아님.
- `DBVM-X-RAG Tesseract`: 별도 에이전트 패키지 계층.
- `ARE`: 시간·중단·복구 경계 (내부 `recover=done`/`finalizing` 신호를 답변 완료로 승격하지 않음).
- `source-only` 출처 연결: 단순 출처 연결도를 지식 그래프 추론으로 표기하지 않음.

## 3. 보안·접근성 불변식

- 외부 문자열 DOM 삽입은 `textContent`만 사용(`innerHTML = 0` in new JS/HTML/CSS); `planStages[].reason` 및 `countScope`는 `/^[A-Za-z0-9_.:-]{1,64}$/` 허용 목록으로 검증합니다.
- `[data-admin-diagnostics]` 및 `AwxChatTraceUi.enabled()` 게이트와 `ChatEvidenceGraph.view()` 공개 계약이 그대로 유지됩니다.
- `.chat-mechanism-node` 최소 터치 영역 `44px`, 테두리 대비 `#7b96c9` (`>= 4.5:1`), `prefers-reduced-motion`, `@media (forced-colors: active)` 선택 표식을 충족합니다.

## 4. 롤백 절차

1. [chat-ui.html](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/templates/chat-ui.html)에서 `chat-orchestration.css`, `chat-mechanism-projection.js`, `chat-mechanism-map.js` 및 `[data-rag-intro]` 마크업을 제거합니다.
2. [chat-progress-view.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-progress-view.js), [chat-trace-ui.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-trace-ui.js), [chat.js](file:///C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat.js)의 호출 훅 4곳을 제거하고 `chat_patch_verify_cycle.py --target main`으로 재배포합니다. (백엔드 Java 변경 없음.)
