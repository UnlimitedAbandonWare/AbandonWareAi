# Evidence-backed portfolio engineering implementation plan

Goal: let a reviewer inspect how a solo developer chooses, implements and falsifies an improvement, with no invented production or hiring claims.

Architecture: retain the existing RAG request path and managed agent queue. The parent is the sole source integrator; twenty Devin roles supply bounded counterexamples and two SOL roles judge architecture and correctness. UAW.txt supplies design context, not current runtime authority.

Constraints: preserve existing dirty hunks, secrets, authentication and dependency versions. No Git writes or publication. No duplicate services or dispatchers. The 180-minute request is the work ceiling; report actual elapsed time and the stop reason. Preserve every blocked test as blocked.

1. [x] Anchor: read current UAW strategy-selection guidance, active sourceSets, branch, HEAD and current capacity. Check: actual files and dispatcher receipts, not recalled values.
2. [x] Fleet: recover all twenty distinct Devin results, with observed start/model/exit/report and checked citations separately. Check: FLEET_RECEIPTS.json observes 20/20 in each stage; citation qualification is location-only. Parent proposal decisions remain separate.
3. [x] Prompt composition: prepare all candidate references before publication. Check: `python -B scripts/test_prompt_composition_transaction.py`: nine methods, RED three failures then GREEN zero. Selected-source proof only.
4. [x] Method choice: do not charge incumbent switching cost to retained-baseline utility. Check: four new metamorphic/CLI methods, nineteen existing methods and forty-three route assertions pass. Other future costs remain charged.
5. [x] Cross-review: both SOL roles ACCEPT all four current source hashes, within focused proof boundaries. Architecture turn 3 refreshed the two new cases and reused unchanged evidence; quality judge independently reran the new cases. Full portfolio acceptance remains PARTIAL.
6. [x] Explain: four cases, rejected alternatives, observable compatibility changes and limits are in docs/portfolio/2026-11-18-engineering-evidence.md. ARTIFACT_CHECKS.json verifies eleven local links, twenty byte-bound reports and the completed context refresh.
7. [x] Finish: scoped diff and sealed postimage hashes match all four repairs; count-only secret check has zero blockers; rulecheck PASS with three warnings and two informational findings. Four findings are identical preimage lines; the new native warning is a reviewed success-allowlist false positive. All five task claims are released and journal is closed/partial. Supervisor ended on heartbeat replacement WinError 5; parent observed the existing final SOL process exit receipt 0 and no remaining direct worker process. No replacement turn was launched. Saved supervisor RUNNING status is stale, not completion proof.

Baseline limitation: the unmodified full Gradle path failed on 2026-11-18 with missing production classes (847 compiler errors reported). Do not restore thousands of absent files, weaken the build, or replace a running server to hide this. Full-build and live-18180 claims remain separate from the focused checks above.

8. [x] Devin d02 follow-through: prevent local generation admission with an exhausted post-probe slice. Check: `python -B scripts/test_fast_router_dispatch_budget.py`: seven methods, RED three failures then GREEN zero. Complete router class with explicit collaborators; no provider timing claim.
9. [x] Devin d13 follow-through: publish native completion only for explicit success and a known model. Check: `python -B scripts/test_native_completion_publication.py`: eight methods, RED five failures then GREEN zero; SOL quality ACCEPT. Existing controller failure mapping remains observable compatibility behavior; HTTP NOT_RUN.
10. [ ] Required global evidence: full Gradle build, documentation-tier anchors and served 18180 verification. Full compile is blocked by absent canonical classes; doc-tier reports thirteen missing T0 anchors; the running older JVM cannot prove this source. Do not remove these failed/NOT_RUN checks from acceptance.

Alternatives: a cosmetic refactor adds little falsifiable evidence; a new orchestration framework duplicates current infrastructure; a narrow transactional fallback and a corrected expected-value decision improve concrete existing behavior with small reversible patches. AUTO_DECIDED: choose the latter.

Rejected for this slice: demanding external request SHA for every terminal standalone policy decision would change an existing documented API contract. Keep that as a separately specified hardening proposal unless an actual affected consumer is shown.
