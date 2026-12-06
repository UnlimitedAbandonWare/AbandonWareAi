# 04. 유지·강화·통합·수정·격리·보류·제거 후보 7단계 분류표

- **분류 집계**: `{"KEEP": 7, "STRENGTHEN": 2, "MODIFY": 3, "CONSOLIDATE": 1, "ISOLATE": 3, "DEFER": 1}`
- **하드 게이트 원칙**: 점수가 낮더라도 런타임 리플렉션 의존성, 보안/마스킹(`SafeRedactor`), 장애 복구(`NightmareBreaker`, `StrategyConflictResolver`), 데이터 무결성(`lmsdb`/벡터 체크포인트), 미측정(`UNMEASURED`) 플래그가 있으면 즉시 삭제를 금지함.

| ID | 구성요소 | 계층 | 1차 진단 분류 | 최종 처분 | 총점(100) | 하드 게이트 | 근거 요약 |
| --- | --- | --- | --- | --- | ---: | --- | --- |
| `C01` | DynamicRagRoutePolicy + SearchDecisionService | `routing` | `active_core` | **`KEEP`** | 91 | `required_runtime` | Core 5-route selector (DIRECT/LITE/WEB/GRAPH/HYBRID) with 401/403/429 non-retry set; needs presupposition guard hook. |
| `C02` | AuthorityScorer | `search_authority` | `active_core` | **`KEEP`** | 91 | `required_runtime` | Separates domain credibility (OFFICIAL/TRUSTED/COMMUNITY/UNVERIFIED) and down-ranks KR portal UGC subdomains. |
| `C03` | ContextOrchestrator + PromptBuilder | `rag_prompt` | `active_core` | **`KEEP`** | 86 | `required_runtime` | Canonical prompt assembly path; keep while gating PromptBuilder.fallbackUsed against silent citation loss. |
| `C04` | AnswerExecutionTrace (7-state) | `observability` | `active_core` | **`KEEP`** | 90 | `required_release_gate` | Mandatory per-answer non-masking execution trace across /chat SSE and history reload. |
| `C05` | DeviceSurfaceRegistry / DeviceSurfaceAdapter | `device_surface` | `active_core` | **`KEEP`** | 89 | `required_runtime,mrbd_t0_anchor` | Reuses core ChatService across web-chat, MRBD 600x600 (0 URL), Even G2, Dabark, and wearables. |
| `C06` | SimHash64 + DecisionEvidenceReconstructionValidator | `verification` | `high_value_underutilized` | **`STRENGTHEN`** | 90 | `evidence_integrity` | Fast O(1) near-duplicate fingerprinting and draft-to-evidence reconstruction check buried inside cfvm package. |
| `C07` | MpAwareWeightedRrfRanking + DualHypothesisEvidenceScorer | `rag_fusion` | `high_value_underutilized` | **`STRENGTHEN`** | 84 | `-` | High-synergy multi-provider RRF + pro/con counterexample scorer; strengthen and bridge cleanly into com.example.lms. |
| `C08` | StrategyConflictResolver + NightmareBreaker + SafeRedactor | `resilience_security` | `conditional_essential` | **`KEEP`** | 89 | `security_or_fail_soft_essential` | Low-frequency in sunny-day runs, vital under low-recall/contradiction bursts, provider outages, and secret redaction. |
| `C09` | Agent Eye + win32_identity + devin_fleet_rebalancer | `orchestration` | `active_core` | **`KEEP`** | 92 | `fixed_core_adjacent` | Singleflight (host, PID, FILETIME) observation, 13-state classifier, and <1200c context compaction. |
| `C10` | RouterPolicy.shouldPromote (tokensThreshold=280) | `routing` | `interference_causing` | **`MODIFY`** | 43 | `required_runtime_bean` | Violates R-TOKEN-CAP-PROMO: promotes almost all requests on maxTokens>=280 while ignoring QueryComplexityGate. |
| `C11` | HybridRetriever @Qualifier('noopCrossEncoderReranker') | `rag_rerank` | `interference_causing` | **`MODIFY`** | 51 | `required_runtime_bean` | Frozen bean-collision hotfix neutralizes configured reranker backend amidst 8 overlapping ranker dependencies. |
| `C12` | central_exec_coordinator unbound pid=null claim path | `orchestration` | `interference_causing` | **`MODIFY`** | 73 | `fixed_core_locked` | Pre-dispatch claims without backfilled (pid, pidStart, runId) risk TTL reap while worker is still running. |
| `C13` | 4-Namespace Duplicate Search/Retriever Adapters | `search_rag` | `duplicate_capability` | **`CONSOLIDATE`** | 41 | `check_spring_scan_before_archive` | Duplicate HybridRetriever (2), BraveSearch (6), NaverSearch (4) spread across 4 Java root packages. |
| `C14` | Duplicate ExtremeZ (6) & Overdrive (7) Mode Handlers | `experimental_modes` | `experimental_residue` | **`ISOLATE`** | 31 | `cross_subsystem_guard` | Experimental burst/anger-narrowing copies in com.abandonware.ai.modes shadowed by StrategyConflictResolver. |
| `C15` | Jev Body-Gen / Uncalibrated Confidence Aliases | `experimental_assist` | `experimental_residue` | **`ISOLATE`** | 35 | `cancelled_design_fence` | 6 R-CONFIDENCE-NAME findings; keep Jev strictly isolated to bounded post-search rerank mock/offline only. |
| `C16` | Inactive app/ reference tree & 990 stale QUEUED markers | `repo_hygiene` | `experimental_residue` | **`ISOLATE`** | 24 | `verify_zero_build_refs_before_delete` | Historical residue increasing search noise and disk/index scan overhead; candidate for non-destructive quarantine. |
| `C17` | Live /chat Multi-Turn Browser Latency & Citation Cohort | `runtime_e2e` | `unverified_live` | **`DEFER`** | 80 | `unmeasured_live_cohort` | Live 18180 responds HTTP 200, but /actuator/health is 404 and active-writer claims fence live promotion. |
