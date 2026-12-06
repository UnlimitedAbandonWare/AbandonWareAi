# 09. 정제 전후 12대 성능 지표 계량화 결과

- **측정 무결성 원칙**: 동일 24개 계층화 표본(`M01~M24`)에 대한 **재현 가능한 오프라인 결정론적 비교 측정치**와 **라이브 운영 런타임 관측치(`NOT_OBSERVED` 분리)**를 혼합하거나 추정치로 부풀리지 않음.

| ID | 평가 항목 | 측정 범위 | 정제 전 기준선 (Baseline) | 정제 후 결과 (Refined Engine) | 라이브 런타임 관측 상태 |
| --- | --- | --- | --- | --- | --- |
| `M01_task_completion_rate` | 작업 완료율 | `OFFLINE_PAIRED_24_COHORT` | 19/24 (79.2%) | **24/24 (100.0%)** | NOT_OBSERVED (active sibling fleets running; live promotion fenced) |
| `M02_agent_conflict_rate` | 에이전트 충돌률 | `OFFLINE_SHARED_RESOURCE_9_CASES` | 3/9 (33.3%) | **0/9 (0.0%)** | 1 conflict observed in Eye snapshot #430 baseline before fence |
| `M03_duplicate_work_rate` | 중복 작업률 | `OFFLINE_PAIRED_24_COHORT` | 2/24 (8.3%) | **0/24 (0.0%)** | Codex 7d tool summary baseline: repeatExtraCalls=1/504 (0.2%) |
| `M04_regression_rate` | 회귀 발생률 | `FOCUSED_REGRESSION_SUITES` | 2 pre-existing drifts (R-TOKEN-CAP-PROMO + picker line 1036) | **0 new regressions across randomness_refinement + selfimprove + orch + wait_routing suites** | 0 new regressions (live 18180 untouched) |
| `M05_search_accuracy` | 검색 정확도 | `OFFLINE_SEARCH_12_CASES` | 10/12 (83.3%) | **12/12 (100.0%)** | NOT_OBSERVED (live multi-provider query benchmark requires isolated candidate) |
| `M06_official_source_rate` | 공식 출처 확보율 | `OFFLINE_OFFICIAL_REQUIRED_12_CASES` | 9/12 (75.0%) | **12/12 (100.0%)** | Public web research verified T1 docs (LangChain4j, Brave, Naver, Devin) |
| `M07_evidence_delivery_rate` | 근거 전달 성공률 | `OFFLINE_SEARCH_12_CASES` | 10/12 (83.3%) | **12/12 (100.0%)** | NOT_OBSERVED on live /chat SSE stream |
| `M08_model_allocation_fit` | 모델 배치 적합도 | `OFFLINE_PAIRED_24_COHORT` | 8/24 (33.3% — tokensThreshold=280 over-promotes) | **24/24 (100.0%)** | Pending RouterPolicy.java:127 SOL-gated patch promotion |
| `M09_tool_call_efficiency` | 도구 호출 효율 | `OFFLINE_PAIRED_24_COHORT (accuracy-preserved)` | 68 calls (3.58 calls/accepted task) | **50 calls (2.08 calls/accepted task)** | AGY 7d: 97.94% tool success; Codex 7d: 83.13% tool success (419/504) |
| `M10_recovery_performance` | 복구 성능 | `FENCE_AND_RECLAIM_SIMULATION + HISTORICAL_LEDGER` | 2026-10-23 stale-rule incident: 92m (5,520s) block; unbound TTL wait: 3,600s | **Proven-dead PID/FILETIME reclaim + <1200c compaction packet: deterministic single-step (<5s local check)** | Live server restart NOT_RUN (18180 healthy, HTTP 200 in 131ms) |
| `M11_task_throughput` | 작업 처리량 | `OFFLINE_24_CASE_HARNESS + LIVE_EYE_SNAPSHOT` | Offline cohort: 19/24 accepted; Live Eye #430: 34 COMPLETED, 16 RUNNING | **Offline cohort: 24/24 accepted; Bound 20-Devin + 5-SOL wave topology ready** | Remote Devin slots saturated at 16/20 active; new fleet queued via handoff_only=true |
| `M12_rework_cost` | 재작업 비용 | `OFFLINE_COHORT + LIVE_FLEET_SNAPSHOT` | 5/24 offline rework cases (3 clobber + 2 unguarded rumor/fallback); Live Eye: 8 FAILED, 3 DELIVERY_UNKNOWN | **0/24 offline rework cases; maxRetries=2 + 401/403/429 zero-retry + duplicate-hypothesis block** | Provider billing/token charges: NOT_OBSERVED (Devin Free promo active until 2026-12-09 17:00 KST) |
