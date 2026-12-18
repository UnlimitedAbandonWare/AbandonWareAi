# AbandonWareAi `/chat` Transformer-Inspired Dynamic RAG Orchestration

- **계약 ID**: `DEMO1-DEVIN-CHAT-MECHANISM-20261201`
- **적용 대상**: 기본 `/chat` UI의 로컬 변경 후보. 아래 GitHub 링크는 공개 비교 기준 `516adecb5c1880ffadab299c5059823e3bc27992`에 고정되어 있습니다. 후보의 수정 사항은 배포 대상의 빌드와 자산을 확인한 뒤 공개 기능으로 판정합니다.

트랜스포머에서 빌린 개념은 입력을 여러 단계에서 처리해 출력에 전달하는 구조입니다. 자기 주의, 순방향 신경망, 잔차 연결과 정규화는 LLM 내부의 토큰 표현을 처리합니다. AbandonWareAi의 앱은 질문에 필요한 탐색을 고르고, 모델에 보낼 근거를 정리하고, 실행과 인용을 답변에 연결합니다. 큐브의 경로·근거·문맥 층은 이 앱의 역할을 설명합니다.

## 1. 4상태 아키텍처와 모듈 분리

1. **초기 빈 화면 (`#chatEmptyState .rag-intro`)**
   - 기존 입체 큐브를 HTML과 CSS로 그립니다. 펼친 뒤 정밀 탐색, 범위 확장, 전략 조정, 근거 정제, 기준 복귀 예시를 라디오 버튼으로 고릅니다. 선택은 브라우저에서 예시만 바꿉니다. [공개 시연 구조](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/resources/templates/chat-ui.html#L477)
   - `EXPLOIT`, `EXPLORE`, `Feedback`, `Refinement`, `RESET`은 탐색·복구 선택을 설명하는 예시입니다. 다섯 예시의 순서가 특정 요청에 적용됐는지는 답변의 실행 근거로 판단합니다.
2. **질문·스트리밍 중 (`.chat-wait-cube`)**
   - 진행 뷰가 현재 응답에 연결된 SSE 단계와 공개 실행 신호를 큐브에 전달합니다. 경로 선택 기록 없이 검색 근거가 들어온 경우 경로 상태는 미관측으로 표시합니다. 실제 실패 신호는 해당 처리 단계에 남습니다. [공개 대기 큐브 진입점](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/resources/static/js/chat-mechanism-map.js#L1068)
3. **답변 완료 (`[data-chat-mechanism]`)**
   - `<summary>` 내부 2번째 줄 `span.chat-mechanism-summary-flow`는 비대화형 `<span>`으로만 구성되며, 펼쳤을 때 `.chat-mechanism-map`의 7개 네이티브 `<button>` 노드가 `[이번 답변 관측]`과 `[아키텍처 구조 참고 (실행 여부와 별개)]`를 분리 표시합니다.
   - 검색 결과, 모델 문맥에 전달된 근거, 답변의 인용 표지를 각각 확인합니다. `finalizing`이나 `recover=done`만 수신한 상태에서는 답변 완료가 확인될 때까지 기다립니다. [공개 답변 지도 진입점](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/resources/static/js/chat-mechanism-map.js#L1495)
4. **이력 복원**
   - 저장된 답변과 연결된 실행·인용 근거를 다시 엽니다. 실행 상세가 없는 기존 답변은 본문과 저장된 출처를 보여 주고 실행 상세를 미관측으로 남깁니다. [공개 이력 렌더링](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/resources/static/js/chat.js#L2118) · [저장 실행 근거 복원](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/resources/static/js/chat-trace-ui.js#L1136)

### 처리 단계와 확인할 실행 근거

| 처리 단계 | 실행 조건과 관측 방법 | 공개 소스 |
| --- | --- | --- |
| 질문 분석과 경로 선택 | 의도, 최신성, 이전 대상 참조, 관계 구조에 따라 직접 답변 또는 필요한 검색 경로를 고릅니다. 당시 경로가 기록됐을 때만 그 선택을 표시합니다. | [DynamicRagRoutePolicy.select](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java#L52) |
| Self-Ask | 배경·관계·반례 보조 질의를 제한된 예산 안에서 만들 수 있습니다. 계획과 생성, 실제 검색에 사용된 질의는 각각 해당 근거가 필요합니다. | [SelfAskPlanner.plan](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/service/rag/SelfAskPlanner.java#L65) |
| 웹·벡터·그래프 검색 | 경로 선택과 실행 시작을 따로 봅니다. 결과 없음은 실행과 0건의 근거가 필요합니다. 실패, 정책으로 인한 생략, 미관측에는 각각 다른 근거가 필요합니다. 그래프 관계의 답변 사용은 경로·원본 식별자와 해당 주장의 인용을 대조합니다. | [그래프 검색 핸들러](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java#L38) · [공개 실행 신호](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/api/ChatStreamSignalBuilder.java#L514) |
| 근거 결합 | 가중 RRF는 결과 목록의 순위를 결합합니다. 실행 기록의 결합 방식과 후보 수로 실제 적용을 확인합니다. | [WeightedReciprocalRankFuser.fuse](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java#L119) |
| 근거 정제와 문맥 구성 | 후보와 실행 조건이 맞으면 재랭킹하거나 프롬프트 분량에 맞춰 문맥을 정리합니다. 적용 기록, 선택 결과, 모델 입력에 전달된 근거를 따로 확인합니다. | [ChatRerankStep.run](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/com/example/lms/service/ChatRerankStep.java#L51) · [DynamicContextCompressor.composeForPrompt](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java#L233) |
| 답변 생성과 복구 | 응답을 만든 모델과 완료 신호를 확인합니다. 최초 경로 실패, 대체 경로 사용, 요청 중단은 별도의 관측 근거입니다. | [직접 답변·선택 단계·폴백 회귀](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/src/test/java/com/example/lms/api/ChatStreamSignalBuilderTransformerSyncTest.java#L21) |

## 2. 정본 용어 교정 (섹션 3.11)

- `계획 선택`: 조건부 계획 분기 표기 (단순 참고 이미지를 정식 DSL 명칭으로 단정하지 않음).
- `Self-Ask (BQ · ER · RC)`: 조건부 배경·관계·반례 보조 질의.
- `동적 문맥 압축 (DynamicContextCompressor)`: 저장 벡터 검색 자체와 구분하여 조건부 실행/미실행을 별도 표기.
- `FinalSigmoidGate`: 내부 신호 게이트이며 답변 정확도 백분율(`100%`)이 아님.
- `DBVM-X-RAG Tesseract`: 별도 에이전트 패키지 계층.
- `ARE`: 시간·중단·복구 경계 (내부 `recover=done`/`finalizing` 신호를 답변 완료로 승격하지 않음).
- `source-only` 출처 연결: 단순 출처 연결도를 지식 그래프 추론으로 표기하지 않음.
- `transformer` SSE, `transformerBlocks`, `TransformerBlockSignal`, `transformer-*` CSS는 기존 통신·렌더링 호환 식별자입니다. 관리자 진단의 원신호와 일반 답변 지도는 표시 목적이 다릅니다.

## 3. 보안·접근성 불변식

- 외부 문자열 DOM 삽입의 기본 규칙은 `textContent`입니다. 단, 현재 `chat.js:7645-7673`의 Google search-rescue 렌더링에는 `innerHTML` 두 곳(`template.innerHTML`, `shadow.innerHTML`)이 있으며, 그 경로는 detached `<template>` 파싱 후 element 허용 목록(`:7646-7649`)·위험 속성 차단(`:7652`)·`A[href]` HTTPS 검증(`:7653`)·`<style>`/`style` 정화(`:7647,7654-7656`)를 통과한 HTML만 closed shadow DOM에 삽입합니다. 따라서 전체 `innerHTML = 0`을 주장하지 않고, 신규 JS/HTML/CSS에서는 동일한 예외를 추가하지 않는 것을 요구합니다. `planStages[].reason` 및 `countScope`는 `/^[A-Za-z0-9_.:-]{1,64}$/` 허용 목록으로 검증합니다.
- `[data-admin-diagnostics]` 및 `AwxChatTraceUi.enabled()` 게이트와 `ChatEvidenceGraph.view()` 공개 계약이 그대로 유지됩니다.
- `.chat-mechanism-node` 최소 터치 영역 `44px`, 테두리 대비 `#7b96c9` (`>= 4.5:1`), `prefers-reduced-motion`, `@media (forced-colors: active)` 선택 표식을 충족합니다.

## 4. 면접 시연 및 재현

1. `/chat` 시작 화면에서 개념 시연을 연 뒤 `범위 확장`을 선택합니다. 브라우저 네트워크 탭에서 선택으로 인한 API 요청이 0개인지 확인합니다.
2. 검증용 환경에서 시점에 무관한 개념 질문을 제출합니다. 경로가 `DIRECT_ANSWER`로 관측되면 검색 생략과 모델 답변을 따로 확인합니다. 출처가 필요한 질문은 새 답변의 검색 결과, 실제 인용, 실행 지도를 대조하고 같은 소유자로 이력을 다시 엽니다.
3. 여러 홉을 입증해야 하는 관계 질문의 경우, 해당 요청 범위에서 승인한 그래프 원본을 준비합니다. 모델 문맥에 전달된 관계와 최종 답변의 해당 문장·인용을 비교합니다. 그래프 실행 또는 검색 적중만으로 인용 연결을 입증할 수 없습니다.
4. 모델 호출 없이 직접 답변, 검색 생략, 대체 경로 및 미관측 표시를 재현하려면 아래 합성 검사를 실행합니다.

```powershell
node --test scripts/chat_ui_orchestration_projection_tests.js scripts/chat_ui_orchestration_interaction_tests.js
```
