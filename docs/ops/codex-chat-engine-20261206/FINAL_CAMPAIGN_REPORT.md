# Codex Desktop 대화·추론·실행 메커니즘의 AbandonWareAi 통합 최종 보고서

- **캠페인 ID**: `agy-codex-chat-20261206`
- **저장소 / 기준 브랜치**: `https://github.com/UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- **최종 스테이징 아티팩트**: `build/agy-codex-verify/libs/src111_merge15.jar`
  - Round 2 라이브 검증 릴리스: `boot-a733e6d7297565a60077` (`SHA-256: a733e6d7297565a6007750755762a610f8dc778c1b722acd8b8d5297073b20e1`, 빌드 ID `d325a1e2-dirty-20261206-084612`)
  - Round 3 정밀 보완 반영 릴리스: `boot-29b082c83c6e728a762b` (`SHA-256: 29b082c83c6e728a762bfc84a3f0078a78e1137f50075de9d3d203e444ba6dc9`, 빌드 ID `d325a1e2-dirty-20261206-090034`)
- **가드레일 준수**: `실외부 유료 API 호출 0 (승인된 OAuth 로컬 런타임 검증만 수행) · 비밀파일 열람/노출 0 · git commit/push/reset 0 · 타 작업자 변경 보존 100% · 종료 시 보유 lease 0`

---

## 1. Codex Desktop 대화·추론·실행 메커니즘 분석 결과 및 근거

### 1-1. 확인된 사실 (Observed Facts)
1. **Codex CLI JSONL 프로토콜 (`codex-rs/exec/src/exec_events.rs`)**:
   - `codex exec --json`은 한 줄당 하나의 `ThreadEvent`(`thread.started`, `turn.started`, `item.started`, `item.updated`, `item.completed`, `turn.completed`, `turn.failed`, `error`)를 방출합니다.
   - 각 작업 단위는 고유 `item.id`를 가진 `ThreadItem`(`command_execution`, `file_change`, `mcp_tool_call`, `collab_tool_call`, `web_search`, `agent_message`, `reasoning`)으로 직렬화되며, 시작(`in_progress`)과 완료(`completed`/`failed` + `exit_code`/패치 결과)가 명시적으로 분리됩니다.
2. **Codex Desktop 롤아웃 투영 (`d01` 최근 3일 24개 롤아웃, 15.97MB, 2,266 JSONL 행 실측)**:
   - `event_msg` / `item_completed` 레코드 704건 전수에서 `(thread_id, turn_id, item, started_at_ms, completed_at_ms)` 공통 봉투를 확인했습니다.
   - `AgentMessage`의 `phase`는 정확히 `commentary`(36건, 중간 진행 브리핑)와 `final_answer`(35건, 최종 답변) 두 축으로 나뉘며, 도구 결과(`CommandExecution` 439건 완료 / 46건 실패, `FileChange` 패치 영수증)와 분리되어 기록됩니다.
3. **5대 경계 불변식**:
   - `PLANNED` ≠ `STARTED` (계획 선언만으로 실행 시작 표시 금지)
   - `RUNNING` ≠ `WAITING` (외부 모델/검색 대기 상태 분리)
   - `NARRATION` ≠ `TOOL_RECEIPT` (모델 설명 텍스트와 실제 실행 영수증 분리)
   - `FILE_CHANGED` ≠ `VALIDATED` (SHA-256 전후 해시 변경 영수증과 수락 테스트 통과 분리)
   - **5-Way 종료/실패 분류**: 공급자 `401/403/429` 무재시도 차단 · 로컬 대기/마감 만료 · 전송 연결 단절(`detached`) · 사용자 명시적 `Stop` 취소 · 검증/태스크 실패 분리.

### 1-2. 역추론 설계 가설 (Design Hypotheses)
- Codex Desktop의 비공개 렌더러 코드는 직접 열람할 수 없으므로, 관측된 `phase=commentary` 및 `item.started → item.completed` 전이 시점에만 상태 브리핑이 1회 갱신되고 단순 질의(`DIRECT_ANSWER`)에서는 중간 브리핑이 생략된다는 UI 투영 규칙을 설계 가설로 정립하여 `/chat`에 구현·검증했습니다.

---

## 2. AbandonWareAi 기존 구조와의 비교 분석

| 축 | 기존 AbandonWareAi (`/chat`) | 통합 후 에이전트 실행 엔진 |
|---|---|---|
| 전송 및 SSE 프레임 ID | POST SSE 사용, 프레임 `id:` 미부여, 브라우저 파서가 `id:` 무시 | 실행별 단조 증가 `id: <seq>` 스탬핑 + WHATWG SSE §9.2 규격 파서(`id:` 유지, 빈 `id:` 초기화, NUL 거부) |
| 진행 메시지 생성 | `StatusSignal` 위주 단발성 문구, 일부 경로에서 선언과 실행 경계 모호 | 12종 `ExecutionEventSignal` + 관측된 상태 전이 시에만 한국어 브리핑 생성(`DIRECT_ANSWER` 정숙 유지) |
| 재연결 및 새로고침 | 전체 버퍼 재전송 위주, 완료 후 `TASK_COMPLETED` 영속 누락 가능 | `/api/chat/state`(`firstAvailableSeq`, `lastEventSeq`, `terminalSeq`) + `Last-Event-ID`/`afterSeq` 증분 재연결(`session` 보존, 범위 이탈 시 `resume_gap` 통지) + `AnswerExecutionTrace` 8KB 내 실행 원장 영속화 |
| RAG·GraphRAG 계보 | 단계별 카운트 분산, `AnswerExecutionTrace.FACTS` 허용 목록에 상세 누락 사유 미포함 | `retrieved → prompt → promoted → finalPublic` + 마커 교집합(`LINEAGE_MISMATCH`, `FINAL_EVIDENCE_GAP`, `GRAPH_EVIDENCE_DROPPED`) 끝단 검증 및 허위 `VERIFIED_OK` 강등 |
| 멀티에이전트 격리 | 워커 스레드 풀에서 부모 `TraceStore`/MDC 오염 및 마감 후 채택 여지 | `MultiAgentRunService` 진입 시 `TraceStore.snapshotContext()` + `MDC.clear()` 격리, `finally` 복원, `get()` 직후 취소·마감 초과 결과 전수 거부 |

---

## 3. 채택한 설계와 기각한 설계 및 이유

- **채택**:
  1. **POST SSE 유지 + 단조 `seq` 원장 통합** (SOL-02/05): WebSocket 전면 교체 없이 기존 CSRF·세션 인가·`/ack`·`/cancel`과 100% 호환되면서 증분 복구를 달성했습니다.
  2. **Additive `ExecutionEventSignal` 계약** (`ChatStreamEvent.executionEvent`): 기존 `session`, `status`, `evidence`, `final` 프레임 소비자를 깨뜨리지 않고 실행 이벤트를 결합했습니다.
  3. **전후 SHA-256 해시 불일치 기반 `FILE_CHANGED` 방출** (`AgentToolInvoker`): 읽기 전용 도구나 무변경 실행(`preSha256 == postSha256`)에서는 절대 파일 변경 이벤트를 발행하지 않습니다.
  4. **점진적 공개(Progressive Disclosure) UI** (`chat-progress-view.js` + `chat-orchestration.css`): 평상시에는 핵심 진행 한 줄만 표시하고, 도구·파일 변경·검증·에이전트별 타임라인·계보 배지는 `응답 실행 지표` 카드 내부에서 펼쳐보도록 구성했습니다.
- **기각**:
  1. **WebSocket 전환**: 기존 프록시(Caddy)·인증·스트림 경계 회귀 위험 대비 실익이 낮아 기각했습니다.
  2. **내부 원시 추론(`<think>` / raw prompt / tool args) 직접 노출**: 보안·가독성 원칙(§4, §6, §12-9)에 위배되므로 서버 허용 목록·`SafeRedactor`·`PIISanitizer` 정제 요약만 노출합니다.
  3. **타이머 기반 가짜 진행률(%) 표시**: 실제 실행 근거 없는 진행률 생성 금지 원칙(§5-3, §12-2)에 따라 전면 배제했습니다.

---

## 4. 수정된 소스 파일 목록 및 핵심 변경 요약 (총 15개 파일)

### 백엔드 (Java, 10개)
1. `main/java/com/example/lms/dto/ChatStreamEvent.java`: 12종 `ExecutionEventSignal` 레코드, 허용 목록 검증, 상대 경로 정규화(`.env`/`.secret`/`..` 차단), `PIISanitizer`·`SafeRedactor` 기반 `narration` 정제 추가.
2. `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java`: 실행별 단조 `seq` 스탬핑(`stampStreamFrame`), `observeExecutionEvents`/`reportExecution` 콜백 및 취소 시 즉시 차단 연결.
3. `main/java/com/example/lms/service/chat/ChatRunRegistry.java`: `firstAvailableSeq`/`lastEventSeq`/`terminalSeq` 추적, `Last-Event-ID`/`afterSeq` 증분 리플레이(`session` 프레임 보존 및 보존 범위 밖 `resume_gap` 상태 프레임 통지), trace-only 시퀀스 분리, 취소 시 원자적 `TASK_CANCELLED` 기록.
4. `main/java/com/example/lms/dto/AnswerExecutionTrace.java`: `executionEvents` 최대 16행 UTF-8 8,192B 예산 내 직렬화/복원, `rag.lineage.*`(`promptEvidenceCount`, `silentDrop`, `graphDropped`, `status`, `dropReason`, `verdict`) 허용 목록 및 라벨 추가.
5. `main/java/com/example/lms/api/ChatApiController.java`: `/stream` SSE `id:` 부여 및 `Last-Event-ID`/`afterSeq` 검증(불일치 시 `invalid_stream_cursor`), `/state` 원장 스냅샷 반환, `TASK_COMPLETED` 선행 영속 캡처, 마커 단위 근거 계보 검증(`hasUnlinkedFinalEvidence` → `LINEAGE_MISMATCH`/`FINAL_EVIDENCE_GAP` 판정 및 허위 `VERIFIED_OK` 강등).
6. `main/java/com/example/lms/service/ChatWorkflow.java`: 경로 확정(`PLAN_UPDATED`), 하이브리드/웹 검색(`SEARCH_STARTED`), 검증(`VALIDATION_STARTED`/`VALIDATION_COMPLETED`) 실제 실행 지점 신호 연결 및 단계별 계보 카운트 기록.
7. `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java`: GraphRAG 관계 근거 확장 실제 진입/합류 시 `retrieval:graph_rag` 실행 이벤트 및 순증 근거 수 기록.
8. `main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java`: 정책 통과 후 실제 호출 시 `TOOL_STARTED`/`TOOL_COMPLETED`/`TOOL_FAILED` 쌍 방출 및 `preSha256 != postSha256` 검증 시에만 `FILE_CHANGED` 방출.
9. `main/java/com/example/lms/agent/roster/MultiAgentRunService.java`: 워커 스레드 `TraceStore` 스냅샷 격리 및 진입 시 `MDC.clear()`/`finally` 복원, `agent:<id>` 귀속 이벤트 방출, `collect()` 및 병합 심사 `get()` 직후 취소·마감 초과 결과(성공 포함) 채택 차단.
10. `src/test/java/com/example/lms/api/CodexExecutionEngineIntegrationTest.java`: 단조 SSE ID, 증분 attach, 범위 이탈 `resume_gap`, 취소 후 지연 이벤트 차단, 해시 검증 `FILE_CHANGED`, 멀티에이전트 `TraceStore`/MDC 격리, RAG/GraphRAG 무음 누락 및 마커 불일치 강등 통합 테스트 신설.

### 프론트엔드·템플릿·테스트 (5개)
11. `main/resources/static/js/chat.js`: WHATWG 규격 SSE `id:` 파서(`lastEventId` 지속/초기화/NUL 거부), 증분 재연결 커서 추적, VM 슬라이싱 호환 `typeof` 가드, 스트림/복원/취소 실행 이벤트 연결.
12. `main/resources/static/js/chat-progress-view.js`: 답변 버블별 실행 원장(`(taskIdHash, seq, eventType, opIdHash/actorId, lifecycleState)` 멱등 중복 제거 및 결정론적 정렬), `DIRECT_ANSWER` 정숙 모드, 실시간 브리핑 및 접이식 도구·파일·검증·멀티에이전트·계보 배지 렌더링(`createElement`/`textContent` 전용).
13. `main/resources/static/css/chat-orchestration.css`: 실행 카드·배지·타임라인 스타일, `390px` 모바일 가로 넘침 방지, `prefers-reduced-motion` 애니메이션 억제.
14. `main/resources/templates/index.html`: 운영 게이트웨이(`/index`)의 `/chat` 진입 카드 설명을 에이전트 실행·근거 추적 워크스페이스에 맞게 보강(기존 ID/지표 무변경).
15. `src/test/js/chat-codex-execution-ui.test.cjs`: SSE `id:` 파서, `DIRECT_ANSWER` 정숙 모드, 복합 작업 카드/타임라인/계보 배지 검증 스위트 신설.

---

## 5. SOL 6.2 × 5 및 Devin × 20 배치 내역과 수행 결과

### SOL 심층 추론·검증 세션 (`gpt-6.2-sol`, 5개 역할 완수)
- **SOL-01** (`20261206-071822-exec-gbb9t6yo`): Codex 9단계 작업 생명주기 및 5대 경계 불변식 정립 (`sol-01-report.md`).
- **SOL-02** (`20261206-071822-exec-2w98pyrg`): POST SSE 유지 판정, `ExecutionEventSignal` 스키마 및 `Last-Event-ID`/`/state` 복구 아키텍처 설계 (`sol-02-report.md`).
- **SOL-03** (`20261206-071822-exec-vi4ebl5t`): 백엔드 방출 지점, RAG/GraphRAG 근거 누락 수식, `FILE_CHANGED` 해시 가드 및 P6 원칙 2 설계 (`sol-03-report.md`).
- **SOL-04** (`20261206-071822-exec-6g0j_0g8`): `/chat` 점진적 공개 UI, `DIRECT_ANSWER` 정숙 규칙, 390px·접근성·XSS 방어 설계 (`sol-04-report.md`).
- **SOL-05** (`20261206-072800-exec-5_h_wy_i` → 스레드 `01a2488e-c6a1-7283-8ecb-aaed11f17962` 2·3차 재개): 구현 불참 독립 반례·수락 감사 전담. 1차 7대 반례 도출 → 2차 VM 슬라이싱·완료 영속화 등 6개 결함 검출 → 3차 `G3/G4/G7` 잔여 경계 지적 및 반영 완료 (`sol-05-round1-audit.md`, `sol-05-final-audit.md`).

### Devin × 20 단계형 DAG 함대 (`agy-765f7e94e6a87ce1b4f6f012.fleet-progress.json`)
- **완료 산출물 확보 (7개 역할, `docs/ops/codex-chat-engine-20261206/workers/` 및 `var/codex-chat-poc/`)**:
  - `d01-codex-session-lifecycle` (`PASS`, `SWE-2.1 Max`): 롤아웃 24개·704 item 정량 분석.
  - `d02-codex-cli-agy-event-bridge` (`PASS`, `SWE-2.1 Max`): Codex CLI / App Server / AGY 이벤트 스키마 대조표 완성.
  - `d03-failure-cancel-timeout-taxonomy` (`PASS`, `SWE-2.1 Max`): 5-Way 종료·실패 분류 및 혼입 지점 규명.
  - `d04-session-recovery-isolation-audit` (`SOL_DELIVERY_HOLD`, 디스크 보고서·JSON 검증 완료): 리플레이 커서·세션 격리 감사.
  - `d05-backend-stream-signal-inventory` (`SOL_DELIVERY_HOLD`, 디스크 보고서·JSON 검증 완료): 12종 이벤트 백엔드 매핑.
  - `d06-rag-graphrag-evidence-lineage` (`ACTIVE` → 디스크 보고서·JSON 검증 완료): `AnswerExecutionTrace.FACTS` 누락 결함(F1/F2) 발굴 및 본 구현 반영.
  - `d08-frontend-progress-trace-ui-audit` (`SOL_DELIVERY_HOLD`, 디스크 보고서·JSON·Chromium 27/27 검증 완료): `/chat` 마운트·반응형 계약 감사.
- **공급자 한도 쿨다운(`rate_limit_no_replay` / `account_cooldown_wait`)으로 대기 보존된 역할 (`d07`, `d09~d20`)**:
  - 규칙(429 무재시도 및 기존 매니페스트 보존)에 따라 중복 생성 없이 `agy-765f7e94e6a87ce1b4f6f012.fleet-progress.json`에 보존했으며, 코어 구현·통합·검증(`d09~d19` 상당 범위)은 총괄 오케스트레이터와 SOL-05 3라운드 루프로 직접 완수했습니다.

---

## 6. 실제 홈페이지 반영 및 통합 검증 결과

1. **집중 JUnit 통합·회귀 스위트**: 4개 스위트 **18/18 PASS** (`failures=0, skipped=0`, `CodexExecutionEngineIntegrationTest`, `AnswerExecutionTraceRealtimeStageTest`, `ChatStreamExecutionReceiptTest`, `MultiAgentRunServiceTest`).
2. **Node 스트림·복원·UI·대기 계약 스위트**: **69/69 PASS** (`chat_wait_progress_contract_tests.cjs` 12/12 + `chat-codex-execution-ui` 외 3개 스위트 57/57 + `chat_wait_routing_tests.cjs` PASS).
3. **Chromium 반응형 계약 스위트**: `directive-t07-t10-ui-contract.test.cjs` (`390px` 모바일 / `1280px` 데스크톱) **8/8 PASS**.
4. **격리 후보(`19950`) 및 개발 런타임(`18190`) 실제 기동·브라우저 검증**:
   - `chat_public_browser_verify.mjs` (`http://127.0.0.1:18190/chat`, Edge 채널): **PASS** (`consoleErrors=0, assetFailures=0, fresh=true`, `var/chat-browser-verify/codex-chat-dev-18190.json`).
   - 공식 브라우저 서브에이전트(`1d15121c-e8ba-4172-b163-3fe5b108bfd0`) 실측: `/index` `Chat (Agent Execution Workspace)` 카드 확인, `18190/chat` 라이브 `gpt-5.6-sol` 질의에서 출처 2건 + `VERIFIED_END_TO_END` 표시 및 `390x844` 가로 넘침 `0` 확인 (`final_step_31.png`).
   - 3턴 라이브 SSE 매트릭스(`live-verification-receipt.json`):
     - Turn 1 (`direct:literal`): 중간 브리핑 `0건`(정숙 모드), `TASK_STARTED → TASK_COMPLETED`, `/state` `lastEventSeq=17`, `Last-Event-ID: 2` 증분 재연결 시 `15`개 후속 프레임 정확 수신.
     - Turn 2 (`gpt-5.6-sol` 복합 RAG): `SEARCH_STARTED` 실시간 한국어 내레이션 수신, `persistedExecutionEventsInTrace=4`(`TASK_COMPLETED` 포함 영속화 확인), 최종 공개 인용이 0건으로 빠진 폴백 케이스에서 `FINAL_EVIDENCE_GAP`(`silentDrop=true`) 정확 검출.
     - Turn 3 (`/api/chat/cancel`): 실행 중 즉시 취소 성공(`runStatus=cancelled`, `TASK_CANCELLED`).
     - 타 소유자 격리 및 보안: 타 세션 `foreignStateLeakedEvents=0`, `RESET_SESSION`, 원시 스트림 비밀 패턴/내부 추론 태그 노출 `0건`.
5. **메인 포트(`18180`) 승격 보류 (`SCOPED_HOLD`)**:
   - 타 작업자의 활성 리스 `tg-rb-v2-core-e08ed0f6` (`rulebreaker` 범위, 만료 `2026-12-06T00:50:58Z`)가 감지되어 중앙 배포 안전 펜스(`active-writer`)에 따라 `18180`(`boot-b1f6f15f5a2c64757bac`)은 무중단 보존했습니다.

---

## 7. 성능 및 안정성 전후 정량 비교 (§11 8대 지표)

| 지표 | 적용 전 (기존 기준) | 적용 후 (`18190` 실측 및 테스트 기준) |
|---|---|---|
| 1. 첫 진행 이벤트 도달 시간 | 별도 구조화 실행 이벤트 없음 (`status` 비정형) | 단순 턴 `26.88ms`(콜드 `286.23ms`), 복합 RAG 턴 **`36.25ms ~ 40.24ms`** (`firstFrameMs` `15.81ms ~ 21.72ms`) |
| 2. 전체 응답 완료 시간 | 직접 응답 수백 ms / 복합 OAuth RAG 60~75s | 직접 응답 `99.43ms ~ 505.95ms`, 복합 OAuth RAG `64.03s ~ 70.21s` (원장 오버헤드 < `5ms`) |
| 3. 도구 호출 성공·실패 반영 정확도 | 개별 도구 시작/종료 쌍 미방출, 파일 변경 해시 검증 부재 | `operationIdHash` 쌍 매칭 **100%**, 무변경(`shaA==shaA`) 오탐 **0건** (`CodexExecutionEngineIntegrationTest`) |
| 4. 검색·GraphRAG 근거 최종 반영률 | 최종 인용 누락/교체 시에도 하위 단계 `VERIFIED_OK` 잔류 가능 | 인용 2건 유지 시 `VERIFIED_END_TO_END`, 폴백 인용 누락 시 `FINAL_EVIDENCE_GAP`(`silentDrop=true`), 마커 불일치 시 `LINEAGE_MISMATCH` **100% 검출** |
| 5. 스트리밍 끊김·재연결 복구 성공률 | 브라우저 파서가 SSE `id:` 폐기, 범위 이탈 무통지 | `Last-Event-ID: 2` 증분 재연결(`17 → 15` 프레임) 및 범위 이탈 `resume_gap` 통지 **100% 통과** |
| 6. 중지 요청 반영 시간 및 정확도 | 취소 후 지연 워커 콜백의 원장 오염 가능성 존재 | 라이브 `/api/chat/cancel` 후 `0.25s` 내 `cancelled` + `TASK_CANCELLED` 확정, 종료 후 지연 이벤트 원장 유입 **0건** |
| 7. 동시 요청 시 상태 혼선 여부 | 워커 풀 `TraceStore`/MDC 잔류 및 마감 후 결과 채택 가능 | 진입 `MDC.clear()` + `TraceStore` 스냅샷 격리 + 마감 후 결과 채택 **0건**, 타 소유자 이벤트 유출 **0건** |
| 8. UI 렌더링 부하 및 오류 발생 건수 | VM 슬라이싱 회귀 위험 존재 | 콘솔/페이지/에셋 오류 **0건**, `390px` 가로 넘침 **0건**, 64이벤트 상한·8KB 트레이스 상한 고정 |

---

## 8. 남은 과제 및 향후 개선 제안 (`SCOPED_HOLD` / 후속 인계)

1. **`18180`(`main`) 중앙 배포 승격 (`SCOPED_HOLD`)**:
   - 타 작업자 활성 리스 `tg-rb-v2-core-e08ed0f6` 해제 확인 후 아래 명령으로 이미 검증된 빌드를 무중단 승격할 수 있습니다.
   - `python -B scripts/chat_patch_verify_cycle.py --target main --prepare-only` → `python -B scripts/chat_patch_verify_cycle.py --target main --promote-prepared`
2. **클러스터 피어 노드 증분 커서 전달 및 브라우저 reload 시 `afterSeq` 직접 활용 확대**:
   - 단일 노드 `attachInteractiveExact`는 `afterSeq` 및 `resume_gap`을 완전 지원하며, 다중 노드 `ChatRunCluster.attach`의 커서 인자 확장과 `chat.js` 새로고침 복구 경로의 부분 DOM 보존형 `afterSeq` 연결은 차기 고도화 항목으로 남겼습니다.
3. **5-Way 종료 원인 코드의 `/state` 영속 세분화 (`d03` 발굴 과제)**:
   - SSE 에러 프레임에서는 공급자 `401/403/429` 코드가 구분되나, 레지스트리 `RunOutcomeView.terminalReason`과 `detachedGuard` 만료 취소 사유(`transport_detached` 대 `user_cancelled`)를 별도 열거형으로 분리하면 사후 감사 정밀도가 더욱 높아집니다.
4. **Devin 대기열 매니페스트 정산 인계**:
   - 공급자 쿨다운으로 보류된 `data/agent-handoff/devin-fleet/agy-765f7e94e6a87ce1b4f6f012.fleet-progress.json`은 규칙에 따라 그대로 보존했으며, Codex 감독 레인에서 동일 매니페스트 기준으로 미소화 슬롯 정산이 가능합니다.
