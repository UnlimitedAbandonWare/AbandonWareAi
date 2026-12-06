# W2-D17 Codex & Antigravity Reusable Tooling Synergy Audit

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0  
Mode: **read-only audit + integration design only**. Product Java/JS/HTML/CSS sources were not edited. Machine-readable companion: [`findings.json`](../../../../var/codex-chat-poc/wave2/w2-d17-codex-agy-tool-synergy/findings.json).

## 1. 결론 / Executive conclusion

네 도구는 모두 재사용 가치가 높지만 역할이 다르다. `fault_matrix_harness.py`는 **우선순위 1(core correctness)**의 합성 계약 오라클, `common_verifier.py`는 우선순위 1/2를 잇는 독립 검증 판정기, `chat_trace_ndjson_analyzer.py`는 우선순위 2 운영 분석기, `AgentBreadcrumbMemory.java`는 내부 진단 메모리다. 이 중 어느 것도 제품 `/chat` 런타임 도구로 그대로 등록하면 안 되며, D07의 스크립트 카탈로그도 `chatRegistration:false`로 유지한다(`var/codex-chat-poc/d07-agent-tool-multiagent-hooks/tool_agent_hooks.json:88-93`).

**English.** The highest-leverage path is not another tool. Reuse the existing fault matrix as a synthetic contract oracle, wrap already-focused verification commands in exact-scope `common_verifier` specs, bind only complete verified receipts to the existing central `verifyQueue`/`trace_reuse_index`, normalize Codex/Antigravity protocol evidence before using the NDJSON analyzer, and keep breadcrumbs as internal metadata memory rather than SSE publication.

## 2. Directive priority-tier reading

Wave 2의 기계 판독 가능한 tiering은 `w2-d01..w2-d12`가 `priority:1`, `w2-d13..w2-d20`이 `priority:2`다 (`data/agent-handoff/devin-fleet/waves/agy-codex-chat-w2-20261206.plan.json:7-8`, `:199-200`, `:263-275`). 이 작업(`w2-d17`)은 priority 2지만, 평가 대상 도구들은 priority 1의 동시성·실패 분류·검증 정직성을 지원한다.

| Tier | Meaning in this audit | Representative evidence |
| --- | --- | --- |
| Priority 1 | core execution correctness: recovery, cursor/cancel fences, 5-way terminal taxonomy, bounded retention, concurrency/deadline fences, RAG/GraphRAG lineage | `docs/ops/codex-chat-engine-20261206/WAVE2_FINAL_REPORT.md:30-40`, `:68-74` |
| Priority 2 | integration/operations leverage: steering, reload recovery, isolation, reusable tooling, mutation provenance, promotion and performance | `data/agent-handoff/devin-fleet/waves/agy-codex-chat-w2-20261206.plan.json:199-318` |

## 3. Verification performed in this audit

| Command | Exit | Evidence |
| --- | ---: | --- |
| `python -B scripts/test_chat_trace_ndjson_analyzer.py` | 0 | `var/codex-chat-poc/wave2/w2-d17-codex-agy-tool-synergy/chat_trace.test.log` — 9 tests, OK |
| `python -B scripts/test_fault_matrix_harness.py` | 0 | `var/codex-chat-poc/wave2/w2-d17-codex-agy-tool-synergy/fault_matrix.test.log` — 11/11 cases behaved; fixture validate/run 28/28 PASS |
| `python -B scripts/test_common_verifier.py` | 0 | `var/codex-chat-poc/wave2/w2-d17-codex-agy-tool-synergy/common_verifier.test.log` — 23/23 cases behaved |
| `python -B scripts/common_verifier.py verify --argv "python -B scripts/test_fault_matrix_harness.py"` | 0 | `var/codex-chat-poc/wave2/w2-d17-codex-agy-tool-synergy/common_verifier_unpinned.probe.log` — reproduced the unpinned-digest boundary |

## 4. Tool-by-tool audit

### 4.1 `scripts/chat_trace_ndjson_analyzer.py`

**Strengths.** This is a safe offline analyzer: read-only, no network, no secret-file reads, token redaction, user-content omission, and oversize-string truncation are explicit (`scripts/chat_trace_ndjson_analyzer.py:10-13`, `:46-55`, `:108-129`). It normalizes rows into phases (`build/apply/launch/verify/test`) and emits p50/p95/mean/min/max plus failure counts (`:192-225`, `:274-289`). It produces schemaed machine output with failure classes, bottleneck ranking, and automation hints (`:31-44`, `:388-465`).

**Limits.** It is not a Codex CLI or Antigravity bridge. Its input abstraction is generic NDJSON keys such as `phase`, `durationMs`, `status`, `traceId`, and `buildId` (`scripts/chat_trace_ndjson_analyzer.py:35-44`), while D02 requires owner-scoped preservation of Codex `thread/turn/item` and Antigravity positional `step_index` semantics (`docs/ops/codex-chat-engine-20261206/workers/d02-codex-cli-agy-event-bridge.md:15-20`, `:95-103`). The correct integration is therefore: normalize first, aggregate second.

**Concrete friction.** `awx_auto_trigger_engine.py` currently suggests `python -B scripts/chat_trace_ndjson_analyzer.py --help` for a RAG/GraphRAG trace symptom (`scripts/awx_auto_trigger_engine.py:490-493`). `--help` cannot produce analysis evidence. A future scoped patch should either pass a concrete `--input <redacted.ndjson> --format json` or omit the command when no input artifact is known.

**Reuse verdict.** Do not write another log miner. D14 already treats this analyzer as one bounded inspection inside a planner-only linker (`docs/ops/synergy-amp-20261206/workers/d14-rag-graphrag-trace-linker.md:19-24`).

### 4.2 `scripts/fault_matrix_harness.py`

**Strengths.** The harness is a deterministic offline model of the resilient subagent boundary: bounded workers/queues, typed rejection, no caller-runs, deadline inheritance, cancel distinct from failure, late-result rejection, catalog last-good reads, Jev stale-generation rejection, router consistency, consent revocation, and one final store (`scripts/fault_matrix_harness.py:37-66`, `:199-249`, `:301-349`). The fixture includes concrete priority-1 scenarios such as queue saturation (`data/fixtures/fault_matrix_28.json:7-9`), cancel-vs-failure separation (`:451-453`), stale-generation 401 (`:755-757`), router consistency (`:782-784`), and duplicate final prevention (`:880-882`).

The self-check is meaningful because it proves both the 28/28 contract and that buggy postures are detectable (`scripts/test_fault_matrix_harness.py:41-49`, `:50-105`; this run: `fault_matrix.test.log`).

**Limits.** It is explicitly a Python mock with no JVM, network, or paid calls (`scripts/fault_matrix_harness.py:2-10`). Therefore `28/28 PASS` is a synthetic preflight oracle, not proof that `MultiAgentRunService`, Nova, `ChatRunRegistry`, or the browser honors the same boundaries. Wave-2 concurrency audit makes the live Java boundary a separate concern (`docs/ops/codex-chat-engine-20261206/wave2/w2-d08-concurrency-deadline-fences.md:10-14`).

**Brittleness.** Validation requires exactly 28 scenarios (`scripts/fault_matrix_harness.py:376-400`). Adding terminal-taxonomy or cluster scenarios will fail validation unless the fixture contract is versioned deliberately.

**Reuse verdict.** Map future Java-focused tests to the existing scenario IDs and extend this one matrix only through an explicit versioned fixture change. Do not create a second scheduler mock.

### 4.3 `scripts/common_verifier.py`

**Strengths.** This is the strongest reuse candidate. It independently executes declared commands and blocks five fake-success shapes: nonzero exit/launch failure, zero executed tests, all-skipped tests, test weakening, and digest invalidation (`scripts/common_verifier.py:2-18`, `:225-303`). `adjudicate` re-judges a recorded receipt without re-running commands (`:389-419`); the test suite proves that source drift or deletion invalidates saved green receipts (`scripts/test_common_verifier.py:221-254`).

**High-priority boundary.** Digest protection is caller-scoped. The pinned set is the union of declared `testFiles`, `sourceFiles`, and digest map keys (`scripts/common_verifier.py:270-281`). If the caller declares no files, that union is empty and no digest mismatch can exist. This audit reproduced the boundary: `testFiles=[]`, `sourceFiles=[]`, empty pre/post maps, yet `VERIFIED_PENDING_APPROVAL` because the wrapped command printed and passed 11 tests (`common_verifier_unpinned.probe.log:1-2`). This is not a reason to discard the verifier; it is a required integration contract: every spec must carry exact owned write scope and test files.

**Machine-ingestion friction.** `verify` prints JSON then a human summary line (`scripts/common_verifier.py:382-386`). Whole-stdout strict JSON parsing therefore fails; a prior SOL review recorded the two-line `Extra data` issue (`docs/ops/port-engine-redesign-20261205/v2/sol05-verdict-v2-round1.md:213-219`). The fault harness has the same JSON-plus-summary shape (`scripts/fault_matrix_harness.py:425-432`).

**Reuse verdict.** Use it as the single adjudicator around existing focused commands. Do not build another verifier. A future small patch should add `--json-out` or a quiet machine mode inside these tools, or consumers must parse only the first line.

### 4.4 `AgentBreadcrumbMemory.java`

**Strengths.** The class intentionally stores compact breadcrumbs rather than raw inputs/prompts/queries/payloads (`main/java/com/abandonware/ai/agent/trace/AgentBreadcrumbMemory.java:14-20`). Tool breadcrumbs carry safe labels, consent/scope booleans, durations, input/output key counts, failure class, and error type (`:52-79`). Raw tiles are hash-only pattern IDs with `rawPayloadStored=false` (`:151-172`). It is already wired into live tool invocation and orchestrator judgment paths (`main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:107-110`, `:218-221`; `main/java/com/abandonware/ai/agent/orchestrator/Orchestrator.java:87-106`).

**Correct boundary.** It is internal diagnostic memory, not a non-blocking SSE publisher. D07 already reached that conclusion (`docs/ops/codex-chat-engine-20261206/workers/d07-agent-tool-multiagent-hooks.md:13`) and its publication design keeps breadcrumb append/failure-pattern operations on the internal diagnostic path (`:27-29`).

**Classification gaps.** `stepFor` maps exact `OK` to `ok`, denied/rejected states to `denied`, and everything else to `error` (`main/java/com/abandonware/ai/agent/trace/AgentBreadcrumbMemory.java:287-296`). Consequently `SKIPPED` and `FAIL_SOFT` can become timeline `error` even though the invoker treats them as distinct execution states (`main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:175-187`, `:227-237`). Consumers must use the separate status/failureClass fields, or a future scoped patch should add explicit skipped/fail-soft steps.

**Consent evidence boundary.** `hasConsent` is computed as `adminAuthorized || scopesSatisfied` (`AgentBreadcrumbMemory.java:56-58`). The invoker separately tracks `userConsentGranted` and `authorizationSource` (`AgentToolInvoker.java:117-123`, `:181-187`), so this field must not be used as exact proof of user consent in cross-agent adjudication.

**Coverage note.** No direct `src/test` reference to `AgentBreadcrumbMemory` or its memory keys was found (`grep AgentBreadcrumbMemory|agent.breadcrumb|agent_tool_breadcrumb|agent_judgment_breadcrumb in src/test -> no matches`). Coverage is indirect through invoker/orchestrator behavior.

## 5. High-leverage integration plan without redundant tools

| ID | Tier | Integration | Why it is high leverage / non-redundant |
| --- | ---: | --- | --- |
| I1 | 1 | Wrap `awx_auto_trigger_engine` focused verification commands in exact-scope `common_verifier` specs. | The trigger already maps changed paths to narrow commands (`scripts/awx_auto_trigger_engine.py:262-289`); `common_verifier` supplies independent execution and anti-fake-pass rules (`scripts/common_verifier.py:225-303`). No new verifier. |
| I2 | 2 | Promote only complete verified receipts into the existing central `verifyQueue` and `trace_reuse_index`. | The index is already SHA-256-fenced and cross-session (`scripts/orch/trace_reuse_index.py:1-7`, `:272-322`); Devin PASS recording already calls it (`scripts/devin_fleet_progress.py:1033-1041`); Antigravity already absorbs exact verified tickets (`scripts/agy_continuous_engine.py:1015-1109`). No second cache. |
| I3 | 1 | Use `fault_matrix_harness` as the synthetic contract oracle for roster/queue/deadline/cancel patches. | Existing scenarios already cover the P6 boundaries; Java tests remain mandatory for live proof. No parallel mock. |
| I4 | 2 | Normalize Codex/Antigravity protocol evidence first, then feed redacted NDJSON rows to `chat_trace_ndjson_analyzer`. | D02 owns protocol semantics (`workers/d02-codex-cli-agy-event-bridge.md:95-103`); the analyzer owns aggregation. No duplicate parser. |
| I5 | 2 | Export only count/hash metadata from breadcrumbs/failure-pattern memory into coordination artifacts. | `FailurePatternMemoryService` already bounds recall and tail memory (`main/java/ai/abandonware/nova/orch/failpattern/FailurePatternMemoryService.java:91-136`, `:296-309`). No new event bus and no raw payloads. |
| I6 | 2 | Add `--json-out` or quiet machine mode inside `common_verifier`/`fault_matrix_harness` later. | Both currently emit JSON plus a summary line. This is a small contract enhancement, not another wrapper. |

## 6. Explicit non-goals / redundancy guards

1. **Do not register the Python scripts as product chat tools.** D07 marks them `chatRegistration:false` (`tool_agent_hooks.json:88-93`) and keeps Java manifest/registry as runtime authority (`workers/d07-agent-tool-multiagent-hooks.md:43-45`).
2. **Do not infer live Java correctness from mock PASS.** The harness is a deterministic Python model (`scripts/fault_matrix_harness.py:2-10`); live proof requires focused Java/runtime evidence.
3. **Do not flatten protocol ownership.** Preserve the D02 distinctions PLANNED/STARTED, RUNNING/WAITING, explanation/receipt, and mutation/validation (`workers/d02-codex-cli-agy-event-bridge.md:50-93`).
4. **Do not use breadcrumbs as public SSE.** Use the existing `ExecutionEventSignal`/publication path for user-visible events and breadcrumbs for internal memory (`workers/d07-agent-tool-multiagent-hooks.md:27-31`).
5. **Do not treat empty digest maps as strong verification.** Exact scoped `sourceFiles`/`testFiles` are mandatory before a receipt can feed reuse (`common_verifier_unpinned.probe.log:1-2`).

## 7. Recommended next scoped work (not implemented here)

1. **P1 — receipt scope guard:** in the verifier spec generation path, refuse edit-task verification when owned write scopes are absent from `sourceFiles`/`testFiles` pins; alternatively add an explicit `requiresPinnedScope` spec field in a future scoped patch.
2. **P1 — fault-matrix linkage:** when touching roster/cancel/deadline code, cite the closest existing `fault_matrix_28` scenario IDs in the test plan and run both the mock harness and focused Java tests.
3. **P2 — trigger correction:** replace the bare analyzer `--help` suggestion with a concrete redacted-input command only when the artifact exists.
4. **P2 — machine output:** add `--json-out` or first-line JSON consumption tests for `common_verifier` and `fault_matrix_harness`.
5. **P2 — breadcrumb taxonomy:** classify `SKIPPED` and `FAIL_SOFT` distinctly in breadcrumb steps, while preserving public SSE ownership in the existing execution-event path.

## 8. Final verdict

**DONE as an audit/design artifact.** The reusable-tooling synergy is real but conditional: the existing tools are sufficient if integration preserves exact scope, owner-scoped protocol semantics, synthetic-vs-live evidence separation, and internal-vs-public memory boundaries. The blocking integration defect found in this run is not missing tooling; it is the possibility of feeding an unscoped `common_verifier` PASS into reuse as if it were a digest-bound verified receipt.
