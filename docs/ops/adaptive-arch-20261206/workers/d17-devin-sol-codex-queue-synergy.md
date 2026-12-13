# Group E-2 — agy/Devin/SOL/Codex queue synergy audit

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## 결론 (3줄)
1. 401/403/429의 **동일 제공자 무재시도 펜스**는 세 파일에 실재하지만, SOL fallback은 인증/권한(401/403)과 rate-limit(429)을 같은 `PROVIDER_LIMIT_OR_COOLDOWN` 경로로 묶어 정책 분리(DECOUPLE)가 필요하다.
2. 부분 결과 보존은 해시·postimage 골격은 강하나 실제 continuity는 약하다: AGY reuse helper는 미배선+자기보고 수용, Devin replacement는 narrative hint 중심, SOL handoff는 `completedChecks=[]`로 타입화된 부분 완료를 버린다.
3. AGY→Codex, Devin↔SOL, 중앙 lease/verify의 상호보완 골격은 유지 가치가 크지만, admission 중첩·과넓은 live fence·bundle all-or-nothing·file-size deliverable heuristic이 큐 효율을 깎는다.

## 범위와 방법
- 정적 감사 전용. 제품/스크립트 수정 0, Gradle 0, 서버 재시작 0, live/provider API 0, secret/git write 0.
- 대상: `scripts/agy_continuous_engine.py`, `scripts/devin_fleet_progress.py`, `scripts/sol62_fallback_executor.py`, `scripts/central_exec_coordinator.py`.
- 캠페인 고정 가드레일은 401/403/429 자동 재시도 0과 유료/클라우드/Ultrafast 금지다(`docs/ops/adaptive-arch-20261206/CAMPAIGN.md:26`-`27`).
- 라우팅 명령: `python -B scripts/demo1_vibe_skill_router.py resolve "Group E-2 audit agy continuous engine devin fleet progress sol62 fallback central exec coordinator evidence only"` -> exit 0, `intent=devin-offload-orchestrate`.
- 기계판독 요약 21건: `var/adaptive-arch-20261206/workers/d17-devin-sol-codex-queue-synergy/summary.json`.

## 검증된 핵심 근거

| 질문 | 판정 | 근거 |
|---|---|---|
| 401/403/429 동일 제공자 재시도가 막혀 있는가 | **대체로 예** | AGY는 401/403을 `AUTH_ENTITLEMENT_STOP`, `retryAllowed=False`로 두고 429도 `retryAllowed=False`다(`scripts/agy_continuous_engine.py:804`-`834`). Devin fleet은 boundary를 `ACCESS_HOLD`로 바꾸고 계속 진행하지 않으며(`scripts/devin_fleet_progress.py:980`-`986`), replacement도 boundary evidence에서 거부된다(`scripts/devin_fleet_progress.py:1051`-`1063`). SOL executor는 `retryDevin=False`를 유지한다(`scripts/sol62_fallback_executor.py:355`-`368`). inline probe -> exit 0. |
| 그 펜스에 남은 틈이 있는가 | **예** | Devin `BOUNDARY`는 canonical/provider 접두 신호는 잡지만 bare `401`은 놓쳤다(`scripts/devin_fleet_progress.py:29`-`32`; probe -> exit 0). SOL eligibility는 401/403/429을 하나의 `_PROVIDER_LIMIT_RE`로 묶고(`scripts/sol62_fallback_executor.py:52`-`57`), `ACCESS_HOLD`이면 곧바로 SOL fallback 후보가 된다(`scripts/sol62_fallback_executor.py:355`-`368`). resilience governor도 AUTH/RATE 모두 `fallback_to_sol=True`다(`scripts/orch/dyn/resilience_governor.py:219`-`223`). |
| AGY 부분 결과 보존은 충분한가 | **아니오** | helper는 PASS+evidence면 `independentSession=False`도 재사용하며(`scripts/agy_continuous_engine.py:744`-`760`), live hashes/current HEAD에 묶어 remaining을 계산한다(`scripts/agy_continuous_engine.py:762`-`769`). 그러나 production call site가 없고 테스트/정의만 검색됐다. probe에서 non-independent self-report 1건이 재사용됐다 -> exit 0. |
| Devin partial preservation은 충분한가 | **부분적** | prior run/receipt/resultSha256/context는 보존한다(`scripts/devin_fleet_progress.py:1076`-`1087`). 그러나 replacement context는 “prior result를 reconcile하고 verified evidence를 재사용하라”는 문장형 지시일 뿐(`scripts/devin_fleet_progress.py:873`-`890`), PASS 체크를 typed remainingAcceptance에서 빼지 않는다. |
| SOL partial preservation은 충분한가 | **아니오** | handoff builder는 `completed_checks=[]`로 고정하고 `remaining=list(acceptance)`로 둔다(`scripts/sol62_fallback_executor.py:633`-`635`), 이 값이 그대로 handoff에 들어간다(`scripts/sol62_fallback_executor.py:690`-`698`). probe에서도 PASS-shaped 입력에도 `completedChecks=[]`, `remaining=['c1','c2']`였다 -> exit 0. 반면 shared continuity filter는 independent/current snapshot PASS만 재사용하는 더 강한 계약이 있다(`scripts/orch/dyn/continuity_handoff.py:69`-`91`). |
| 소스/외국 작업 보호는 강한가 | **예** | AGY patch transaction은 shared-lock 아래 preimage backup을 만들고(`scripts/agy_continuous_engine.py:1215`-`1263`), rollback 전 saved apply-time postimage와 CAS를 요구한다(`scripts/agy_continuous_engine.py:1337`-`1404`). central coordinator는 byte-range lock+atomic save(`scripts/central_exec_coordinator.py:236`-`319`), live owner TTL 보호(`scripts/central_exec_coordinator.py:217`-`233`), generation/run binding(`scripts/central_exec_coordinator.py:435`-`537`)을 제공한다. |
| 검증 완료 주장은 강한가 | **예** | central completed-edit ticket은 claimant scope, exact binding, expected postimages와 실제 changed delta를 요구한다(`scripts/central_exec_coordinator.py:681`-`728`). reconcile은 active overlap/live worker/unknown liveness를 거부하고 postimage divergence에서만 supersede한다(`scripts/central_exec_coordinator.py:821`-`882`). |
| Antigravity-Codex handoff는 효율적인가 | **구조는 강함, fence는 과보수** | handoff plan은 schema/owner/sibling plan/checkpoint를 검증하고(`scripts/devin_fleet_progress.py:2017`-`2031`), detached supervisor를 띄우며(`scripts/devin_fleet_progress.py:2034`-`2067`), exact checkpoint/heartbeat로 continuation한다(`scripts/devin_fleet_progress.py:2070`-`2147`). 반면 AGY live fence는 `agent != agy-commander`도 보호 대상으로 넓게 잡아(`scripts/agy_continuous_engine.py:986`-`1008`) complementary lane을 과도하게 지연시킬 수 있다. |
| SOL 실행·검증은 안전한가 | **예** | old pid alive, scope overlap, unreconciled exact run이면 실행하지 않고(`scripts/sol62_fallback_executor.py:1132`-`1142`), prior claim release 후 fallback claim을 잡는다(`scripts/sol62_fallback_executor.py:1167`-`1177`). verifier는 independent session/thread와 evidence가 없으면 PASS하지 않는다(`scripts/sol62_fallback_executor.py:965`-`999`). delivery unknown이면 claim을 유지해 중복 writer를 막는다(`scripts/sol62_fallback_executor.py:1304`-`1311`). |
| 큐/admission 효율은 좋은가 | **아니오, 중첩** | occupied slots, recovery cap, circuit admitCap이 먼저 결합되고(`scripts/devin_fleet_progress.py:1287`-`1326`), fair-share seat가 별도 gate로 들어가며(`scripts/devin_fleet_progress.py:1380`-`1403`), live capacity/circuit/host budget/fair share가 tick에서 다시 계산된다(`scripts/devin_fleet_progress.py:1833`-`1936`). SOL도 RAM/CPU/pool budget을 별도로 계산한다(`scripts/devin_fleet_progress.py:1638`-`1645`). 단일 admission kernel로 CONSOLIDATE가 필요하다. |
| bundle은 효율적인가 | **부분적으로만** | bundle acceptance는 모든 member의 모든 check가 PASS가 아니면 빈 배열이 되고(`scripts/sol62_fallback_executor.py:1330`-`1343`), member result는 같은 stage/state를 공유한다(`scripts/sol62_fallback_executor.py:1420`-`1434`). 한 member 실패가 다른 member의 검증된 부분 결과까지 버릴 수 있다. |
| fleet accounting은 정확한가 | **아니오** | `allowed_paths` 중 하나가 64바이트보다 크면 deliverable로 보고(`scripts/agy_continuous_engine.py:1888`-`1897`) unverified deliverable bucket에 넣는다(`scripts/agy_continuous_engine.py:1900`-`1915`). pre-existing 파일을 worker 산출로 오인할 수 있어 heuristic은 REPLACE다. |

## 6-way 분류 요약

| 분류 | 메커니즘 |
|---|---|
| KEEP | AGY no-retry failure taxonomy; AGY patch transaction CAS/rollback; AGY→Codex bounded subdealer brief; Devin pinned plan/DAG/worktree validation; exact registration/run recovery; handoff supervisor; SOL lease-safe execution + independent verification; central claim authority/run binding; central postimage tickets |
| REFINE | AGY partial-check reuse wiring/independence; AGY 429 termination gate; AGY live-fence role precision; Devin boundary canonicalization; Devin typed partial extraction; SOL bundle member accounting; SOL-to-Devin automatic reverse handoff; central release-by-id authority |
| CONSOLIDATE | circuit breaker + fair-share + host budget + adaptive allocator + SOL pool admission layers |
| DECOUPLE | SOL failure classification(401/403 vs 429 vs capacity/dispatch)과 alternate-provider routing policy |
| REPLACE | SOL custom handoff partial-check handling; AGY file-size deliverable heuristic |
| RETIRE_CANDIDATE | 이번 정적 감사에서 즉시 퇴역 확정한 메커니즘은 없음 |

## 설계 비교

| 축 | 현재 설계 | 목표 설계 |
|---|---|---|
| 인증/한도 실패 | 401/403/429 모두 same-provider retry는 false지만 SOL takeover가 한 pathway에 융합돼 있다. | failure classification과 routing decision을 분리한다. AUTH entitlement는 user/policy hold, 429은 cooldown metadata, capacity/dispatch는 lane budget으로 분기한다. |
| partial result | hash/postimage 도구는 많지만 typed independent completedChecks가 끊긴다. | central verified ticket 또는 independent SOL verifier receipt만 `completedChecks`로 승격하고 current baseCommit+exact scoped postimages에 묶는다. self-report는 context로만 남긴다. |
| AGY↔Codex | bounded subdealer brief와 exact verified-ticket absorption은 좋지만 live fence가 넓고 partial helper는 미배선이다. | role-aware foreign fence + typed partial receipt + surgical brief를 하나의 continuity contract로 연결한다. |
| Devin↔SOL | exact-run blocker, lease transfer, independent verifier는 강하다. 그러나 Devin→SOL handoff가 completedChecks를 버리고 reverse handoff는 자동 공급이 없다. | `continuity_handoff`의 strict filter를 공통 SSOT로 사용하고, SOL→Devin도 검증된 remaining acceptance만 자동 전달한다. |
| admission | circuit/fair-share/host/adaptive/pool이 중첩되어 예측·디버깅이 어렵다. | 단일 admission kernel이 lane별 budget, hold reason, cooldownUntil, fair-share seat를 한 번에 반환한다. |
| bundle | session 수는 줄지만 member-level partial이 전부묶음 실패로 사라질 수 있다. | member별 verification outcome을 저장하고 실패 member만 재실행/개별 검증한다. |

## 즉시 권장 순서
1. `build_sol62_handoff_packet`의 custom partial handling을 shared `continuity_handoff.filter_remaining_acceptance` 계약으로 교체한다.
2. `preserve_and_reuse_partial`를 verification/handoff 경로에 배선하되 `independentSession=True` + exact postimage를 강제한다.
3. `_PROVIDER_LIMIT_RE`/결정 로직에서 AUTH(401/403), RATE(429), capacity-zero, dispatch failure를 분리한다.
4. admission gate들을 하나의 reason-code emitting kernel로 통합한다.
5. `has_deliverable` file-size heuristic을 preimage→postimage delta+receipt provenance로 교체한다.
6. central `release --id`에 coordinator/dead-owner evidence 요구를 추가한다.

## NOT_RUN
- Gradle compile/test: **NOT_RUN** — analysis/evidence mode에서 금지.
- 서버 재시작, live 18180/https://abandonwareai.kro.kr 검증: **NOT_RUN**.
- 실제 provider/유료 API 호출: **NOT_RUN**.
- `.env`/`.secrets`/`auth.json` 읽기: **NOT_RUN**.
- git write/commit/push: **NOT_RUN**.
- full test suite: **NOT_RUN** — common rules의 focused-only 제한.
- rulecheck: 이 문서 작성 시점에는 **NOT_RUN**; 최종 result에 명령/결과를 별도 기록한다.

## Acceptance 증거
- `summary.json`은 21개 findings, file:line anchors, 6-way classificationSummary를 포함하며 `python -B -c json.load` 검증이 exit 0이었다(`var/adaptive-arch-20261206/workers/d17-devin-sol-codex-queue-synergy/summary.json:1`).
- 이 문서는 결론 3줄, 검증 evidence, 설계 비교, NOT_RUN을 포함한다(`docs/ops/adaptive-arch-20261206/workers/d17-devin-sol-codex-queue-synergy.md:4`-`82`).
