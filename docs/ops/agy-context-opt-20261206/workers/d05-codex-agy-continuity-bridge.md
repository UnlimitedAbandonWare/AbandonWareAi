# d05 — Codex Desktop ↔ Antigravity Desktop 연속성 브리지 감사

## 결론 (3줄 이내)

1. 현재 경로는 **바이트 고정은 일부 되지만 의미 연속성은 손실**된다: AGY subdealer brief는 `<=1.6KB`를 맞추려고 파일 7개째 이후, 수용 기준 4개째 이후, 완료 증거, 실패 접근, 소유권, 실행/검증 provenance, tombstone을 버린다.
2. 가장 위험한 drift는 Codex→AGY 흡수다: `absorb_codex_deltas`가 원래 brief/task/epoch/handoff와 무관하게 `verified` 티켓의 경로+현재 해시만으로 작업을 `RESOLVED_BY_CODEX_SUBDEALER`로 올릴 수 있고, 흡수 시점의 신규 `directiveRevision`으로 과거 작업을 재라벨한다.
3. `<1.6KB` 안에 전체 상태를 넣는 것은 불가능하므로, 정답은 **불변 snapshot + 해시 참조 wire envelope**다. wire는 캠페인/바인딩/작업/`epoch`/`stateRev`/intent/signal/resume/snapshot SHA만 싣고, 전체 목표·수용·소유권·검증·tombstone은 hash-bound snapshot에 둔다.

## 범위·방법

- 정적 감사 대상: `scripts/agy_continuous_engine.py`의 `subdealer-brief`/`absorb-codex`, `scripts/orchestra_signal.py`, `scripts/orchestra_resume.py`, `scripts/checkpoint_doctor.py`.
- 인접 증거는 읽기만 했다: `scripts/orchestra_paste.py`, `scripts/central_exec_coordinator.py`, `scripts/codex_work_checkpoint.py`, `scripts/task_completion_gate.py`, `scripts/orch/dyn/continuity_handoff.py`, `scripts/agy_context_sentinel.py`, `scripts/agy_fleet_mcp_core.py`.
- 편집/실행 금지 범위를 지켰다: 제품 소스·`scripts/*.py`·config·`~/.gemini` 수정 0, Gradle 0, 서버 재시작 0, 유료/라이브 provider 호출 0, secret/git write 0.
- 기존 캠페인 사실은 재사용했다. 장시간 네이티브 CHECKPOINT 손실은 `d01` 보고서의 compact 기준 `Task Overview/Key Findings/Active Context 0/38` 관측을 다시 계산하지 않고 인용한다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:47-67`.
- 필드별 상세표는 머신 리더블 매트릭스에 있다: `var/agy-context-opt-20261206/d05-codex-agy-continuity-bridge/summary.json`. 검증 명령 `python -B -c <json load/count>` -> exit 0, 필드 31개·결함 14개·46,624B.

## 1. 현재 전송 경로와 보존 지점

정상적인 의도 경로는 다음과 같다.

1. AGY 캠페인이 `build_codex_subdealer_brief`로 `<=1,600B` JSON을 만든다: `scripts/agy_continuous_engine.py:1129-1185`.
2. 그 내용을 Orchestra signal의 `notes`/continuation으로 옮기고 `orchestra_resume.py freeze`가 signal 파일·소스 파일·도구 해시를 고정한다: `scripts/orchestra_resume.py:86-135`.
3. Codex는 checkpoint/중앙 verifyQueue를 거쳐 편집·검증 후 돌아오고, AGY는 `absorb_codex_deltas`로 흡수한다: `scripts/agy_continuous_engine.py:937-1116`.
4. 장시간 세션 내부 복구에는 `checkpoint_doctor`의 실행 검사와 `awx.task-continuity.v1` 상태가 따로 존재한다: `scripts/checkpoint_doctor.py:37-39`, `scripts/checkpoint_doctor.py:1007-1022`.

현재 좋아진 점도 있다. subdealer packet에는 이미 `instructionEpoch`, `baseCommit`, `headCommit`, `preimageSha256`, `fileSha256`가 들어간다: `scripts/agy_continuous_engine.py:1145-1158`. 또한 미검증 외부 변경은 `baselineHashes`를 덮어쓰지 않는다: `scripts/agy_continuous_engine.py:977-1004`. 이 감사는 그 개선을 부정하지 않고, 아직 남은 end-to-end 단절을 지적한다.

## 2. 확정된 손실/드리프트

| ID | 판정 | 핵심 사실 | 근거 |
|---|---|---|---|
| D05-L1 | HIGH | subdealer packet은 파일 `[:6]`, remaining acceptance `[:3]`, completed check 이름 `[:3]`만 보낸다. 목표/차단/수용 문장은 360/220/180자로 자르고 cap 초과 시 completedChecks를 통째 삭제한다. | `scripts/agy_continuous_engine.py:1141-1181` |
| D05-L2 | HIGH | builder는 `parent_signal_id`를 받지만 CLI는 인자를 노출하지 않고 호출도 안 하므로 일반 CLI packet은 `parentSignalId=null`이다. | `scripts/agy_continuous_engine.py:1129-1135`, `scripts/agy_continuous_engine.py:1991-1994`, `scripts/agy_continuous_engine.py:2022-2024` |
| D05-L3 | HIGH | Orchestra handoff 필드는 `fromTask/toTask/lastCheckpoint/ownedChanges/.../findings`뿐이고 campaign/epoch/intent/base/source/lease/run/verification/tombstone typed field가 없다. | `scripts/orchestra_signal.py:55-60`, `scripts/orchestra_signal.py:198-221` |
| D05-L4 | MEDIUM | `signal_id` 해시 입력은 from/kind/summary/files/parent(+continuation 일부)뿐이라 `ownedChanges/openItems/findings/status/lane/evidenceTier/lastCheckpoint` 변화는 id를 바꾸지 않는다. | `scripts/orchestra_signal.py:94-108`, `scripts/orchestra_signal.py:184-195` |
| D05-L5 | HIGH | resume receipt는 task/signal id, HEAD, signal SHA, tool SHA, source SHA만 묶는다. epoch/intent/goal/acceptance/lease/run/checkpoint/verification/tombstone은 해석하지 않는다. | `scripts/orchestra_resume.py:86-135` |
| D05-L6 | MEDIUM | `check`는 `sourceCommit`이 조금이라도 달라지면 HOLD다. scope 파일이 그대로여도 2-3시간 사이 무관한 HEAD 이동이 있으면 유효한 인계가 false drift가 된다. | `scripts/orchestra_resume.py:93-99`, `scripts/orchestra_resume.py:138-146` |
| D05-L7 | HIGH | absorption은 worker에 `codex`가 포함되고 state=`verified`이며 postimages가 현재 파일과 맞으면 충분하다고 본다. completion object 존재나 task/run/claim/handoff/epoch 일치는 요구하지 않는다. | `scripts/agy_continuous_engine.py:1018-1038`, `scripts/agy_continuous_engine.py:1101-1116` |
| D05-L8 | HIGH | 흡수 레코드의 `instructionEpoch`는 brief의 원 epoch가 아니라 흡수 시점 `doc["directiveRevision"]`이다. | `scripts/agy_continuous_engine.py:1065-1074` |
| D05-L9 | HIGH | checkpoint의 `commandId/verificationExitCode/failureClass/logSha256`는 로컬에 있지만, central ticket과 absorb를 거치면 `verifiedEvidence`는 `codex_verified_tickets:<ids>` 문자열로 축약된다. | `scripts/codex_work_checkpoint.py:1872-1878`, `scripts/central_exec_coordinator.py:685-688`, `scripts/agy_continuous_engine.py:1109-1115` |
| D05-L10 | MEDIUM | coordinator는 resolved ticket을 최근 50개만 유지하므로 장시간 지연 흡수에서는 원본 티켓이 이미 밀려날 수 있다. | `scripts/central_exec_coordinator.py:807-815` |
| D05-L11 | MEDIUM | checkpoint doctor의 run report는 status/blockingRule/nextAction/targetCount/lease/hint만 내고, task continuity는 별도 스키마라 두 모델이 campaign/epoch/handoff/source hash 없이 갈라진다. | `scripts/checkpoint_doctor.py:318-370`, `scripts/checkpoint_doctor.py:1007-1022` |
| D05-L12 | MEDIUM | AGY wave `instructionRef`는 `<campaign>:rev<n>:<wave>`지만 Codex launch/resume은 `user:<ref>` 형식만 파싱한다. 같은 “instruction”이라도 namespace가 호환되지 않는다. | `scripts/agy_continuous_engine.py:703-709`, `scripts/checkpoint_doctor.py:484-501`, `scripts/task_completion_gate.py:34-35` |
| D05-L13 | MEDIUM | campaign의 `compactionCards` 배열은 초기화만 있고 audited engine에 writer가 없다. wave card는 count/절단 projection이므로 상태 복구 원본이 아니다. | `scripts/agy_continuous_engine.py:309-312`, `scripts/agy_continuous_engine.py:1677-1730`, `rg -n "compactionCards" scripts/agy_continuous_engine.py -> exit 0 (line 312만)` |
| D05-L14 | LOW | `preserve_and_reuse_partial`의 completedChecks에는 `instructionEpoch`가 없다. strict continuity 필터는 omitted epoch를 1로 간주하므로 epoch 진행 후 유효한 과거 PASS도 재사용되지 않는다. | `scripts/agy_continuous_engine.py:749-760`, `scripts/orch/dyn/continuity_handoff.py:137-146` |

## 3. 필드 보존 판정 요약

전체 31필드 매트릭스는 `summary.json`에 있다. 핵심 범주는 다음과 같다.

- **강한 보존**: Orchestra의 `parentSignalId/signalId` 계보와 freeze receipt의 파일/도구 SHA는 바이트 변조 탐지에는 강하다: `scripts/orchestra_resume.py:114-135`.
- **부분 보존**: campaign/task/goal/acceptance/baseCommit/preimage는 AGY 쪽에는 있지만 Orchestra/checkpoint typed schema로 넘어가지 않는다.
- **의미 없는 보존**: `notes` 안에 텍스트를 넣을 수는 있으나 검증기가 파싱·비교하지 않으므로 schema preservation으로 인정하지 않았다.
- **드리프트 위험**: epoch, absorption binding, lease/run provenance, verification evidence, tombstone은 값이 있어도 원래 handoff와 연결되지 않는다.
- **완전 부재**: 공통 `bindingId`, `handoffId`, `scopeSha256`, `snapshotSha256`, `intentSha256`, `verifyTicketId`, `checkpointSha256`의 end-to-end 필드는 없다.

## 4. lossless `<1.6KB` 정렬 스키마

### 원칙

`1.6KB` 안에 목표·제약·전체 수용 기준·파일 해시·실패 이력·검증 로그를 **직접** 넣으면 손실이 불가피하다. 따라서 두 층으로 분리한다.

1. **wire envelope**(`awx.codex-agy-continuity-wire.v1`): 라우팅/활성화에 필요한 최소 ID와 hash만 담는다. canonical JSON UTF-8 기준 `<=1,600B`.
2. **immutable snapshot**(`awx.codex-agy-continuity-snapshot.v1`): repo-local 파일. 전체 상태를 canonical JSON으로 담고 wire의 `snapshot.sha256`으로 묶는다. 수정하지 않고 새 revision을 만든다.

### wire 필수 필드

`schema, v, campaign, binding, task, epoch, stateRev, intentSha256, instructionRef, supersedes, signal{store,parent,id}, resume{receipt,sha256}, baseCommit, snapshot{ref,sha256}, nextCheckId,status`.

- epoch와 stateRev를 분리한다. epoch는 사용자/지시 단조 버전, stateRev는 continuity snapshot CAS revision이다.
- campaign/binding/task는 ASCII 80자, refs/path는 ASCII 160자, hashes는 64hex로 제한한다.
- legacy 비ASCII `instructionRef`는 wire에 원문을 억지로 넣지 않고 SHA-256 표현을 쓰며 원문은 snapshot에만 둔다.
- representative example는 **883B**, declared max ASCII length example는 **1,576B**로 측정했다. 명령 두 개 모두 exit 0. 상세 object와 명령 설명은 `summary.json:losslessUnder1600SchemaAlignment` 참조.

### snapshot 필수 섹션

- `identity`: campaignId, bindingId, taskId, worker, handoffId, signalId, parentSignalId, direction, createdAtUtc
- `directive`: instructionEpoch, stateRev, instructionRef, supersedes, intentSha256, goal, nonGoals, constraints, directiveChain, supersededTombstones
- `source`: baseCommit, freezeHeadCommit, allowedPaths, preimageSha256, verifiedPostimageSha256, freezeObservationSha256, scopeSha256
- `work`: acceptance, remainingAcceptance, completedChecks, failedApproaches, retryHistory, nextCheck
- `ownership`: ownerAgent, leaseId, ownerId, claimGeneration, claimAcquiredAt, leaseReleased, protectedForeignPaths, inventoryComplete
- `verification`: checkpointRun, checkpointSha256, commandId, verificationExitCode, logSha256, verifyTicketId, completion, independentVerifierRef, evidenceTier
- `execution`: originalRunId, verifierRunId, session/thread refs, nativeProfile, budget,status

### 필수 의미 규칙

1. snapshot 누락/해시 불일치/campaign-task-handoff 불일치/더 낮은 epoch는 `HOLD/STALE`이며 절대 조용히 재사용하지 않는다.
2. resume validity는 scoped preimage/postimage equality로 판단한다. HEAD/baseCommit은 provenance이며 무관한 HEAD 이동만으로 무효화하지 않는다.
3. Codex→AGY 승격은 completion의 `taskId/runId/claimGeneration/claimAcquiredAt`, handoffId, epoch, scopeSha256, postimage map, verification evidence가 모두 같은 snapshot과 일치할 때만 허용한다.
4. absorbed row는 원래 brief epoch과 검증 provenance를 보존한다. absorption-time epoch는 별도 관찰값이다.
5. 새 지시는 새 snapshot과 tombstone을 만든다. 구 wire packet은 삭제하지 않고 stale로 감사 가능하게 남긴다.
6. checkpoint doctor 출력은 진단 projection일 뿐 상태 원본이 아니다. 상태 원본은 checkpoint run+sha256과 continuity snapshot이다.

## 5. 제안 패치 순서

1. **P0**: absorption이 completed-edit completion object와 원래 handoff identity를 요구하게 만든다. 대상 앵커 `scripts/agy_continuous_engine.py:1018-1038`, `scripts/central_exec_coordinator.py:681-728`.
2. **P0**: immutable continuity snapshot reader/writer를 만들고 `subdealer-brief`가 wire envelope를 출력하게 한다. 대상 앵커 `scripts/agy_continuous_engine.py:1129-1185`.
3. **P1**: subdealer CLI에 `--parent-signal-id`를 추가한다. 대상 앵커 `scripts/agy_continuous_engine.py:1991-1994`.
4. **P1**: Orchestra continuation validation이 wire envelope 또는 snapshot hash를 요구하되 legacy signal은 read-only 호환 유지. 대상 앵커 `scripts/orchestra_signal.py:135-195`.
5. **P1**: resume receipt에 continuity hashes를 넣고, scope 해시가 같으면 무관한 HEAD 이동을 false drift로 처리하지 않게 한다. 대상 앵커 `scripts/orchestra_resume.py:86-146`.
6. **P2**: compaction card를 hash-addressed snapshot으로 저장하거나 상태 전송 용도에서 제외한다. 대상 앵커 `scripts/agy_continuous_engine.py:1677-1730`.

## 6. 반증된 가설과 상속 사실

- 반증됨: “현재 subdealer brief에 epoch가 전혀 없다”는 구형 가설은 현재 소스에서 성립하지 않는다. `instructionEpoch`는 이미 있다: `scripts/agy_continuous_engine.py:1150-1152`. 문제는 downstream Orchestra/resume/checkpoint/absorb가 이를 검증하지 않는 점이다.
- 반증됨: “미검증 Codex 변경이 baselineHashes를 항상 덮어쓴다”는 가설은 현재 코드에서 성립하지 않는다. unverified/protected 경로는 skip된다: `scripts/agy_continuous_engine.py:977-1004`.
- 상속 사실: 네이티브 compact transcript는 핵심 섹션을 물리적으로 잃을 수 있으므로 외부 상태 카드 없이 2-3시간 복구를 맡기면 안 된다: `docs/ops/agy-context-opt-20261206/workers/d01-agy-checkpoint-mechanics.md:55-67`.
- 상속 사실: 기존 handoff 감사도 exact-ID 재사용 중심·결과 아티팩트 메타데이터 부재·preimage drift를 지적했다. 본 감사는 그 결론을 현재 코드 기준으로 세부 필드에 재대조했다: `docs/ops/agy5-parallel-20261206/workers/d04-handoff-result-transfer.md:21-35`.

## Acceptance mapping

1. `var/agy-context-opt-20261206/d05-codex-agy-continuity-bridge/summary.json` with field-level preservation matrix — PASS: JSON load exit 0, 31 fields, 14 findings.
2. Korean report — PASS: 본 파일.

## NOT_RUN / 한계

- Gradle/test/server/provider/API/secret/git write: NOT_RUN(분석 전용 brief).
- live 2-3시간 Codex↔AGY 재현: NOT_RUN(정적 감사 범위). 대신 현재 스키마와 매칭 로직의 존재 여부를 file:line으로 고정했다.
- 모든 640개 brain 재스캔: NOT_RUN(brief가 기존 캠페인 baseline 재사용을 지시).
- 본 파일은 패치를 구현하지 않는다. 스키마 정렬 명세와 우선순위만 확정한다.
