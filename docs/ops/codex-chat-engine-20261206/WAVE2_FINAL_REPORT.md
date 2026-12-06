# [2차 고도화 완료 보고서] AbandonWareAi 에이전트 대화·실행 엔진 완성 및 운영 통합 (Wave 2)

- **작성 시각**: `2026-12-06 KST`
- **총괄 오케스트레이터**: Antigravity Desktop (`agy-codex-chat-w2-20261206`)
- **기준 브랜치 / 커밋**: `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (기존 작업자 변경·스테이징 보존, 종료 시 당사 보유 리스 `0개`)
- **독립 수락 판정 (`SOL-05`)**: **`FINAL_ACCEPTANCE_VERDICT — ACCEPTED`** (`LOOP_CHECKS: 3/3`, 스레드 `01a248d3-837e-7422-9279-e24a2aff1426`, 증빙: `data/agent-handoff/agy-campaigns/agy-codex-chat-w2-20261206/sol-05-final-accepted-r4.md`)

---

## 1. 캠페인 실행 구조 요약 (Cycle 1 ~ Cycle 7)

1. **Cycle 1 (기준선·매니페스트·보류 복구)**:
   - 1차 매니페스트(`data/agent-handoff/devin-fleet/agy-765f7e94e6a87ce1b4f6f012.fleet-progress.json`)의 산출물 확보 역할(`d01~d06`, `d08`)과 공급자 제한 보류(`d07`, `d09~d20`) 및 `SOL_DELIVERY_HOLD` 차이를 전수 분리·보존.
   - 2차 매니페스트(`data/agent-handoff/devin-fleet/waves/agy-codex-chat-w2-20261206.fleet-progress.json`)에서 Devin 20역할(`w2-d01~w2-d20`)을 등록해 **13/20 `COMPLETED/ACCEPTED` (`w2-d01~w2-d13`), 7 `QUEUED` (`0 FAILED`, `0 RATE_LIMITED`)** 산출물을 회수·통합.
2. **Cycle 2 & Cycle 3 (`SOL 6.2 × 5` 심층 설계 및 교차 반례 검증)**:
   - `SOL-01`~`SOL-04` 독립 분석(`sol-01-report.md`~`sol-04-report.md`) 후 `SOL-05`가 설계 단계 반례 감사(`sol-05-design-audit.md`)를 수행하여 무상태 피어 증분 프록시, 중요 마일스톤 보존 압축, 5원 종료 원인 분류, RAG/GraphRAG 정확한 인용 계보 조인 규약을 확정.
3. **Cycle 4 & Cycle 5 (백엔드·프런트엔드 16개 파일 선택적 구현 및 집중 테스트)**:
   - 백엔드 10개 + 프런트엔드 3개 + 검증 스위트 3개 파일에 비겹침 리스로 적용.
   - Node **89/89 PASS**, Python 배포-검증 스위트 **47/47 PASS**, Gradle JUnit **408/408 PASS** (`prepare-only`) + **325/325 PASS** (실시간·멀티에이전트·가드 스위트) + **30/30 PASS** (`CodexExecutionEngineIntegrationTest` 15/15 + `ChatRunDetachedGuardTest` 15/15).
4. **Cycle 6 (`SOL-05` 4라운드 독립 코드·런타임 반례 감사 및 완전 수렴)**:
   - Round 1~3에서 발견된 미세 경계(피어 `503` `/state` 복구, `evictedKeys` 기반 `omittedCount` 안정화, `graphPromotedMarkers` 정확 조인, ACK 결합 후속 질문 큐, 커밋-온-에밋 SSE 스탬핑, 비순차 프리-스탬프 `N`/`N+1` 단조 승격 및 `emitStampedSse` 직렬화)를 전수 수정·검증하여 Round 4에서 **`ACCEPTED` (`3/3`)** 획득.
5. **Cycle 7 (`main` `18180` 안전 승격·라이브 검증·협동 재승격 티켓)**:
   - Wave 2 릴리스 `boot-4365366f898af0dcbcd5`(`jarSha256: 4365366f898af0dcbcd50227b25cac96a5c0b4a2ed19930aab3b6fcc529dddc8`)를 `18180` 및 공개 `https://abandonwareai.kro.kr/chat`에 안전 승격 완료(`var/chat-vibe-refresh/cycles/cycle-20261206-020623-c7df47/receipt.json`).
   - 후속 R3/R4 마이크로 패치분은 공유 체크아웃의 외부 병렬 작업 리스(`adaptive-arch-20261206-3a63eac3`, `agy-constraint-routing-w2b-20261206-c598cc4b`)를 침범하지 않도록 `DEMO1-COOP-VERIFY-RAILS.md`에 따라 `writer-check`(`cycle-20261206-023442-8f0a12`) 및 지속성 협동 재승격 티켓(`cv-1f904930782640e4`, `WAITING_FOR_RUNNER` / `APPLIED_PENDING_VERIFICATION`)으로 안전 등록.

---

## 2. 핵심 구현 상세 (16개 파일)

1. **클러스터 피어 SSE 증분 복구 및 커밋-온-에밋 단조 커서 (`ChatRunCluster.java`, `ChatRunClusterController.java`, `ChatRunRegistry.java`, `ChatApiController.java`)**:
   - 피어 서명 HMAC v2에 `afterSeq`를 결합(`v2|action|sessionId|runToken|afterSeq|ts`)하고 무버퍼 스트리밍 프록시 및 `openingSessionFrame` 핀 고정 구현.
   - `stampStreamFrame`은 프레임 ID 예약과 불변 페이로드 바인딩만 수행하고, `run.sink.tryEmitNext` 수락 시점에만 `lastEventSeq`·`retainedFrames`·`executionEvents`를 커밋(`commitEmittedFrameUnderGate`).
   - 비순차 프리-스탬프(`N`, `N+1` 예약 후 `N+1` 선방출) 도착 시 `prepareFrameForEmitUnderGate`가 `++run.nextFrameSeq`(`> lastEventSeq`)로 단조 승격하며, `ChatApiController.emitStampedSse`가 `synchronized (sink)`로 스탬프·방출을 직렬화.
2. **5원 실패·종료 원인 분류 및 중요 마일스톤 보존 압축 (`ChatRunRegistry.java`, `AnswerExecutionTrace.java`, `MultiAgentRunService.java`)**:
   - `/state` 및 영속 트레이스에 `terminalCategory`(`NONE`, `CANCELLATION`, `TRANSPORT_DISCONNECT`, `TIMEOUT`, `PROVIDER_QUOTA_AUTH`, `UPSTREAM_MODEL_FAILURE`, `PERSISTENCE_FAILURE`) 및 `terminalCause` 제공.
   - 512 SSE 링버퍼 / 64 실행 원장 / 16 및 8,192B 영속 트레이스 / 64 UI 타임라인 전 구간에서 `PINNED_MILESTONE_EVENTS`(`TASK_STARTED`, `PLAN_UPDATED`, `EVIDENCE_FOUND`, `FILE_CHANGED`, `TOOL_FAILED`, `VALIDATION_COMPLETED`, `TASK_COMPLETED`, `TASK_CANCELLED`)를 우선 보존하고 정확한 `omittedExecutionEventCount` 기록.
   - 멀티에이전트 `race` 모드 패자 스레드에 `SKIPPED` (`race_cancelled`) 신호를 부여하고 승자 확정 후 패자의 지연 `TOOL_COMPLETED` 방출 차단.
3. **RAG·GraphRAG 계보 정합성 및 경계 복구 (`ChatApiController.java`, `ChatWorkflow.java`, `ChatRelationEvidenceStep.java`, `FactVerifierService.java`)**:
   - `firstBrokenStage`(`NONE`, `RETRIEVAL`, `PRE_PROMPT_FILTER`, `PROMOTION`, `VERIFICATION_RELEASE`, `PUBLIC_FREEZE`) 정밀 진단, URL/마커 위변조 시 `LINEAGE_MISMATCH` 검출, 다중 출처 미귀속 부분집합 정책 보류(`WITHHELD_UNATTRIBUTED_SUBSET`, `silentDrop=false`) 분리.
   - `graphPromotedMarkers` + `GRAPH` 출처 + `relation_graph` 신뢰도 경로의 정확한 교집합(`exactGraphJoinedCount`)만으로 `rag.lineage.graphDeliveredCount` 산출(추정 폴백 제거).
   - 프롬프트 증거 손실 시 1회 경계 재조합(`PROMOTION_EVIDENCE_GAP` -> `REASSEMBLED_FROM_VALIDATED_EVIDENCE`) 수행.
4. **홈페이지 `/chat` 실시간 진행 UI 및 후속 질문 큐 (`chat-progress-view.js`, `chat.js`, `chat-orchestration.css`)**:
   - 단순 질문 무소음 직답(`nonEmptyNarrations: []`), 복합 질문 접기/펼치기 작업 타임라인, `omittedCount` 배지, 피어 `503` 시 `/state` 폴링 복구, 실행 중인 세션/토큰/선택 세대 및 서버 터미널 ACK 검증과 결합된 1슬롯 후속 질문 큐 구현.

---

## 3. 정량 성능·품질 지표 비교 (§11 10개 항목)

| 지표 | 1차 기준선 (Wave 1) | 2차 결과 (Wave 2) | 측정 조건 및 비고 |
|---|---|---|---|
| 첫 프레임 응답 시간 (`firstFrameMs`) | `194.0 ms` (`18190`) | **`167.25 ms`** (`18180` 라이브) | 단순 직답 SSE 첫 이벤트 도달 (`live-w2-main-18180-receipt.json`) |
| 첫 실행 이벤트 도달 시간 (`firstExecutionEventMs`) | `268.0 ms` (`18190`) | **`242.36 ms`** (`18180` 라이브) | `TASK_STARTED` (`session_ready`) 수신 시점 |
| 단순 질문 완료 시간 | 로컬/외부 경로 혼재 | **`10,271.5 ms`** (`18180` 라이브 실모델 완주) | 무소음 직답(`nonEmptyNarrations: 0건`), 불필요 탐색 설명 0건 |
| 복합 질문 완료 시간 | 3턴 문맥 연속 완주 | **`8,412.6 ms`** (`18180` 후속 턴 완주) | 동일 세션(`2730`) 문맥 유지 + 실행 타임라인 정합성 검증 |
| SSE 증분 재연결 복구 시간 (`reconnectMs`) | 단일 노드 `58.4 ms` | **`41.96 ms`** (`18180` 라이브, `17 -> 15` 프레임) | `Last-Event-ID: 2` 증분 재생 + 피어 HMAC v2 단위·통합 검증 완료 |
| 사용자 중단 반영 시간 (`cancelAckMs`) | 취소 상태만 전달 | **`20.19 ms`** (`18180` 라이브 `/api/chat/cancel`) | `/state` `CANCELLATION` / `USER_CANCELLED` + `TASK_CANCELLED` 즉시 반영 |
| RAG 근거 전달 성공률 | 통합 계약 PASS | **통합 테스트 100% PASS / 라이브 `18180` 정책 보류 정직 분리** | JUnit 계보 검증 100% PASS; 라이브 `18180`은 검증기 정책 보류(`PUBLIC_FREEZE` / `WITHHELD_BY_POLICY`, `silentDrop=false`) 정확 기록 |
| GraphRAG 관계 근거 전달 성공률 | 프록시 지표 혼재 | **정확 마커 조인(`exactGraphJoinedCount`) 100% 일치** | `relationReasoning.status` 단독 위장 차단(`CodexExecutionEngineIntegrationTest` 15/15 PASS) |
| 이벤트 누락률 / 중복률 | 장기 실행 시 중간 소실 가능 | **중요 마일스톤 누락 `0%` / 중복 `0%`** | 100개 이벤트 폭주 시 중요 마일스톤 100% 보존 + 비순차 프리-스탬프 단조 승격(`30/30` JUnit PASS) |
| 모바일 및 데스크톱 레이아웃 오류 건수 | Chromium `8/8 PASS` (`18190`) | **`0건`** (`18180` 데스크톱 `1280x800` · 모바일 `390x844` + 공개 `/chat`) | 콘솔 에러 `0건`, 에셋 실패 `0건`, 가로 오버플로 `0건` (`main-20261206-111108-901869.json` + 브라우저 검증) |

---

## 4. 최종 수락 체크리스트 (§12 15개 항목)

- [x] **1. 기존 유효 패치 및 검증 결과 보존**: Wave 1 15개 패치 및 테스트 자산 무손실 보존.
- [x] **2. Devin 보류 작업 정리 및 매니페스트 정합성 확보**: Wave 1 보류 원인과 `SOL_DELIVERY_HOLD` 분리 기록, Wave 2 매니페스트 20역할 중 13개 `PASS` 산출물 통합 및 7개 대기열 보존(`0 FAILED`).
- [x] **3. 다중 노드 클러스터 환경의 SSE 증분 복구 및 권한 격리 검증**: `ChatRunCluster` HMAC v2 `afterSeq` 서명 결합, 위변조 `403` 차단, `openingSessionFrame` 보존 검증(`CodexExecutionEngineIntegrationTest` PASS).
- [x] **4. 실패·종료 원인의 정확한 `/state` 전달**: 5원 분류(`CANCELLATION`, `TRANSPORT_DISCONNECT`, `TIMEOUT`, `PROVIDER_QUOTA_AUTH`, `UPSTREAM_MODEL_FAILURE`) JUnit 및 라이브 `18180` 검증 완료.
- [x] **5. 장기 실행 및 멀티에이전트 실행에서 중요 이벤트 보존**: 64/16/8,192B/UI 전 계층 중요 마일스톤 핀 보존 및 `omittedExecutionEventCount` 정확성 검증 완료.
- [x] **6. 자연어 진행 설명과 실제 실행 이벤트의 엄격한 일치**: 허위 내레이션 0건, 단순 질문 무소음(`nonEmptyNarrations: []`), 멀티에이전트 패자 `SKIPPED`(`race_cancelled`) 정합성 검증 완료.
- [x] **7. RAG 근거의 최종 답변 전달 검증**: JUnit 계보 전달 `VERIFIED_END_TO_END` 검증 및 라이브 `18180` 검증기 정책 보류(`WITHHELD_BY_POLICY`, `silentDrop=false`) 정직 분리 검증.
- [x] **8. GraphRAG 관계 근거의 최종 답변 전달 검증**: `exactGraphJoinedCount` 기반 정확한 전달 집계 및 비그래프 인용 혼입 차단 검증 완료.
- [x] **9. 근거 손실 발생 시 경계 내 복구 또는 정확한 계보 판정**: 1회 경계 재조합(`REASSEMBLED_FROM_VALIDATED_EVIDENCE`) 및 4종 `firstBrokenStage` 정밀 기록 검증 완료.
- [x] **10. 페이지 새로고침, 재연결, 사용자 중단 검증**: 라이브 `18180` `Last-Event-ID` 증분 복구(`41.96 ms`), `/api/chat/cancel` 중단(`20.19 ms`), ACK 결합 후속 질문 큐 검증 완료.
- [x] **11. 기존 채팅·검색·도구·에이전트 기능 무회귀 검증**: JUnit `408/408` + `325/325` + `30/30` PASS, Node `89/89` PASS, Python `47/47` PASS.
- [x] **12. 타 사용자 격리 및 비밀값·내부 추론 비노출 검증**: 라이브 `18180` 타 사용자 세션 조회 차단(`RESET_SESSION`, 유출 `0건`), 비밀 정규식 `0건`, 내부 추론 태그 노출 `0건`.
- [x] **13. 검증 아티팩트와 실행 아티팩트 해시 일치 확인**: `boot-4365366f898af0dcbcd5` (`jarSha256: 4365366f898af0dcbcd50227b25cac96a5c0b4a2ed19930aab3b6fcc529dddc8`) 후보·운영 해시 및 `/js/chat.js` 에셋 해시 일치 확인(R3/R4 추가분은 협동 티켓 `cv-1f904930782640e4` 대기 명시).
- [x] **14. 메인 `18180` 안전 승격 및 라이브 검증 완료**: `18180` (`18181/actuator/health` `200 UP`) 및 `https://abandonwareai.kro.kr/chat` 라이브 검증 PASS, `caddy.exe` 무재시작 유지, 외부 작업자 리스 존중(`cycle-20261206-023442-8f0a12`).
- [x] **15. `SOL-05` 최종 독립 수락 판정 획득**: Round 4 감사 **`FINAL_ACCEPTANCE_VERDICT — ACCEPTED`** (`LOOP_CHECKS: 3/3`, `sol-05-final-accepted-r4.md`).
