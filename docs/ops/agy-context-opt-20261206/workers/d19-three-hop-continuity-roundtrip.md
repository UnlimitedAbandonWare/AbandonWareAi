# d19 — 로컬 드라이런 3-hop continuity roundtrip

## 결론(3줄 이내)

1. 격리된 `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121`에서 **AGY Wave 1 → Codex Sub-Dealer `<1.6KB` brief → compaction 후 AGY Wave 2 resume**를 실제 로컬 실행했고, harness는 `PASS`/`roundtripDiffCount=0`으로 종료했다(`python -B var\agy-context-opt-20261206\d19-three-hop-continuity-roundtrip\roundtrip_harness.py` -> exit 0; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:115-122`).
2. 초기 goal, 최신 `instructionEpoch=2`, non-goals 3개, lease 2건, postimage SHA-256 2건이 pre-compaction canonical과 post-resume canonical에서 **100% 동일**했다. 독립 byte 비교 명령도 `canonical-byte-equal True bytes 3081 3081` -> exit 0이었다.
3. 단, `<1.6KB` subdealer brief는 surgical projection이며 non-goals/lease 전체를 직접 싣지 않는다. roundtrip 보존은 설계대로 **durable sentinel snapshot + isolated central lease store + continuity ledger**의 결합으로 달성됐다. brief 단독을 canonical state로 취급하면 안 된다.

## 범위·방법

- 캠페인 기준선은 재측정하지 않고 재사용했다. RC-5는 Anchor/Delta/Tombstone 분리와 검증 receipt 손실 문제, RC-6은 `instructionEpoch`와 stale-fact 격리 문제다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:24-25`.
- wire card와 canonical snapshot을 분리하는 설계 근거는 d10을 재사용했다: `docs/ops/agy-context-opt-20261206/workers/d10-codex-vs-agy-compaction-mechanisms.md:84-110`.
- production 메커니즘은 수정하지 않고 호출만 했다. sentinel snapshot은 state revision마다 immutable JSON과 SHA-256을 쓰고(`scripts/agy_context_sentinel.py:247-257`), directive는 CAS로 epoch를 전진시키며 non-goals를 유지한다(`scripts/agy_context_sentinel.py:375-512`). 카드 compaction loop는 initial/latest epoch와 snapshot pointer를 보호한다(`scripts/agy_context_sentinel.py:789-859`).
- lease는 production `cmd_claim_edit`의 overlap/preimage/generation 경로를 사용했다(`scripts/central_exec_coordinator.py:435-490`). 다만 dry-run 격리를 위해 harness 안에서만 `SCRIPT_DIR`를 fixture root로 일시 rebound해 `_claim_preimages`가 실제 repo가 아니라 isolated fixture를 읽게 했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:64-87`.
- compact 후 resume는 메모리 객체 재사용이 아니라 새 `SentinelStore`/`ContinuityLedger` facade를 만들어 durable 파일만 읽는 방식으로 모의했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:362-376`.

## 3-hop 실행 시퀀스

### Hop 1 — AGY Wave 1 anchor 및 lease 생성

- fixture `dryrun/target-a.txt`, `dryrun/target-b.txt`, `dryrun/wave1-owned.txt`만 isolated root 아래 만들고, 초기 goal/non-goals/제약을 sentinel에 기록했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:187-219`.
- `wave-1` campaign과 `d19sub` edit task를 만들고, `agy-wave1` lease 1건과 `codex-subdealer` lease 1건을 비겹침 경로에 획득했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:221-256`.
- 중간 지시를 넣어 sentinel epoch을 `1 -> 2`로 올리고 `no ~/.gemini changes` non-goal을 추가했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:258-271`.

### Hop 2 — Codex Sub-Dealer `<1.6KB` brief와 verified return

- production `build_codex_subdealer_brief`가 생성한 wire는 **1,104B**이며 `instructionEpoch=2`와 두 preimage SHA-256을 포함했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/hop2-codex-subdealer-brief.json:20-35`. production 구현 anchor는 `scripts/agy_continuous_engine.py:1129-1185`다.
- Codex 역할 fixture가 두 파일만 수정했고, independent receipt(`sol-independent:d19-dryrun-receipt-001`)가 있는 결과만 sentinel verified ledger에 승격됐다. postimage는 `target-a=0a432a5d...`, `target-b=35ec751e...`다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/post-resume-anchor-card.json:58-70`.
- handoff packet은 `instructionEpoch=2`, claim `ce-codex-subdealer` generation `1`, `leaseReleased=false`, `reconciledDelivery=true`를 보존했다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/hop2-continuity-handoff.json:19-32`. full postimage/preimage map은 같은 파일 `:68-92`에 있다.
- ledger 기록/재조회는 production `ContinuityLedger.record_handoff/get_latest`를 사용했다(`scripts/orch/dyn/continuity_handoff.py:411-466`).

### Hop 3 — synthetic compaction 후 AGY Wave 2 resume

- synthetic transcript에 `type=CHECKPOINT,source=SYSTEM,status=DONE`와 `# Resuming from a compaction` 본문을 넣었고, production detector가 1회만 `391B` re-anchor를 발생시켰다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/compaction-checkpoint-detection.json:1-15`.
- post-resume anchor card에는 initial goal, epoch 1/2 instruction chain, non-goals 3개, snapshot `snapshots/rev-0004.json` 및 SHA-256이 그대로 남았다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/post-resume-anchor-card.json:7-53`.
- resume 후 `wave-2` read-only verification task를 append했고 wave 수는 `2`, `directiveRevision=2`, `driftDetected=false`, `intentVerified=true`였다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/wave2-compaction-card.json:3-25`.

## roundtrip diff=0 증거

비교 대상 canonical 필드는 다섯 핵심 축 + handoff continuity core다: initialGoal, latest instruction epoch/digest/supersedes, active nonGoals, lease claim object 전체, verified postimage map, handoff epoch/ownership/hash core. 추출 규칙은 `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:143-170`이고 leaf diff 규칙은 `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/roundtrip_harness.py:173-184`다.

| 항목 | 결과 | 근거 |
|---|---:|---|
| 초기 goal | preserved=true | `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:70-74`; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/pre-compaction-canonical.json:31`; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/post-resume-canonical.json:31` |
| 최신 instruction epoch | preserved=true, epoch=2, digest `d054cdff...`, supersedes=1 | `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:75-82`; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/post-resume-anchor-card.json:31-43` |
| non-goals | preserved=true, 3개 | `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:88-95`; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/post-resume-anchor-card.json:33-37` |
| leases | preserved=true, 2건, canonical lease SHA-256 `01a9141f...` | `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:83-87`; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/pre-compaction-canonical.json:37-78` |
| postimage SHA-256 | preserved=true, 2파일 exact map | `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:96-104`; `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/hop2-continuity-handoff.json:80-87` |
| 전체 canonical | before/after SHA-256 `a8c42a2e...` 동일, diff=0 | `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:115-122` |
| 독립 byte 비교 | `canonical-byte-equal True bytes 3081 3081` -> exit 0 | 실행 명령: `python -B -c "...read_bytes() equality..."` |

`summary.json`의 16개 check는 모두 true다(`var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:13-29`). 특히 brief cap, epoch, preimage exact, handoff postimage exact, lease reference, checkpoint 1회성, snapshot digest, canonical equality, wave2 append가 포함된다.

## 해석과 한계

1. 이 실험은 **파일 상태를 canonical source로 두는 설계**를 검증했다. 대화 요약이나 compressed context만 canonical로 취급하지 않았다. 이는 Codex context compaction 스킬의 “상태는 파일, 대화에는 포인터” 원칙과 같다.
2. `<1.6KB` brief는 task files, epoch, preimage, 다음 acceptance를 전달하는 surgical envelope다(`var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/sandbox/run-20261206-135121/artifacts/hop2-codex-subdealer-brief.json:20-35`). non-goals/lease는 각각 sentinel snapshot과 central lease store가 보존했다. 따라서 brief만 떼어내 재개하면 본 실험의 100% 보존을 재현할 수 없다.
3. isolated fixture가 실제 repo 아래 `var/`에 있으므로 `git rev-parse`는 부모 repo HEAD `877b779f...`를 읽었다. 이는 read-only 관측이며 git write는 없었다. 파일 SHA-256 검증과 task scoping은 harness가 만든 fixture root 기준으로 수행했다.
4. lease의 `expiresAt`은 dry-run 시점의 TTL이므로 운영 lease 정책 평가가 아니라 “compaction 전후 레코드 불변성” 평가다. lease generation, worker, paths, runId, taskId, preimage를 포함한 claim object가 byte 단위 canonical 비교에서 유지됐다.
5. `wave-2` append는 post-resume 행동 증명이며 product source 수정이나 실제 Codex/Desktop 세션 실행은 아니다.

## Acceptance 매핑

1. `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json with roundtrip diff=0 proof` — **PASS**. `result=PASS`, `roundtripDiffCount=0`, `roundtripDiffs=[]`, canonical before/after SHA-256 equality가 있다: `var/agy-context-opt-20261206/d19-three-hop-continuity-roundtrip/summary.json:115-123`.
2. `docs/ops/agy-context-opt-20261206/workers/d19-three-hop-continuity-roundtrip.md Korean report` — **PASS**. 본 문서.

## NOT_RUN

- Gradle/build/test suite: NOT_RUN(분석·증거 전용 brief, product source 변경 없음).
- server restart/live browser/provider/API calls: NOT_RUN(격리 로컬 dry-run).
- 실제 Antigravity/Codex Desktop 세션의 네이티브 compaction: NOT_RUN( synthetic `SYSTEM CHECKPOINT` transcript 사용).
- product source/scripts/config/`~/.gemini` 수정: NOT_RUN(strict write boundary).
