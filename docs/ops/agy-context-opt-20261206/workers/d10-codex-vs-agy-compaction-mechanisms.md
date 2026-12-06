# d10 — Codex vs Antigravity compaction/resume 메커니즘 비교

## 결론 (3줄 이내)

1. Codex 생존 패턴의 핵심은 “작은 카드” 자체가 아니라 **canonical state는 파일, 대화에는 hard-cap projection, revision/hash/CAS로 검증, 의무 손실은 명시적 실패**라는 분리다.
2. `agy_continuous_engine`은 이미 persistent campaign store, `intentSha256`, immutable wave `planSha256`, hash-gated PASS reuse, 실패 분류를 갖고 있지만 `WAVE_CARD_SCHEMA`는 count/절단 projection이고 durable compaction-card writer가 없다.
3. Antigravity 2-3시간 세션에는 `<=3KB RESUME.md`를 그대로 옮기기보다 **<=1.6KB wire envelope + hash-bound immutable snapshot + scoped postimage·instructionEpoch 기반 PASS reuse**를 이식해야 한다. native compact prose, 반복 hook 주입, raw output 누적, HEAD-only 재사용 판정은 부활시키지 않는다.

## 범위·방법

- 캠페인 지시대로 `CAMPAIGN.md`를 먼저 읽고 640개 brain 재스캔 없이 고정 사실만 재사용했다. 장시간 코퍼스 431개, 3시간 이상 35개, late-session 반복 호출 증가, RC-5/RC-6은 `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:12-25`다.
- 비교 대상 4개 파일만 정적으로 읽었다: `tools/codex-context/resume_card.py`, `scripts/checkpoint_doctor.py`, `scripts/build_codex_context_pack.py`, `scripts/agy_continuous_engine.py`.
- 기존 검증 보고서는 재계산하지 않고 다음 사실만 가져왔다.
  - d04: exact-ID 없이 scope만으로 완료 결과를 검색하는 공용 인덱스는 없고, 강한 reuse는 HEAD+postimage exact-match와 verified ticket absorption에 있다: `docs/ops/agy5-parallel-20261206/workers/d04-handoff-result-transfer.md:3-6`, `:21-35`.
  - d09: `agy_fleet` 10개 도구가 전역/플러그인에 중복 노출됐으므로 새 MCP 표면 추가는 피해야 한다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:25-35`.
  - d10(hook): `yield to Codex`가 commander transcript에 183회/91,686B 반복됐고, deprecated `ephemeralMessage`도 hidden system message가 된다: `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:40-44`.
  - d11: commander와 lease/verification rail은 keep, 중복 orchestration 표면은 merge/combine 방향이다: `docs/ops/agy5-parallel-20261206/workers/d11-skill-overlap-orchestration.md:3-7`.
  - d17: steady-state는 3 동시성이 효율·수용률에서 우세하고 5+는 burst-only 판단이다: `docs/ops/agy5-parallel-20261206/workers/d17-session-scaling-metrics.md:3-7`.
- 네이티브 CHECKPOINT 손실도 재계산하지 않고 d01을 인용했다. compact transcript에서 Task Overview/Key Findings/Active Context가 0% 가시성이고, 압축 후 10 turn에서 repeat-read/error가 상승했다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:55-82`.
- 실행 제한을 지켰다: 소스/스크립트/config/`~/.gemini` 수정 0, Gradle 0, 서버 재시작 0, 유료 또는 live external API 0, secret/git write 0.

## 메커니즘 비교표

| 메커니즘 | Codex 쪽 검증된 동작 | AGY continuous engine의 현재 동작 | 전이 판정 |
|---|---|---|---|
| hard-cap resume card | `RESUME.md`는 히스토리 재독을 막기 위한 40줄/3072B 카드다: `tools/codex-context/resume_card.py:2-3`, `:16`, `:30-31`. 상태·목표·non-goal·blocker·access failure·remaining·다음 한 수·금지를 고정 섹션으로 둔다: `tools/codex-context/resume_card.py:209-255`. | wave card는 `<=1,600B`를 목표로 하지만 cap 초과 시 `remainingTasks`, `protectedCodexPaths`, `remainingAcceptance`를 순차 삭제한다: `scripts/agy_continuous_engine.py:1677-1730`. | **ADAPT-P0**. 작은 카드는 유지하되 protected field와 droppable projection을 분리한다. |
| 의무 손실 처리 | `EXTRA_MARK`가 붙은 선택 줄만 버리고 mandatory line은 보호한다. mandatory만으로 cap을 넘으면 조용히 자르지 않고 over-cap 카드를 내 `--check`/main이 실패한다: `tools/codex-context/resume_card.py:258-303`, `:486-496`. | wave card의 while-loop는 상태 단서를 줄여서라도 cap을 맞춘다: `scripts/agy_continuous_engine.py:1717-1729`. | **ADAPT-P0**. identity/epoch/hash/non-goal/tombstone 참조는 절대 자르지 않고, 못 넣으면 FAIL/STALE로 멈춘다. |
| 현재성 바인딩 | status는 `state.md` continuity contract가 caller-supplied `user:<ref>`와 expected revision에 맞을 때만 신뢰하고 아니면 UNVERIFIED다: `tools/codex-context/resume_card.py:98-124`. | campaign은 `directiveRevision`과 `intentSha256`를 갖고, mid-campaign 지시는 revision을 올리고 intent를 재계산한다: `scripts/agy_continuous_engine.py:272-285`, `:1647-1674`. | **ADOPT-P0**. directiveRevision/epoch과 snapshot CAS stateRev를 분리해 wire card에 모두 싣는다. |
| canonical machine contract | `awx.task-continuity.v1`은 exact field set을 요구하고 deliverable은 sha256을 가진다: `scripts/checkpoint_doctor.py:33-39`, `:318-370`. 중복 JSON 필드와 누락을 fail-closed로 거부한다: `scripts/checkpoint_doctor.py:373-389`. | campaign.json도 persistent state지만 compactionCards는 초기화만 있고 writer가 없다는 것이 d05의 확인이다: `scripts/agy_continuous_engine.py:309-313`, `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:44`. | **REQUIRED-P0**. durable machine state 없이 wave card만으로 재개하지 않는다. |
| CAS/atomic write | state write는 mutex, expected revision CAS, instruction supersession 검사, preimage recheck, atomic `os.replace`를 사용한다: `scripts/checkpoint_doctor.py:392-462`. | CampaignStore 역시 mutex와 atomic JSON write를 사용하고 wave append도 같은 lock에서 planSha256을 고정한다: `scripts/agy_continuous_engine.py:218-251`, `:647-730`. | **KEEP+EXTEND-P0**. 이미 있는 primitive를 compaction snapshot/card append로 확장한다. |
| freshness digest | context pack은 <=200줄/<=12KB이고 원본 hash table, generationSha256, bodySha256으로 stale을 판정한다: `scripts/build_codex_context_pack.py:3-8`, `:37-42`, `:353-390`. 판정은 metadata cache가 아니라 source bytes를 다시 읽는다: `scripts/build_codex_context_pack.py:528-552`. | `status`는 카드를 즉석 계산해 JSON으로 출력할 뿐 durable artifact hash/ freshness check가 없다: `scripts/agy_continuous_engine.py:1943-1966`, `:2016-2018`. | **ADOPT-P0**. snapshot file+sha256을 쓰고 no-write digest/refresh-if-stale 계약을 둔다. |
| single-writer refresh | context pack refresh는 lock 안에서 generation을 다시 읽고, source drift면 쓰기를 중단하며 atomic replace한다: `scripts/build_codex_context_pack.py:753-818`. | continuous engine은 campaign state를 lock 아래 저장하지만 compaction card는 저장하지 않는다: `scripts/agy_continuous_engine.py:248-251`, `:1677-1730`. | **KEEP+EXTEND-P0**. snapshot write→sha 계산→card append를 하나의 CAS 단위로 묶는다. |
| PASS reuse | completion은 artifact sha와 delivery evidence의 sha/version/taskRevision/environment가 맞아야 한다: `scripts/checkpoint_doctor.py:557-616`. | `preserve_and_reuse_partial`은 PASS+`baseCommit==HEAD`+`postimageSha256==live scoped hashes`일 때만 check를 유지한다: `scripts/agy_continuous_engine.py:733-769`. | **ADAPT-P0**. exact hash gate는 keep, HEAD-only gate는 scoped hash+epoch으로 바꾼다. |
| independent evidence/epoch | strict continuity 계층은 PASS, check, independentSession=true, evidence, baseCommit/postimage 일치, strict integer `instructionEpoch` 일치를 요구한다: `scripts/orch/dyn/continuity_handoff.py:117-147`. | continuous engine의 completedChecks에는 `instructionEpoch`가 없어 epoch 생략값 1로 간주될 수 있다는 결함이 이미 확인됐다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:44-45`. | **REQUIRED-P0**. PASS reuse는 independent evidence+epoch+scoped postimage가 모두 맞을 때만이다. |
| 실패 분류 | checkpoint doctor는 errors/remedies/single nextAction을 반환해 맹목적 재시도를 피한다: `scripts/checkpoint_doctor.py:14-17`, `:1007-1022`. | engine은 401/403 stop, 429 live-owner hold/cooldown, local expiry, delivery hold, context pollution을 구분한다: `scripts/agy_continuous_engine.py:782-888`. | **KEEP+SURFACE-P1**. failureClass/replaces/runId를 wave snapshot의 typed field로 올린다. |
| Anchor-Delta-Tombstone | continuity contract는 goal/nonGoals/deliverables/remaining/blockers/accessFailures를 typed field로 갖고 superseded delivery는 `supersededBy` binding을 요구한다: `scripts/checkpoint_doctor.py:37-43`, `:331-365`, `:571-574`. | wave card는 stageCounts와 잘린 remaining 목록 중심이라 anchor/delta/tombstone이 없다. RC-5도 동일하게 지적한다: `scripts/agy_continuous_engine.py:1690-1716`, `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:24`. | **REQUIRED-P0**. 아래 설계안처럼 세 층을 분리한다. |

## 해석: 무엇이 “Codex 생존 패턴”인가

### 1. `<=3KB RESUME.md`는 기억 장치가 아니라 안전한 projection이다

`resume_card.py`는 optional input이 없으면 건너뛰지만 현재 상태는 임의 텍스트에서 상속하지 않는다. 현재 상태는 continuity contract와 caller가 준 최신 instructionRef/expected revision이 맞을 때만 사용하고, 아니면 UNVERIFIED다: `tools/codex-context/resume_card.py:12-16`, `:98-124`. 카드에는 상태 출처, instructionRef/revision, goal, non-goal, blocker, access failure, remaining, lease/scope, 다음 한 수, 금지 3줄이 들어간다: `tools/codex-context/resume_card.py:209-255`.

따라서 이식해야 하는 것은 “3KB라는 숫자”보다 다음 규칙이다.

1. 대화에 상태 전체를 넣지 않는다.
2. 카드는 상태 원본이 아니라 원본을 가리키는 projection이다.
3. 최신 지시/revision과 맞지 않는 상태는 UNVERIFIED/STALE이다.
4. 보호 의무가 cap에 안 맞으면 조용히 자르지 않고 실패한다.

### 2. `checkpoint_doctor`는 human summary가 아니라 machine contract를 검증한다

continuity contract는 exact schema와 taskId/revision/instructionRef/goal/nextAction을 강제하고, deliverable에는 sha256이 필요하다: `scripts/checkpoint_doctor.py:318-370`. write는 CAS다. 예상 revision이 다르거나, taskId가 다르거나, instruction 변경이 supersedes 없이 일어나거나, 기존 required delivery obligation을 없애면 거부된다: `scripts/checkpoint_doctor.py:410-445`. 쓰기 직전에도 preimage를 다시 읽어 달라졌으면 `state-preimage-conflict`다: `scripts/checkpoint_doctor.py:451-458`.

completion 판정도 문자열 주장이 아니다. artifact source hash, delivery evidence sha/version/taskRevision/environment, 파일 destination hash를 비교한다: `scripts/checkpoint_doctor.py:557-616`. 이 패턴은 2-3시간 Antigravity 세션에서 “끝났다고 말한 적이 있다”가 아니라 “현재 파일과 현재 epoch에 대해 검증된 receipt가 있다”만 완료로 인정하게 한다.

### 3. `build_codex_context_pack`은 압축 문서보다 freshness 증명이 중요함을 보여준다

context pack은 규칙 원본 전체를 대화에 복사하지 않고 핵심 줄과 파일:줄 앵커만 모은다: `scripts/build_codex_context_pack.py:3-8`. 팩 상단에는 generationSha256과 bodySha256이 있고 source hash table이 있다: `scripts/build_codex_context_pack.py:353-390`. freshness 판정은 metadata-only cache를 신뢰하지 않고 source bytes를 읽고, source가 사라지거나 새 source가 생겨도 stale로 잡는다: `scripts/build_codex_context_pack.py:528-552`.

refresh는 dirty할 때만 일어나고 writer lock 안에서 재검사한다. lock 승자가 이미 썼으면 unchanged, 쓰는 동안 source generation이 바뀌면 `SOURCE_DRIFT_ABORT`, 최종 쓰기는 atomic replace다: `scripts/build_codex_context_pack.py:753-818`. 이는 여러 Antigravity 세션이 동시에 compaction card를 만들 때 필요한 그대로의 패턴이다.

### 4. AGY engine은 이미 절반은 갖고 있고, 카드 계층이 약하다

강한 기반은 다음과 같다.

- CampaignStore의 persistent state와 lock/atomic write: `scripts/agy_continuous_engine.py:218-251`.
- campaign의 goal/acceptance/constraints → `intentSha256`, `directiveRevision`, `directiveHistory`: `scripts/agy_continuous_engine.py:272-285`.
- task별 acceptance/completedChecks/remainingAcceptance/preimage/postimage: `scripts/agy_continuous_engine.py:321-376`.
- wave append는 이전 manifest를 변이하지 않고 새 planSha256을 고정한다: `scripts/agy_continuous_engine.py:647-730`.
- PASS check는 HEAD+postimage exact-match일 때만 재사용한다: `scripts/agy_continuous_engine.py:733-769`.
- Codex verified ticket은 exact postimage가 현재 파일과 맞을 때만 baseline을 승격하고 task를 `RESOLVED_BY_CODEX_SUBDEALER`로 바꾼다: `scripts/agy_continuous_engine.py:1015-1116`.

약한 부분은 다음과 같다.

- `compactionCards` 배열은 있지만 durable writer가 없다: `scripts/agy_continuous_engine.py:309-313`, `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:44`.
- wave card는 `stageCounts`, `verifiedPatchUnits`, `absorbedCodexDeltas`, 잘린 `remainingTasks`/`remainingAcceptance` 중심이다: `scripts/agy_continuous_engine.py:1690-1716`.
- cap 초과 시 중요한 상태 단서를 순차 삭제한다: `scripts/agy_continuous_engine.py:1717-1729`.
- PASS reuse는 현재 HEAD equality를 요구해 2-3시간 동안 무관한 커밋이 생기면 false drift가 될 수 있다. d05도 scoped equality와 HEAD provenance 분리를 요구했다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:87-89`.
- completedChecks에 instructionEpoch가 없어 strict 계층에서는 epoch가 진행된 뒤 재사용되지 않거나, 반대로 epoch 없는 PASS를 느슨하게 취급할 위험이 있다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:44-45`, `scripts/orch/dyn/continuity_handoff.py:137-147`.

## Antigravity 2-3시간 세션용 이식 설계

### A. 두 층 상태 구조

1. **wire envelope/card `awx.agy-wave-compaction-card.v2`**: `<=1,600B` 유지. 라우팅과 stale 판정에 필요한 최소 필드만 둔다.
2. **immutable snapshot `awx.agy-continuity-snapshot.v1`**: repo-local canonical JSON 파일. 수정하지 않고 새 revision으로 append한다. card에는 path/ref+sha256만 넣는다.

이 분리는 d05가 제안한 wire+snapshot 정답과 같다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:57-73`.

### B. wire protected fields — 절대 자르지 않는다

- `schema`, `campaignId`, `taskId`, `waveId`, `handoffId`
- `instructionEpoch`/`directiveRevision`, `stateRev`, `instructionRefSha256`, `supersedes`
- `intentSha256`, `snapshot{ref,sha256}`, `scopeSha256`
- `baseCommit`, `headCommitObserved` — provenance 전용
- `nextCheckId`, `status`, `failureClass`, `replaces`
- `nonGoalRefs`, `tombstoneRefs`

여기에 들어가지 않는 `stageCounts`, 최근 샘플, remaining 목록 상위 N개는 droppable projection이다. protected field가 cap을 넘으면 `CARD_OVER_CAP_STALE`로 실패해야 한다. 이는 `resume_card.py`가 mandatory line을 명시적 실패로 처리하는 규칙을 옮긴 것이다: `tools/codex-context/resume_card.py:258-303`.

### C. snapshot sections — Anchor/Delta/Tombstone 분리

- **Anchor**: goal, nonGoals, constraints, acceptance 원문, 최신 directive chain, intentSha256, directiveRevision.
- **Delta**: completedChecks, verified receipts, scoped postimages, verification command/exit/log sha, independentSession 여부, accepted evidence pointers.
- **Tombstone**: superseded directives, stale PASS, quarantined claims, 폐기된 wire packet과 사유.
- **Ownership/execution**: lease/owner/claimGeneration, originalRunId/verifierRunId/replaces lineage.
- **Freshness**: scoped preimage/postimage hashes, snapshotSha256, stateRev, observedAtUtc.

d05의 snapshot 필수 섹션과 같은 방향이다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:75-83`.

### D. PASS reuse predicate

다음 조건이 모두 맞을 때만 PASS를 재사용한다.

1. `result=PASS`이고 evidence가 있다.
2. independent verifier/session 표시가 있다.
3. 현재 `instructionEpoch`와 같거나 명시적 supersedes chain으로 승계가 허용된다.
4. 현재 scoped live postimage map과 recorded postimage map이 exact equality다.
5. acceptance check 문자열이 canonical identity로 같다.
6. snapshot hash와 상태 revision이 검증된다.

HEAD/baseCommit은 provenance로만 둔다. 무관한 HEAD 이동은 재사용을 무효화하지 않지만, scoped file hash나 epoch mismatch는 무효화한다. 이 방향은 continuous engine의 현재 hash gate를 약화하는 것이 아니라 false drift를 줄이면서 evidence/epoch 조건을 추가로 강화하는 것이다.

### E. 쓰기와 재개 프로토콜

1. wave boundary 또는 40분 milestone에서만 카드를 고정한다. 현재 engine은 이미 40분 drift milestone을 갖고 있다: `scripts/agy_continuous_engine.py:15`, `:1683-1697`.
2. CampaignStore mutex 안에서 snapshot을 쓰고 sha256을 계산한 뒤 compactionCards에 append한다.
3. expected stateRev/campaign preimage가 다르면 쓰지 않는다.
4. 압축 후 첫 행동은 transcript 재생이 아니라 card→snapshot hydration→필요한 scoped file만 읽기다.
5. post-compaction 첫 10 planner turn은 repeat-read/error/hydration failure KPI로 계측한다. d01이 이 구간의 위험을 실측했다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:69-89`.

### F. 배포 표면

새 MCP server나 새 반복 hook을 만들지 않는다. 기존 commander/fleet 표면에 bounded digest/read 카드를 결합한다. 이유는 `agy_fleet` 10개 도구 중복이 이미 확인됐고, hook 반복 주입은 컨텍스트 후보가 되기 때문이다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:25-35`, `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:40-44`. 동시성은 5+ 상시가 아니라 d17의 needs-evidence 판단대로 3 steady-state를 유지하고 burst만 확장한다: `docs/ops/agy5-parallel-20261206/workers/d17-session-scaling-metrics.md:3-7`.

## 부활시키면 안 되는 설계

| deprecated/비대상 설계 | 이유 |
|---|---|
| native compact transcript/prose를 상태 원본으로 사용 | compact에서 Task Overview/Key Findings/Active Context가 0% 보였다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:55-67`. |
| 반복 systemMessage/ephemeral hook을 메모리처럼 사용 | deprecated ephemeralMessage도 hidden system message가 되고 후속 prompt 후보가 된다: `docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:42-44`. |
| raw subagent/poll output을 parent context에 누적 | RC-5가 unbounded return payload를 root cause로 지정했다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:24`. |
| 전체 brain/transcript를 재스캔해 상태 재구성 | 캠페인은 640 brain 재스캔 금지를 명시하고, d01도 selective hydrate를 권한다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:84-89`. |
| HEAD equality만으로 모든 PASS 무효화/재사용 | 무관한 HEAD 이동은 false drift를 만든다. scoped equality가 validity, HEAD는 provenance다: `docs/ops/agy-context-opt-20261206/workers/d05-codex-agy-continuity-bridge.md:87-89`. |
| 중복 MCP/새 상시 데몬 추가 | 이미 `agy_fleet`가 전역/플러그인에 중복 등록돼 있다: `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:25-35`. |

## 권고 패치 순서

1. **P0**: CampaignStore CAS에 immutable continuity snapshot writer와 compactionCards append를 추가한다. 대상 앵커 `scripts/agy_continuous_engine.py:218-251`, `:1677-1730`.
2. **P0**: wave card protected-field contract를 정한다. 보호 필드 초과 시 자르지 않고 STALE/FAIL로 반환한다. 참조 앵커 `tools/codex-context/resume_card.py:258-303`.
3. **P0**: PASS reuse를 scoped postimage+independent evidence+instructionEpoch/supersession chain으로 재정의하고 HEAD equality는 provenance로 내린다. 참조 앵커 `scripts/agy_continuous_engine.py:733-769`, `scripts/orch/dyn/continuity_handoff.py:117-147`.
4. **P1**: checkpoint-aware reader가 compact만 읽지 않고 truncated line만 transcript_full에서 selective hydrate하게 한다. KPI는 hydration failure, repeat-read, read_file error다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:84-89`.
5. **P1**: 새 MCP/반복 hook 대신 기존 commander/fleet digest endpoint에 카드 hash와 snapshot ref만 노출한다. 참조 앵커 `docs/ops/agy5-parallel-20261206/workers/d09-mcp-tool-surface-latency.md:25-35`.
6. **P1**: failureClass/replaces lineage를 wave snapshot typed field로 올려 CONTEXT_POLLUTION 재배치가 exact replacement로 이어지게 한다: `scripts/agy_continuous_engine.py:862-876`.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d10-codex-vs-agy-compaction-mechanisms/summary.json` with mechanism comparison table — PASS. JSON parse 명령 `python -B -c "import json,pathlib; ..."` -> exit 0, rows=7, patterns=6, bytes=19203.
2. `docs/ops/agy-context-opt-20261206/workers/d10-codex-vs-agy-compaction-mechanisms.md` Korean report — PASS. 본 파일.

## NOT_RUN / 한계

- Gradle/test/server restart/provider/live external API: NOT_RUN(분석·증거 전용 brief).
- 전체 640 brain 재스캔: NOT_RUN(캠페인이 재사용을 지시).
- 실제 구현 패치: NOT_RUN(본 brief는 비교·설계만 허용).
- `summary.json`의 권고는 실행된 코드 변경이 아니라 file:line 근거가 있는 설계 판정이다.
