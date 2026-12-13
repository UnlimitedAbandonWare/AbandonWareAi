# d18 — worker DONE/PASS 미검증 주장 격리 설계 감사 (2026-12-06)

## 결론 (3줄)

1. 현재 `scripts/common_verifier.py`, `scripts/devin_sol_evidence_packet.py`, `scripts/agy_continuous_engine.py`만으로는 요구 조건을 충족하지 못한다. self-report `DONE/PASS`가 `verified` 또는 ground-truth성 `PASS`로 승격되는 경로가 남아 있다.
2. 특히 evidence packet은 worker가 쓴 `accepted=true`와 정확한 SHA-256만으로 `verificationStatus=verified`가 될 수 있고, continuous engine은 receipt 없는 `passed=True`를 `PASS` 단계와 compaction count로 옮긴다.
3. 설계안은 새 프레임워크가 아니라 이미 구현된 `agy_context_sentinel.record_subagent_outcome`의 3계층 게이트와 `continuity_handoff.filter_remaining_acceptance`의 strict predicate를 canonical gate로 재사용해, 부족한 주장을 정확히 `CLAIM_UNVERIFIED`로 격리하고 compacted ground-truth에서 제외하는 것이다.

## 범위 · 방법 · 재사용한 기준선

- 쓰기 범위: 이 보고서와 `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/`뿐이다. `scripts/*.py`, 제품 소스, 설정, `~/.gemini`는 수정하지 않았다.
- Gradle, 서버 재기동, 유료/라이브 외부 API, 비밀 파일 열람은 실행하지 않았다. 정적 감사 + 로컬 scoped Python 테스트 + temp-dir adversarial probe만 사용했다.
- 캠페인 기준선은 재계산하지 않고 재사용했다. RC-5는 lossy flat compaction과 unbounded return payload를, RC-6은 epoch/ stale-fact 격리 부재를 지적한다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:24-25`.
- 기존 검증 자산은 exact hash 재사용 원칙을 이미 확정했다: `DIRECT_REUSE`는 정규 해시와 라이브 SHA-256 일치를 요구하고, `REVERIFY_REQUIRED`는 1바이트 drift나 `result.json` 해시 불일치 시 PASS 채택을 금지한다: `docs/ops/agy5-parallel-20261206/REPORT.md:74-77`.
- d04의 검증된 전이 분석도 “강한 reuse는 HEAD+postimage exact-match와 verified Codex ticket absorption에만 있다”고 좁혀 있다: `docs/ops/agy5-parallel-20261206/workers/d04-handoff-result-transfer.md:3-6`, `:34-35`.
- 현재 캠페인 worker 문서들은 같은 방향의 compaction 설계를 제안하지만, 본 감사의 판정 근거는 아래 라이브 파일 앵커와 temp probe다.

## 실행한 검증 명령

| 명령 | exit | 결과 |
| --- | ---: | --- |
| `python -B scripts/test_common_verifier.py` | 0 | `23/23 cases behaved` |
| `python -B scripts/test_devin_sol_evidence_packet.py` | 0 | `Ran 20 tests ... OK` |
| `python -B scripts/test_agy_continuous_engine.py` | 0 | `Ran 10 tests ... OK` |
| `python -B scripts/test_agy_context_sentinel.py` | 0 | `Ran 29 tests ... OK` |
| `rg -n 'agy_context_sentinel|record_subagent_outcome|claimQuarantine|verifiedStateLedger' scripts/common_verifier.py scripts/devin_sol_evidence_packet.py scripts/agy_continuous_engine.py` | 1 | 세 대상 파일에 canonical quarantine gate 직접 연결 없음 |

기존 단위 테스트는 모두 통과하지만, 아래 adversarial probe가 보여주듯 현재 테스트는 “self-verified worker claim” 승격을 막는 계약을 아직 고정하지 못했다.

## 라이브 파일 해시

| 파일 | lines | SHA-256 |
| --- | ---: | --- |
| `scripts/common_verifier.py` | 444 | `D918B1C1ED83CEE80D04DC34432C3B0D1C1C1535EEF2912D8363A084FCCB142D` |
| `scripts/devin_sol_evidence_packet.py` | 503 | `A4E6A570B8CDFB9D49983A51F0886468F7328C3D25D35EED48AF9625658144D0` |
| `scripts/agy_continuous_engine.py` | 2033 | `C204E1CB43E2CF098B171ACE3F588F766842CFB7C2B0D2DE4909DA69D662A227` |

## 파일별 감사

### 1. `scripts/common_verifier.py`

강한 점:

- 파일 헤더는 agent의 `"PASS"`/success JSON은 claim이며 evidence가 아니라고 명확히 선언하고, required command가 모두 exit 0이고 테스트가 실제 실행되며 digest가 유지될 때만 `VERIFIED_PENDING_APPROVAL`을 낸다: `scripts/common_verifier.py:4-18`.
- non-zero exit, zero tests, all-skipped, test weakening, digest mismatch를 순서대로 차단한다: `scripts/common_verifier.py:225-303`.
- `verify` 경로는 명령을 직접 실행하고 pre/post digest와 canonical spec digest를 출력한다: `scripts/common_verifier.py:346-386`.

남은 결함:

- `adjudicate`는 명령을 다시 실행하지 않고 recorded `commands[].metrics`를 재판정한다: `scripts/common_verifier.py:389-419`. 따라서 verifier-owned provenance가 없으면 worker가 만든 기록과 구분할 수 없다.
- temp probe에서 위조한 empty-pin record(`exitCode=0`, `testCount=1`, digest map empty)가 `VERIFIED_PENDING_APPROVAL`, exit 0을 반환했다: `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/adversarial_probe.json:5-12`.
- verdict는 independent verifier receipt로는 강하지만, `CLAIM_UNVERIFIED` enum이나 compaction ground-truth admission 계약으로 연결되지 않는다.

판정: **직접 `verify` 실행은 유효한 독립 검증 primitive**지만, `adjudicate` 출력이나 worker-supplied 기록을 그대로 ground truth로 쓰면 안 된다.

### 2. `scripts/devin_sol_evidence_packet.py`

강한 점:

- changed file을 live disk에서 읽어 SHA-256, line count, bounded excerpt를 계산한다: `scripts/devin_sol_evidence_packet.py:160-187`.
- 다중 파일에서는 모든 changed file이 declared hash와 같아야 하고, 일부만 맞는 partial hash는 false다: `scripts/devin_sol_evidence_packet.py:219-229`.
- anchor claim이 명시됐는데 실패하면 verified가 되지 않도록 하는 guard가 있다: `scripts/devin_sol_evidence_packet.py:230-243`.

남은 결함:

- `accepted`는 worker가 쓴 `result.json`의 self-report인데도 `verificationStatus`의 핵심 조건이다: `scripts/devin_sol_evidence_packet.py:240-243`.
- packet top-level `status`와 `summary`는 worker result를 그대로 복사한다: `scripts/devin_sol_evidence_packet.py:347-349`. 따라서 compact packet에서 `status=DONE`이 quarantine 상태와 나란히 노출되어 downstream이 완료로 읽을 수 있다.
- acceptance/check evidence와 `cmd -> exit N` 문자열은 재실행하지 않고 최대 8개 복사한다: `scripts/devin_sol_evidence_packet.py:191-208`.
- temp probe에서 worker의 `accepted=true`와 정확한 live SHA-256만으로 `verificationStatus=verified`, `hasClaimUnverifiedTag=false`가 관측됐다: `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/adversarial_probe.json:49-58`.

판정: 현재 로직은 **hash consistency checker**로는 유용하지만 independent verification gate가 아니다. self-declared hash는 파일이 존재한다는 사실만 증명할 뿐 작업 정확성이나 독립 수락을 증명하지 못한다.

### 3. `scripts/agy_continuous_engine.py`

강한 점:

- patch transaction 검증은 apply-time postimage map이 없으면 HOLD하고, verify 전 live hash를 비교한 뒤 명령을 직접 실행하며, verify 후에도 live postimage가 다르면 무효화한다: `scripts/agy_continuous_engine.py:1426-1511`.
- SOL-5 PASS는 exact thread id, artifact SHA-256, 현재 intent/directive revision과 live artifact digest를 다시 확인한다: `scripts/agy_continuous_engine.py:1526-1628`, `scripts/agy_continuous_engine.py:1733-1794`.
- Codex verified ticket은 exact postimage가 live SHA와 같을 때만 baseline과 failed task를 승격한다: `scripts/agy_continuous_engine.py:1015-1116`.

남은 결함:

- `VERIFIED_WORK_STAGES`가 `PASS`를 포함하므로 stage 문자열만으로 verified work 취급된다: `scripts/agy_continuous_engine.py:89-90`.
- `preserve_and_reuse_partial`은 observed row가 `result=PASS`이고 nonempty evidence만 있으면 independentSession false여도 completedChecks에 넣고 acceptance를 제거한다. strict epoch 필드도 없다: `scripts/agy_continuous_engine.py:733-769`. probe에서는 self-report 한 줄이 `reusedCount=1`, `remainingCount=0`이었다: `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/adversarial_probe.json:14-23`.
- `record_verification_outcome`은 `passed=True`라는 입력만으로 `stage=PASS`를 기록하고 milestone을 전진시킨다. independent receipt나 expected postimage 비교가 없다: `scripts/agy_continuous_engine.py:1807-1835`. probe는 `stage=PASS`, compaction card `PASS=1`, quarantine field absent를 보였다: `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/adversarial_probe.json:25-35`.
- wave compaction card는 `stageCounts`, `verifiedPatchUnits`, `absorbedCodexDeltas`, remaining projection만 담고 `claimQuarantine`/`quarantinedClaims`가 없다: `scripts/agy_continuous_engine.py:1677-1730`.
- fleet accounting은 `stage in VERIFIED_WORK_STAGES`만으로 verified bucket에 넣으므로 receipt 없는 PASS도 `verifiedAcceptedCount=1`이 된다: `scripts/agy_continuous_engine.py:1878-1939`; probe: `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/adversarial_probe.json:37-47`.

판정: patch transaction/SOL-5/Codex ticket 경로는 강하지만, **generic worker completion ingestion과 compaction projection은 여전히 self-PASS 오염을 허용**한다.

## 이미 존재하는 canonical 기반 — 재사용해야 할 대상

- `agy_context_sentinel`의 헤더는 VerifiedStateLedger에 live SHA-256 + independent receipt가 있는 항목만 넣고, DONE/PASS claim 누락은 ClaimQuarantine에 둔다고 명시한다: `scripts/agy_context_sentinel.py:8-19`.
- `record_subagent_outcome`은 stale epoch/tombstone을 먼저 격리하고, 모든 postimage를 live disk SHA-256과 비교하며, verifier가 task/run/self/worker와 다르고 verdict PASS인 receipt가 있을 때만 `SHA256_VERIFIED` 또는 `SOL5_ACCEPTED`로 승격한다: `scripts/agy_context_sentinel.py:515-644`.
- `reconcile_live_state`는 verified entry의 파일이 1바이트라도 바뀌면 `STALE_PASS`, 사라지면 `EVIDENCE_UNAVAILABLE`로 강등한다: `scripts/agy_context_sentinel.py:647-705`.
- Anchor card는 `verifiedStateLedger`, `claimQuarantine`, `supersededTombstones`를 별도 projection으로 유지한다: `scripts/agy_context_sentinel.py:767-785`.
- strict continuity 필터는 independentSession, exact base/postimage, strict integer instructionEpoch를 요구한다: `scripts/orch/dyn/continuity_handoff.py:112-147`.
- 그러나 세 대상 파일은 이 gate를 직접 참조하지 않는다(`rg` exit 1). 중복 구현이 아니라 이 canonical gate를 호출/공유해야 한다.

## 설계 — strict quarantine 규칙

### A. 해석 원칙

파일 산출물이 있는 worker `DONE/PASS`는 다음 두 조건을 **동시에** 만족할 때만 ground-truth fact가 된다.

1. verifier-owned independent receipt가 존재하고 현재 intent/epoch/acceptance identity에 유효하다.
2. complete canonical postimage map이 live SHA-256과 exact equality다.

둘 중 하나만 있으면 fact가 아니다. 파일이 없는 행동/관측 검증은 verifier-owned 실행 영수증이 필요하다. self-report의 정확한 SHA-256은 “현재 바이트 식별”에는 쓸 수 있어도 “독립 검증”은 아니다.

### B. canonical evidence tier

| tier | ground-truth eligible | 의미 |
| --- | --- | --- |
| `CLAIM_UNVERIFIED` | false | worker DONE/PASS/VERIFIED claim이지만 independent receipt, provenance 또는 required live hash equality가 없다 |
| `SHA256_OBSERVED` | false | live bytes가 declared postimage와 맞지만 independent verification이 없다 |
| `INDEPENDENTLY_VERIFIED` | true | verifier-owned command receipt PASS + required live postimage exact match |
| `SOL5_ACCEPTED` | true | 현재 intent/revision에 유효한 독립 SOL-5 receipt/artifact가 있다 |
| `STALE_PASS` | false | 과거 verified fact였지만 live postimage가 drift했다 |
| `EVIDENCE_UNAVAILABLE` | false | 필요한 artifact/evidence가 없거나 읽을 수 없다 |

### C. admission predicate

1. `result.json`의 `status`, `accepted`, `summary`, acceptance 문자열은 모두 worker claim input으로만 정규화한다.
2. verifier identity는 worker/task/run/`self`와 달라야 하고, receipt는 worker가 쓸 수 없는 verifier-owned 경로에 있어야 한다.
3. edit/file-backed claim은 모든 allowed/changed/artifact path의 canonical repo-relative map을 요구한다. 빈 map, 누락, extra path, non-64hex, live mismatch는 즉시 `CLAIM_UNVERIFIED` 또는 `STALE_PASS`다.
4. acceptance check 문자열은 canonical identity로 정규화하고, strict integer `instructionEpoch`/`directiveRevision`이 현재 또는 명시적 supersedes chain과 일치해야 한다.
5. 통과 항목만 `verifiedStateLedger`/`verifiedReceipts`에 append하고 compaction의 `verifiedFacts`에 넣는다. 실패 항목은 원문 status를 지우지 않되 `CLAIM_UNVERIFIED`와 reason을 `quarantinedClaims`에 남긴다.

### D. 파일별 최소 설계 변경

#### `common_verifier.py`

1. `verify` receipt에 `verifierId`, `verifierRunId`, `inputClaimSha256`, `acceptanceSha256`, `artifactPostimages`, `receiptSha256`, started/finished timestamp를 추가한다.
2. orchestrator가 실행하고 verifier-owned path에 쓴 receipt만 independent receipt로 인정한다. worker result dir에 있는 유사 JSON은 claim이다.
3. `adjudicate`는 재판정 도구로 남기되, provenance-less/empty-pin record는 ground-truth verified로 반환하지 않는다. file-backed edit claim은 non-empty complete pins를 요구한다.
4. test count parsing은 실행된 harness 출력이라는 사실을 receipt에 바인딩하고, command selection/spec는 worker가 임의로 약화할 수 없게 acceptance digest와 연결한다.

#### `devin_sol_evidence_packet.py`

1. top-level `status`를 `claimedStatus`로 분리하거나, 최소한 `groundTruthStatus`/`claimClass`를 추가해 downstream이 raw DONE을 사실로 읽지 않게 한다.
2. `verificationStatus` enum을 정확히 `CLAIM_UNVERIFIED`, `SHA256_OBSERVED`, `INDEPENDENTLY_VERIFIED`, `SOL5_ACCEPTED`, `STALE_PASS`, `EVIDENCE_UNAVAILABLE`로 확장한다.
3. `accepted`와 self-declared sha는 consistency input으로만 사용하고 independent receipt가 없으면 절대 `verified`가 되지 않게 한다.
4. byte-cap shrink가 excerpt/summary를 삭제하더라도 `claimClass`, `groundTruthEligible=false`, quarantine reason은 마지막까지 보존한다.

#### `agy_continuous_engine.py`

1. worker return은 `record_verification_outcome`에 직접 `passed=True`로 넣지 않고 `agy_context_sentinel.record_subagent_outcome` 또는 공유 canonical gate를 통과시킨다.
2. receipt 없는 완료는 `COMPLETED_UNVERIFIED`/`CLAIM_UNVERIFIED`로 두고 `VERIFIED_WORK_STAGES`에서 분리한다. `PASS`는 receipt-backed만 사용한다.
3. `preserve_and_reuse_partial`은 `continuity_handoff.filter_remaining_acceptance`와 동일한 strict predicate를 사용한다: independentSession/receipt, strict epoch, canonical acceptance identity, exact live postimages.
4. wave compaction card는 `verifiedFacts`와 `quarantinedClaims`를 분리한다. `stageCounts`는 운영 projection으로 남길 수 있지만 ground-truth facts가 아님을 schema에 명시한다.
5. `summarize_fleet_accounting`은 stage PASS만으로 verified를 세지 말고 receipt-backed row만 verified로 센다. receipt-less PASS + deliverable은 `COMPLETED_UNVERIFIED_DELIVERABLE`에 넣는다.
6. compaction 전에 `reconcile_live_state`와 동일한 live-hash drift demotion을 적용해 stale PASS가 verifiedFacts에 남지 않게 한다.

### E. compaction 계약

- compacted ground-truth facts는 verifier-admitted fact만 포함한다. worker 원문 완료 주장은 `quarantinedClaims`의 count/id/reason 참조로만 남긴다.
- 카드 cap을 넘으면 quarantine/exclusion 의미를 삭제하지 않고 참조형으로 줄인다. `CLAIM_UNVERIFIED`를 생략하고 PASS count만 남기는 것은 오염이다.
- d10 worker가 제안한 PASS reuse predicate와 같은 방향이다: independent verifier/session, epoch/supersedes, scoped live postimage, canonical acceptance identity, snapshot/stateRev를 모두 만족할 때만 재사용한다: `docs/ops/agy-context-opt-20261206/workers/d10-codex-vs-agy-compaction-mechanisms.md:112-123`.

## 최소 회귀 테스트 계획

1. packet: self `accepted=true` + correct SHA-256 + no independent receipt => `CLAIM_UNVERIFIED`, `groundTruthEligible=false`.
2. common verifier: forged empty-pin adjudicate record => ground-truth verified 아님.
3. continuous reuse: self PASS evidence => `reusedCount=0`, acceptance 유지.
4. continuous ingestion: verifier-owned receipt 없음 => `PASS` stage/milestone 없음, quarantine row 생성.
5. fleet accounting: receipt-less PASS => `verifiedAcceptedCount=0`, unverified bucket 포함.
6. compaction: self claim이 `verifiedFacts`에 없고 deterministic `quarantinedClaims` count/id가 남는다.
7. positive path: verifier-owned receipt + exact live postimages => `INDEPENDENTLY_VERIFIED` 및 fact admission.
8. drift path: admission 후 1바이트 변경 => `STALE_PASS` 또는 `CLAIM_UNVERIFIED`로 강등되고 다음 compaction fact에서 제거된다.

## 최종 판정

- 현재 코드: **NONCOMPLIANT**. 정적 앵커와 temp probe가 self-PASS 승격 경로를 확인했다.
- 설계 방향: **READY**. 기존 sentinel/continuity gate를 재사용하면 새 큐나 새 데몬 없이 최소 패치로 닫을 수 있다.
- 구현은 이 brief 범위가 audit/design-only이므로 수행하지 않았다.

## Acceptance mapping 및 NOT_RUN

1. `var/agy-context-opt-20261206/d18-unverified-claim-quarantine-design/summary.json` with quarantine rule checks — PASS. valid JSON, `quarantineRuleChecks` 10개 포함.
2. `docs/ops/agy-context-opt-20261206/workers/d18-unverified-claim-quarantine-design.md` Korean report — PASS. 본 파일.
3. 구현 패치 — NOT_RUN(audit/design-only). Gradle/full suite — NOT_RUN(brief 금지). live provider/API — NOT_RUN(brief 금지). server restart — NOT_RUN(brief 금지).
