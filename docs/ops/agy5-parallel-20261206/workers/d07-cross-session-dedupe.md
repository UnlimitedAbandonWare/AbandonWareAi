# d07-cross-session-dedupe — 기존 dedupe/영수증 캐시/결과 재사용 인벤토리 + 최소 재사용 연결 제안

## 결론 (3줄)
1. 기존 재사용 체계는 **정확한 ID/해시 바인딩**(specHash, workBinding scopePreimages, verifyQueue postimage, resumeHash, signal content-hash)에서는 강하지만, **완료된 결과를 scope/preimage로 역조회하는 경로가 없어** 세션 간 재사용이 안 된다.
2. 최근 7일 `data/agent-handoff/devin-fleet/*.plan.json` 89개 plan / 1,417개 task 중 보수적(정확 일치) 기준 **618개 task(43.61%)**가 크로스-fleet 목표/경로 중복에 참여했고, wave-family 제외 후에도 **602개(42.48%)**가 남는다. 포괄(strong+moderate) 추정은 **759개(53.56%)**다.
3. 권고: **patch** — 기존 정확-해시 가드는 keep 하고, 완료 시 append-only 결과 인덱스 1개 + 기존 `existing_run_id` 시드 경로를 통한 read-only exact lookup만 추가한다(의미 유사도 자동 재사용 금지).

## 방법과 입력
- 캠페인 사실 재사용(재계산 안 함): `docs/ops/agy5-parallel-20261206/CAMPAIGN.md`, `var/agy5-parallel-poc/baseline/baseline_7d.json`.
- 중복 분석 스크립트: `var/agy5-parallel-poc/d07-cross-session-dedupe/analyze_overlap.py` (stdlib-only, read-only). 윈도우: plan 파일 mtime 기준 최근 7×24h — plan JSON에 createdAt 필드가 없음(`overlap_analysis.json:5`).
- 추정 규칙: `overlap_analysis.json:197-204` — canonical goal 정확 일치 / 명시된 파일 경로 정확 일치 = 보수적 objectExact 하한; 가중 토큰 코사인/containment + 희귀 토큰 = strong; strong+moderate = 포괄 상한. weak는 추정에서 제외.
- 기계판독 요약: `var/agy5-parallel-poc/d07-cross-session-dedupe/summary.json` (메커니즘 22개, gap 4개, 제안 4단계).

## 1. 기존 메커니즘 인벤토리 (file:line)

### 1.1 등록/플릿 단계 dedupe
| 메커니즘 | 키/동작 | 근거 |
|---|---|---|
| devin-sub specHash + workIdentity | 정규화된 goal+paths+acceptance+access의 sha256(`work:v1:`) | `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:375-388` |
| devin-sub workBinding | contextSha256 + 경로별 scopePreimages sha256 | `devin_sub.py:391-410` |
| devin-sub dedupe/HOLD | 동일 등록은 기존 run/result_dir 재사용, preimage 드리프트는 `work_binding_conflict` fail-closed | `devin_sub.py:2790-2846`, `devin_sub.py:2910-2928` |
| plan 내부 중복/충돌 가드 | 정확 goal 중복 거부, allowed path overlap/shared resource/protected path/lease 충돌 | `scripts/devin_offload_cli.py:155-217`, `scripts/devin_offload_cli.py:376-380` |
| fleet 등록 영수증 복구 | spec+binding 정확 일치 로컬 영수증 조회 | `scripts/devin_fleet_progress.py:606-657`, `scripts/post_boot_checkpoint_resume.py:470-529` |
| in-fleet overlap 가드 | overlapping_active_writer / running_scope_overlap / concurrent-edit-scope-overlap | `scripts/devin_fleet_progress.py:865-872`, `scripts/devin_fleet_progress.py:1367-1374` |

### 1.2 결과/영수증 재사용(정확 바인딩)
| 메커니즘 | 키/동작 | 근거 |
|---|---|---|
| crossWave/campaignFindingGate | campaign/wave/task id로 PASS·SKIP·finding 게이트; RESOLVED_BY_CODEX_SUBDEALER 흡수 | `scripts/devin_fleet_progress.py:302-315`, `scripts/devin_fleet_progress.py:364-412` |
| existing_run_id 시드 | read-only task가 기존 run id로 시드 — **단, 호출자가 정확한 id를 미리 알아야 함** | `scripts/devin_fleet_progress.py:496-501` |
| `[replaces=<run_id>]` 계승 | 실패/오염 시도를 새 세션에서 계승(중복 아님, 계보) | `scripts/devin_fleet_progress.py:1053-1065`, `scripts/devin_fleet_rebalancer.py:854-887` |
| continuity handoff ledger | handoffId+baseCommit+scoped postimage+independent PASS check만 필터 재사용, 드리프트 시 `handoff_source_snapshot_changed` | `scripts/orch/dyn/continuity_handoff.py:69-91`, `:172-216`, `:219-256` |
| central verifyQueue 티켓 | worker+completion binding+정확 scoped postimage 일치 시 기존 티켓 반환 | `scripts/central_exec_coordinator.py:675-722`, `scripts/agy_continuous_engine.py:1003-1108` |
| common_verifier adjudicate | 기록된 verify 영수증을 명령 재실행 없이 재판정, digest 드리프트 시 무효 | `scripts/common_verifier.py:225-303`, `:389-414` |
| hook 영수증+발화 dedupe | 요청 경로를 덮는 verified postimage 재사용, OS-lock 단조 TTL로 반복 발화 억제 | `scripts/awx_auto_trigger_engine.py:155-203`, `:593-647` |
| session evidence cache | source+revision+path 키, stamp+digest 검증 후 파싱값 재사용 | `scripts/session_evidence_cache.py:92-180` |
| Agent Eye singleflight | 공유 스냅샷 TTL + 리더/팔로워 단일수집(운영 텔레메트리 전용) | `scripts/orch/eye/snapshot_bus.py:49-84`, `:315-344` |
| agy acceptance 부분 재사용 | PASS check + independentSession + 현재 HEAD/baseCommit + scoped postimage 정확 일치만 | `scripts/agy_continuous_engine.py:733-769` |

### 1.3 신호/조정/지식 레이어
| 메커니즘 | 키/동작 | 근거 |
|---|---|---|
| orchestra signal content-hash | 12-hex content hash, 정확 중복은 `duplicateOf` 반환, link cycle/중복 방지+rollback | `scripts/orchestra_signal.py:94-108`, `:419-444`, `:454-526` |
| orchestra_resume freeze/check | signal pair+sourceCommit+tools+preimage+checkpoint sha 정확 동결 영수증 | `scripts/orchestra_resume.py:86-146` |
| shared-vision resumeHash | agent/task/files/symbols/deps 해시로 checkpoint 재개 — **역조회는 taskId/agent뿐** | `scripts/shared_vision_hub.py:1688-1752`, `:1782-1812` |
| shared-vision commander handoff | TASK_EXISTS/SHARED_SCOPE/SOURCE_LEASE 활성 충돌 가드 + postimage 일치 인수인계 — **COMPLETED/RELEASED는 충돌 검사에서 제외** | `scripts/shared_vision_commanders.py:313-345`, `:426-455` |
| commander_state v2 | non-terminal taskKey 중복 방지; scope_sha256/acceptance_sha256/base_commit은 **저장만 되고 역조회 소비자 없음** | `scripts/orch/commander_state.py:167-200`, `:701-714`, `:825-877` |
| intent BOARD + know | open topic 교집합 DUPLICATE→know lookup(REUSE 가능), sha12 소스 통화 검증 — **현재 agy 행은 topics가 비어 있어 경로 미작동** | `scripts/orch/intent/intent.py:205-220`, `:432-459`, `scripts/orch/know.py:11-44`, `data/agent-intents/BOARD.md:5-24` |
| agent_scope_lease | 경로 exact/prefix overlap + lockDir fingerprint 스냅샷 캐시(활성 쓰기 보호 전용) | `scripts/agent_scope_lease.py:707-715`, `:867-906` |
| agy_fleet evidence batch | 최대 20개 정확 run id의 evidence packet + 상태/accepted 행의 resumeHash | `scripts/agy_fleet_mcp.py:576-635`, `:699-744` |
| SOL evidence fingerprint | packet+result+radius+cap의 fingerprintSha256 — result.json에 workIdentity/scopePreimages가 없어 scope 역인덱스 불가 | `scripts/devin_sol_evidence_packet.py:287-319`, `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:96-112` |

## 2. 중복 추정 (최근 7일 plan)
- 입력: plan 89개 / fleet 89 / family 82 / task 1,417 (read-only 629, edit 761, write 27) — `overlap_analysis.json:11-21`.
- 신호별 task 수: exactGoal 30 / exactWriteFile 349 / exactMentionedFile 429 / highGoalSupported 82 / objectiveExact 618 / strongModerate 759 — `overlap_analysis.json:221-229`.
- 보수적(objectiveExact): pair 1,866 / cross-family pair 1,809 / task 618(43.61%) / cross-family task 602(42.48%) / family 77 — `overlap_analysis.json:312-321`.
- strong: task 634(44.74%) / cross-family 605(42.7%) — `overlap_analysis.json:322-330`.
- 포괄(strong+moderate): pair 2,445 / task 759(53.56%) / cross-family task 728(51.38%) / family 78 — `overlap_analysis.json:332-345`.
- 해석: wave-family 내부 재등록은 dedupe 대상이라기보다 이미 플릿 내 가드/게이트가 다루는 계보다. 그러나 family를 달리하는 정확 중복도 크다 — 예: `agy-ee443301a60b4eb37907943d-cont` w15↔`agy-to-grok-20261129` w15(동일 goal·동일 산출 경로, `agy-ee443301a60b4eb37907943d-cont.plan.json:96` ↔ `agy-ee443301a60b4eb37907943d.plan.json:275`), w12b↔w12(`:27`↔`:193`). 수치는 검토 작업량 상한이지 모든 pair가 불필요했다는 증명은 아님.
- 방법 한계: 목표 유사도는 stdlib 토큰 휴리스틱(의미 모델 아님); objectiveExact는 경로 문자열 정확 일치에만 의존하므로 **하한**이다.

## 3. Gap (왜 세션 간 재사용이 안 되나)
- G1: scope_sha256는 commander_state에 저장되지만 terminal task는 중복 검사에서 빠지고, 이를 역조회하는 verified-result 소비자가 없다 — `scripts/orch/commander_state.py:701-714`, `:825-877`.
- G2: result.json에 workIdentity/workBinding/scopePreimages/baseCommit이 없어 오프라인 재사용 근거가 없다 — `var/agy5-parallel-poc/d04-handoff-result-transfer/devin_sub_scan.json:96-112` (resultJsonKeyPresence `{}`).
- G3: specHash/workIdentity는 자연어 정확 일치라 문구가 다른 의미 중복을 못 잡는다 — `devin_sub.py:375-388`.
- G4: intent BOARD topics가 비어 있어 duplicate-topic→know REUSE 경로가 실제로는 안 탄다 — `data/agent-intents/BOARD.md:5-24`.
- d04와의 관계: 본 제안은 d04(`docs/ops/agy5-parallel-20261206/workers/d04-handoff-result-transfer.md`)의 "canonical append-only result index + read-only scope lookup" 권고와 같은 방향이며, d07은 7일 plan 중복 규모(42-54%)로 그 필요성을 계량화하고, 기존 `existing_run_id` 시드 경로(`devin_fleet_progress.py:496-501`)를 재사용 진입점으로 지정해 구현 표면을 더 좁혔다.

## 4. 최소 재사용 연결 제안 (기존 도구만, 신규 프레임워크 없음)
1. **completion-index-append**: devin_sub가 terminal accepted 결과를 기록할 때 비밀값 없는 JSONL 1행(runId/state/resultDir/workIdentity/specHash/contextSha256/allowedPaths/scopePreimages/acceptanceSha256/baseCommit/postimage+changedFile sha/verification fingerprint/campaign·fleet·task/finishedAtUtc)을 append-only로 추가. 기존 devin_sub binding + evidence fingerprint + common_verifier 필드 재사용.
2. **read-only-scope-lookup**: 기존 agy_fleet/devin_sub 인터페이스에 조회 1개 — 입력 정규화 allowedPaths+현재 scoped preimage(+acceptanceSha256), 출력은 유일한 accepted 정확 일치만. 드리프트/다중 일치는 NO_MATCH·AMBIGUOUS_HOLD로 fail-closed.
3. **preflight-wire**: read-only fleet task 등록 전 devin_fleet_progress/devin_offload_cli가 lookup을 호출하고, hit은 기존 `existing_run_id` 시드 경로로 흡수. edit task는 independent verification + 전체 write scope를 덮는 정확 live postimage가 있을 때만 재사용, 아니면 정상 실행.
4. **commander-terminal-query**: commander_state의 scope_sha256/acceptance_sha256/base_commit을 후보 필터로 쓰되 resultDir/verification을 가진 JSONL 인덱스를 authoritative로 유지.
- 안전 규칙: 1단계는 exact-only, 의미 유사 자동 재사용 금지 / 401·403·429·모호 증거는 재시도·재사용 금지 / secret 경로는 기존 validator 그대로 / preimage·baseCommit·postimage 드리프트는 NEEDS_EVIDENCE·HOLD.

## 5. 권고 (keep/combine/patch/merge/retire/needs-evidence)
- **keep**: devin-sub workBinding dedupe, central verifyQueue postimage 티켓, continuity handoff, orchestra signal/resume 해시, common_verifier adjudicate — 정확 바인딩 재사용은 이미 강함.
- **patch**: 위 4단계 최소 연결(append-only 결과 인덱스 + exact scope lookup + existing_run_id 진입) — 본 보고서의 핵심 권고.
- **combine**: commander_state scope 컬럼을 인덱스의 SQL 필터로 결합; intent BOARD topics를 채워 know REUSE 경로를 실제로 타게 함.
- **needs-evidence**: hook 영수증 조회의 baseCommit 바인딩 결손, shared-vision reverse-lookup 부재의 실사용 영향 — 별도 측정 필요.
- **retire/merge 대상 없음** — 중복되는 재사용 프레임워크는 발견되지 않았고, 문제는 연결 부재이지 과잉 중복 구현이 아니다.

## 부록: 산출물
- `var/agy5-parallel-poc/d07-cross-session-dedupe/summary.json` — 기계판독 요약(메커니즘 22개).
- `var/agy5-parallel-poc/d07-cross-session-dedupe/overlap_analysis.json` — 중복 분석(7,971행, 상위 100쌍 증거 포함).
- `var/agy5-parallel-poc/d07-cross-session-dedupe/analyze_overlap.py` / `build_summary.py` — 재현 스크립트.
