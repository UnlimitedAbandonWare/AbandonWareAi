# d11 — dot_tool_pick / trace_reuse_index / context-pack 적응 사이클 분석

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0.

## 결론 (3줄)
1. `trace_reuse_index`의 SHA-256 계약은 엄격하고 테스트도 green이지만, production은 PASS 기록만 하고 dispatch 전 lookup을 호출하지 않아 SHA-bound reuse가 실제 생략 결정으로 이어지지 않는다.
2. `dot_tool_pick`은 카탈로그 검증을 통과하지만 `pack` 속 `ack` substring 때문에 context-pack 분석 요청을 channel-io로 오선택하고, trace-reuse/context-pack/adaptive delegation 트리거가 없다.
3. context pack은 FRESH/no-write digest가 맞지만 prior-hint는 요청이 아니라 팩 유지보수 고정 질의이며, digest 중앙값 357ms/109 skill files라 request-scoped evidence gate와 비용 분리가 필요하다.

## 검증 명령(이번 run)

| 명령 | 결과 |
|---|---|
| `python -B -m pytest scripts/test_v2_trace_and_synergy.py -q -p no:cacheprovider` | exit 0, 18 passed |
| `python -B -m pytest scripts/test_build_codex_context_pack.py -q -p no:cacheprovider` | exit 0, 27 passed |
| `python -B -m pytest scripts/test_dot_tool_pick.py -q -p no:cacheprovider` | exit 0, 276 passed + 275 subtests |
| `python -B scripts/dot_tool_pick.py --verify` | exit 0, allOk=true, checks 143, missing/bad 0 |
| `python -B scripts/build_codex_context_pack.py --digest` | exit 0, `PACK-DIGEST FRESH sources=4 staleTop=-` |
| `python -B scripts/build_codex_context_pack.py --refresh-if-stale --dry-run --json` | exit 0, action `unchanged`, lines 137, bytes 11318 |
| `python -B scripts/orch/trace_reuse_index.py lookup ... --access read-only` | exit 0, `CONDITIONAL_REUSE`, priorRun `20261206-203046-group-c-4-audit-scripts-dot-tool-d15682` |

## 검증된 근거

### 1) Positive — 이미 갖춰진 안전장치
- trace index는 6-state reuse 분류와 SHA-fenced JSONL을 표준 라이브러리만으로 정의한다(`scripts/orch/trace_reuse_index.py:1-6`). goal/context/acceptance 정규화 해시와 inspected file SHA-256를 기록한다(`scripts/orch/trace_reuse_index.py:117-125`, `:200-221`, `:292-307`).
- 결과 artifact는 canonical `result.json` digest와 파일 SHA를 둘 다 대조하고, exact + live + read-only 단일 후보일 때만 `DIRECT_REUSE`다(`scripts/orch/trace_reuse_index.py:183-197`, `:387-427`). edit access exact hit는 `CONDITIONAL_REUSE`, source drift/artifact drift는 `REVERIFY_REQUIRED`다(`scripts/orch/trace_reuse_index.py:438-461`).
- PASS 완료점은 `devin_fleet_progress`에서 trace record를 자동 호출한다(`scripts/devin_fleet_progress.py:1028-1041`). 테스트는 six-tier, artifact 삭제/대체, case/whitespace drift, legacy row fail-closed를 덮는다(`scripts/test_v2_trace_and_synergy.py:309-368`, `:771-830`).
- selector는 추천/실행을 분리한다(`executionStatus=NOT_RUN`, `scripts/dot_tool_pick.py:3681-3684`). no-match는 agent_tool_find → fallback file preflight → vibe router in-process 순서로 fail-soft 해소한다(`scripts/dot_tool_pick.py:3503-3582`, `:3320-3357`). recipe는 lazy first-wins O(1) 색인이다(`scripts/dot_tool_pick.py:3018-3045`).
- context pack은 200줄/12KB budget과 generation/body hash를 렌더링하고(`scripts/build_codex_context_pack.py:37-55`, `:353-391`), digest는 no-write이며 refresh는 lock + atomic replace + source-drift abort를 사용한다(`scripts/build_codex_context_pack.py:603-637`, `:753-818`). same-mtime 변경과 payload-only 변경도 테스트된다(`scripts/test_build_codex_context_pack.py:430-507`).

### 2) 계량 스냅샷
- 대상 크기: `dot_tool_pick.py` 3,820 lines/31 funcs; `trace_reuse_index.py` 584 lines/18 funcs/8 guards; `build_codex_context_pack.py` 889 lines/47 funcs. test 함수는 각 관련 파일에 276/18/27개다.
- selector catalog: triggers 70(active 69/retired 1), skills 24, keywords 608(정규식 21), checks 119, springActions 6, recipes 102, aliases 481, fallback rows 117.
- live trace index: 117 rows/117 unique runId, 102 rows는 inspected+artifact를 갖고 15 rows는 legacy 결측이다. 현재 live SHA와 artifact가 모두 유효한 row는 80(read-only 9, edit 71), source drift row는 22(29 file refs), duplicate exact contract는 0이다.
- lookup 한 번은 현재 index에서 313 source refs + 204 artifact refs = 517 hash refs를 읽고, 5회 중앙값 110.05ms였다. 이번 d11 형태의 read-only spec은 exact가 아니라 overlapping-current-file `CONDITIONAL_REUSE`로 분류됐다.
- context pack digest 5회 중앙값은 356.97ms였다. 입력 skill file은 repo 59 + user 50 = 109개이고, 현재 pack은 FRESH, generation `fd57ff1a3f0b`, 137 lines/11,318 bytes다.
- `pick('db check')` 중앙값 0.67ms, 정적 오선택 사례 0.51ms, no-match fallback(`trace reuse index lookup`) 중앙값 103.91ms다.

### 3) Negative — 연결되지 않은 adaptive cycle
- production Python에서 `record_verified_pass`는 fleet progress가 호출하지만 `lookup_reusable_trace` 호출은 tests와 trace CLI 자기 자신뿐이다. orchestrator/dispatcher/dot selector가 dispatch 전에 lookup하지 않는다(`scripts/devin_fleet_progress.py:1030-1041`; repo scan 명령 evidence는 summary.json에 기록).
- dot selector는 trace index를 직접 부르지 않고 `patternReuse` positive stats만 vibe-router fallback으로 전달한다(`scripts/dot_tool_pick.py:3428-3467`). 그런데 live `patternReuse` arms는 `tool:*`/`executor:*` 7개고 router entries 111개/211 lookup names와 direct overlap이 0이다. positive tie-break는 exact-score tie에서만 작동하므로(`scripts/demo1_vibe_skill_router.py:753-812`) 현재 schema 그대로는 사실상 비활성이다.
- `prior_cycle_tool_hints`는 사용자 요청이 아니라 고정된 질의와 3개 고정 target만 회수한다(`scripts/build_codex_context_pack.py:71-79`, `:223-245`). 현재 생성 팩도 `none fresh` fallback만 보여준다(`data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md:20-21`).
- user-prompt hook은 pack digest와 dot pick을 매번 수행한다(`scripts/codex_turn_start_cli.py:835-874`). digest는 정확성을 위해 source bytes를 항상 읽는 설계이므로(`scripts/build_codex_context_pack.py:545-552`, `:603-612`) 357ms급 비용은 prompt 경로에 그대로 들어간다.
- trace row schema는 `baseCommit`을 갖고 있지만(`scripts/orch/trace_reuse_index.py:298`), live 117/117 rows가 비어 있다. 현재 production call은 `base_commit`을 전달하지 않는다(`scripts/devin_fleet_progress.py:1036-1039`).
- selector는 reuse/adaptive/delegation 트리거가 0개이고 context-pack 전용 트리거도 없다. `trace`는 server/dot trace 두 종류뿐이고 `pack`은 memory/battery 계열에만 존재한다.

### 4) Counterexample — 재현/확인된 오선택과 schema 반례
- `python -B scripts/dot_tool_pick.py "analyze scripts/dot_tool_pick.py trace reuse context pack" --text`는 exit 0이지만 `intent=channel-io`와 `chan.py tail`을 출력했다. 이유는 channel keyword `ack`가 `pack` 내부 substring으로 매칭되기 때문이다(`scripts/dot_tool_pick.py:153-158`, `:3141-3155`).
- 같은 목적의 trace index manual lookup은 `CONDITIONAL_REUSE`와 기존 d12 audit run을 반환했는데, selector는 그 evidence gate 대신 채널 도구를 추천했다. 이것이 request → prior evidence → lightest tool의 실제 단절이다.
- positive stats 회귀 테스트는 손으로 쓴 `patternReuse.skills` fixture를 사용해 beta-skill tie-break를 증명하지만(`scripts/test_dot_tool_pick.py:3650-3678`), live producer는 `arms`/`patterns`만 만들고 `skills`는 만들지 않는다(`scripts/orch/dyn/adaptive_allocator.py:294-354`). 현재 direct overlap 0/111 entries라 production 반례가 된다.
- 기존 d12 audit도 한국어 교훈 회수가 write-oriented conditional-commit으로 오선택됨을 보고했고, 한국어/negative guard와 tool-learning-rag 트리거를 P0/P1로 권고했다(`docs/ops/exp-absorb-uaw-20261206/workers/d12-tool-selector-wiring-audit.md:8-20`, `:65-74`). 그 결함 유형이 이번 ASCII substring 사례와 동일하다.
- 기존 d16 측정은 trace-reuse direct 절감 0%/미측정과 exact-only 정책을 기록했다(`docs/ops/agy-context-opt-20261206/workers/d16-fleet-fanout-overload-curve.md:101-113`, `:122`). semantic similarity 자동 재사용은 금지하되 exact/conditional evidence gate가 없으면 절감은 계속 0이다.

## 최소 패치 권고

| 우선 | 파일 | 최소 변경 | 검증 |
|---|---|---|---|
| P0 | `scripts/dot_tool_pick.py`, `scripts/test_dot_tool_pick.py` | ASCII alphanumeric keyword는 양끝 token boundary로 매칭하고, 한국어/공백구문은 기존 substring 유지. 최소한 1-3자 약어(`ack` 등)는 boundary 강제 또는 longer phrase로 대체. | regression probe: `context pack`/`build codex context pack`은 channel-io가 아니어야 하고, `ACK`/`ack 메시지`는 channel-io여야 한다. 기존 276 tests green. |
| P0 | `scripts/dot_tool_pick.py`, `scripts/test_dot_tool_pick.py` | `trace-reuse`와 `context-pack` 트리거/레시피 추가. trace-reuse primary는 lookup CLI, context-pack primary는 `--digest`, advisory refresh는 `--refresh-if-stale --dry-run --json`만 노출. | `trace reuse index lookup` intent=trace-reuse, `context pack freshness` intent=context-pack, no-match fallback 금지. `--verify` green. |
| P0 | fleet dispatch integration + focused tests | task를 Devin/SOL에 보내기 전 `lookup_reusable_trace`를 exact-only로 호출. `DIRECT_REUSE`는 read-only+artifact verified일 때만 dispatch skip/reuse receipt, `CONDITIONAL_REUSE`는 priorRun/resultDir를 evidence로 주입, edit은 절대 direct skip 금지. 기존 exact-only 정책 유지. | duplicate exact read-only spec 2회 제출 시 2번째 native dispatch 0 + reuse receipt SHA 일치; edit exact는 항상 conditional. |
| P1 | `scripts/orch/trace_reuse_index.py`, `scripts/test_v2_trace_and_synergy.py` | row loop에서 key overlap/set equality를 먼저 보고 non-overlap row의 recorded-file hashing을 skip. 필요하면 index mtime 기준 JSONL parse cache 추가(lookup correctness는 SHA 재검증 유지). | 현재 117-row fixture 기준 중앙값 110ms → 목표 <20ms 또는 hash syscall 횟수 감소를 test/perf probe로 증명. classification 결과 동일. |
| P1 | `scripts/orch/dyn/adaptive_allocator.py`, `scripts/demo1_vibe_skill_router.py`, tests | positive stats namespace 정렬: producer가 실제 skill id가 있는 trace만 `skills`/`intents`로 요약하거나, consumer가 `tool:`/`executor:`를 의도적 exact namespace로만 해석. executor 승리를 skill 승리로 승격 금지. | live-schema fixture에서 overlap 0이 아닌 정상 skill 매칭 1건 + generic executor-only row는 tie-break 0. |
| P1 | `scripts/devin_fleet_progress.py`, plan/manifest producer | `baseCommit`을 plan/fleet 메타에서 trace record로 threading. 없으면 `unknown` 명시, 빈 문자열을 유효 증거로 오독하지 않게 한다. | new PASS row에 baseCommit 40hex 또는 explicit unknown; backfill/legacy는 conditional 이상 승격 금지. |
| P1 | `scripts/codex_turn_start_cli.py`, `scripts/build_codex_context_pack.py` | user-prompt full byte digest를 session-start/주기적 authoritative digest와 분리하고, prompt 경로는 마지막 authoritative receipt 또는 명시적 fast advisory만 사용. request-specific evidence는 pack fixed hint가 아니라 hook/route 단에서 bounded 조회. | authoritative byte digest는 유지, prompt hook p50이 현재 357ms급에서 내려가고 stale 판정 회귀 테스트 green. |
| P2 | selector telemetry | trigger/recipe hit count, fallback 발생, positiveTieBreak 발화, trace classification별 skip/reuse/verify 결과를 구조화해 카탈로그 pruning과 adoption 측정. | 102 recipes/481 aliases 중 top/long-tail이 측정 가능, d12가 지적한 shared-primary 오판을 subcommand metadata로 분리. |

## 운영 권고
1. 통합 전까지는 delegation brief를 만들 때 manual `trace_reuse_index.py lookup`을 evidence gate로 실행하고, `DIRECT_REUSE`가 아니면 절약 수치를 0으로 보고한다. semantic similarity 자동 재사용은 하지 않는다.
2. selector가 반환한 primary는 실행 명령이 아니라 추천이다. `executionStatus=NOT_RUN`과 `verifiedExisting`을 그대로 전달하고, missing primary는 절대 실행하지 않는다.
3. context pack은 FRESH일 때만 재사용하고 STALE/MISSING이면 분석/읽기 경로에서는 `--digest`로만 판정한다. 쓰기 가능한 소유 lane에서만 `--refresh-if-stale`을 실행한다.
4. P0 적용 후에는 한 번만 golden probe 묶음을 재실행해 channel-io 오선택, trace-reuse trigger, positiveTieBreak live-schema 발화, dispatch skip receipt를 측정한다.

## NOT_RUN / 경계
- source patch: NOT_RUN — 이번 brief는 analysis/evidence mode이고 세 script는 허용 수정 경로 밖이다.
- Gradle/build/server/Caddy restart: NOT_RUN — brief가 금지했다.
- paid/network/provider API: NOT_RUN.
- `codex_turn_start_cli` full live hook run: NOT_RUN — scope snapshot cache write 가능성을 피하고, 대신 해당 소스와 개별 digest/pick을 read-only로 측정했다.
- secrets/`.env`/`auth.json` read 0, git write 0, product source diff 0.
