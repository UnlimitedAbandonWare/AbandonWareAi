# d11-autolearn-closed-loop-gap

## 결론(3줄)
현재 closed-loop는 신규 accepted sample를 데이터셋/벡터/stage까지 연결하지만, 저장된 경험을 다시 평가해 승격·감쇠·폐기로 갱신하는 루프는 없다.
`QUARANTINE`/`SHADOW_REVIEW` 안전 라벨은 있으나 reusable experience와 counterexample 자산을 엄격히 나누는 스키마/소비자는 없다.
application config 자동 변경은 발견되지 않았으나, AutoLearn PENDING 메모리 경로의 사용자 동의 전달이 암묵적이므로 명시 consent seam이 필요하다.

## 검증 범위와 방법
- 대상: `main/java/com/example/lms/uaw/autolearn/**/*.java` 23개 + `FailurePatternOrchestrator.java`, `MemoryReinforcementService.java`, `scripts/uaw_autolearn_boot.py` = 총 26개 파일, 약 14,884행.
- 읽기 전용 인접 seam: `PendingMemorySoakScheduler`, `QuarantineReprocessScheduler`, `EmbeddingStoreManager`, `scripts/uaw_evidence_index.py`, `UawAutolearnOpsController`.
- 실행 증거: `python -B scripts\uaw_autolearn_boot.py --self-test` → exit 0, stdout `PASS: taxonomy, bounded batch, pre-review rejections, dual SOL, v1 restart, calendar continuity and receipts`.
- 부정 스캔: `public-evidence-index|uaw_evidence_index|requiresProductValidation|productRunOnce`를 `main\java`에서 검색 → rg exit 1(매치 없음). 설정 쓰기 패턴 스캔도 rg exit 1.

## 경험적 카운트
| 항목 | 값 | 해석 |
|---|---:|---|
| exact `decay` | 0 | 경험 감쇠 필드/명명 없음 |
| exact re-evaluate 계열 | 0 | 사후 재평가 루프 없음 |
| exact `consent` | 0 | 명시 동의 객체/용어 없음 |
| config write API | 0 | 대상 파일의 application config 직접 변경 없음 |
| `QUARANTINE` 리터럴 | 32 | 격리 라벨은 풍부 |
| `SHADOW_REVIEW` 리터럴 | 10 | 검토 대기 라벨 존재 |
| cooldown 계열 | 132 | 운영 피드백은 cooldown 중심 |
| requery 계열 | 158 | 사전 검증/재질의는 많지만 사후 재평가와 다름 |
| MemoryMode 계열 | 11 | 일반 메모리 경로에는 모드 가드 존재 |

## 현재 closed-loop 지도
1. JVM 루프는 `Closed-loop: retrain/reindex step` 주석 아래에서 데이터셋 결과를 `maybeRetrain`에 넘긴다: `main/java/com/example/lms/uaw/autolearn/UawAutolearnOrchestrator.java:168`, `:187`.
2. retrain orchestrator는 최소 accepted 수와 일일 cap을 확인하고 ingest 결과만 TraceStore에 기록한다: `main/java/com/example/lms/uaw/autolearn/AutolearnRagRetrainOrchestrator.java:44`, `:61`, `:89-93`.
3. validation은 accept/reject를 계산하지만 `accepted()`는 rejectReasons와 needle promotion만 본다: `main/java/com/example/lms/uaw/autolearn/LearningSampleValidationMetadata.java:203-206`.
4. 생성 시점 벡터 결정은 rejectReasons 유무로 `SHADOW_REVIEW`/`QUARANTINE`을 정하고, anomaly가 있으면 quality tracker가 다시 `QUARANTINE`으로 강제한다: `LearningSampleValidationMetadataBuilder.java:935-937`, `UawAutolearnQualityTracker.java:531-538`.
5. ingest 메타데이터는 처음부터 `quarantine_until_verified`와 `QUARANTINE` 계열 delete decision을 단다: `main/java/com/example/lms/uaw/autolearn/ingest/TrainRagIngestService.java:267-286`; 최종 purity decision은 `:885-903`에서 재계산된다.
6. dataset writer는 `validation_rejected`와 `vector_quarantine`을 쓰기 전에 거부한다: `main/java/com/example/lms/uaw/autolearn/UawDatasetWriter.java:87-96`.
7. Python boot worker는 reviewed artifact를 만들 때 `candidates`와 `quarantined`를 함께 저장하고 `requiresProductValidation=True`, `productRunOnce="not-run"`을 쓴다: `scripts/uaw_autolearn_boot.py:1206-1210`.
8. evidence index는 envelope의 `candidates`만 검증/색인하고 BM25 검색 API를 제공한다: `scripts/uaw_evidence_index.py:57-61`, `:152-212`, `:223-238`. Java 소비자는 이번 스캔에서 확인되지 않았다.

## reusable experience vs quarantine/counterexample 분리
| 구분 | 현재 구현 | 부족한 점 | 설계 방향 |
|---|---|---|---|
| 재사용 경험 | accepted만 dataset append, handoff `accepted.jsonl` 분리(`UawLearningAgentHandoffWriter.java:169`) | 승격 후 freshness/decay/re-evaluation 상태 없음 | verified/reusable envelope에 `evaluatedAt`, `lastVerifiedAt`, `decayedScore`, `reuseConditions` 추가 |
| shadow review | `SHADOW_REVIEW`는 허용된 관찰 상태로 유지됨 | 검토자/승인 근거와 만료 정책이 메타데이터에 약함 | review receipt, reviewer run id, expiry class를 별도 ledger에 기록 |
| quarantine | validation/ingest/purity 단계에서 `QUARANTINE` 강제 | 안전 격리와 장기 반례 자산이 섞임 | QUARANTINE은 임시 안전 상태로만 사용하고 장기 반례는 `counterexample` 타입으로 분리 |
| counterexample | boot의 `quarantined` 배열과 실패 로그가 일부 존재 | non-reuse 조건, root cause, recovery evidence 연결이 없음 | `counterexamples[]`를 분리해 internal-only 검색/회귀 평가에 사용 |

## 실행 가능한 패치/설계 seam
1. **사후 재평가 서비스 추가(HIGH)**: stored sample/candidate + 현재 source fitness + verification 결과를 읽어 `priorDecision/currentDecision/evidenceDelta` ledger를 쓰는 read-only `ExperienceReevaluationService`를 둔다. activation/promotion만 사용자 승인 게이트를 거친다.
2. **decay metadata v2(HIGH)**: 원본을 고치지 않고 derived ledger에 `evaluatedAt`, `lastVerifiedAt`, `decayedScore`, `decayReason`, `freshnessClass`를 추가한다. 시간 민감 재사용 지식과 반례 자산의 half-life를 분리한다.
3. **counterexample lane 분리(HIGH)**: boot artifact를 `reusableCandidates[]`와 `counterexamples[]`로 나누고 각각 sha256/review binding/non-reuse conditions를 둔다. counterexample은 공개 사실 인용이 아니라 avoidance/recovery 평가에만 사용한다.
4. **명시 consent seam(MEDIUM)**: `UawAutolearnService.java:1240`이 호출하는 validation overload에 MemoryMode 또는 `LearningConsent` capability를 전달한다. 사용자 히스토리 seed(`UawAutolearnService.java:438-443`)는 write-enabled memory mode 또는 기존 승인 동의가 있을 때만 메모리 후보로 둔다.
5. **quarantine salvage provenance(MEDIUM)**: default-off reprocessor는 `PENDING` 복귀 전 provenance와 독립 evidence를 요구한다. 현재 SYSTEM-origin 통과 조건은 AutoLearn/AUTOLEARN 계열까지 강한 origin으로 볼 수 있다: `QuarantineReprocessScheduler.java:170`, `:235`, `MemoryReinforcementService.java:109-117`.
6. **failure-pattern counterexample export(MEDIUM)**: FailurePatternOrchestrator는 로그→JSONL→cooldown의 운영 루프다(`FailurePatternOrchestrator.java:32`, `:134`). 반복 실패를 장기 경험으로 쓰지 말고, root cause/recovery evidence가 있는 counterexample candidate로만 export한다.

## 보존해야 할 가드
- 사용자 활동/예산/사전중단 가드: orchestrator가 user absence와 budget을 먼저 본다: `UawAutolearnOrchestrator.java:151-166`; per-sample hold/preemption은 `UawAutolearnService.java:319-328`.
- 사용자 메모리 쓰기 모드: 일반 reinforcement는 `memoryMode.isWriteEnabled()`가 아니면 no-op이다: `MemoryReinforcementService.java:1524-1530`, `:1831-1840`.
- AutoLearn memory reinforcement 기본값은 off다: `UawAutolearnProperties.java:238-243`.
- dynamic threshold는 in-memory EWMA/tuning delta다: `UawAutolearnQualityTracker.java:86-92`, `:541-554`; application config 직접 쓰기 패턴은 0건.
- retrieval-order feedback은 요청/세션 scoped evidence 안에서만 순서를 조정하고 foreign cooldown은 차단한다: `RetrievalOrderFeedbackAspect.java:63-93`.

## NOT_RUN
- Gradle compile/test: NOT_RUN — analysis/evidence mode에서 금지.
- 18180 서버 재시작/브라우저 검증: NOT_RUN — 제품 변경 없음.
- 유료 API/provider 호출: NOT_RUN.
- 제품/스크립트 편집: NOT_RUN — 허용된 worker artifact만 작성.
- LENS visual check/MRBD visual gate: NOT_RUN — display/meta/lens/MRBD UI 파일 변경 없음.

세부 JSON 증거와 finding ID는 `var/exp-absorb-uaw-20261206/workers/d11-autolearn-closed-loop-gap/summary.json`에 있다.
