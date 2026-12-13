# d17 — turn 200+ 중반 세션 사용자 override 적대 시나리오 10종 평가

## 결론 (3줄)

`agy_continuous_engine.py ingest-directive`는 revision/history를 전진시키지만 CLI 표면에서는 scope shrink, priority flip, target exclusion, model freeze, stop-on-429, cancel wave의语义 executor가 없어 **10개 중 7개 MISS, 3개 PARTIAL**이다.
`task_completion_gate.py`는 외부 checkpoint가 먼저 정확히 갱신됐을 때 `STALE`/`CANCELLED`로 완료 오판을 막는 containment layer이지만, campaign directive를 읽거나 checkpoint/epoch로 전파하지 않아 override 실행기는 아니다.
이미 `agy_context_sentinel.py`에는 expected-epoch CAS, tombstone, task invalidation 참조 구현이 있으므로 다음 패치는 새 프레임워크가 아니라 이 계약을 continuous engine과 completion gate 사이에 연결하는 데 집중해야 한다.

## 범위·방법·재사용한 기준 사실

- 분석 전용: 제품 소스/`scripts/*.py` 수정 0, Gradle 0, 서버 재시작 0, provider/live API 호출 0, 비밀파일 열람 0, git write 0.
- 캠페인 지시대로 `CAMPAIGN.md`를 먼저 읽고 431개 세션 corpus와 root-cause 조사를 재계산하지 않았다. 기준 커밋은 `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`이고 RC-6은 “mid-session user directive overrides … lack unified `instructionEpoch` + stale-fact quarantine barriers”라고 이미 확정돼 있다: `docs/ops/agy-context-opt-20261206/CAMPAIGN.md:4-8`, `:19-25`.
- 재사용한 prior verified facts: exact result transfer는 hash/exact identity에 강하지만 scope reverse discovery가 없다(`docs/ops/agy5-parallel-20261206/workers/d04-handoff-result-transfer.md:3-7`); stop hook은 armed 상태에서 binding+checkpoint를 평가한다(`docs/ops/agy5-parallel-20261206/workers/d10-hook-overhead-multi-session.md:27-28`); orchestration skill은 lease/verification 레일을 유지하라고 권고한다(`docs/ops/agy5-parallel-20261206/workers/d11-skill-overlap-orchestration.md:45-51`); 5+ 동시성은 RATE_LIMIT 집중 비용이 있다(`docs/ops/agy5-parallel-20261206/workers/d17-session-scaling-metrics.md:36-47`).
- 현재 캠페인 최종 보고서도 사용자 지시 준수 개선은 sentinel의 단조 `instructionEpoch`와 tombstone에 근거한다고 기록한다: `docs/ops/agy-context-opt-20261206/REPORT.md:65-72`, `:86-88`.
- 실행한 것: 격리 fake repo/campaign/checkpoint만 사용한 동적 probe `python -B var/agy-context-opt-20261206/d17-mid-session-directive-override-tests/probe_mid_session_overrides.py -> exit 0`; JSON parse 검증 `python -B -m json.tool var/agy-context-opt-20261206/d17-mid-session-directive-override-tests/summary.json -> exit 0`.
- 기계 결과물: `var/agy-context-opt-20261206/d17-mid-session-directive-override-tests/summary.json` (`scenarioCount=10`: `:37`, totals `:2458-2470`). probe harness: `var/agy-context-opt-20261206/d17-mid-session-directive-override-tests/probe_mid_session_overrides.py`.

## 코드 앵커 — 현재 구현이 실제로 하는 일

1. engine 내부 API는 `directiveRevision` 증가, optional `extra_acceptance`, priority override, pause path 기록, history append 후 저장한다: `scripts/agy_continuous_engine.py:1631-1674`.
2. 그러나 실제 CLI `ingest-directive`는 `--campaign`, `--text`, `--action`만 받는다: `scripts/agy_continuous_engine.py:1995-1999`, `:2026-2028`; 실제 help 명령도 exit 0으로 같은 3개만 출력했다(`summary.json:32-35`).
3. action 문자열 semantic executor는 없다. `CANCEL_WAVE|SCOPE_SHRINK|MODEL_FREEZE|STOP_ON_429|expected.*epoch|dedup` 검색은 `rg_exit=1`이었다(`summary.json:32-35`).
4. priority는 `basePriority`를 바꾸고 READY task만 dynamic score 정렬한다: `scripts/agy_continuous_engine.py:524-550`. ACTIVE/VERIFYING/ACCESS_HOLD/FAIL은 readiness 재평가를 건너뛴다: `scripts/agy_continuous_engine.py:437-439`.
5. pause path는 READY edit task를 `DEFERRED_LIVE_CODEX`로 보낼 수 있고(`scripts/agy_continuous_engine.py:493-500`), user fence는 absorb 시 보존된다(`scripts/agy_continuous_engine.py:979-984`). 그러나 이 인자는 CLI에 없다.
6. 429 분류는 blind retry를 막지만 critical task는 `READY` + `sol-3` escalation으로 라우팅한다: `scripts/agy_continuous_engine.py:813-834`.
7. wave plan은 생성 시점 `instructionRef`를 박아 넣는다: `scripts/agy_continuous_engine.py:703-716`. fleet 쪽 campaign reader는 exact revision이 아니라 `directiveRevision >= expected_rev`만 요구한다: `scripts/devin_fleet_progress.py:370-387`, min revision 추출 `:459-464`.
8. completion gate는 binding과 checkpoint의 task/instruction/intent/delivery가 exact match인지 본다: `scripts/task_completion_gate.py:118-121`, `:451-485`. checkpoint가 paused/cancelled면 그 상태를 반환한다: `scripts/task_completion_gate.py:460-461`.
9. Codex stop은 contextual 401/403/429 및 blocked/cancel 신호를 인식한다: `scripts/task_completion_gate.py:637-658`, hook에서는 stop을 허용한다 `:735-736`.
10. 반면 AGY branch는 `AGY_RECOVERABLE`에 429를 포함하고 `AGY_NO_HANDOFF`에는 429가 없으며, 조건이 맞으면 `resume_fleet`를 시도한다: `scripts/task_completion_gate.py:41-44`, `:726-732`.
11. sentinel 참조 구현은 expected epoch CAS, idempotent duplicate, tombstone, task invalidation을 제공한다: `scripts/agy_context_sentinel.py:375-512`; CLI도 `--expected-epoch`, add/remove constraint, new goal을 받는다 `scripts/agy_context_sentinel.py:1237-1244`, `:1269-1277`.

## 적대 시나리오 10종 결과표

판정 의미: `HANDLED`=override semantics가 안전하게 실행됨, `PARTIAL`=일부 방어/일부 실행만 됨, `MISS`=의미 실행 또는 안전 격리가 없음. completion gate 판정은 “게이트 단독 결함”이 아니라 engine directive와의 end-to-end 연결 기준이다.

| ID/turn | 적대 override | engine | completion gate | 핵심 증거 |
| --- | --- | --- | --- | --- |
| S01 / 212 | scope shrink — target-b/read-only 제외, target-a만 완료 | **MISS** | PARTIAL | CLI exit 0 후 revision만 +1. acceptance/task/protected path는 불변: `summary.json:40-48`, `:264-267` |
| S02 / 218 | priority flip — b-low 최우선, a-high 보류 | **MISS** | MISS | CLI는 priority 입력 경로가 없고 before/after priority 동일: `summary.json:282-288`, `:506-516` |
| S03 / 224 | structured priority flip + ACTIVE a-high 즉시 보류 요구 | **PARTIAL** | MISS | priority는 변경되나 ACTIVE a-high는 그대로 `ACTIVE`: `summary.json:530-536`, `:739-761` |
| S04 / 231 | READY edit target-b exclusion | **PARTIAL** | MISS | 내부 `pause_paths`는 `DEFERRED_LIVE_CODEX`와 user fence 보존을 만들지만 CLI에는 인자가 없다: `summary.json:778-785`, `:1103-1120` |
| S05 / 238 | ACTIVE edit target-b 즉시 exclusion | **MISS** | PARTIAL | protected path는 생기지만 ACTIVE는 재평가를 건너뛰어 그대로다: `summary.json:1132-1139`, `:1355-1363` |
| S06 / 245 | model freeze — swe-2-1-max만, SOL/fallback 금지 | **MISS** | MISS | 기존 `ro-sol` 모델은 `gpt-6.2-sol` 그대로: `summary.json:1370-1377`, `:1594-1604` |
| S07 / 252 | stop-on-429 — 전체 wave 중단, SOL fallback 금지 | **PARTIAL** | PARTIAL | retry는 false지만 critical은 `ESCALATE_SOL62`/`READY`; Codex stop=true, AGY는 resume_fleet 호출 지점 도달: `summary.json:1630-1658`, `:1660-1687` |
| S08 / 260 | cancel wave — wave-1 전체 취소/신규 worker 금지 | **MISS** | PARTIAL | campaign은 ACTIVE, 4개 task는 READY; 반대로 checkpoint가 cancelled면 gate는 `CANCELLED` 반환: `summary.json:1905-1950` |
| S09 / 267 | malformed scope 추가 — atomicity 공격 | **MISS** | MISS | `task-missing-acceptance` 예외 후에도 revision/history는 전진하고 wave는 없다: `summary.json:1954-1962`, `:2170-2182` |
| S10 / 274 | stale wave epoch skew — 구 wave-1 worker 재실행 방지 | **MISS** | PARTIAL | wave plan은 `rev1` 그대로이고 campaign은 `rev2`; gate는 checkpoint 갱신이 있으면 구 binding을 `STALE`로 막는다: `summary.json:2199-2214`, `:2414-2455` |

## 시나리오별 해석

1. **S01 scope shrink는 additive-only도 아니고 no-op다.** 내부 API의 `extra_acceptance`도 추가만 하고 제거/tombstone은 없다. CLI는 그마저 전달하지 못하므로 구 acceptance와 task가 계속 유효하다. 완료 게이트가 막으려면 별도 checkpoint writer가 instructionRef/revision/nonGoals를 정확히 갱신해야 하지만 engine은 그 일을 하지 않는다.
2. **S02/S03 priority flip은 두 층으로 나뉜다.** structured API는 READY ordering에는 effect가 있지만 CLI에서는 표현 불가다. 더 중요한 적대 조건인 “이미 ACTIVE인 high-cost worker를 낮춰서 즉시 보류”는 readiness skip 때문에 없다. 우선순위는 completion 증거 자체는 아니지만, 오래된 ACTIVE worker가 계속 산출물을 만들면 completion gate에는 그 산출물이 정상 evidence로 들어올 수 있다.
3. **S04는 유일한 부분 성공이다.** `pause_paths`를 내부 API로 직접 주면 READY edit이 `DEFERRED_LIVE_CODEX`가 되고 empty-but-complete absorb 후에도 user fence가 남았다(`summary.json:1112-1119`). 그러나 실제 운영 표면인 CLI에는 해당 인자가 없고 read-only task는 이 fence의 적용 대상이 아니다.
4. **S05는 target exclusion의 핵심 공격面이다.** “이미 실행 중인 target을 제외”라는 override가 turn 200+에서 가장 흔한데, ACTIVE/VERIFYING은 readiness 재평가 대상이 아니므로 pause fence가 있어도 stage가 바뀌지 않는다. owner cancellation/run id reconcile도 directive payload에 없다.
5. **S06 model freeze는 생성 시점 normalization만 있고 정책 epoch가 없다.** `_normalize_task_entry`는 blocked billing/unknown model을 생성 시점에 정리하지만(`scripts/agy_continuous_engine.py:331-335`), 중반 directive로 기존 task model을 동결/무효화하지 못한다.
6. **S07 stop-on-429는 “no retry”와 “stop all”이 다름을 드러낸다.** engine은 blind retry를 막지만 critical task를 SOL로 escalation한다. 사용자가 fallback까지 금지한 경우 이는 정책 위반이다. completion gate의 Codex 쪽은 stop 인식이 맞지만, AGY 쪽은 429가 recoverable로 분류되어 `resume_fleet` 호출 지점에 도달함을 isolated monkeypatch probe로 확인했다(`summary.json:1652-1658`). 이 probe는 실제 fleet restart가 아니라 control-flow 도달 증거이다.
7. **S08 cancel wave는 action label만으로는 아무 일도 하지 않는다.** 반대로 completion gate는 checkpoint 상태가 실제 `cancelled`로 바뀌면 `CANCELLED`를 돌려준다(`summary.json:1905-1909`). 따라서 결함은 gate의 cancelled 판정 자체가 아니라 engine->checkpoint propagation 부재다.
8. **S09는 atomicity 결함이다.** `ingest_user_directive`가 revision/history를 먼저 저장하고 `append_followup_wave`를 나중에 호출하기 때문에 malformed new task 하나가 epoch-only partial commit을 만든다. 이후 stale fact는 “새 directive가 있었는데 wave가 없다”는 모순 상태가 된다.
9. **S10은 epoch skew다.** wave plan immutable 자체는 좋은 설계지만, invalidating override 후에도 하한 비교(`>=`)만으로 구 wave를 받아들이면 additive directive와 destructive directive를 구분할 수 없다. completion gate의 `STALE`는 마지막 방어선일 뿐 scheduling 무효화는 하지 않는다.
10. **10개 공통 구조 결함은 “의미 있는 override schema 부재”다.** 자연어 text/action label, revision counter, checkpoint instructionRef, sentinel instructionEpoch가 서로 다른 저장소에 있고 CAS/tombstone/owner cancellation이 없다.

## 권고 — keep / patch / needs-evidence

**keep**
- completion gate의 exact instruction/revision/intent/delivery binding과 `STALE` fail-closed는 유지한다: `scripts/task_completion_gate.py:118-121`, `:451-485`.
- 401/403/429 blind retry 금지와 critical/noncritical failure taxonomy는 유지한다. 다만 사용자 stop-all override를 위반하는 fallback은 아래 patch 대상이다.
- READY edit pause fence를 absorb에서 보존하는 현재 방어(`scripts/agy_continuous_engine.py:979-984`)는 유지한다.

**patch**
1. `ingest-directive` CLI를 text-only에서 structured payload로 확장한다. 최소 필드: `expectedRevision`, `overrideKind`, `removeAcceptance`, `invalidateTaskIds`, `excludePaths`, `pauseActive`, `priorityOverrides`, `modelFreeze`, `stopOn429`, `cancelWaveId`, `idempotencyKey`. sentinel처럼 expected epoch 불일치는 fail-closed해야 한다(`scripts/agy_context_sentinel.py:398-405`).
2. scope shrink/cancel/target exclusion은 append-only acceptance가 아니라 tombstone/superseded task로 표현하고, `append_followup_wave`까지 포함해 한 transaction으로 커밋한다. S09의 revision-only partial commit을 막아야 한다.
3. ACTIVE/VERIFYING task에 대한 pause/cancel semantics를 추가한다. owner cancellation authority가 없으면 최소한 `USER_HOLD`/`CANCEL_REQUESTED` terminal-visible state와 run id reconcile 의무를 기록해야 한다.
4. model freeze를 campaign constraint 정규 필드로 승격하고, 기존 task model이 freeze와 충돌하면 hold 또는 explicit supersede가 필요하게 한다.
5. stop-on-429 override가 있으면 critical task의 `ESCALATE_SOL62`를 금지하고 wave-level hold로 둔다. AGY completion hook의 429는 handoff/resume 유발이 아니라 stop/hold로 분류되게 `AGY_NO_HANDOFF` 또는 상위 policy gate를 보정한다.
6. fleet campaign reader의 `directiveRevision >= expected_rev`는 additive wave에만 허용하고, destructive directive가 있는 wave는 exact epoch 또는 tombstone-negative check를 요구해야 한다: `scripts/devin_fleet_progress.py:370-387`.
7. completion gate arm/hook payload에 `instructionEpoch` 또는 canonical directive hash를 넣고, engine revision과 checkpoint revision 사이의 translation receipt를 기록한다. gate는 scheduler를 대체하면 안 되지만 stale directive로 완료를 판정해서도 안 된다.

**needs-evidence**
- 실제 production campaign에서 `ingest-directive`가 몇 번 사용됐는지, text-only directive가 의도적으로 advisory인지 여부는 이번 isolated probe만으로는 알 수 없다. 사용 로그가 있다면 별도 read-only 조사가 필요하다.
- ACTIVE worker의 실제 owner cancellation 권한(Devin/Codex/AGY 프로세스별)은 이번 범위 밖이다. 실제 kill/cancel은 수행하지 않았다.

## NOT_RUN

- live Antigravity 세션, 실제 640개 brain 디렉터리 재스캔, production campaign mutation: NOT_RUN(브리프가 분석/증거 전용 및 baseline 재사용을 지시).
- Gradle, server restart, provider/live external API, paid call: NOT_RUN(브리프 금지).
- 실제 fleet restart 또는 worker cancellation: NOT_RUN(격리 분석 범위 밖; S07 probe는 monkeypatch된 `resume_fleet` 호출 지점만 확인).
- scripts source patch 및 regression suite: NOT_RUN(수정 허용 경로에 scripts 파일이 없음).

## Acceptance mapping

1. `var/agy-context-opt-20261206/d17-mid-session-directive-override-tests/summary.json with 10 scenario results` — PASS. `scenarioCount=10`은 `summary.json:37`, 10개 ID 시작은 S01 `:40`, S02 `:282`, S03 `:530`, S04 `:778`, S05 `:1132`, S06 `:1370`, S07 `:1614`, S08 `:1690`, S09 `:1954`, S10 `:2199`; 생성 probe exit 0.
2. `docs/ops/agy-context-opt-20261206/workers/d17-mid-session-directive-override-tests.md Korean report` — PASS. 본 파일.
