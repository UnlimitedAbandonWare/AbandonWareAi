# SOL 6.2 × 5 / Devin × 20 — 다중 웨이브 정밀 아티팩트 정비 및 운영 구조 정합화 최종 종합 보고서 (Cycle 1~5)

- **최종 갱신 일시**: `2026-12-06 01:12 KST` (총 작업 구간 `2026-12-05 20:24 ~ 2026-12-06 01:12 KST`, 5웨이브 누적 정밀화 + SOL #5 4라운드 반례 폐루프 완료)
- **저장소 / 브랜치 / 커밋 체인**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart` · 시작 기준선 `10c49d72fd2f97d4b49db69bac68a1a276ace27d` (`origin` `cf66fdd9760d` 대비 트리 파일 차이 `0`건 확인) → 로컬 경로 선택 커밋 6회(`8d3e5bb3` → `34c9f5ee` → `d8c7c487` → `7d293746` → `218571e8` → **`d8292a9643fadd2c1268c0f57adff531c1a1217a`**) · `git push` **`0`회**
- **REPORT 헤더**: `유료 API 실호출 0, 비밀 열람 0, git push 0, fixed_core 수정 0/15, 예약 작업 비활성화 0, 라이브 18180(PID 30908)/caddy 재시작 0, common_verifier VERIFIED_PENDING_APPROVAL (50/50 PASS, adjudicate exit 0), 격리 bootJar 라이브 E2E PASSED (5/5 SSE + explicitSol56Stream preservedToExactOAuthGate=true), 종료 시 보유 lease 0`

---

## 1. 운영자 결정 사항(`2-1` ~ `2-5`) 반영 및 종단 간 검증 결과 (Cycle 5)

| 항목 | 운영자 지휘 결정 요지 | 구현된 종단 간(`End-to-End`) 구조 및 핵심 파일 | 독립 검증 증거 |
| --- | --- | --- | --- |
| **2-1** `SILENT_FALLBACK` 및 모델 선택 정책 | 명시 `REQUEST` 모델 우선 보존(`gpt-5.6-sol` 무음 `gpt-6.2-sol` 재작성 금지, 조기 퇴역 금지), `auto` 유연성 유지, `preferred` 대체 시 사유 표시, 4대 실패 원인 분리, `requestedModel`·`selectedModel`·`observedModel`·`fallbackReason` 구분 | ① `ChatApiController.java:211,3498,6246` `shouldRequireChatOAuth`: 비-OAuth 명시 요청(`openai:*`, `llmrouter.gemma` 등)을 OAuth로 납치하지 않고 `chatgpt-oauth:*`·`gpt-*-sol\|luna`만 OAuth 강제<br>② `ChatRequestSettingsMerger.java:52-76`: `REQUEST` 계층은 `normalizeRetiredChatGptOAuthSlug` 제외, 저장 계층(`USER`/`SESSION`/`ADMIN_DB`/`FACTORY`)만 정규화 사유 기록<br>③ `ChatWorkflow.java:1613-1615`: `requiresChatOAuth()` 활성 시 로컬 카탈로그 선행 게이트(`backend_unavailable`) 우회<br>④ `PolicyBasedModelRouter.java:297-311,384-397,796` + `ModelSelectionException.java:16,41-55,134-152`: 명시 `preferred` 보존, 대체 사유 기록, 4대 실패 분류(`AUTH_ERROR`·`PROVIDER_RATE_LIMIT`·`MODEL_UNSUPPORTED`·`LOCAL_EXECUTION_ERROR`) 및 `AnswerExecutionTrace.java:53-54` 공개 투영 | `ChatRequestModelPreservationAndFallbackReasonTest` **`11/11 PASS`**, `AnswerExecutionTracePolicyFieldsTest` **`5/5 PASS`**, 격리 라이브 E2E `explicitSol56Stream`: **`observedErrorCode="chatgpt_oauth_not_configured"`**, `fixtureAnswerObserved=false`, **`preservedToExactOAuthGate=true`** (`isolated-live-e2e-receipt.json`) |
| **2-2** `FactVerifierService` 3분류 지능형 가드레일 | ① 실질 검증 실패(`REJECT` 유지) / ② 검증기 기술 실패(대체 검증 경로 활용) / ③ 저위험 조건부 응답 가능(`acceptedForMemory=false` + 사용자 고지·트레이스 명시) 분리 | ① `FactVerifierService.java:850-905,1240-1310` + `ChatWorkflow.java:6540-6575` + `RagControlRuntimeAdapter.java:626,695,726`: 실질 실패(`CONFLICTING`, `verdicts=[false]`, 미근거 숫자, 극성 반전, 동사 치환, 고위험 질의, 루머 도메인, 동일 URL, 근접 중복)는 엄격 `REJECT` 유지<br>② 보조 검증기 기술 실패(`malformed`/`invalidShape`/`timeout`/`judgeUnavailable`) 시 `ClaimVerifierService.evaluateDeterministicAlignment` + `AuthorityScorer` + `SimHash64` + `DecisionEvidenceSynergyVerifier` + `RuleBreaker` 결정론 검증 수행<br>③ 통과한 저위험(`risk != HIGH`) 초안만 `CONDITIONAL_TECHNICAL_FALLBACK`(`UNVERIFIED`, `acceptedForMemory=false`, 보조 검증기 실패 및 검증 범위 안내 배너 포함) 방출 | `FactVerifierThreeWayGuardrailAndSynergyTest` **`5/5 PASS`** (SOL #5 R1~R4 반례: `"42"` vs `"142"`, `"prohibits"`/`"denies"`, 장문 `"caches"` vs `"throttles"`, 접두 위조 `"stores"` vs `"restores"`, 동일 URL 다중 청크, 루머 블로그, 고위험 복약 질의 전량 차단 확인) |
| **2-3** 공유 워크트리 보호 및 경로 선택 로컬 커밋 | 소유 미상 `0B` `.git/index.lock` 아카이브, 타 작업자 변경분 보호, 순수 소유 파일만 선택 로컬 커밋(`git push` 금지) | `agent_git_vibe_commit.py --preserve-foreign-staged`(사설 `GIT_INDEX_FILE` 격리)로 `0B` 스테일 락을 `data/agent-handoff/stale-index-lock/index.lock.bak-20261205`로 안전 이동 후 **순수 소유 33개 파일**만 6회 로컬 커밋 완료. 타 작업자 미스테이징 변경이 공존하는 **혼합 워크트리 7개 Java 파일**은 타 작업자 헝크 탈취 방지를 위해 의도적으로 미커밋 보존(`c5-04` 정적 증명 일치) | 커밋 영수증 `c5-local-commit-receipt.json` 및 `r2`~`r6` 영수증 전건 `foreignStagingPreserved=true`, `git push` `0`회 |
| **2-4** 예약 작업 매핑 및 `central_exec_coordinator` 격리 CAS | 예약 작업 전체 호출 관계·중복 실행 방지·복구 절차 정리(임의 비활성화 금지), `fixed_core` 무수정 격리 CAS 검증 | ① Devin `c5-01`/`g13`: Windows 예약 작업 67개 스캔(52개 매핑), `AWX-OAuthKeepalive`(`launcher.lock`, Logon+PT6H) vs 구형 `AWX_ChatGPT_OAuth_Keepalive`(외부 락 우회) 및 소진된 `DEMO1AgyDevinSuccessor` 경합 구조 규명 + `P0..P6` XML 백업/전환/롤백 절차 수립(`0`건 비활성화)<br>② `scripts/test_central_exec_coordinator_cas_isolated.py`: `fixed_core` 수정 `0`건 상태에서 격리 `tmp_path` 위에서 원자 저장·세대 잠금·하트비트 계약을 검증 | `g13` Python OAuth/예약 작업 테스트 `37/37 PASS` + PowerShell `-DryRun` 3종 `exit 0`; `test_central_exec_coordinator_cas_isolated.py` + `test_prepatch_foundation_harness.py` **`9/9 PASS`** |
| **2-5** 라이브 `18180` 배포 준비도 및 격리 서버 E2E | `chat_patch_verify_cycle.py` 건조 점검·롤백 절차 확인, 격리 패키징 JAR 실서버 E2E 검증, SOL #5 최종 판정 후 승인 요청 | ① Devin `c5-02`: `chat_patch_verify_cycle.py --target main --dry-run`(`exit 0`), `manage.py status/main-preflight/attest-main`(`exit 0`), 현행 `boot-b1f6f15f5a2c64757bac`(`PID 30908`) 및 직전 `boot-32a596c8912e992d9a55` 10단계 롤백 런북 완비<br>② `run_isolated_live_e2e_verify.py`: `build/agyc5t1/libs/src111_merge15.jar`(`d8292a96-dirty-20261206-010923`) 실제 부팅 후 인증 로그인(`/login` `200`)·`/chat`(`200`)·`/api/chat/models`(`200`)·`5/5` SSE 케이스·`explicitSol56Stream` OAuth 게이트 실측 및 종료/리스 반환 완료 | `isolated-live-e2e-receipt.json` (`status="passed"`, `protectedPids=[30908]`, `protectedUnchanged=true`, `ownedProcessExited=true`, `leasesReleased=true`) |

---

## 2. 로컬 Git 커밋 원장(순수 소유 33개 파일) 및 혼합 워크트리 보류 목록(7개 파일)

### 2-1. 순수 소유 로컬 커밋 체인 (`git push` `0`회, `foreignStagingPreserved=true`)

| 순서 | 커밋 SHA | 영수증 경로 | 포함 범위 요약 |
| --- | --- | --- | --- |
| 1 | `8d3e5bb3464ca6bf7237166754e1649aded02156` | `data/agent-handoff/prepatch-foundation-20261205/cycle5/c5-local-commit-receipt.json` | 스테일 `0B` `index.lock` 아카이브 + 순수 소유 Cycle 1~5 파일 **29종**(Java 14 + Python 3 + JUnit 12) |
| 2 | `34c9f5ee38e1017ab8883c1baa5a00e3cc9d6ceb` | `data/agent-handoff/prepatch-foundation-20261205/cycle5/c5-local-commit-r2-receipt.json` | SOL #5 R1 보정 순수 소유 파일 **3종**(`DecisionEvidenceSynergyVerifier.java`, `RagControlRuntimeAdapter.java`, `FactVerifierThreeWayGuardrailAndSynergyTest.java`) |
| 3 | `d8c7c487b7d2fe041388d2d42b9982df9012e258` | `data/agent-handoff/prepatch-foundation-20261205/cycle5/c5-local-commit-r3-receipt.json` | SOL #5 R2 보정 순수 소유 파일 **4종**(`ModelSelectionException.java`, `PolicyBasedModelRouter.java`, 관련 JUnit 2종) |
| 4 | `7d2937464549e25d288ab669dc69fcac3265c53d` | `data/agent-handoff/prepatch-foundation-20261205/cycle5/c5-local-commit-r4-receipt.json` | `QueryTransformerRejectionSafetyTest.java` `CompletableFuture.postComplete` LIFO 동기화 보정 |
| 5 | `218571e87635a5dbd57ca9a0b07e59080f9332ce` | `data/agent-handoff/prepatch-foundation-20261205/cycle5/c5-local-commit-r5-receipt.json` | SOL #5 R3 장문 동사 치환 반례 테스트 추가(`FactVerifierThreeWayGuardrailAndSynergyTest.java`) |
| 6 | **`d8292a9643fadd2c1268c0f57adff531c1a1217a`** | `data/agent-handoff/prepatch-foundation-20261205/cycle5/c5-local-commit-r6-receipt.json` | SOL #5 R4 접두 부분문자열 위조(`"stores"` vs `"restores"`) 반례 테스트 고정 |

### 2-2. 타 작업자 변경분 공존으로 미커밋 보존한 혼합 워크트리 7개 파일 (`c5-preimage-manifest.json` 백업 완비)

> `agent_git_vibe_commit.py`는 파일 단위 스테이징(`git add -- <path>`)을 수행하므로(`c5-04` 감사 확인), 타 작업자의 기존 미스테이징 수정(`HEAD != earliest preimage`)이 섞인 아래 7개 파일은 헝크 단위 분리 합의 전까지 의도적으로 워크트리에만 유지했습니다.

1. `main/java/com/example/lms/api/ChatApiController.java` (`shouldRequireChatOAuth` 추가)
2. `main/java/com/example/lms/api/ChatRequestSettingsMerger.java` (`REQUEST` 명시 모델 보존 및 저장 계층 정규화 사유 기록)
3. `main/java/com/example/lms/llm/ChatGptOAuthRegistration.java` (`gpt-5.6-sol` 명시 라우트 허용 유지)
4. `main/java/com/example/lms/dto/AnswerExecutionTrace.java` (`requestedModel`/`selectedModel`/`observedModel`/`fallbackReason` 및 `CONDITIONAL_TECHNICAL_FALLBACK` 공개 투영)
5. `main/java/com/example/lms/service/verification/ClaimVerifierService.java` (결정론 정렬·`RuleBreaker` 힌트·단일 언어 100% 완전 단어/어간 정합)
6. `main/java/com/example/lms/service/FactVerifierService.java` (3분류 가드레일 및 보조 검증기 기술 실패 분리)
7. `main/java/com/example/lms/service/ChatWorkflow.java` (`requiresChatOAuth` 시 로컬 카탈로그 선행 게이트 우회 및 조건부 방출 배너 연결)

---

## 3. 아티팩트 시너지 실측·프로덕션 결합 및 지표 정밀도 교정 (`§4` & `g09`)

1. **프로덕션 런타임 결합 완료 조합**:
   - **`SimHash64.localitySensitive64` + `DecisionEvidenceSynergyVerifier` (`DecisionEvidenceReconstructionValidator` + 정규화 URL 중복 차단)**: 근접 중복 신디케이션 발췌(`Hamming <= 3`)와 동일 정규화 URL의 서로 다른 프래그먼트(`#sec1` vs `/#sec2`)를 독립 출처 수에서 제외(`insufficient_distinct_simhash_sources` / `insufficient_distinct_source_urls`).
   - **`MpAwareWeightedRrfRanking` + `AuthorityScorer` 소프트 가중**: `AcmeWebSearchAdapterConfig`(`rag.mp.fuser.enabled=true` 카나리) 및 `ClaimVerifierService` 출처 신뢰도 게이트 결합(오프라인 9-구성 벤치마크 `C6` Top-1 `100.0%`, 스팸 누수 `0.0%`, 반례 보존 `100.0%`; 하드 필터 `C8`은 반례 `-100pp` 손실 부작용 실측 기록).
   - **`RuleBreaker` → `ClaimVerifierService.CounterexampleHint`**: 요청·초안·문장 SHA-256에 결속된 반례 힌트를 프롬프트 및 결정론 검증기에 동시 주입(`rulebreaker_counterexample_contradicted`).
2. **지표 재현성 감사 정밀 교정 (`g09`, `20261205-225206-sol62-fallback-vjpssycc`)**:
   - 과거 세션에서 인용된 AGY 캐시 읽기 비중 `96.4%`는 재현되지 않았으며, 과거 출력 원장 합산치는 소수 첫째 자리 기준 **`96.5%`**, 현행 라이브 7일 집계치는 **`96.83%`**로 확인되어 정밀 수치를 바로잡았습니다(13개 큐레이션 점수 및 합성 충돌 재현치는 100% 일치 확인).

---

## 4. Windows 예약 작업(`P0..P6`) 가역 정비안 및 `18180` 중앙 배포·롤백 런북

### 4-1. 예약 작업 단일 비행 및 가역 전환 절차 (`c5-01` & `g13`, 현재 비활성화 `0`건)
- **식별된 중복/잔재**: 현행 정본 `AWX-OAuthKeepalive`(`launcher.lock` 단일 비행, Logon + 6시간 주기) 외에 외부 런처 락을 우회하는 레거시 `AWX_ChatGPT_OAuth_Keepalive`, 1회성 소진 작업 `awx-oauth-refresh-aef5b5fde3`, 구형 `DEMO1AgyDevinSuccessor`가 공존함.
- **승인 후 가역 전환(`P0..P6`)**: `P0` 전 대상 XML 원본 내보내기(`schtasks /Query /XML`) → `P1` 활성 실행 PID 부재 확인 → `P2` `post_boot_task_cutover.ps1 -DryRun` 검증 → `P3` 레거시 중복 작업만 순차 `Disable-ScheduledTask`(삭제 금지) → `P4` 정본 `AWX-OAuthKeepalive` 단독 스케줄 확인 → `P5` OAuth 갱신 영수증 관측 → `P6` 이상 시 백업 XML/원복 명령(`Enable-ScheduledTask`) 즉시 롤백.

### 4-2. 라이브 `18180` 무중단 반영 및 즉시 롤백 런북 (`c5-02`)
- **사전 상태 확인 완료**: `chat_patch_verify_cycle.py --target main --dry-run` (`exit 0`), `run/g2-runtime/manage.py status / main-preflight / attest-main` (`exit 0`), 현행 라이브 `18180` `PID 30908` (`boot-b1f6f15f5a2c64757bac`), 직전 릴리스 아카이브 `boot-32a596c8912e992d9a55`, `caddy.exe` 무재시작 원칙 준수.
- **승인 후 승격 및 롤백**: 혼합 워크트리 7개 파일 헝크 정합 커밋 완료 → `python -B scripts/chat_patch_verify_cycle.py --target main` 실행(`server.shutdown=graceful` 20s + `./var/meta-display-db/lmsdb.mv.db` 보존) → 헬스·`/chat` 스모크 실패 시 실행기가 자동으로 `boot-b1f6f15f5a2c64757bac` JAR로 즉시 롤백하고 `failure-bundle.json`을 보존함.

---

## 5. 운영자 최종 승인 요청 사항 (`HOLD_FOR_OPERATOR_APPROVAL`)

1. **혼합 워크트리 7개 Java 파일의 타 작업자 헝크 정합 및 로컬 커밋 승인**:
   - Codex Sub-Dealer 인계 신호로 전달한 7개 파일(`ChatApiController`, `ChatRequestSettingsMerger`, `ChatGptOAuthRegistration`, `AnswerExecutionTrace`, `ClaimVerifierService`, `FactVerifierService`, `ChatWorkflow`)의 선행 워크트리 헝크와 Cycle 5 패치 헝크를 정합 커밋할지 승인해 주십시오.
2. **라이브 `18180` 중앙 배포(`chat_patch_verify_cycle.py --target main`) 실행 승인**:
   - 격리 패키징 JAR 라이브 E2E(`d8292a96-dirty-20261206-010923`, `5/5` SSE + `chatgpt_oauth_not_configured` 보존 + `common_verifier` `50/50 PASS`)까지 검증된 후보 빌드를 `18180` 본 서버에 반영할 시점을 승인해 주십시오.
3. **레거시 중복 예약 작업(`AWX_ChatGPT_OAuth_Keepalive`, `DEMO1AgyDevinSuccessor`) `P0..P6` 비활성화 및 `central_exec_coordinator.py`(`fixed_core`) CAS 패치 본체 승격 승인**:
   - XML 백업 기반 가역 비활성화 실행 여부와 격리 검증 완료된 `central_exec_coordinator.py` 원자 저장/세대 CAS 패치의 `fixed_core` 반영 여부를 승인해 주십시오.
