# Antigravity Desktop × UnlimitedAbandon DOT 양방향 기억·신호 중계 및 선택적 Self-Ask 고도화 최종 보고서

```text
RESULT: PARTIAL - 로컬 양방향 중계 계약(A01~A14 로컬 14/14)·발신 귀속·컨텍스트 보조 배터리·선택적 Self-Ask 구현 및 Common Verifier(103건)·SOL-05 독립 판정(PARTIAL_ACCEPT) 통과; 실제 ChatGPT UnlimitedAbandon DOT 웹 UI 왕복(A01~A03 Live)은 카드 봉인 완료 후 NOT_RUN 분리
EVIDENCE: python -B scripts/common_verifier.py verify --spec var/agy-dot-relay-20261207/common_verifier_spec.json --root . -> code=0, verdict=VERIFIED_PENDING_APPROVAL, testCount=103, failures=0, sha256=5ecc9377876ae44a643743397ab7824df65b7f69c747c53b061163a9b31f1b7f
```

- **작성일**: `2026-12-07 KST`
- **캠페인 / 작업 ID**: `agy-dot-relay-20261207` / `agy-dot-relay-20261207-8c30947a`
- **주력 지휘 환경**: Antigravity Desktop (`executionOwner="agy"`)
- **기준 저장소 / 브랜치**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart`
- **웹 사전 확인 커밋**: `5ea6032a717ea81eeaefd5269619f1589c741fed` (`Source-Commit: 8d8b2c8f91f3e9b47c6be57139b2250cf0717b96`)
- **현재 활성 로컬 `HEAD`**: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`

---

## 1. 기존 Antigravity–DOT 연결 단절 지점 및 원인 분석 (§6, §15.1)

`SOL-01`(긍정), `SOL-02`(부정), `SOL-03`(반례 `C01~C08`)의 초기 결론 비공유 독립 조사와 로컬 소스 대조를 통해 확인한 실제 단절·오귀속 지점은 다음과 같습니다.

1. **공유 기억·오케스트라 발신자 오귀속 및 위조 허용 (`scripts/agent_signal_bus.py`)**:
   - `emit_memsync_note`가 `agy`/`codex`/`astra`/`chatgpt_dot`을 모두 단일 `--agent dot`으로만 투영해 원본 발신자와 시스템 경계(`antigravity_desktop` vs `chatgpt_dot` vs `local_codex_dot`)가 소실되었습니다.
   - 구 `emit_orchestra_signal` 매핑에서 `--from dot --to agy`가 `o_from="agy" -> o_to="agy"`(`codex-brief`)로 뒤바뀌어 기록되었으며, 호출자가 `source_system="chatgpt_dot"`을 임의 주입할 경우 로컬 `dot`(Codex)이 실제 ChatGPT `UnlimitedAbandon DOT`를 사칭할 수 있었습니다.
2. **전달 실패 전 중복 억제 선기록 및 ACK 순환 (`scripts/agent_signal_bus.py`)**:
   - 3개 신호 평면(`channel`, `memsync`, `orchestra`)이 모두 실패해도 전달 시도 전에 `dedupe` 마커를 먼저 기록하여, 재시도 시 미전달 신호가 `duplicate_suppressed`(`ok=True`)로 허위 보고되는 결함이 있었습니다.
   - `ACK`/`RECEIPT` 신호가 일반 작업 브리프로 재투영될 경우 수신 확인이 다시 신호를 낳는 순환 가능성이 존재했습니다.
3. **수신 상태 혼동 및 세션·결과 미바인딩**:
   - 로컬 파일에 기록한 상태(`RECORDED`), 상대 시스템이 실제 관찰한 상태(`READ`), 상대 세션이 산출물에 반영한 상태(`APPLIED`)가 분리되어 있지 않았고, 새 채팅 복원(`A03`) 시 기존 세션의 `READ`만으로 타 세션의 `APPLIED`가 승격될 수 있는 반례(`C01`, `C03`)가 확인되었습니다.
4. **폐기된 브리프 및 구 세대(`instructionEpoch`) 기억 재주입 (`scripts/grokbot_memory_primer.py`)**:
   - `recent_briefs()`가 최신 시각순 슬라이싱 전에 `status in {"SUPERSEDED", "REVOKED", "DROPPED"}` 행을 걸러내지 않아 폐기된 과거 지시가 상위 컨텍스트로 재주입될 수 있었습니다(`C04`).
5. **오류 피드 ACK 오인 및 방향 미검증 (`API_FAIL_FOR_DOT.jsonl`)**:
   - `memsync.py`의 오류 요약 경로가 `kind="API_FAIL_DOT_ACK"` 행까지 일반 실패(`unknown_error`)로 집계할 수 있었고, 송신(`antigravity_desktop -> chatgpt_dot`) 실패 사건과 역방향 알림의 수신 확인 방향 구분이 없었습니다.
6. **폐기된 스킬 경로 잔존 (`DEMO1-DOT-CONTROL-TOWER.md`, `demo1-orchestra-synergy/SKILL.md`)**:
   - 워킹트리에서 `.agents/skills/demo1-dot-control-tower/SKILL.md`는 이미 퇴역(`D`)되었으나 규칙·시너지 문서 일부가 구 `Downloads` 수동 파일 역할만 가리키고 있었습니다.

---

## 2. GitHub 기준 커밋과 현재 로컬 상태의 차이 대조 (§2, §15.2)

웹 사전 확인 커밋(`5ea6032a717ea81eeaefd5269619f1589c741fed`)은 로컬 Git 객체 저장소에 존재하며, 현재 활성 로컬 `HEAD`(`7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`)는 그보다 선행된 패치를 포함하고 있습니다. 지시서 §2 원칙에 따라 로컬 선행 패치와 타 에이전트 리스를 덮어쓰지 않고 보존했습니다.

| 경로 | `5ea6032a` 대비 로컬 `HEAD`(`7491f893`) 상태 | 이번 캠페인 조치 |
|---|---|---|
| `scripts/selfask_triad.py` | 로컬 `HEAD`에 이미 `counterexample-opposition`(`counterexample_opposed`) 중립 심판 보강 반영됨 | **보존 (`HEAD` 대비 0-byte diff)**, `agy_dot_relay.py`에서 조합 호출 |
| `scripts/demo1_goal_switch_barrier.py` | 로컬 `HEAD`에 `--read-only` 및 `active-intent` 격리 반영됨 | **보존 (`HEAD` 대비 0-byte diff)** |
| `scripts/memsync.py`, `scripts/dot_memory_thinking_boost.py` | 로컬 기존 구현 활성 + 만료 유예 리스 보호 구간 | **보존 (`HEAD` 대비 0-byte diff)**, 읽기 전용 호출로 재사용 |
| `scripts/dot_api_fail_reporter.py` | 외부 작업 워킹트리 변경 존재 (`API_FAIL_FOR_DOT.jsonl` 출력 활성) | **미수정 보존**, `sync_failure_signals`가 JSONL 피드를 읽기 전용 소비 |
| `scripts/agent_signal_bus.py` | `5ea6032a`와 동일(발신 귀속 붕괴·선행 dedupe 결함 잔존) | **최소 패치 완료** (`35e234439d76...`) |
| `scripts/grokbot_memory_primer.py` | 로컬 `HEAD`에 커밋 경험 통화성 반영, `recent_briefs` 폐기 필터 미비 | **최소 패치 완료** (`f8e2bef6352a...`) |
| `scripts/agy_dot_relay.py`, `scripts/test_agy_dot_relay.py` | 신규 | **신규 구현 및 9개 통합 회귀 스위트 검증 완료** |
| `.agents/skills/adapt-antigravity-development/SKILL.md` 등 스킬 3종 + T1 규칙 2종 | 로컬 `HEAD` 선행분 위 증분 필요 (`T1` 규칙은 `append-only` 보호) | **선행분 보존 + 증분/append-only 반영** (`doc_tier_check.py` `ERROR=0 WARN=0`) |

---

## 3. 실제 DOT 연결 가능성 판정 및 채택한 양방향 중계 계약 (§3, §6, §7, §15.3)

### 3.1 A·B·C안 연결성 검증 결과
- **A안 (직접 앱/MCP 자동 연결) — 미지원(채택 불가)**:
  - 공식 OpenAI 도움말(`20001530`, `chatgpt.com/dots`) 확인 결과 ChatGPT의 `UnlimitedAbandon DOT`는 클라우드 워크스페이스·앱 커넥터 및 독립 지속 메모리를 사용하는 ChatGPT 측 엔티티이며 로컬 IDE가 직접 호출할 공개 웹훅/서명키 API를 노출하지 않습니다.
  - Antigravity Desktop 측에서도 `list_plugin_accounts` 확인 결과 외부 OAuth 계정 연결이 `0`건이고 활성 MCP는 로컬 `devin_sub`, `agy_fleet` 2종뿐이며, `AGENTS.md`("Antigravity 계정 보호")상 브라우저 쿠키/토큰 추출이나 비인가 UI 자동 조작은 금지됩니다.
- **B안 + C안 하이브리드 — 실제 지원 경로로 채택 및 구현**:
  - **B안(공유 신호 규격 + GitHub/SHA-256 근거 대조)**: 정본 스키마 `awx.agy-dot-relay-card.v1`(`<= 1,599 UTF-8 bytes`, 키 정렬 결정론 직렬화, 중복 JSON 키·비밀 패턴 즉시 거부) 및 GitHub 커밋 URL + 워킹트리 파일별 SHA-256 매니페스트(`inputSha256`) 결합.
  - **C안(사용자 전달형 최소 인계 카드)**: `scripts/agy_dot_relay.py export-to-dot`으로 `1,385B` 봉인 카드를 생성해 ChatGPT `UnlimitedAbandon DOT`에 전달하고, 반환된 응답/영수증 카드를 `import-from-dot`으로 반입.

### 3.2 4대 시스템 분리 및 3단계 수신 상태 기계 (`RECORDED → READ → APPLIED`)
1. **4대 시스템 엄격 분리 (`A04`)**:
   - `antigravity_desktop`(주 지휘자) ↔ `chatgpt_dot`(ChatGPT `UnlimitedAbandon DOT`) 간 인계만 카드 교환 쌍으로 허용하며, `local_codex_dot`(로컬 `dot`/Codex 에이전트)의 `chatgpt_dot` 사칭과 `product_rag_memory`(`AbandonWareAi /chat` 제품 RAG) 혼입을 스키마와 신호 버스 양쪽에서 예외로 차단합니다.
   - 오프라인 파일 반입(`import_card_from_dot`)은 OpenAI 클라우드 암호 서명이 없으므로 레저에 `"provenance": "file_import_unattested_dot_origin"`, `"liveCrossProductVerified": false`로 정직하게 기록해 로컬 파일 반입만으로 라이브 제품 왕복 완료를 가장하지 않습니다.
2. **세션 바인딩 `READ → APPLIED` 및 역방향 산출물 해시 검증 (`A01~A03`, `A07`, `A08`)**:
   - `READ`는 `compute_observation_proof`(`eventId|receiver_system|receiver_session|inputSha256`의 SHA-256) 일치 및 대상 파일의 현재 워킹트리 지문(`FRESH`) 재검증을 통과해야만 승격됩니다(`HOLD_UNVERIFIED_OBSERVATION`, `HOLD_STALE_TARGET`, `HOLD_SUPERSEDED_TARGET`).
   - `APPLIED`는 **동일 수신 세션(`system:sessionRef`)의 선행 `READ`**가 존재해야 하며(`HOLD_AWAITING_READ`), 임의 호스트 파일 읽기(`auth.json` 등 원천 차단) 없이 레저에 등록된 **동일 수신자의 역방향 `SIGNAL` 카드(`card:<eventId>`, `parentId == target.eventId`)** 해시와 `resultSha256`이 일치할 때만 승격됩니다(`HOLD_UNVERIFIED_RESULT_DIGEST`).
   - `RECEIPT`에 대한 재-`RECEIPT`는 `ack-of-ack-forbidden`으로 차단되어 `maxAckDepth = 0`을 보장합니다.
3. **실제 생성·봉인된 송신 카드 영수증**:
   - 경로: `var/agy-dot-relay-20261207/cards/agy_to_dot_outbound.card.json`
   - 크기 / 파일 SHA-256: **`1,385 bytes`** (`<= 1,599B`) / `d5caddacfc72b5bf2daba790959d76cf4b0232545dd9fbd96898515fe4bc542b`
   - `eventId` / `inputSha256`: `a97936b1da9b4d3005aafb6fa0c9c40a878d753326cf3c63b3fef5237021020d` / `bcb5e70e7fa5bca89f2a8787fa77d1b545a13efb0d47f655485a4eee69789d3c`
   - 레저 상태: `receiptState="RECORDED"`, `currency="FRESH"`, `liveCrossProductVerified=false`

---

## 4. DOT의 컨텍스트 보조 배터리 역할 및 통화성 검증 (§8, §11, §15.4)

`agy_dot_relay.py restore-context`(`build_context_battery`, 스키마 `awx.dot-context-battery.v1`)는 DOT 기억을 대량 주입하지 않고 **`<= 2,400 bytes` 예산**(실측 벤치마크 `587 bytes`) 안에서 현재 목표·경로와 일치하는 기억만 압축 복원합니다.

1. **계층별 우선순위 회상 및 예산 초과 자동 절삭**:
   - `LIVE_STATE.md`(30분 이내 `dot_memory_thinking_boost.recall`) + 검증된 `chatgpt_dot` 권고 최대 2건 + `currency == "current"` 커밋 경험(`grokbot_memory_primer.recent_commit_experiences`) 최대 2건 + 활성 스코프 브리프(`SUPERSEDED`/`REVOKED`/`DROPPED` 사전 제거) 최대 2건만 선택하고, 예산 초과 시 하위 항목부터 제거하며 `omittedCount`를 기록합니다.
2. **세대·리비전(`(instructionEpoch, revision)`) 단조 우선 및 1바이트 드리프트 보류 (`A05`, `A07`)**:
   - 작업별 `(acceptedTaskEpochs, acceptedTaskRevisions)`를 사전식 단조 증가로 강제하여, 상위 `epoch=2, rev=2` 수락 후 과거 `epoch=1, rev=9`나 `epoch=2, rev=1`이 유입되면 즉시 격리(`REJECTED_STALE_EPOCH`, `REJECTED_STALE_REVISION`)합니다.
   - 동일 `HEAD` 커밋이어도 대상 파일 워킹트리 바이트가 1바이트라도 달라지면 `_check_anchor_currency`가 `STALE_DRIFT`로 판정해 자동 주입을 보류(`withheldStaleCount` 증가, `dotSourceConflict=true`)하고, `agy_context_sentinel.CANONICAL_TOMBSTONE_RULES` 매칭 폐기 지시도 차단합니다.
3. **DOT 미연결 시 Antigravity 단독 지속성 (`A09`)**:
   - DOT 중계 저장소가 없거나 응답이 지연되어도 `standaloneReady=true, dotConnected=false` 상태로 로컬 체크아웃 지문과 `LIVE_STATE`·커밋 경험만으로 즉시 실행을 계속합니다.
4. **실패 신호 무누락 상태 분리 (`A13`)**:
   - `API_FAIL_FOR_DOT.jsonl`을 읽기 전용으로 스캔하여 `API_FAIL_DOT_ACK` 행을 분리(`skippedAckRows`)하고, `OCCURRED → RECORDED → EXPORTED_FOR_DELIVERY → NOT_DELIVERED / DELIVERY_UNKNOWN / ACKED`를 추적합니다.
   - 호출자의 임의 `transport_state="ACKED"` 주입은 거부하며, 반드시 **`antigravity_desktop -> chatgpt_dot` 방향 `FAILURE` 카드에 대해 `chatgpt_dot` 수신 영수증이 결합된 경우에만** `ACKED`(`ackReceiptEventId` 기록)로 승격합니다.

---

## 5. 선택적 Self-Ask 강화 및 후보 A/B/C/D 비교 결과 (§9, §10, §15.5)

### 5.1 5대 충돌·불확실 조건 한정 트리거 및 반례(`HOLD`) 보존
- `adapt-antigravity-development`는 Self-Ask 로직을 중복 소유하지 않고 `agy_dot_relay.evaluate_selective_selfask` → 단일 정본 `scripts/selfask_triad.py`로 위임합니다.
- **활성화 조건 (5개 한정)**: `dot_memory_source_conflict`, `patch_currency_uncertain`, `unverified_delivery_claim`, `repeated_unexplained_failure`, `memory_regression_risk`.
- **일상 작업 생략 (`A11`)**: 일반 `ACK`, 결정론적으로 지문이 일치하는 일상 신호는 `selfAskTriggered=false, dispatchCount=0`으로 즉시 통과합니다.
- **반례 보존 (`A10`, `C06`)**: 서로 다른 근거 앵커를 가진 검증된 `T2 SUPPORT` 2건과 검증된 `T2 OPPOSE` 1건이 대립할 때 다수결로 덮지 않고 `verdict="HOLD"`(`reason="counterexample-opposition"`, `selectedAnswer=null`)를 유지함을 회귀 테스트로 고정했습니다.

### 5.2 후보 A/B/C/D 시뮬레이션 및 적대적 프로브 실측 비교 (`var/agy-dot-relay-20261207/abcd_comparison.json`)
동일 워크로드(일상 신호 100건 `1건/s` + 5대 충돌 트리거 + 중복 재전송 2회 + `READ` 없는 조기 `APPLIED` 1회 + 구 세대/구 리비전 카드 2건) 실행 결과:

| 지표 | 후보 A (AGY 단독) | 후보 B (무조건 3중 질의·단순 버스) | **후보 C (채택: 선택적 중계 + 선택적 Self-Ask)** | 후보 D (과잉 대량 주입 + 무조건 Self-Ask) |
|---|---:|---:|---:|---:|
| 외부 DOT 컨텍스트 복원 (`contextRestoreSuccess`) | `false` | `false` | **`true`** | `true` |
| 단독 실행 지속성 (`standaloneContinuity`) | `true` | `true` | **`true`** | `true` |
| 일상 신호 리뷰 디스패치 (`routineReviewDispatches`) | `0` | `300` | **`0`** | `300` |
| 총 리뷰 디스패치 (`totalReviewDispatches`) | `0` | `315` | **`15`** | `315` |
| 일상 신호 시뮬레이션 p95 지연 (`routineP95LatencyMs`) | `1.0 ms` | `481,000.0 ms` | **`1.0 ms`** | `481,000.0 ms` |
| 최대 대기열 깊이 (`maxQueueDepth`) | `0` | `495` | **`0`** | `495` |
| 중복 적용 건수 (`duplicateApplications`) | `0` | `2` | **`0`** | `0` |
| 허위 영수증 승격 (`falseReceiptPromotions`) | `0` | `1` | **`0`** | `0` |
| 오래된 기억 재사용 (`staleMemoryReuseCount`) | `0` | `2` | **`0`** | `2` |
| 프롬프트 주입 바이트 (`injectedBytes`) | `479 B` | `479 B` | **`587 B`** | `3,410 B` |

---

## 6. SOL 6.2 다섯 개와 Devin 스무 개 실제 배정·실행 기록 (§4, §5, §15.6)

### 6.1 SOL 6.2 × 5 독립 실행 영수증 (`gpt-6.2-sol` 롤아웃 메타데이터 실측 확인)
`SOL-01~03`은 서로의 결론을 공유하지 않은 독립 `codex exec`(`read-only`) 스레드로 실행되었고, `SOL-04`가 최소 패치 계약을 통합했으며, 구현과 완전히 분리된 `SOL-05`(`sol-verifier`)가 1~3차 `BLOCK` 결함 지적 후 4차 재검증에서 `14/14` 로컬 계약 통과(`Verdict: PARTIAL_ACCEPT`)를 독립 판정했습니다.

| 슬롯 | 역할 | 네이티브 `threadId` | 관측 모델 | 산출물 경로 | 산출물 SHA-256 | 체크 |
|---|---|---|---|---|---|---|
| `SOL-01` | 긍정 탐색 (재사용·시너지) | `01a24eb4-1f6d-7780-8cc9-fddc5e63a4af` | `gpt-6.2-sol` | `var/agy-dot-relay-20261207/sol/sol01-report.md` | `a21c58eac2695e5b4d50bf49e7f2084acf9f22afa1c35c7b3a4b73ddea24eb8e` | `4/4` |
| `SOL-02` | 부정 탐색 (오염·오귀속·단절) | `01a24eb4-108d-7ab1-ba0c-9bf5670d2fbc` | `gpt-6.2-sol` | `var/agy-dot-relay-20261207/sol/sol02-report.md` | `981af6b48beee34990d6c810c2b304bee06d9327eb9426064bba37562ee745db` | `4/4` |
| `SOL-03` | 반례 탐색 (`C01~C08`) | `01a24eb4-10a1-7c43-82b9-b24827c59e67` | `gpt-6.2-sol` | `var/agy-dot-relay-20261207/sol/sol03-report.md` | `7605d50ba6a96dafd91d162d07560ff939694622cbf6aff1761a93f61935da44` | `8/8` |
| `SOL-04` | 최소 패치·양방향 계약·배정 통합 | `01a24ebb-8f81-7313-b242-5fdbc7ea5b49` | `gpt-6.2-sol` | `var/agy-dot-relay-20261207/sol/sol04-report.md` | `9f1f2ab3ac52b1a1264c15bfb57cb79e2c6713673e551de4cdf1035372ce0cb8` | `5/5` |
| `SOL-05` | 구현 분리 독립 심판 (Round 1~4) | `01a24ece-75c3-7d41-b652-a56c278d7876` | `gpt-6.2-sol` | `var/agy-dot-relay-20261207/sol/sol05-report.md` | `1ee76b68dcc3c4affe95bd309248f0e40fa139e16052088fa54d3d62119d1872` | `14/14` (`PARTIAL_ACCEPT`) |

### 6.2 Devin × 20 (`D01~D20`) 관리형 무료 큐(`swe-2-1-max`) 배정 및 상태 스냅샷
`swe21_policy.py` 무료 가드(`costTier="Free"`, `billingStatus="FREE_PROMO_ACTIVE"`, `paidFallbackBlocked=true`, `chargeObserved=false`) 하에 단일 관리형 대기열로 `D01~D20` 20개 읽기 전용 슬라이스를 중복 없이 1회씩 등록했습니다(매니페스트: `var/agy-dot-relay-20261207/devin20_manifest.json`). 최종 조회(`14:07 KST`) 기준 캠페인 20건 중 **`19`건 착수(`started`), `16`건 반환(`returned`), `10`건 수락(`accepted`), `1`건 대기열 순차 대기(`queued`), `4xx/유료 과금 0건`**을 확인했습니다(별도 공개 웹 리서치 큐 `20261207-130219-public-web-research-8dae17` `PENDING` 보존).

- `D01`: `20261207-130947-d01-dot-git-history-and-prior-de-7f7411` (`DONE` / `PASS`, `SWE-2.1 Max`, `pollen-diamond`)
- `D02`: `20261207-130952-d02-antigravity-memory-and-skill-fcb84f` (`NEEDS_CONFIRM`)
- `D03`: `20261207-131000-d03-git-shared-context-and-file-c95879` (`DONE` / `PASS`, `SWE-2.1 Max`, `glossy-element`)
- `D04`: `20261207-131013-d04-existing-signal-bus-and-rout-767984` (`DONE` / `PASS`, `SWE-2.1 Max`, `married-mountain`)
- `D05`: `20261207-131018-d05-memsync-py-shared-memory-syn-d0278c` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D06`: `20261207-131025-d06-sender-recipient-and-ack-att-427eb0` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D07`: `20261207-131031-d07-antigravity-hooks-and-active-986fa0` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D08`: `20261207-131037-d08-dot-connectable-surfaces-and-76514c` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D09`: `20261207-131043-d09-bidirectional-relay-minimal-b7df2d` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D10`: `20261207-131049-d10-delivery-failure-dedupe-loop-f87ee9` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D11`: `20261207-131055-d11-memory-priority-ranking-and-eccf99` (`DONE` / `PASS`, `SWE-2.1 Max`)
- `D12`~`D17`: `1ac864`, `f5f1c1`, `835e3e`, `7a0eda`, `2082a8`, `ff1c86` (반환/진행 스냅샷 보존)
- `D18`~`D20`: `20261207-131145-d18-signal-schema-security-redac-a10e3a`, `20261207-131151-d19-candidate-a-b-c-d-connection-17a3b1`, `20261207-131158-d20-execution-receipt-integratio-3f9053` (`RUNNING`, run ID 보존)

---

## 7. 수정·신규 파일 SHA-256 및 수락 기준(`A01~A14`) 검증 결과 (§12, §13, §15.7)

### 7.1 변경 파일 Postimage SHA-256 (`common_verifier_receipt.json` `15/15` 일치)
- `scripts/agy_dot_relay.py` (신규): `5ecc9377876ae44a643743397ab7824df65b7f69c747c53b061163a9b31f1b7f`
- `scripts/test_agy_dot_relay.py` (신규): `4694bb3d15c54942a7ef4d39a7e4aa4809ff989da8544f1c39f953019b0a0d72`
- `scripts/agent_signal_bus.py` (패치): `35e234439d7602984899f227a2e5fe915763b176748fd344087549523378a5f5`
- `scripts/grokbot_memory_primer.py` (패치): `f8e2bef6352a35f618b5af1d42f92bb621309ad6f6205ace39af639d03faf368`
- `.agents/skills/adapt-antigravity-development/SKILL.md` (증분): `cf952c7aac6ca297536c1bd2a35f8bdcd5ae2a1582f434fef5323e365fd36ba0`
- `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md` (증분): `40abdb387a1cee9f37ee35cf881d270d9c5d11e8c5fcd20b040a61d35631efbc`
- `.agents/skills/demo1-orchestra-synergy/SKILL.md` (갱신): `142bdb1d7afabeeab098daa32c0e0e05364bfdf92c57dc7992903c609dc7d647`
- `docs/agents-rules/DEMO1-OPENAI-DOTS-SIGNAL-SPEC.md` (`T1 append-only`): `4087b969fcd876433441ea5ff53a520be6910cef38201ddc5d4fd3f0d797341f`
- `docs/agents-rules/DEMO1-DOT-CONTROL-TOWER.md` (`T1 append-only`): `9a6edca09858fdd0ac7f5f79c77e5967694b7b09a87c559d56ee88ffbb1de946`

### 7.2 독립 검증기 실행 결과
- **Common Verifier (`scripts/common_verifier.py`)**: `exitCode=0`, `verdict="VERIFIED_PENDING_APPROVAL"`, `verified=true`, **`testCount=103`, `skipped=1`, `failures=0`**, `digestMatches=true` (`var/agy-dot-relay-20261207/common_verifier_receipt.json`).
- **단위 회귀 스위트 (`scripts/test_agy_dot_relay.py`)**: `exitCode=0`, `9/9` 메서드 통과 (`var/agy-dot-relay-20261207/test_agy_dot_relay_verbose.log`).
- **문서 계층 검사 (`scripts/doc_tier_check.py`)**: `exitCode=0`, `ERROR=0 WARN=0`.
- **제품 경계 보호 (§14)**: Java 17 / Spring Boot / LangChain4j `1.0.1` 제품 서비스, `/chat`, 웨어러블, 제품 RAG 수정 `0건`; `18180` 및 `caddy.exe` 재기동 `0회`; Git 커밋/푸시 및 비밀 열람 `0건`.

### 7.3 수락 기준 (`A01~A14`) 최종 판정표 (`SOL-05` Round 4 대조)

| ID | 수락 항목 | 로컬 계약 판정 | 실제 제품 간(ChatGPT UI) 판정 | 검증 근거 |
|---|---|---|---|---|
| `A01` | Antigravity → 실제 DOT 전달·수신 확인 | `LOCAL_CONTRACT_PASS` | **`NOT_RUN`** (`LIVE_CHATGPT_DOT_NOT_RUN`) | `1,385B` 송신 카드 봉인(`RECORDED`), 관찰 증명(`observationProofSha256`) 검증 및 `liveCrossProductVerified=false` 분리 |
| `A02` | DOT → Antigravity 기억·권고 반영 확인 | `LOCAL_CONTRACT_PASS` | **`NOT_RUN`** (`LIVE_CHATGPT_DOT_NOT_RUN`) | 동일 부모·동일 수신자의 등록된 역방향 `SIGNAL` 카드 해시 일치 시에만 `APPLIED` 승격(호스트 파일 읽기 0) |
| `A03` | 동일 `taskId`·`signalId` 양방향 왕복 및 새 채팅 복원 | `LOCAL_CONTRACT_PASS` | **`NOT_RUN`** (`LIVE_CHATGPT_DOT_NOT_RUN`) | 신규 세션의 자체 `READ` 없이는 타 세션 `APPLIED` 보류(`HOLD_AWAITING_READ`), 자체 `READ + APPLIED` 시에만 `newChatRestored=true` |
| `A04` | 발신자·수신자 귀속 정확성 및 4대 시스템 분리 | **PASS** | `NOT_RUN` | `local_codex_dot` 사칭·`product_rag_memory` 혼입·버스 `source_system` 위조 모두 예외 차단 |
| `A05` | Git 및 로컬 파일 SHA-256 지문·세대 유효성 검사 | **PASS** | 로컬 검증 | `(instructionEpoch, revision)` 사전식 단조 강제 + 폐기된 세대 대상 영수증 `HOLD_SUPERSEDED_TARGET` |
| `A06` | 새 세션에서 유효 기억과 목표 결정론 복원 | **PASS** | 로컬 검증 | 양방향 한글 멀티바이트 바이트 결정론(`<=1,599B`), 중복 키·비밀값 거부, `<=2,400B` 배터리 복원 |
| `A07` | 폐기·충돌 기억 자동 재주입 차단 | **PASS** | 로컬 검증 | 동일 `HEAD` 1바이트 드리프트 시 배제(`C05`), 영수증 승격 시 재검증(`HOLD_STALE_TARGET`), `recent_briefs` 폐기 필터(`C04`) |
| `A08` | 중복 신호·동시 반입·무한 ACK 루프 방지 | **PASS** | 로컬 검증 | 6스레드 동시 반입 멱등성, 크래시 `.tmp` 정리, `ack-of-ack-forbidden`(`maxAckDepth=0`), 버스 `ACK` 종단 단락 |
| `A09` | DOT 미연결 시 Antigravity 단독 작업 지속 | **PASS** | 공식 Desktop `NOT_RUN` | 중계 저장소 부재 시 `standaloneReady=true, dotConnected=false` 무중단 복원 |
| `A10` | Self-Ask 유효 반례의 중립 판정 반영 | **PASS** | 로컬 검증 | 상이 앵커 `T2 OPPOSE` 존재 시 `verdict="HOLD"`(`counterexample-opposition`), `selectedAnswer=null` |
| `A11` | 일상 작업에서 불필요한 Self-Ask 생략 | **PASS** | 로컬 검증 | 일상 신호 `dispatchCount=0` (`routineP95LatencyMs=1.0ms` vs 무조건 실행 `481,000ms`) |
| `A12` | 기존 스킬·MCP·정상 워커·전달 실패 재시도 보존 | **PASS** | 로컬 검증 | 3개 평면 전체 실패 시 `NOT_DELIVERED` 및 `dedupe` 미확정으로 정당한 재시도 보장 |
| `A13` | 오류 신호 및 `NOT_DELIVERED`·방향 일치 `ACKED` 분리 | **PASS** | 공식 Desktop `NOT_RUN` | 역방향 `FAILURE` 영수증에 의한 허위 `ACKED` 차단, 송신 `AGY->DOT` 영수증 결합 시에만 `ACKED` 승격 |
| `A14` | 구현과 분리된 `SOL-05`의 실행 근거 기반 최종 판정 | **PASS** (`PARTIAL_ACCEPT`) | 로컬 검증 | `common_verifier` `103`건 통과 + 보호 파일 `3종` 0-diff + `SOL-05` Round 4 `PARTIAL_ACCEPT` (`LOOP_CHECKS: 14/14`) |

---

## 8. 자동 연결이 불가능한 부분의 제약 조건 및 합법적 대체 방법 (§7, §15.8)

1. **기술·정책적 제약 조건**:
   - ChatGPT `UnlimitedAbandon DOT`(`chatgpt.com/dots`)는 OpenAI 클라우드 측 엔티티로 로컬 Antigravity Desktop이 무인으로 직접 읽고 쓸 수 있는 공개 API·웹훅·비대칭 서명키를 제공하지 않습니다.
   - `AGENTS.md`("Antigravity 계정 보호") 및 플랫폼 정책상 브라우저 세션 쿠키 추출, 비공식 프록시, 열린 창 자동 붙여넣기·제출은 엄격히 금지됩니다.
2. **합법적 대체 경로 (채택한 B+C 하이브리드)**:
   - 비밀값이 제거되고 Git 커밋 URL과 워킹트리 SHA-256(`inputSha256`)이 봉인된 `<=1,599B` JSON 인계 카드를 사용자가 ChatGPT `UnlimitedAbandon DOT` 대화창에 전달하고, DOT가 출력한 JSON 응답·영수증 카드를 `import-from-dot`으로 반입합니다.

---

## 9. 남은 문제와 다음 결정적 검증 1단계 (§15.9)

- **남은 항목**: 실제 ChatGPT 웹 UI의 `UnlimitedAbandon DOT` 세션을 통한 라이브 왕복 영수증(`A01~A03`의 `LIVE_CHATGPT_DOT_NOT_RUN` → `LIVE_PASS` 전환).
- **다음 결정적 검증 1단계**:
  1. 이미 생성·봉인된 `var/agy-dot-relay-20261207/cards/agy_to_dot_outbound.card.json`(`1,385B`) 전문을 ChatGPT `UnlimitedAbandon DOT`에 붙여넣고 `READ` 영수증 및 역방향 `SIGNAL`(`CONTEXT_ADVISORY`) + `APPLIED` JSON 카드를 파일로 저장합니다.
  2. 아래 명령 한 줄씩으로 반입해 라이브 왕복과 새 채팅 복원(`A01~A03`)을 확정합니다:
     ```powershell
     python -B scripts/agy_dot_relay.py --store var/agy-dot-relay-20261207/relay-store import-from-dot --file <dot_read_receipt.json>
     python -B scripts/agy_dot_relay.py --store var/agy-dot-relay-20261207/relay-store import-from-dot --file <dot_advisory_signal.json>
     python -B scripts/agy_dot_relay.py --store var/agy-dot-relay-20261207/relay-store import-from-dot --file <dot_applied_receipt.json>
     ```
