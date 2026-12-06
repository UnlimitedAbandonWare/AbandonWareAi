# d02 — 2026-11..2026-12 Codex/Git 경험 궤적 분석

## 결론 (3 lines)
1. 2026-11..12 pinned baseline 커밋 375개 중 구조화된 Git 경험 trailer는 3개(0.8%)뿐이지만, 그 3개와 verified autonomy cycle에서 재사용 가능한 8개 경험 레코드를 추출했다.
2. 핵심 반례는 명확하다. 경험 recall은 수락 10/12→12/12를 만들었지만 같은 HEAD에서 평균 검증 지연 201.2322→7,672.1585ms로 약 38배 악화됐다.
3. 따라서 경험은 조건부 재사용 자산으로만 승격하고, cold recall 기본 적용·lexical recall 충분성·짧은 SHA identity·offline PASS=live PASS 가정은 격리한다.

## 범위와 방법
- 분석 전용: 제품/스크립트 수정, Gradle, 서버 재시작, 브라우저, OAuth, live provider/paid API 없음.
- 기준: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`; live HEAD 관측은 `5480d61e96ed379128110bacc288002d1b5d8017`이나 census는 pinned baseline 기준.
- 구조화 산출물: `var/exp-absorb-uaw-20261206/workers/d02-codex-nov-dec-trajectories/summary.json` (`experienceRecords` line 510, `quarantinedAssumptions` line 708, `actionableFindings` line 790).
- 검증기: `python -B data/agent-handoff/devin-sub/20261206-173442-group-a-2-analyze-2026-11-2026-1-99b4d5/validate_summary.py` → exit 0, `PASS valid UTF-8 JSON; anchors=61; records=8; quarantines=8; findings=6`.

## 검증된 empirical evidence
- Git census: 375 commits, 2026-11 47개/2026-12 328개, `Task-Id` 321개, structured trailer 3개 — `summary.json:377`, 원시 evidence `data/agent-handoff/devin-sub/20261206-173442-group-a-2-analyze-2026-11-2026-1-99b4d5/empirical-evidence.json:8`.
- structured trailer 커밋: `a42736ba` line 60, `2fc0a09c` line 38, `f8d89568` line 16 of `empirical-evidence.json`.
- freshness: `a42736ba` drifted (`commit-experience-probe.json:8`), `2fc0a09c` drifted (`commit-experience-probe.json:50`), `f8d89568` current (`commit-experience-probe.json:96`).
- autonomy scan: journal 4,457개 parse, parse error 0; baseline-like month count Nov 1,565/Dec 542; verified Nov 653/Dec 240/합계 893 — `summary.json:407`, 원시 `empirical-evidence.json:83-121`.
- earlier canonical baseline은 4,449 parsed journals, Nov 1,566/Dec 533이다. 생성 시각이 달라 count drift로만 해석하고 품질 판정에 섞지 않는다 — `var/exp-absorb-uaw-20261206/baseline/empirical_session_corpus_summary.json:242`.
- benchmark: 같은 HEAD `4ef209ec...`에서 acceptance 10/12→12/12, Git calls 12→4, context 5,082→4,242이지만 tool calls 0→25, mean request-to-verified 201.2322→7,672.1585ms — `data/agent-handoff/git-orch-20261130/benchmark-before-after.json:794`, `:816`, `:886`.
- recall position probe: 5개 query에서 `a427` 3회(position field 15/17/6), `2fc` 0회, `f8d` 1회(position field 1) — `empirical-evidence.json:272`, `:301`, `:317`.
- CLI probe: `python -B scripts/git_experience_recall.py --ask "git experience recall handoff benchmark" --target scripts/git_experience_recall.py --limit 10 --max-bytes 12000 --dedupe-provenance --json` → exit 0, entries=10, truncated=true (`data/agent-handoff/devin-sub/20261206-173442-group-a-2-analyze-2026-11-2026-1-99b4d5/recall-cli-probe.json`).

## 재사용 가능한 8단계 경험 레코드
전체 8-stage record는 `summary.json:510-2094`에 있다. 각 record는 campaign의 8 stage(`CAMPAIGN.md:17`)와 d09 exact keys(`situation`→`nonReuseConditions`)를 모두 채웠다.

| ID | 재사용 경험 | 핵심 조건/근거 |
|---|---|---|
| EXP-GIT-ZERO-MUTATION-001 | Git 이력/신선도 조회는 `no-optional-locks`, `diff-index --numstat`, fsmonitor off 기반 zero-mutation으로 한다 | `scripts/codex_git_inspect.py:6`, `:152`, `:645`; 단 freshness가 drifted면 현행 앵커 재확인 |
| EXP-HANDOFF-BUDGET-002 | 인계는 1,200자 이하 + CRLF-aware 실제 wire byte로 제한하고 401/403/429는 재시도하지 않는다 | immutable excerpt `data/agent-handoff/devin-sub/20261206-173442-group-a-2-analyze-2026-11-2026-1-99b4d5/devin-context-reset-excerpt.txt:8-10`(live source line drift observed); `scripts/codex_turn_start_cli.py:994` |
| EXP-BENCH-HONEST-COST-003 | 전후 benchmark는 같은 HEAD로 bracket하고 품질 개선과 지연/도구 비용을 함께 보고한다 | `scripts/bench_git_experience_cycle.py:49`, `:400`; benchmark 원시 KPI 위 참조 |
| EXP-QUEUE-STARVATION-PIVOT-004 | managed worker가 `pending:7/running:0`으로 starvation이면 supervisor는 보존하고 대체 레인으로 동적 재배정한다 | `git-orch-experience-cycle-2560e39c/journal.json:29`, `:59` |
| EXP-TRACE-OWNER-EXACT-005 | JSON transport 소유권은 HTML이 아니라 exact owner/binding 조합으로 RED→GREEN 검증한다 | `trace-restore-json-owner-1c1aca9f/journal.json:19`, `:27` |
| EXP-REM-MEMORY-SNAPSHOT-006 | 실시간 /chat은 cold scan이 아니라 immutable in-memory snapshot + REM gate만 사용한다 | `ExecutionExperienceEvaluator.java:27`, `:275`; `agy-exp-uaw-20261206/journal.json:55` |
| EXP-WORKTREE-INVENTORY-007 | registered worktree inventory는 read-only로 수치화하고 반복 실행 noop/foreign staged preservation을 확인한다 | `git-worktree-inventory-3e7a9fdb/journal.json:27`, `:39` |
| EXP-FIXTURE-SCOPE-TRUTH-008 | fixture GREEN과 production/public PASS를 분리하고 raw candidate/final public count도 분리한다 | `long-context-sse-fixture-9b4e4257/journal.json:34`; `chat-trace-source-count-test-1e75b5e0/journal.json:34` |

## 격리/폐기 대상 가정
전체 quarantine은 `summary.json:2095-2176`에 있다.

1. `Task-Id`가 있으면 재사용 가능한 경험이다 → 격리. structured trailer는 3/375뿐이다.
2. historical verified는 현재 적합성이다 → 격리. `a427`/`2fc`는 drifted다.
3. 정확도가 오르면 cold recall을 매 요청 기본 경로에 둘 수 있다 → 격리. 약 38배 지연 반례가 있다.
4. lexical OR/recency recall이 정확한 trailer를 안정적으로 찾는다 → 격리. `2fc`는 5개 probe에서 0회였다.
5. 401/403/429는 같은 실행에서 재시도/fallback 확장 가능 → 격리. STOP_NO_RETRY와 hard fence가 현재 정책이다.
6. offline PASS는 live 18180/공개 /chat PASS다 → 격리. 최신 캠페인도 live swap을 HOLD/NOT_RUN으로 남겼다.
7. short commitSha만으로 root identity가 충분하다 → 격리. 번들의 `2fc0a09c`, `f8d89568`은 short SHA다.
8. fixture/assertion GREEN은 production renderer/공개 수면 수정이다 → 격리. fixture scope와 public evidence를 분리해야 한다.

## actionable patch/design findings
전체 finding은 `summary.json:2177-2259`에 있다.

1. **AF-1 provenance-aware recall index**: Pattern/Failed-Approach/Acceptance를 typed field로 인덱싱하고 full SHA/runId provenance로 먼저 묶는다. 현재 `depth=40` lexical OR/recency 중심(`scripts/git_experience_recall.py:327`, `:214`)만으로는 부족하다.
2. **AF-2 full identity + receipt digest validator**: `distilled-execution-experiences.json`의 short SHA(`:189`, `:250`)를 full 40자와 immutable receipt digest로 정규화한다. 현재 validator는 이를 강제하지 않는다(`scripts/orch/experience_policy.py:382`).
3. **AF-3 runtime REM gate 유지/cold scan 금지**: runtime 경험 조회는 in-memory snapshot + REM gate만 허용하고 subprocess/Git/disk scan은 오프라인 정제로 분리한다.
4. **AF-4 verification receipt schema**: command, exit, selected count, RED/GREEN artifact hash, browser/runtime NOT_RUN을 machine-readable receipt로 남긴다.
5. **AF-5 handoff/no-retry contract consolidation**: handoff byte budget과 STOP_NO_RETRY를 공통 receipt로 통합한다.
6. **AF-6 raw/public evidence 분리**: raw candidate, final public count, fixture GREEN, live surface PASS를 다른 claim kind/scope로 저장한다.

## NOT_RUN
- Gradle/compile/JUnit: NOT_RUN — analysis/evidence mode, 제품/스크립트 변경 없음.
- pytest full/focused suite: NOT_RUN — acceptance는 분석 산출물만 요구; 기존 journal/test receipt만 인용.
- 18180 restart, browser, OAuth, live provider/paid API: NOT_RUN — brief가 금지.
- product/scripts edits outside allowed worker artifacts: NOT_RUN — strict write boundary.

## 산출물 검증
- `summary.json` valid UTF-8 JSON, 61 anchors exact-line 검증, 8 records/8 quarantines/6 findings: validate script exit 0.
- 이 보고서는 한국어, 결론 3 lines, reusable/quarantine split, evidence와 NOT_RUN을 포함한다.
