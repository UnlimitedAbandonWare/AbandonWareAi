# D12 Adaptive Agent Allocation — Devin/SOL empirical analysis

## 결론(3줄)
1. `observedBaselines` null의 원인은 UTF-16LE BOM baseline을 utf-8만 읽는 구 quantifier가 decode 실패를 삼키고 빈 dict로 진행한 것이며, 현재 worktree quantifier는 `preferred_ok`로 실측값을 읽는다.
2. empirical 비교는 Devin=높은 수용/낮은 재작업/긴 queue, SOL fallback=짧은 fallback 실행중앙값/낮은 검증완결성으로 갈리므로, 일반 edit은 Devin primary·SOL은 검증/설계/반복실패/cooldown fallback이 타당하다.
3. 현재 KPI의 `failoverLatency=0`, mixed completion, fixture-contaminated traces는 lane 비교 근거로 쓰면 안 되며 lane-split과 production-only 필터가 필요하다.

## 검증된 증거
- UTF-16 입력: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/baseline_encoding_manifest.json:3-14`; 구 버전 utf-8-only read/swallow: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/ecosystem_synergy_quantifier_HEAD_e60a74dc.py:48-54`, 빈 dict 진입: same file `:340-341`.
- 과거 null 출력: `var/session-evidence/synergy_quantification_20261206.json:5-25`; HEAD reproduction null: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/quantifier_repro_head_e60a74dc.json:5-25`.
- 현재 수정 동작: `scripts/ecosystem_synergy_quantifier.py:49-60`, `:112-135`, `:447-470`; current output Codex 545/84.77%, AGY 2024/98.76%: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/quantifier_current.json:5-28`.
- Canonical KPI: Devin launch 246/287=85.71%, SOL verified 49/88=55.68%, mixed completion median 767s, rework 10/1.34%, final acceptance 258/448: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/fleetmetrics/baseline-analysis.md:7-12`.
- Lane split: Devin native 209/361 script-PASS, pass-only median 1091s, rework signals 5/361; SOL fallback 49/87 script-PASS, fallback-only median 609.53s, verification PASS/FAIL/UNCONFIRMED/MISSING=47/11/18/11: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/lane_comparison.json:38-90`, `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/lane_comparison.json:129-184`.
- CapabilityStore weighted all: Devin accept 98.11%, p50 945s, rework 1.34%; SOL accept 74.32%, p50 517.7s, rework 24.36%: `data/agent-handoff/orch-dynamic/capability_store.json:3531-3557`, `:3733-3760`.
- Counterexample: 최신 25 trace cohort 1,673/1,966 fixture 의심, 789 pytest evidence, 917 zero-duration rows: `data/agent-handoff/devin-sub/20261207-084045-devin-12-analyze-scripts-devin-o-c5e32a/lane_comparison.json:262-290`.

## Positive / negative / counterexample 요약
- Positive: router는 verification/architecture/P0 saturation/repeated failure에서만 SOL escalation (`scripts/devin_orch_router.py:351-371`), no-retry와 verify-unconfirmed 분류(`:1353-1395`)를 이미 갖춤.
- Negative: Devin queue median 2413s(300 subruns)와 SOL verification 공백 40/87(FAIL+UNCONFIRMED+MISSING)이 모두 운영 비용이다.
- Counterexample: SOL fallback은 native 실패 후 선택집단이라 head-to-head가 아니며, CapabilityStore의 exact-class은 `all` fallback로 과대 대표될 수 있다(`scripts/orch/dyn/capability.py:379-385`).

## 권고
1. UTF-16 positive regression test 추가 및 baseline producer UTF-8화 (`scripts/test_awx_synergy_amplification.py:426-451` 보강).
2. `fleet_fallback_metrics.py`에 lane별 KPI, verification split, fallback-as-duplicated-effort, production-only trace filter 추가.
3. allocation은 exact class evidence가 없으면 `fallbackAll`로 표시하고 learned SOL 승격을 막는다.
4. 운영 배정은 Devin primary 유지, SOL은 independent verifier/root-cause/protected anchor/repeated failure/cooldown 또는 saturation fallback에 한정한다.

## NOT_RUN
- Gradle/build/server restart/browser/paid API: brief의 analysis/evidence mode로 실행하지 않음.
- source patch/unit test suite/exact live queue join: 허용 경로 외 쓰기·라이브 결합 없이 artifact 분석만 수행.
