<!-- SOL Role: sol-3 | Model: gpt-6.2-sol | Effort: high | Thread: 01a24e23-cab0-7da1-81f2-f1060865537f -->

## SOL-03 홈페이지 · 실행 영수증 · 저장 Trace 검증 계약

지정된 다섯 파일의 줄 범위에서 저장 허용 목록, HTML 투영, 실행 이벤트 처리, 상세 Trace 연결 지점을 확인했다. **서버 소유 공지 코드 5개와 한국어 문구 원문은 지정 범위에서 확인되지 않았다.** 정확한 5개 매핑의 수락에는 서버의 `userNoticeCode → 한국어 원문` 표 또는 코드와 원문을 함께 담은 `ExecutionEventSignal` fixture 5건이 필요하다.

### 1. 저장 영수증 허용 목록과 8,192B 상한

아래 11개 키를 `AnswerExecutionTrace.FACTS`에 각각 추가하고, `executionTrace.facts`에 동일한 키로 저장한다. [AnswerExecutionTrace.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:169)

| 정확한 키 | 검증 계약 |
|---|---|
| `timeBudget.policy.decision` | 서버 결정 코드 허용값 |
| `timeBudget.policy.causeClass` | 서버 원인 분류 코드 허용값 |
| `timeBudget.policy.pivotReason` | 서버 전환 사유 코드 허용값 |
| `timeBudget.policy.userNoticeCode` | 서버 공지 코드 5개만 허용 |
| `timeBudget.policy.elapsedMs` | `TYPED_LONG_FACTS` · 경과 ms |
| `timeBudget.policy.budgetMs` | `TYPED_LONG_FACTS` · 예산 ms |
| `timeBudget.policy.remainingMs` | `TYPED_LONG_FACTS` · 남은 ms |
| `timeBudget.policy.reserveMs` | `TYPED_LONG_FACTS` · 예약 ms |
| `timeBudget.policy.cumulativeWorkMs` | `TYPED_LONG_FACTS` · 누적 작업 ms |
| `timeBudget.policy.routePath` | 서버가 정의한 경로 형식과 허용 경로 ID만 수용 |
| `timeBudget.policy.duplicateRewardSuppressed` | `TYPED_BOOLEAN_FACTS` · JSON 불리언 |

- 코드 4종은 `DYNAMIC_RAG_LABELS`의 기존 필드별 허용값 패턴을 따른다. `routePath`는 서버 직렬화 형식을 확인한 뒤 해당 형식으로 제한한다. 원문 쿼리, URL, 자격증명, 자유문은 제외한다. [AnswerExecutionTrace.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:93)
- 11개 유효 값과 기존 facts·stages·searches가 함께 있는 포화 fixture를 직렬화한다. **영수증 전체 UTF-8 크기 ≤ 8,192B**, 공급된 11개 유효 값의 저장·복원 일치, 숫자 `0`과 불리언 `false` 보존을 모두 확인한다. 지정 범위에서 확인한 것은 `MAX_BYTES` 선언이며, 포화 상태의 보존 동작은 실행 검증 항목이다. [AnswerExecutionTrace.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:86)

### 2. 홈페이지의 한국어 공지 5개

- 각 케이스의 기대값은 **서버 코드·한국어 원문 1쌍**이다. 실시간 화면은 같은 실행에 귀속된 `ExecutionEventSignal`의 승인된 코드 또는 그 신호에 실린 서버 원문을 사용한다. 저장 이력은 같은 답변의 `executionTrace.facts["timeBudget.policy.userNoticeCode"]`로 동일한 원문을 복원한다. 두 경로의 표시 문구를 각 fixture의 원문과 글자 단위로 비교한다.
- 현재 이벤트 정규화는 `reasonCode`와 `narration`을 읽는다. `reasonCode`를 공지 코드로 사용할 경우 서버가 동일한 코드 집합을 보낸다는 계약이 필요하다. `userNoticeCode`를 별도 필드로 보낼 경우 정규화와 원장에 명시적으로 전달한다. `TASK_COMPLETED`의 기존 병합은 `verdict`와 근거 건수만 같아도 후속 이벤트를 생략하므로, **공지 값만 달라지는 최종 이벤트**도 검증한다. [chat-progress-view.js](C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-progress-view.js:87)
- 누락·미등록 코드, 타 답변 신호, 신호 없는 경과 시간에서는 정책 공지 5종이 모두 미표시여야 한다. `chat-request-budget-ms`는 서버가 렌더링한 요청 예산 값이다. 이 값과 클라이언트 타이머, 경로, 일반 오류 상태에서 정책 문구를 생성하는 경로는 수락 실패다. [ChatUiViewConfig.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/config/ChatUiViewConfig.java:157)

### 3. 운영자 상세 Trace와 저장 이력

- `chat-mechanism-projection.js`는 해당 답변의 `fields.executionTrace.facts`에서 11개 키를 읽고 허용값과 타입을 검증한다. 경과·예산·잔여·예약·누적 작업은 각각 저장된 ms로 표시한다. 경로와 중복 보상 억제 여부도 저장 값에 귀속한다. 실시간 부분 업데이트는 같은 답변의 직전 관측값을 이어받을 수 있다. 저장 복원은 복원된 영수증을 기준으로 하고 누락 값은 생략하거나 `미관측`으로 표시한다. [chat-mechanism-projection.js](C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-mechanism-projection.js:115)
- `chat-trace-ui.js`의 `upsertSummary`가 영수증을 받아 프로젝터에 전달하고 실시간 `capture`와 이력 `restore`에서 같은 정책 값을 보여주는지 확인한다. 운영자 상세 표시는 서버가 부여한 진단 읽기 권한에 귀속한다. 일반 세션은 기존 답변 Trace의 열기·닫기와 이력 복원을 사용할 수 있어야 한다. 권한별 화면과 새로고침 후 복원에서 각각 확인한다. [chat-trace-ui.js](C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat-trace-ui.js:562), [ChatUiViewConfig.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/config/ChatUiViewConfig.java:169)

`LOOP_CHECKS`는 계약 산출물 기준이다. 키·타입, 바이트 상한 수락 조건, 홈페이지 귀속, 상세 Trace·복원 계약을 작성했다. 서버 코드와 문구 5쌍의 대조는 미확인이다.

LOOP_CHECKS: 4/5