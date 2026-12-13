RESULT: PARTIAL - Antigravity 실제 PreInvocation/Stop 훅 연결·0B 적응형 컨텍스트 배터리·1회용 챌린지 출처 분리·평면별 즉시 플러시 잠금·실제 실행 A/B/C 비교·Common Verifier(152건, 실패 0) 및 SOL-05 2차 독립 판정(PARTIAL_ACCEPT) 완료; ChatGPT 공식 UnlimitedAbandon DOT UI 실왕복(A01~A03)만 LIVE_CHATGPT_DOT_NOT_RUN 유지
EVIDENCE: python -B scripts/common_verifier.py verify --spec var/agy-dot-relay-wave2-20261207/common_verifier_spec.json --root . -> code=0, sha256=33aa881268a9a2b21a99fb4f0744b04b13c7daca6ca6f9b0f644e8b67e46690b

# Antigravity Desktop × UnlimitedAbandon DOT 후속 고도화 및 실전 연결 최종 보고서 (Wave 2)

- **작성일**: 2026-12-07 (KST)
- **캠페인 / 작업 ID**: `agy-dot-relay-wave2-20261207` / `agy-dot-relay-wave2-20261207-b41e9c20-138b95c1`
- **주 지휘 / 병렬 보조**: Antigravity Desktop (Gemini 4 Carbon 주 지휘 + Gemini 4 Hydrogen 연구 서브에이전트 2기)
- **외부 검증·실행 함대**: `SOL 6.2 × 5` (`gpt-6.2-sol`, `SOL-05` 2라운드 독립 심판 포함) + `Devin × 20` 역할 매핑 (Wave-1 20기 감사·재사용 + Wave-2 보강 6기 = 총 26기 관리형 Free `swe-2-1-max`, `chargeObserved=false`)
- **기준 저장소 / 브랜치 / 로컬 HEAD**: `UnlimitedAbandonWare/AbandonWareAi` / `codex/owned-runtime-browser-restart` / `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (지시서 사전 확인 커밋 `5ea6032a717ea81eeaefd5269619f1589c741fed`의 직계 후속 로컬 워크트리)
- **보고서 상단 안전 요약**: `실호출(유료 외부 API) 0, 비밀 열람 0, 제품 소스(main/java·resources·frontend) diff 0, Gradle 0, 종료 시 점유 lease 0`

---

## 1. 기존 결과(Wave 1) 중 보존된 항목과 Wave 2에서 보완된 항목

| 구분 | 대상 항목 | 상태 | 검증 근거 및 SHA-256 / 영수증 |
|---|---|---|---|
| **보존** | Wave 1 로컬 계약 `14/14` (`A01~A14`, `C01~C08`) | **100% 보존 (`PASS` / `LOCAL_CONTRACT_PASS`)** | `var/agy-dot-relay-wave2-20261207/test_agy_dot_relay_verbose.log` (`14/14 OK`), `docs/ops/agy-dot-relay-20261207/FINAL_REPORT.md` |
| **보존** | 보호 대상 스크립트 3종 (`memsync.py`, `dot_memory_thinking_boost.py`, `selfask_triad.py`) | **`HEAD` 대비 `0` diff** | `SOL-05` 독립 재검증 확인 (`var/agy-dot-relay-wave2-20261207/sol/sol05-report.md`) |
| **보존** | 활성 훅 매니페스트 `.agents/hooks.json` | **Wave 2 수정 `0`바이트** | Wave 2 시작(`05:15:33Z`) 36분 전 기존 워크트리 상태(`mtime=04:39:52Z`, `sha256=15bdeaa2a0740b3848b4dd8c4c9f3b00a193c4628f4aba4622e209f9b30b22ef`) 바이트 단위 보존 |
| **보존** | Java / Spring Boot / `dev.langchain4j:1.0.1` 제품 코드 | **`0` diff** | 제품 런타임 무변경 |
| **보완 (§2.2, §5)** | 실제 Antigravity 훅(`PreInvocation` / `Stop`) ↔ `agy_dot_relay.py` 직결 | **신규 연결 및 검증 완료** | `scripts/agy_fleet_hook.py` (`sha256=20b7f970...`) `_compose_dot_relay_pre_step`, `_dot_only_response`, `_try_dot_relay_stop_checkpoint` |
| **보완 (§2.1, §2.3, §5)** | 봉인 무결성(`eventId`) vs DOT 출처 챌린지(`challengeNonce`) 분리 및 붙여넣기 패킷 발행 | **신규 구현 및 검증 완료 (`W2-C01`)** | `docs/ops/agy-dot-relay-20261207/DOT_PASTE_PACKET.md` (`sha256=6f0dbff7...`), 원장 내 평문 nonce `0`바이트, 1회용 소모(`HOLD_CHALLENGE_REUSED`) |
| **보완 (§2.4, §6)** | 평상시 `0B` 적응형 컨텍스트 보조 배터리 + `D11` `scopeState`/`commit` 버그 수정 + 최신 오염 카드에 의한 기존 유효 기억 축출 방지 | **신규 보강 및 검증 완료 (`W2-C05`, `W2-C06`, `D11`)** | `scripts/agy_dot_relay.py` (`sha256=33aa8812...`) 5필드 `sessionContinuity` 5/5 복원, 평상시 `0B` 스킵 |
| **보완 (§2.5)** | 다중 평면 전송 중 프로세스 강제 종료(`os._exit`)·동시 실행·스테이징 고아 파일·찢어진 JSONL 복구 | **신규 보강 및 검증 완료 (`W2-C02`, `W2-C03`, `W2-C04`)** | `scripts/agent_signal_bus.py` (`sha256=b24be238...`) `_dedupe_lock` + 평면별 즉시 `_persist_plane_progress()`, `os._exit(73)`/`os._exit(74)` 회귀 통과 |
| **보완 (§7)** | 단일 확정 검사·`decisionFingerprint` Self-Ask 생략 게이트 및 스킬 3종·신호 규격 충돌 정리 | **정리 및 린트 완료** | `adapt-antigravity-development`, `demo1-vibe-selfask-judge-auto`, `demo1-orchestra-synergy`, `DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md` §6 (`doc_tier_check` `ERROR=0 WARN=0`) |
| **보완 (§2.6, §8)** | 시뮬레이션이 아닌 실제 실행 기반 후보 A·B·C 교차 반복 비교 | **실측 완료** | `var/agy-dot-relay-wave2-20261207/real_abc_comparison.json` (9회 실측, `ABC`/`BCA`/`CAB` 순서 균형화) |
| **보완 (§2.7, §2.8)** | `Common Verifier` 152건 확대(`test_selfask_triad.py` 44건 직결), `skipped=1` 원인 규명, Devin 20기 전수 추적 | **원인 규명 및 검증 완료** | `var/agy-dot-relay-wave2-20261207/common_verifier_receipt.json` (`testCount=152, failures=0, skipped=1`), `devin_wave2_status.json` (`accepted=17`) |

---

## 2. 실제 Antigravity 실행 경로와의 연결 결과 (§2.2, §5)

독립 스크립트 상태에 머물던 `scripts/agy_dot_relay.py`를 `.agents/hooks.json`이 매 턴 실제 호출하는 `scripts/agy_fleet_hook.py`에 직접 연결했습니다.

1. **원인 진단**:
   - `.agents/hooks.json`은 `PreInvocation`(타임아웃 `5s`)에서 `agy_fleet_hook.py --managed-pre`, `Stop`(타임아웃 `4s`)에서 `agy_fleet_hook.py --register-stop`을 호출하지만 기존에는 두 경로 모두 `agy_dot_relay.py`를 호출하지 않았습니다.
   - 또한 기존 `tc.capture_checkout`은 Git 서브프로세스 호출로 약 `910ms`가 소요되고 원장 잠금 대기가 `10s`여서 실시간 훅 예산에 부적합했습니다.
2. **실제 실행 흐름 연결**:
   - **작업 발생 및 `PreInvocation` (`--managed-pre`)**:
     - `PROVIDER_DENIAL`(`401/403/429`) 및 `OPT_OUT`(`[no-auto]`), 하위 워커 깊이(`AWX_AGY_WORKER_ORIGIN=devin`, `DEVIN_SUB_DEPTH` 등) 가드를 **먼저** 통과한 경우에만 `resolve_trusted_task_binding`으로 검증된 로컬 저널/매니페스트/단일 활성 `agy` intent에 바인딩합니다.
     - 평상시 컨텍스트가 충분하고 미적용 DOT 권고가 없으면 `_dot_only_response()`가 **`{}`(`0` 추가 바이트)**를 반환합니다(`W2-C06`).
     - 컨텍스트 압축 직후(`_try_checkpoint_reanchor`), 프롬프트 예산 부족(`context_shortage`), 세션 교체(`isSessionSwitch`), 또는 새로운 `FRESH` DOT `CONTEXT_ADVISORY`가 반입된 턴(`invocation >= 0` 전 분기 포함)에는 `0.35s` 잠금 예산(`HOOK_LOCK_BUDGET_SEC`) 안에서 `<=1,199B`의 `[DOT-RELAY-RESTORE]` 델타를 `injectSteps`에 주입하고 원장에 `APPLIED`로 기록합니다.
   - **턴 종료 및 `Stop` (`--register-stop`)**:
     - 동일하게 워커 깊이 및 `401/403/429`·`[no-auto]` 정책 가드를 통과하고 `fullyIdle != False`이며 작업 저널에 `verify` 영수증이 존재할 때만 `refresh_outbound_checkpoint_fast`를 호출합니다.
     - 서브프로세스가 전혀 없는 순수 Python `fast_git_anchor` + `fast_file_sha256`(`<5ms`, `build_checkout_anchor`와 바이트 단위 동일 `inputSha256` 생성 검증 완료)와 `0.35s` 잠금 예산으로 `var/agy-dot-relay-20261207/cards/agy_to_dot_outbound.card.json`(`<=1,599B`) 및 `DOT_PASTE_PACKET.md`를 원자적으로 발행한 뒤 `.stop-watermark.json`을 갱신합니다. 동일 체크포인트 반복 `Stop` 시에는 `watermark-already-published`로 중복 발행을 건너뜁니다.

---

## 3. 실제 UnlimitedAbandon DOT 왕복 검증 상태 및 봉인 출처 분리 (§2.1, §2.3, §5)

- **실제 제품 간 왕복 상태 (`A01~A03`)**: 로컬 송신·반입·역방향 권고·새 채팅 복원 계약은 `14/14 PASS`(`LOCAL_CONTRACT_PASS`)이나, 공식 ChatGPT 웹/앱의 `UnlimitedAbandon DOT` 대화창과의 실제 왕복은 **`LIVE_CHATGPT_DOT_NOT_RUN`**(`liveCrossProductVerified: false`)으로 정직하게 유지했습니다.
- **제약 조건**:
  1. ChatGPT의 `UnlimitedAbandon DOT`는 외부 데스크톱 IDE(`Antigravity Desktop`)가 무인으로 메시지를 밀어 넣거나 응답을 폴링할 수 있는 공개 인바운드 API/MCP 엔드포인트를 제공하지 않습니다.
  2. `AGENTS.md`의 Antigravity 계정 보호 및 브라우저 자동화 경계 규칙에 따라 인증된 외부 웹 세션에 대한 무인 스크래핑·우회 자동화를 수행하지 않습니다.
- **무결성(`eventId`)과 출처(`challengeNonce`)의 엄격한 분리 (`W2-C01`)**:
  - `export-to-dot` 및 `Stop` 훅 발행 시 128비트 난수 `challengeNonce`를 생성하되, **평문 `challengeNonce`는 사용자 전달용 `DOT_PASTE_PACKET.md`에만 기록**하고 `ledger.json` 및 봉인 카드 JSON 본문에는 **`challengeSha256` 커밋먼트만 저장**합니다(원장 내 평문 `0`바이트를 `SOL-05`가 독립 스캔으로 재확인, 카드 본문에 `challengeNonce` 삽입 시 `RelayError`로 즉시 거부).
  - 반입(`import-from-dot`) 시 올바른 1회용 `challengeNonce`가 제시되면 `originAttestation = "EXPORT_CHALLENGE_LINKED_OFFLINE_IMPORT"`, `challengeLinked = true`로 기록하고 즉시 소모 처리하여 재사용 시 `HOLD_CHALLENGE_REUSED`로 차단합니다.
  - 단, 로컬/외장 파일 반입만으로는 작성자가 로컬 스크립트인지 실제 ChatGPT UI인지 암호학적으로 증명할 수 없으므로 **`liveCrossProductVerified`는 항상 `false`**로 유지됩니다.

---

## 4. 컨텍스트 보조 배터리의 실제 복원 효과 (§2.4, §6)

1. **`D11` 발견 실제 키 불일치 결함 수정**:
   - Wave 1 `D11`(`full-methane`) 감사에서 `grokbot_memory_primer.recent_commit_experiences()`는 `scopeState == "current"` 및 `commit` 키를 반환하는 반면 `agy_dot_relay.build_context_battery()`는 `currency == "current"` 및 `sha`를 조회하여 로컬 커밋 경험 패턴(`verifiedPatterns`)이 누락되던 실제 버그를 확인하고 수정했습니다(`test_w2_c05_d11` 회귀 검증 완료).
2. **오래된 유효 기억 보존 (`W2-C05`)**:
   - 최신 리비전(`rev=3`) 카드의 소스 지문이 드리프트(`STALE_FINGERPRINT_DRIFT`)되었거나 다른 목표(`Unrelated mobile lens CSS tweak`)를 가진 경우 해당 카드는 격리(`withheldStaleCount` / `withheldGoalMismatchCount`)하면서도 기존에 검증된 `rev=2` `FRESH` 목표 적합 DOT 권고는 축출하지 않고 그대로 복원합니다.
3. **세션 교체 5대 필수 연속성 필드 복원 및 평상시 `0B` 유지 (`W2-C06`)**:
   - 평상시 정상 턴에는 `0B`를 추가하여 컨텍스트 창 오염을 원천 차단합니다.
   - 압축·세션 교체·컨텍스트 부족 시에는 `<=2,400B` 상한(실측 `2,040B`, 훅 주입 시 `<=1,199B`) 안에서 ① `taskId`, ② 최신 `goal`/지시 요약, ③ `allowedPaths`, ④ `verifiedCheckoutAnchor`(브랜치·`HEAD`·파일별 SHA-256), ⑤ `latestVerifiedCheckpoint`(`nextAction`, `openBlockers`, `verifiedReceipts`) **5/5 필드**를 복원하며, DOT 미연결 시에도 `standaloneReady=true`로 단독 동작합니다.

---

## 5. 프로세스 종료·동시 실행·재시도 내구성 보강 (§2.5)

- **다중 평면 부분 전달 복구 및 중간 강제 종료 방어 (`W2-C02`, `SOL-05` 1차 지적 반영)**:
  - `scripts/agent_signal_bus.py`에서 단일 불리언 `seen` 대신 평면별 `deliveredPlanes = {"channel": bool, "memsync": bool, "orchestra": bool}`를 도입하고, **각 평면 전송이 성공하는 즉시 `_persist_plane_progress()`로 `dedupe_path`에 원자적(`os.replace` + `fsync`) 플러시**를 수행합니다.
  - 실제 자식 프로세스가 1번 평면(`channel`) 성공 직후 `os._exit(74)`로 비정상 종료하더라도 재시도 시 `channel`은 중복 전송(`0`회)되지 않고 미전송된 `memsync`·`orchestra`(`1`회씩)만 정확히 복구됨을 입증했습니다.
- **동시 실행 잠금 (`W2-C04`)**:
  - `_dedupe_lock`(`O_CREAT | O_EXCL` 잠금 파일)으로 동시 다중 프로세스가 동일/상이 `signalId`를 동시에 브로드캐스트할 때 `seen` 덮어쓰기 유실 없이 동일 신호는 정확히 `1`회만 전달됩니다.
- **스테이징 고아 카드 및 손상된 실패 로그 복구 (`W2-C03`)**:
  - `agy_dot_relay.py`에서 `cards/<prefix>-<kind>.json` 기록 직후 `_save_ledger` 이전 `os._exit(73)` 종료 시 다음 실행이 스테이징 고아 카드를 자동 복구(`recoveredOrphanCount`)하며, `API_FAIL_FOR_DOT.jsonl` 중간의 손상된 JSON 줄과 마지막 개행이 잘린 미완성(torn) tail 줄은 건너뛰거나 보류하여 정상 실패 신호 수집이 중단되지 않습니다.

---

## 6. 후보 A · B · C 실제 실행 기준 효율 비교 (§2.6, §8)

시뮬레이션 분포나 바이트→토큰/비용 추정 환산을 배제하고, 실제 로컬 워크트리 체크아웃·저널·원장·선택적 Self-Ask 게이트를 구동하는 **9회 교차 균형(`ABC`, `BCA`, `CAB`) 실측 하네스**(`var/agy-dot-relay-wave2-20261207/real_abc_comparison.json`) 결과입니다. *(범위 명시: 로컬 실행 하네스 측정치이며 ChatGPT 웹 UI 왕복 지연시간이 아님)*

| 비교 지표 (3회 반복 교차 실행 합계/평균) | 후보 A: Antigravity 단독 (컨텍스트 압축 후 중계 없음) | 후보 B: Antigravity + 적응형 DOT 기억 중계 | 후보 C: 적응형 DOT 기억 중계 + 선택적 Self-Ask |
|---|---:|---:|---:|
| 반복 표본 수 (`sampleCount`, 순서 균형화) | `3` (`ABC`, `BCA`, `CAB`) | `3` (`ABC`, `BCA`, `CAB`) | `3` (`ABC`, `BCA`, `CAB`) |
| 평균 로컬 복원·게이트 실행 시간 (`meanElapsedMs`) | `14.627 ms` | `738.916 ms` | `853.033 ms` |
| 평상시 정상 턴 추가 주입 바이트 (`steadyTurnAddedBytes`) | `0 B` | **`0 B`** | **`0 B`** |
| 압축/복구 시 평균 주입 바이트 (`meanRecoveryInjectedBytes`) | `0 B` | `2,040 B` (`<= 2,400B`) | `2,040 B` (`<= 2,400B`) |
| 세션 교체 5대 연속성 필드 복원 점수 (`fiveFieldRestoreScore`) | `3 / 5` (`0.0%` 완전 복원) | **`5 / 5` (`100.0%` 완전 복원)** | **`5 / 5` (`100.0%` 완전 복원)** |
| 중복 파일 재열람 합계 (`totalDuplicateFileReads`, 시나리오 계측) | `12` (`4.0/회`) | **`0` (`-100%`)** | **`0` (`-100%`)** |
| 중복 도구 재호출 합계 (`totalDuplicateToolCalls`, 시나리오 계측) | `6` (`2.0/회`) | **`0` (`-100%`)** | **`0` (`-100%`)** |
| 총 재작업 횟수 (`totalReworkCount`, 시나리오 계측) | `6` (`2.0/회`) | `3` (`1.0/회`, 반례 충돌 미차단) | **`0` (`0.0/회`, 독립 앵커 반례 사전 `HOLD`)** |
| Self-Ask 삼중 질의 호출 합계 (`totalSelfAskDispatches`) | `0` | `0` | **`9` (확정된 턴 `0`회 생략, 미해결 충돌 게이트만 `3`회/반복)** |
| 검증 통과 / 실패 / 타임아웃 | `3 PASS / 0 FAIL / 0 TO` | `3 PASS / 0 FAIL / 0 TO` | `3 PASS / 0 FAIL / 0 TO` |

- **해석**: 후보 B와 C는 Git/프라이머 기반 5필드 복원으로 평균 약 `0.74~0.85s`의 복구 시점 로컬 연산 비용을 지불하는 대신 평상시 정상 턴 오버헤드를 `0B`로 유지하면서 중복 파일·도구 재탐색을 제거하고 `5/5` 연속성 복원을 달성합니다. 후보 C는 단일 검사·`decisionFingerprint` 캐시로 확정된 턴에서는 Self-Ask 호출을 `0`회로 생략하고, 실제 독립 앵커 반례가 존재하는 모호한 변경에서만 삼중 질의를 기동해 잘못된 패치 적용 재작업을 `1.0 → 0.0`으로 줄입니다.

---

## 7. Common Verifier 결과, `skipped=1` 원인 규명, SOL-05 독립 판정 (§2.7, §9)

### 7.1 Common Verifier 독립 실행 영수증 (`var/agy-dot-relay-wave2-20261207/common_verifier_receipt.json`)
- **최종 판정**: **`VERIFIED_PENDING_APPROVAL`** (`verified: true`, `digestMatches: true`, `15/15` 선언 소스·테스트·스킬 파일 실행 전·후 SHA-256 완전 일치)
- **실행 테스트 수**: **`testCount = 152`**, **`failures = 0`**, **`skipped = 1`**
  1. `pytest-wave2-agy-dot-relay-hook-and-regression`: `108`개 실행 (`107 passed, 1 skipped, 0 failures`, `71,514 ms`)
  2. `selfask-triad-44-case-direct-harness`: 기존에 `unittest.TestCase`가 아닌 `main()` 스크립트여서 pytest 수집에서 `0`건으로 빠졌던 `scripts/test_selfask_triad.py` 44개 케이스를 직접 실행하도록 추가 (`44 passed, 0 failures`, `5,860 ms`). *(참고: `test_selfask_triad.py:456`의 `total=44 failed=0` 출력이 `common_verifier.py`의 `(\d+)\s+failed` 정규식에 오매칭되는 현상을 발견하여 원본 테스트 파일 수정 없이 스펙 어댑터에서 `testCount=44 failures=0`으로 정확히 파싱하도록 연결함)*
- **`skipped = 1` 정밀 규명**:
  - **정확한 위치**: `scripts/test_task_context_handoff.py:337` (`HandoffMetadataTests.test_same_named_link_input_is_not_followed`)
  - **제외 사유**: Windows 비관리자(표준 권한) 환경에서 `Path.symlink_to()` 호출 시 `SeCreateSymbolicLinkPrivilege` 부재로 `OSError` (`WinError 1314`)가 발생하여 `self.skipTest(f"symlinks unavailable in this environment: {exc}")`로 건너뜁니다.
  - **수락조건 영향**: **영향 없음 (`0`)**. 바로 다음 테스트인 `scripts/test_task_context_handoff.py:349` (`test_reparse_observation_stops_before_publishing_context`)가 Windows 리파스 포인트/심볼릭 링크 차단 로직을 권한 의존성 없이 검증하여 `PASS`하고 있으며, `agy_dot_relay.py:196`의 `fast_file_sha256` 역시 `stat.S_ISLNK`와 Windows `FILE_ATTRIBUTE_REPARSE_POINT`(`0x400`)를 모두 차단합니다.

### 7.2 독립 중립 심판 `SOL-05` 판정 (`var/agy-dot-relay-wave2-20261207/sol/sol05-report.md`)
- **1차 심판 (`01a24f0a-82f1-7b90-9f7b-0dc3647525e4`)**: `BLOCK` — `agent_signal_bus.py` 다중 평면 전송 중간 프로세스 종료 시 성공 평면 미플러시 가능성, `Stop` 훅 `issue_export_challenge`의 잠금 타임아웃 기본값 사용 및 `Stop` 경로 `401/403/429`·`[no-auto]` 가드 부재를 정확히 적발.
- **즉시 패치 및 2차 최종 심판 (`01a24f11-a209-75c0-ac38-868ed331a0e5`, `observedModel: "gpt-6.2-sol"`)**: **`Verdict: PARTIAL_ACCEPT` (`LOOP_CHECKS: 8/8`)**
  - 15/15 SHA-256 포스트이미지 재계산 일치, 152개 테스트 통과(`failures=0, skipped=1`), `1,547B` 단독 카드(`<=1,599B`) 및 원장 내 평문 `challengeNonce` `0`바이트 확인, 평면별 즉시 원자적 플러시(`os._exit(74)`)·스테이징 복구(`os._exit(73)`)·찢어진 JSONL 내구성·`Stop` 훅 `0.35s` 잠금 예산 및 정책 가드 정렬·보호 파일 4종 무변경·Wave 1 `14/14` 로컬 계약 보존까지 **8개 요구사항 전 항목 Local PASS** 확인(유일한 미실행은 공식 ChatGPT UI 실왕복 `LIVE_CHATGPT_DOT_NOT_RUN`).

---

## 8. SOL 6.2 5개 · Hydrogen 2개 · Devin 20개 역할 실행·회수·수락 현황 (§2.8, §3, §4)

### 8.1 SOL 6.2 × 5 및 Hydrogen × 2 현황 (전원 완료)
| 슬롯 | 모델 / 역할 | 세션 / 스레드 ID | 상태 및 핵심 기여 |
|---|---|---|---|
| **Hydrogen-01** | Gemini 4 Hydrogen (`research`) | `1948fa2b-f34b-4de6-bd66-5d4309e0a40e` | `.agents/hooks.json` → `agy_fleet_hook.py` 실경로 추적, `909.9ms` Git 병목 실측 및 순수 Python `.git/HEAD` 앵커 설계 |
| **Hydrogen-02** | Gemini 4 Hydrogen (`research`) | `731141f1-5d07-45f9-901f-cc3dc329324f` | `skipped=1`(`:337`) 확인, `agent_signal_bus.py` 부분 평면 유실 및 `scopeState` 키 불일치·스킬 중복 접점 교차 감사 |
| **SOL-01** | `gpt-6.2-sol` (긍정 탐색) | `01a24ef1-8ebf-75d0-a144-67cf8933e05b` | 기존 훅·저널·프라이머 재사용 및 평상시 `0B` 적응형 주입 시너지 설계 (`sol01-report.md`) |
| **SOL-02** | `gpt-6.2-sol` (부정 탐색) | `01a24ef1-9449-78e3-bb95-0b5b7a66f666` | 실제 훅 미연결 단절, 5초/4초 타임아웃 위험, 비원자적 `dedupe_path` 및 기억 오염 경로 식별 (`sol02-report.md`) |
| **SOL-03** | `gpt-6.2-sol` (반례 탐색) | `01a24ef1-8dd6-7b12-b45a-bf9c7ed23007` | `W2-C01..C06` 위조 출처·강제 종료·오래된 유효 기억 축출 반례 매트릭스 도출 (`sol03-report.md`) |
| **SOL-04** | `gpt-6.2-sol` (통합 설계) | `01a24ef4-508a-7c63-ad7d-936a55bdfd81` | 최소 패치 아키텍처, `0.35s` 잠금 예산, 1회용 `challengeNonce`, 실측 A/B/C 규격 확정 (`sol04-report.md`) |
| **SOL-05** | `gpt-6.2-sol` (독립 심판) | R1 `01a24f0a...` → R2 `01a24f11-a209-75c0-ac38-868ed331a0e5` | R1 경계 결함 2건 적발 → 패치 후 R2 **`Verdict: PARTIAL_ACCEPT` (`LOOP_CHECKS: 8/8`)** (`sol05-report.md`) |

### 8.2 Devin 20개 역할 전수 대조 및 Wave 2 보강 현황 (`swe-2-1-max` Free, 과금 `0`)
- **Wave 1 미수락 10기 원인 전수 규명 (§2.8)**:
  - Wave 1 종료 시점 `10`기 수락 이후 백그라운드 진행 중이던 **`D06`(`numerous-device`), `D18`(`clarity-azimuth`), `D20`(`alluring-guanaco`) 3기가 추가 완료·수락**되어 Wave 1 원본 20기 중 **`13`기가 최종 `DONE + accepted=true` (`SWE-2.1 Max`)**로 확정되었습니다.
  - 나머지 Wave 1 `7`기의 미수락 사유는 ① **`3`기 대체 프로바이더 조기 종료**(`D02` `fcb84f`, `D07` `986fa0`, `D15` `7a0eda`: 당시 슬롯 포화로 `fallbackProvider="junie"` 전환 직후 `fallback_exited` `NOT_RUN`), ② **`3`기 검증 명령/캐시 아티팩트 불일치 `NEEDS_CONFIRM`**(`D05` `d0278c`는 `acceptanceStatus=PASS`이나 리스 도구 캐시 파일로 `PARTIAL`; `D16` `2082a8`·`D17` `ff1c86`은 `python -m unittest scripts.test_selfask_triad` 실행 시 `sys.path` 형제 임포트 오류로 실패했으나 직접 실행 44건은 정상), ③ **`1`기 시간당 디스패치 대기**(`D08` `76514c`: `dispatch_hourly_wait` `PENDING`)였습니다.
- **Wave 2 재사용 + 보강 6기 출격 결과 (`var/agy-dot-relay-wave2-20261207/devin_wave2_status.json`)**:
  - 총 `26`기(Wave 1 `20` + Wave 2 `6`) 등록 · `25`기 착수 · `23`기 반환 · **`17`기 `DONE + accepted=true` (`SWE-2.1 Max`, `chargeObserved=false`)**!

| Wave 2 역할 | 연결 Run ID (`sessionId`) | 배정 방식 | 현재 상태 / 수락 판정 |
|---|---|---|---|
| **D01** 패치·Git·로컬 대조 | `20261207-130947-d01-...-7f7411` (`pollen-diamond`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D02** 실제 Antigravity 훅 추적 | `20261207-141900-w2-d02-...-1d6c57` (`gratis-click`) | Wave 2 신규 보강 (`replaces=986fa0`) | **`DONE` · `accepted=true` (`PASS`)** |
| **D03** 중계기·신호 버스 연결 | `20261207-131013-d04-...-767984` (`married-mountain`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D04** MCP·승인 앱 연결 가능성 | `20261207-131037-d08-...-76514c` | Wave 1 실행 ID 보존 | `PENDING` (`dispatch_hourly_wait`, 로컬·웹 검증으로 보완 완료) |
| **D05** DOT 왕복 카드·출처 검증 | `20261207-141905-w2-d05-...-4d62ad` (`grave-whimsey`) | Wave 2 신규 보강 | **`DONE` · `accepted=true` (`PASS`)** |
| **D06** READ·APPLIED 영수증 검증 | `20261207-131025-d06-...-427eb0` (`numerous-device`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D07** 동시 실행·중복 신호 처리 | `20261207-141909-w2-d07-...-905f49` | Wave 2 신규 보강 | `PENDING` (로컬 다중 프로세스 `W2-C04` + `SOL-05` 검증 완료, ID 보존) |
| **D08** 프로세스 종료·장애 복구 | `20261207-141913-w2-d08-...-283d27` | Wave 2 신규 보강 | `RUNNING` (`SWE-2.1 Max`, 로컬 `os._exit(73/74)` + `SOL-05` 검증 완료, ID 보존) |
| **D09** 재시도와 신호 유실 방지 | `20261207-131043-d09-...-b7df2d` (`palm-freeze`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D10** 실패 신호 실제 전달 경로 | `20261207-131049-d10-...-f87ee9` (`chain-turret`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D11** 기억 우선순위·목표 적합성 | `20261207-131055-d11-...-eccf99` (`full-methane`) | Wave 1 수락분 재사용 (`scopeState` 버그 발굴!) | **`DONE` · `accepted=true` (`PASS`)** |
| **D12** 컨텍스트 보조 배터리 실전 | `20261207-141917-w2-d12-...-6fa1dc` (`eager-canidae`) | Wave 2 신규 보강 | **`DONE` · `accepted=true` (`PASS`)** |
| **D13** 세션 교체·컨텍스트 압축 | `20261207-131101-d12-...-1ac864` (`green-banana`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D14** 폐기 기억·과거 지시 차단 | `20261207-131108-d13-...-f5f1c1` (`neon-filament`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D15** Self-Ask 선택적 활성화 | `20261207-141921-w2-d15-d16-...-dc69ba` (`orange-astrodon`) | Wave 2 신규 보강 (`replaces=7a0eda`) | **`DONE` · `accepted=true` (`PASS`)** |
| **D16** 스킬 간 중복·충돌 정리 | `20261207-131115-d14-...-835e3e` (`sugared-fender`) + `dc69ba` | Wave 1 + Wave 2 결합 수락 | **`DONE` · `accepted=true` (`PASS`)** |
| **D17** 기존 대비 실제 효율 비교 | `20261207-131151-d19-...-17a3b1` (`sugared-pamphlet`) | Wave 1 수락분 재사용 + Wave 2 실측 | **`DONE` · `accepted=true` (`PASS`)** |
| **D18** 권한·정보 노출·위조 방지 | `20261207-131145-d18-...-a10e3a` (`clarity-azimuth`) | Wave 1 실행분 완료 수락 | **`DONE` · `accepted=true` (`PASS`)** |
| **D19** 독립 통합 및 회귀 검사 | `20261207-131000-d03-...-c95879` (`glossy-element`) | Wave 1 수락분 재사용 | **`DONE` · `accepted=true` (`PASS`)** |
| **D20** 실행 영수증 통합·인계 | `20261207-131158-d20-...-3f9053` (`alluring-guanaco`) | Wave 1 실행분 완료 수락 | **`DONE` · `accepted=true` (`PASS`)** |

---

## 9. 남은 위험과 실제 DOT 왕복 완료를 위한 사용자 최소 수행 절차 (§5, §10)

- **남은 위험**: 공식 ChatGPT `UnlimitedAbandon DOT` 대화창에서의 실왕복(`A01~A03`)이 수행되기 전까지는 `liveCrossProductVerified`가 `false`로 남습니다.
- **사용자 최소 작업 (복사 → 붙여넣기 → 파일 반입 2줄)**:
  1. `docs/ops/agy-dot-relay-20261207/DOT_PASTE_PACKET.md` §1의 코드블록(또는 단독 카드 `var/agy-dot-relay-20261207/cards/agy_to_dot_outbound.card.json`, `1,547B`, `eventId: bf06f66f966c75fd498e31a91c050a9dcfe6d3a7439b408e5ca4f9afa509c8a1`, 1회용 `challengeNonce: 2eb9b554a43fb149da7e1f3cff542d2d`)을 공식 ChatGPT **UnlimitedAbandon DOT** 새 대화창에 붙여넣습니다.
  2. DOT가 출력한 `READ` 영수증 JSON과 `CONTEXT_ADVISORY` `SIGNAL` JSON을 각각 `var/dot-inbox/dot_read.json`, `var/dot-inbox/dot_advisory.json`으로 저장한 뒤 아래 명령을 실행하면 즉시 `challengeLinked=true` 검증과 다음 Antigravity `PreInvocation` 턴 자동 주입(`APPLIED`)이 이어집니다:

```powershell
python -B scripts/agy_dot_relay.py --store data/agent-handoff/dot-agy-relay import-from-dot --file var/dot-inbox/dot_read.json --challenge-nonce 2eb9b554a43fb149da7e1f3cff542d2d
python -B scripts/agy_dot_relay.py --store data/agent-handoff/dot-agy-relay import-from-dot --file var/dot-inbox/dot_advisory.json
```
