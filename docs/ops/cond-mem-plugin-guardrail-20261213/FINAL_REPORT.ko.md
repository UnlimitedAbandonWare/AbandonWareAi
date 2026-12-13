# 조건부 기억 회수·플러그인 안정화·개발 지시 교정 체계 구축 최종 보고 (2026-12-13)

- Task ID: `3ab12eb6-8856-4d71-9ac6-038428b45803`
- Base Revision: `7491f893ca8cbe4bb1ef1809d7820bb9f715ab76`
- 비교 리포트: `var/cond-mem-plugin-20261213/after/comparison_report.json`

## 1. 실제 반영 항목

### 1) 3단계 조건부 기억 회수 라우터 (`scripts/conditional_memory_router.py`, `scripts/test_conditional_memory_router.py`)
- **1단계 (`evaluate_stage1_scope`, `inspect_git_origin_state`)**: 현재 작업 파일, `.git` 순수 파이썬 상태 점검, 기존 검증 근거만으로 충분하면 과거 기록 스캔 없이 종료(`stage1ElapsedMs: 8.877ms` / 벤치마크 `13.161ms`, `historicalScans: 0`).
- **2단계 (`retrieve_stage2_scoped`, `read_cdr_with_drift`, `lookup_counterexample_guards`)**: 7가지 회수 조건에 해당하는 경우에만 제한적 회수를 수행하고, 외래 리스 파일 `scripts/orch/know.py`를 수정하지 않고도 해시 드리프트된 `CDR-03`·`CDR-08`을 `DRIFT` 상태로 복원하며 빈 소스는 `UNAVAILABLE`로 구분.
- **3단계 (`escalate_stage3_cross_source`)**: 근거 충돌 또는 해시 드리프트 시 Codex 작업 일지·AGY 캠페인·GitHub 이력을 제한적으로 교차 비교하되 `activeSourcePrimacy=true`로 현재 활성 소스를 우선 적용.
- **우선순위 및 5-저장소 분리 (`score_pattern_priority`, `route_storage_destination`)**: 빈도·재발·영향·심각도·복구비·파급·신뢰/최신성 7요소 점수화, 단건 미검증 패턴 `provisional`(<=45 상한) 및 `verified=True and occurrences>=2` 조건 충족 시만 `autoBlockEligible` 부여, `memory`/`skill`/`project_rule`/`github_record`/`session_log` 역할 분리.

### 2) 고빈도·반복 실패 도구 안정화 (`scripts/tool_failure_classifier.py`, `scripts/agy_fleet_mcp.py`, `scripts/agy_fleet_mcp_core.py`, `scripts/agent_scope_lease.py`, `scripts/orch/intent/intent.py`)
- **8종 원인 분류 및 허위 성공 차단 (`scripts/tool_failure_classifier.py`, `scripts/test_tool_failure_classifier.py`)**: 인증/제한/계약불일치/타임아웃/세션종료/상태불일치/환경차이/구현결함 및 `FALSE_SUCCESS_UNFINISHED`(`SUBMITTING` + `invoke_timeout` 조합에서 `TIMEOUT`보다 우선 분류하여 `autoRetryAllowed=False` 지정) 구현. `401/403/429` 인증·한도 오류 시 플러그인·테스트 보존 원칙 유지.
- **MCP/리스/인텐트 결함 수정**:
  - `agy_fleet_mcp.py`: `_coord_summary()`, `_eye_dispatch_from_selector()`, `agy_fleet_pulse()`에서 `allTerminal` 누락 시 `KeyError` 대신 fail-soft(`tri.get('ok', False)` / `tri.get('allTerminal', False)`) 반환.
  - `agy_fleet_mcp_core.py`: `dispatch_continuity_selector()`에 `recall:*`·`tools:*` 핫리로드 선택자 추가, `_clip_packet_to_cap`에서 `items`/`triggers`/`leaseTrace`/`stageTotals`/`error` 및 알 수 없는 가드 액션 클리핑.
  - `agent_scope_lease.py`: 최상위 파서 및 `reclaim`/`gc`/`show`에 `--no-trace`/`--no-cache` 지원(`default=argparse.SUPPRESS`), `reclaim`/`gc`에 `--path` 별칭 추가.
  - `orch/intent/intent.py`: `brief_paths()`에서 인용·중첩 CLI 호출(`python -B "scripts/..."`, `-File`) 문자열을 먼저 제거해 `scripts/work_journal.py` 오인 추출 방지.

### 3) 지시서 모순 검출·조건부 교정·부분 보류·적응형 Self-Ask (`configs/conditional-guardrail-patterns.json`, `scripts/conditional_change_guardrail.py`, `scripts/dot_brief_check.py`)
- `CGP-17..20` 패턴을 10개 섹션-5 메타데이터 필드와 함께 추가하고 `CGP-17` 단어 경계(`\bpushed\b`) 및 `CGP-20` MCP/캐시/로그 제외 규칙 반영.
- `conditional_change_guardrail.py`에 3분기 판정(`NORMAL_EXECUTION`/`CONDITIONAL_CORRECTION`/`PARTIAL_HOLD`), 위험도 비례 Self-Ask(`None`/`SCOPED_4Q`/`FULL_9Q`), `conditionalCorrection`, 6필드 `partialHold` + `heldLanes`/`continuableLanes`, `memoryRecall` 연결 추가.
- `dot_brief_check.py`에 fail-soft 가드레일 점검 연동(`PROPOSE_ALTERNATIVE`/`PARTIAL_HOLD` 시 `PASS->WARN`).

### 4) 스킬 연계 (8192B 제한 준수)
- `.agents/skills/adapt-antigravity-development/SKILL.md` (`8103 bytes`) 및 `.agents/skills/session-evidence-analysis/SKILL.md` (`8136 bytes`)에 3단계 조건부 기억 회수와 도구/가드레일 연계 절차 반영.

## 2. 검증 완료 항목

- **공통 독립 검증 (`common_verifier.py` -> `var/cond-mem-plugin-20261213/after/common_verifier.json`)**:
  - `verdict=VERIFIED_PENDING_APPROVAL`, `verified=true`, `testCount=141`, `skipped=0`, `failures=0`, `digestMatches=true`
  - `fast-cond-mem-plugin-guardrail`: 96 passed, 0 skipped, 0 failures (`117359ms`)
  - `mcp-fleet-suite`: 45 passed, 0 skipped, 0 failures (`23375ms`)
- **단위 회귀 테스트 (`test_agent_scope_lease.py`, `test_codex_harmony_wiring.py`)**:
  - `Ran 61 tests in 88.465s`, `OK (skipped=1)`, `failures=0`
- **개선 전후 비교 (`before/baseline_metrics.json` vs `after/tool_verify.json`, `after/guardrail_benchmark.json`, `after/memory_benchmark.json`)**:
  - `agyFleetPulseKeyError`: `FAIL_REPRODUCED (KeyError: 'allTerminal')` -> `PASS (responseOk=false)`
  - `agentScopeLeaseNoTraceFlag`: `rc=2` -> `PASS (rc=0)`
  - `intentBriefPathsCliPollution`: `['scripts/foo.py', 'scripts/work_journal.py']` -> `PASS (['scripts/foo.py'])`
  - `recallColdAndCdrDriftDrop`: 무조건 조회 `1183.24ms`·`CDR-03`/`CDR-08` 누락 -> `PASS (Stage 1 8.877ms, 0 scans, CDR-03·CDR-08 복구)`
  - `guardrail_benchmark`: `activeFailureRecall` `1/12 (8.33%)` -> `12/12 (100.0%)`, 오탐 `0/8`·`0/12`, 정상 경로 훅 `0 bytes`, 지연 P50 `8.985ms`·P95 `16.88ms`·fastPath P50 `0.164ms`
- **실워크스페이스 도구 감사 (`after/workspace_audit.json`)**: `leaseTrace` 최근 500건 성공률 `1.0` (`nonzeroExits=0`), 최근 매니페스트 10건 중 `SUBMITTING=6`, `invokeTimeoutsObserved=9` 관측.
- **문서·스킬·보안 린트**: `skill_frontmatter_lint.py` (`violationFiles=0`), `doc_tier_check.py` (`ERROR=0`), 비밀·원시 홈 경로 스캔 `0`건.

## 3. 부분 완료 및 미해결·후속 과제

- **SOL 6.2 교차 검토 현황**:
  - `SOL-1`: `LOOP_CHECKS: 6/6` (`exitCode=0`), P0/P1 반영 완료.
  - `SOL-2`: 180s 타임아웃(`TIMED_OUT_180S`), 미완료.
  - `SOL-5 R2`: `VERDICT: CONCERNS`, `LOOP_CHECKS: 4/7` (`1, 3, 4, 6 RESOLVED`, 아래 3건 `OPEN` 잔여):
    1. `scripts/conditional_memory_router.py:159,399,652,698` — Stage 1 민감 경로 판별을 원본 상대 경로 기준으로만 수행(인레포 별칭 우회 여지) 및 Stage 3 containment를 resolved repo root가 아닌 resolved scan base 기준으로 검사.
    2. `configs/conditional-guardrail-patterns.json:450,584` (`scripts/conditional_change_guardrail.py:733`) — `CGP-20` 제외 규칙이 `MCP` 직후 토큰만 확인해 `429 MCP debug log remove` 문구에서 오탐 매칭 지속.
    3. `var/cond-mem-plugin-20261213/after/common_verifier.json:2` — 실운영 `SUBMITTING` 타임아웃 재시도 차단은 외래 리스(`chp-w2fix-*`, `uaw-f3-*`) 대상 디스패처(`devin_fleet_progress.py` 등) 영역에 있어 이번 6개 파일 범위 밖이며 `tool_failure_classifier.py` 분류 수준에서 우선 방어함.
- **Devin Free (`swe-2-1-max`) 읽기 전용 감사 4기 (`PENDING` 유지)**:
  - `20261213-123514-d1-high-frequency-tool-failure-c-3f5c30`
  - `20261213-123527-d2-cross-source-cdr-drift-and-un-d4b7b2`
  - `20261213-123541-d3-fleet-progress-false-success-4097b5`
  - `20261213-123554-d4-directive-correction-partial-92a51f`
  - 공용 큐 대기(`queued=4, started=0`) 상태이며 중복 등록 없이 기존 run ID를 보존함. 종료 시 `devin_sub_verify`로 결과 수거 가능.
