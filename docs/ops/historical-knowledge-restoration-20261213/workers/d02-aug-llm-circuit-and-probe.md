# d02 — 2026-08 LLM fallback/circuit, GPU benchmark, source probe, debug intent classifier

Base HEAD: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` on `codex/owned-runtime-browser-restart`; the corpus snapshot records the same HEAD/branch and 42 commits for `2026-08` (`var/hist-know-restore-20261213/corpus_snapshot.json:4-15`). This pass was read-only for product/scripts: no Gradle, no provider calls, no secrets, no git writes.

## 1. August commit population and merge verdict

Verified command evidence: `git log --all --since=2026-08-01 --until=2026-08-31T23:59:59 --format=%H%x09%ad%x09%s --date=short --no-merges` exited 0 with 42 unique commits. A per-commit `git merge-base --is-ancestor <sha> HEAD` loop exited 0 overall and classified **2 commits as HEAD ancestors** and **40 as not ancestors**.

The only exact August commits already in HEAD ancestry are the two owned-runtime-browser-restart documents:

- `7075e425866643e323fbec280615e2f271da159d` — `docs: design owned runtime browser restart`
- `0796a3c5b29bbb08c3314bd40649d856d4a7bce6` — `docs: plan owned runtime browser restart`

The other 40 are exactly the August commits carried by the four target side branches. They are **not HEAD ancestors**:

- `codex/desktop-local-model-benchmark-v2`: 1 commit, tip `46215ac9e9f3280d360b7677d5e24e7cf1bfa1b7`.
- `codex/local-llm-fallback`: 15 commits, tip `7d3978c22e2a7282cd981fc1caf754b0305b675b`.
- `codex/source-edit-probe-v2`: 23 commits, tip `4353e54a694b70f1c3f29b6521a1f33530fe4e4c`.
- `codex/chat-evidence-intent-classifier`: 1 August commit, `1fb1207df9269b573aee655dbeb9e74ca7965950`; the branch tip also carries 12 older July commits, so whole-branch file diffs are noisy.

The corpus independently agrees on the side-branch tip/count shape: chat classifier `uniqueCommitsNotInHead=13`, benchmark `1`, fallback `15`, and source probe `23` (`var/hist-know-restore-20261213/corpus_snapshot.json:2595-2604`, `:2639-2647`, `:2689-2700`, `:2759-2768`). The detailed ancestor test above is the stronger evidence because it separates the one August classifier commit from the branch's July baggage.

## 2. File-level landing matrix

Blob comparison used `git rev-parse --verify <ref>:<path>` for every file changed by each small branch diff; command exit 0. “Same blob” means exact file content is in HEAD even though the commit itself is not. It does **not** prove a normal merge.

| Branch | Branch-diff file states in HEAD | Verdict |
|---|---|---|
| `codex/desktop-local-model-benchmark-v2` | 3 same blob, 5 different blob, 1 absent of 9 | **Partially landed by snapshot/evolution** |
| `codex/local-llm-fallback` | 0 same blob, 16 different blob, 13 absent of 29 | **Implementation unmerged; important concepts reappeared evolved** |
| `codex/source-edit-probe-v2` | 0 same blob, 6 different blob, 6 absent of 12 | **Locator/probe implementation unmerged; hook/preflight shell evolved differently** |
| `1fb1207d` classifier file pair | 0 same blob, 2 different blob, 0 absent of 2 | **Refinement unmerged or later simplified/replaced** |

## 3. GPU benchmark branch — what landed and lessons

### Landing evidence

`46215ac9e9f3280d360b7677d5e24e7cf1bfa1b7` (`2026-08-01`, `feat: pin local GPUs and benchmark desktop models`) changed 9 files / 3,303 insertions; `git show --stat` exited 0. The commit is not a HEAD ancestor, but these three files are byte-identical in HEAD:

- `scripts/config/desktop-ollama-model-benchmark.json` — branch/HEAD blob `104918359dbc`; first HEAD addition `9f12a891558c39489110cddc807ce21709b95c76` (`2026-09-27`, snapshot scripts part 3/10).
- `scripts/config/desktop-ollama-model-benchmark-oracle.json` — branch/HEAD blob `ee4b60f0a56c`; same HEAD addition `9f12a891558c`.
- `scripts/desktop_ollama_model_benchmark.ps1` — branch/HEAD blob `4d5c8ddede66`; first HEAD addition `6b06d0ffec94c242f16884ec3e31c8f4ba8eb82b` (`2026-09-27`, snapshot scripts part 4/10).

The remaining files show evolution rather than exact transplantation:

- `scripts/modules/DesktopOllamaModelTools.psm1` differs only modestly from the branch blob (`11 insertions, 4 deletions` by blob diff); HEAD addition `84d5434880e80f7955c0daee66a031f86377ab4f` (`2026-09-27`).
- `scripts/tests/DesktopOllamaModelBenchmark.Tests.ps1` differs by 13 added lines; HEAD addition `63f52680219ad8814bf2e001bd563d40e8ce1711` (`2026-09-27`).
- `main/resources/application-desktop-gpu-node.yml` differs by 6 insertions/5 deletions; the relevant HEAD snapshot touch is `2b471fd2` (`2026-09-27`), not the original file birth.
- `main/java/com/example/lms/config/LocalLlmProcessManager.java` is massively evolved (`2,041 insertions, 105 deletions` versus the branch blob), so the branch cannot be treated as current implementation truth.
- `src/test/java/com/example/lms/config/LocalLlmDesktopGpuProfileTest.java` was added to HEAD in `604c5ac9a23985d35bdeb1cb737d65158b29ca70` and later removed in `0a683d6d0dad2a4cd81e29531e0794ee33f11a89` (`2026-12-01`, dead legacy code batch 68/153).

### GPU benchmark lessons worth preserving

1. **Keep the request corpus and scorer oracle physically separate.** The runner validates both files before any live call (`scripts/desktop_ollama_model_benchmark.ps1:24-30`), and the contract rejects `expected`, `oracle`, or `correctAnswer` keys in outbound request material (`scripts/modules/DesktopOllamaModelTools.psm1:123-137`, `:177-209`). The tests explicitly verify separation and oracle-only mutation isolation (`scripts/tests/DesktopOllamaModelBenchmark.Tests.ps1:10-15`, `:100-108`).
2. **Strict typing beats coercive JSON validation.** The evolved HEAD module rejects string-coerced `schemaVersion`, undeclared root properties, and undeclared case properties (`scripts/modules/DesktopOllamaModelTools.psm1:135-176`; tests at `scripts/tests/DesktopOllamaModelBenchmark.Tests.ps1:64-78`). This is a direct hardening lesson: schema equality is not enough if PowerShell/JSON coercion silently accepts drift.
3. **Benchmark determinism is contractual, not documentary.** The corpus fixes `temperature=0`, `seed=42`, `num_ctx=8192`, `num_predict=192`, `stream=false`, `think=false`, and `keep_alive=5m` (`scripts/config/desktop-ollama-model-benchmark.json:3-12`). The module hashes canonical options/ontology/case contracts before accepting them (`scripts/modules/DesktopOllamaModelTools.psm1:151-176`).
4. **Promotion is gated; the benchmark recommends, it does not mutate defaults.** Hard gates include digest stability, lane evidence, lineage, one cold plus 21 warm samples, 21/21 schema-valid warm responses, zero truncation, GPU-resident ratio ≥0.99, minimum free VRAM, no endpoint restart, and zero timeouts (`scripts/modules/DesktopOllamaModelTools.psm1:460-488`). A candidate is only `recommend-candidate` with `promotion-approval-required`; otherwise the baseline stays (`:543-590`).
5. **GPU identity must be process-attributed.** The implementation reads exactly two RTX 3060/3090 cards through `nvidia-smi`, maps loopback endpoint listener process trees, cross-checks compute rows, and proves both correct lane use and release after unload (`scripts/modules/DesktopOllamaModelTools.psm1:979-1075`). The model matrix pins fast lanes to `RTX 3060`/port 11435 and main lanes to `RTX 3090`/port 11434 with digest-pinned models (`:1331-1339`).
6. **Operational evidence is isolated and atomic.** The script rejects output paths aliasing corpus/oracle, takes a benchmark lease, validates the report privacy envelope, and writes JSON atomically (`scripts/desktop_ollama_model_benchmark.ps1:17-35`; lease at `scripts/modules/DesktopOllamaModelTools.psm1:1090`; privacy at `:1446`).
7. **Current runtime config moved toward opt-out local GPU readiness.** `application-desktop-gpu-node.yml` now routes primary chat to 11434, fast/embedding to 11435 (`main/resources/application-desktop-gpu-node.yml:37-39`), defaults `autostart` and warmup to true, and enables CUDA auto-discovery (`:60-64`). Current process-manager evidence distinguishes `gpuAllocationObserved`, `gpuRoleVerified`, `exclusivePlacementVerified`, and `gpu_allocation_evidence_needed` (`main/java/com/example/lms/config/LocalLlmProcessManager.java:1050-1071`).

## 4. Local-LLM fallback and circuit-breaker branch — what landed and lessons

### Landing evidence

The 15 commits are all non-ancestors. No branch file is byte-identical in HEAD. Sixteen files exist with different blobs and thirteen are absent, including `main/java/com/example/lms/llm/gateway/FallbackProvider.java` (branch blob `54c494c82185`), `main/java/com/example/lms/llm/gateway/LlmFallbackCircuitRegistry.java` (branch blob `75138090a257`), their tests, the failover autoconfiguration, and both branch design docs.

However, HEAD now contains a more advanced fallback/circuit surface:

- `HEAD:main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java` has bounded primary time slices (`PRIMARY_SLICE_NUMERATOR` at lines 29/202), capped multi-route fallback (`maxFallbackCalls` at lines 46/102/106), provider-order and same-route 429 handling (`:249-321`, `:684-732`), and terminal/no-eligible-fallback tracing (`:386-391`).
- `HEAD:main/java/com/example/lms/llm/gateway/LlmGatewayFailureClassifier.java` retains typed-first classification with bounded cause traversal (`MAX_CAUSE_DEPTH` at line 27; classifier at `:187-217`), cancellation as neutral (`:268-277`), and explicit status mapping for 401/403/404/429/408/504/5xx (`:302-323`).
- `HEAD:main/java/com/example/lms/llm/ModelRuntimeHealthTracker.java` implements endpoint quarantine with a single half-open permit (`:1702-1789`), generation-checked completion (`:1820-1827`), timeout/failure reopening (`:1827-1833`), and multi-success stabilization before close (`:1834-1847`).

This is functional convergence, not proof of direct transplantation. The first `-S'halfOpenProbeInFlight'` hit in HEAD history is bulk snapshot `6f411302e4ceb37b8dc81b9f11de0d14d92b5ac7` (`2026-09-27`), but the exact branch classes are absent and the current implementation is materially different.

### Circuit-breaker lessons worth preserving

1. **Half-open needs ownership, not a boolean.** The branch circuit used an owner id plus generation, allowing exactly one probe and invalidating stale completions (`codex/local-llm-fallback:main/java/com/example/lms/llm/gateway/LlmFallbackCircuitRegistry.java:117-190`; blob `75138090a257`). Its tests pin the single-probe invariant at `LlmFallbackCircuitRegistryTest.java:19-45`.
2. **Cancellation is neutral and must release only its own probe.** Branch logic releases a cancelled half-open owner without closing or counting it as provider evidence (`LlmFallbackCircuitRegistry.java:134-160`; tests `:59-83`). HEAD preserves the same rule in endpoint form: “Cancellation releases only its own permit and is never a GPU failure” (`HEAD:main/java/com/example/lms/llm/ModelRuntimeHealthTracker.java:1671-1680`).
3. **A terminal half-open failure must not strand the route forever.** Branch tests `terminalHalfOpenFailureDoesNotLeaveRouteClaimedForLaterRequests` and `staleClosedRequestCannotReleaseLiveHalfOpenClaim` cover this exact failure shape (`codex/local-llm-fallback:src/test/java/com/example/lms/llm/gateway/FallbackProviderTest.java:141-237`). HEAD handles it with generation checks and probe deadlines (`HEAD:main/java/com/example/lms/llm/ModelRuntimeHealthTracker.java:1745-1772`, `:1820-1833`).
4. **Do not let telemetry mutate routing.** The branch wrapped breadcrumb and health observer calls so telemetry failures could not alter provider routing (`codex/local-llm-fallback:main/java/com/example/lms/llm/gateway/FallbackProvider.java:96-146`). Preserve this boundary in any restoration.
5. **Only operational/replayable failures advance.** Branch tests pin cancellation, authentication, missing model, and unknown failure as non-advancing, while blank/null/malformed responses are operational failures that may advance (`FallbackProviderTest.java:242-329`). This avoids both credential-remediation loops and silent acceptance of empty answers.
6. **Synthetic expected-failure UX is not physical provider health.** The branch abandons, rather than success-records, `ExpectedFailureChatModel` responses (`FallbackProvider.java:56-76`; test at `FallbackProviderTest.java:331-360`). This is an important anti-self-healing illusion.
7. **Circuit-open skips are not physical attempts.** The branch's route observer documented physical attempts only; circuit-open skips were breadcrumb-only (`FallbackProvider.java:48-54`, `:174-190`). HEAD's endpoint quarantine similarly separates probe admission from completion evidence.
8. **Typed causes outrank prose in wrappers.** The branch introduced bounded cause traversal and prioritized nested HTTP statuses before message scraping (`codex/local-llm-fallback:main/java/com/example/lms/llm/gateway/LlmGatewayFailureClassifier.java:33-119`). HEAD still uses typed-first bounded traversal, but the exact strict explicit-cancellation message tightening did not survive unchanged; current message classification is broader (`HEAD:main/java/com/example/lms/llm/gateway/LlmGatewayFailureClassifier.java:187-217`, `:268-323`, `:349-358`). Treat cancellation false-positive risk as an open regression-review item rather than a solved fact.

## 5. Source-edit probe branch — what landed and lessons

The 23 commits are all non-ancestors. Core probe files are absent in HEAD: `scripts/source_edit_probe.py` (branch blob `27d4081490e3`), `scripts/java_reference_classifier.py` (`b658985926e0`), and `scripts/test_source_edit_probe.py` (`771dc7decf25`). The design/plan documents are also absent. A HEAD `git grep` for `source_edit_probe`, `java_reference_classifier`, `five-stage`, `source owner probe`, and `unrequested legacy audit` outside `data/`/`var/` exited 1 with no matches.

What did land is a different, evolved preflight shell:

- `.agents/skills/demo1-source-edit-three-way-preflight/SKILL.md` exists in HEAD but differs from the branch. The branch required running `python -B scripts/source_edit_probe.py ... --json` exactly once and required `locatorStatus=proven` plus exact `legacyCandidateSet` handling (`codex/source-edit-probe-v2:.agents/skills/demo1-source-edit-three-way-preflight/SKILL.md:18-23`, `:46-51`). HEAD removed that probe requirement and instead added fast-path exemptions for read-only, docs/scripts, quick tasks, and isolated harnesses (`HEAD:.agents/skills/demo1-source-edit-three-way-preflight/SKILL.md:12-18`).
- `.codex/hooks/source_edit_triage.py` exists in HEAD but differs substantially. It is a compact classifier using mutation/root/source/read-only regexes and local-environment exclusion (`HEAD:.codex/hooks/source_edit_triage.py:32-44`), not the branch's Java candidate/probe pipeline.
- `scripts/demo1_source_edit_three_way_preflight_contract_tests.ps1` exists in HEAD but no longer contains the branch's `legacy-scope-broadened` / unrequested legacy audit cases.

Lessons to preserve if the probe is ever restored:

1. **The probe was read-only and bounded.** It capped target count/length, hashed source-set evidence, classified active vs inactive roots, rejected reparse-point evidence, and scanned property/environment names without exposing secret-shaped values (`codex/source-edit-probe-v2:scripts/source_edit_probe.py:30-110`, `:210-280`).
2. **Compile inclusion matters.** The branch distinguished `main/java`, `app/src/main/java_clean`, inactive `app/src/main/java`, legacy modules, and compile-excluded owners instead of treating every same-named class as authoritative (`source_edit_probe.py:34-58`, `:225-250`).
3. **Unrequested audit activity is evidence of scope violation.** Tip commit `4353e54a694b70f1c3f29b6521a1f33530fe4e4c` added cases where broad discovery rejects even when unrequested, an unrequested invocation holds, and unrequested candidate/outcome data holds (`git show 4353e54a...`, exit 0). This is a reusable negative-contract pattern even though the exact contract test text is gone.
4. **Do not resurrect the probe blindly.** HEAD's preflight intentionally has fast-path exemptions and a simpler triage hook. A restoration should first explain why hash-bound Java ownership evidence is needed again, then integrate with the current owner/lease/preimage flow rather than replacing it.

## 6. Chat evidence intent classifier — what landed and lessons

The August commit `1fb1207df9269b573aee655dbeb9e74ca7965950` changed only `main/java/com/example/lms/service/AgentVisibleDebugEvidenceBuilder.java` and its test, adding 562 insertions and removing 36 (`git show --stat`, exit 0). Both files exist in HEAD with different blobs; the branch file blob was `81696759a8d7`, while HEAD is `52b4deec9210`.

The branch refinement is not present as such. HEAD lacks the branch symbols `MAX_QUOTED_CONTEXT_CHARS`, `QUOTED_TEXT_PATTERN`, `NEGATED_LOCAL_DEBUG_ACTION_PATTERN`, `normalizeLocalDebugQuery`, `maskQuotedLocalDebugText`, and `localDebugIntentSignal`; a HEAD object scan found only the simpler status/debug gates plus a different hypothetical-incident guard (`HEAD:main/java/com/example/lms/service/AgentVisibleDebugEvidenceBuilder.java:48`, `:1400-1425`). In contrast, the branch implementation masked quoted text, removed meta-classification and negated debug clauses, normalized Unicode NFC, separated citation-output intent, and recognized explicit status phrases (`codex/chat-evidence-intent-classifier:main/java/com/example/lms/service/AgentVisibleDebugEvidenceBuilder.java:76-126`, `:1096-1240`).

Lesson: the branch's reusable value is **negative control**, not the exact regex tower. Quoted examples, “classify whether …” meta-discussion, contrastive clauses, and negated instructions must not trigger a local debug-status answer merely because they contain words like debug/trace/browser/model/status. Before any adaptation, write counterexample tests first; the branch test concentrated those cases around `codex/chat-evidence-intent-classifier:src/test/java/com/example/lms/service/AgentVisibleDebugEvidenceBuilderTest.java:263-396`. HEAD's simpler implementation plus `asksHypotheticalIncidentAnalysis` is not evidence that those counterexamples are still covered.

## 7. Restoration priority

1. **Immediate reuse:** GPU benchmark corpus/oracle/runner contract, because three key files are exact in HEAD and the remaining harness is present with small, understandable hardening diffs.
2. **Adapt with current code:** circuit/fallback semantics. Reuse the invariants and tests conceptually, but target `ModelRuntimeHealthTracker`, `FallbackAwareChatModel`, and `LlmGatewayFailureClassifier` as they exist in HEAD; do not resurrect `LlmFallbackCircuitRegistry` as a parallel second breaker.
3. **Failure-lesson preserve:** source-edit probe. Keep its compile-inclusion, reparse rejection, bounded evidence, and unrequested-audit negative contracts as design lessons; do not overwrite HEAD's simpler preflight without a fresh need.
4. **Needs verification:** debug intent classifier counterexample coverage. Run or port focused tests before treating HEAD as protected against quoted/negated/meta-classification false positives.

## 8. Verification boundaries

- No Gradle/tests were run; the brief explicitly prohibited Gradle and scoped this as historical analysis.
- All git operations were read-only. No refs, index, or working tree were mutated.
- “Landed” above means either exact HEAD ancestry, exact blob equality, or explicitly labeled semantic convergence. It never means GitHub PR merge state; no network/PR lookup was performed.
