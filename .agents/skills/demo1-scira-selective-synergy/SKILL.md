---
name: demo1-scira-selective-synergy
description: 'Selects and evaluates independently designed Scira-inspired mechanisms for AbandonWareAi using existing skill owners and managed SOL/Devin coordination; use for explicit Scira comparison, selective adoption, or candidate synergy experiments, not routine chat, generic coding, or unrelated projects.'
---

# Demo-1 Scira Selective Synergy

Thin, read-only-first selector and synergy evaluator for adopting **principles only** from pinned Scira (`zaidmukaddam/scira` @ `e1692f5bdec7ec3f6482a24e0c6cf9b483d810f9`, `AGPL-3.0`) into AbandonWareAi (`MIT`, `LICENSE` SHA12 `6769D4027E4E`).
Never copy, translate, or port Scira source code, prompts, UI, tests, SDKs, DBs, or MCP subscriptions. Never create a new MCP server, daemon, scheduler, queue, DB, or large Python runner.

## 1. Activation & Non-Activation Contract

Activate **only** when the user directly asks to compare, selectively adopt, combine, or validate Scira-inspired mechanisms for **AbandonWareAi / demo-1** (including explicit `$demo1-scira-selective-synergy` or `/demo1-scira-selective-synergy` calls).

Do **not** activate (or return zero action / `NOT_RUN`) for:
- Routine chat or factual questions (e.g., `"HTTP 503 뜻?"`).
- Unrelated projects, external repos, or generic coding without Scira selection.
- Quoted logs, markdown blockquotes, past reports, or README mentions where `scira` only appears inside quotes/data.
- Explicit Stop/halt phrases (`잠깐`, `멈춰`, `중단`, `stop`, `wait`, `hold on`) — Stop overrides invocation.
- Status-only checks on existing tracks (`SCIRA-TRACE`, `SCIRA-CODEX-02`, `SCIRA-DOT-01-03`, `scira-ui`) or Skydive `[SD접수]`/`[SD개발]` tags — route those to their existing owner without competing dispatch.

Follow-up read-only constraints (e.g., `TEST-314 수정 금지, 원인만`) are binding: keep `readOnly: true`, `writeAllowed: false`, zero edits, zero builds, zero deployments.

## 2. First Action — Continuity & Fingerprint Gate

Before designing or dispatching anything:
1. Check active leases (`python -B scripts/agent_scope_lease.py who`) and task journals (`scripts/work_journal.py`).
2. Check existing Orchestra signals, handoff docs, and active Scira tracks (`SCIRA-TRACE`, `SCIRA-CODEX-02`, `SCIRA-DOT-01-03`, `scira-ui`, `95ecd3f69b7d`). Recover verified owners; never re-dispatch or overwrite foreign work. Mark unverifiable status `UNKNOWN`.
3. Verify pinned Scira metadata and local file SHA-256 digests (`python -B scripts/scira_ref_fingerprint.py ...` — metadata/hashes only, never copies remote source).
4. Reconfirm active skill copy per surface (`python -B scripts/antigravity_skill_doctor.py --scope all --json --redact-home`) — workspace wins App/IDE; CLI-only roots can win CLI (`A10`).
5. Preserve model policy bounds (`scripts/agy_native_policy.py`, `configs/agy-model-policy.json`): Neon/Carbon `128 KiB` direct active dev; Hydrogen `32 KiB` summary-only orchestrator; never mutate the user's selected model.

## 3. Minimal Owner Composition (1 Primary + <=1 Guard per Phase)

Delegate to existing owners in sequence — do not reimplement their logic or stack overlapping stacks:

| Phase / Boundary | Existing Owner | Role |
|---|---|---|
| Surface & Java/RAG seam routing | `demo1-core-request-router` | Classify surface/owner; keep 1 primary per phase |
| Citation & first-failure trace | `rag-evidence-tracer` | Trace zero-attempt vs empty vs filtered vs timeout |
| Campaign / SOL / Devin dispatch | `demo1-agy-fleet-commander`, `demo1-swe21-sol-orchestrator`, `demo1-devin-offload-orchestrator` | Managed Free `swe-2-1-max` (<=20) + SOL 6.2 (<=5); reuse run IDs |
| Lease & edit preflight | `agent-scope-lease`, `demo1-source-edit-three-way-preflight` | Claim/verify before any authorized edit; CAS rollback |
| Session failure telemetry | `session-evidence-analysis` | Redacted aggregate counts only (never raw prompts) |
| Manual cross-client handoff | `demo1-orchestra-synergy` | `STAGED_AWAITING_ACK`; zero auto-submit |
| Multi-perspective check (explicit) | `demo1-vibe-selfask-judge-auto` | Positive/negative/neutral check only when requested |

Never launch 25 agents on a single narrow question. Scale strictly to unresolved, file-disjoint independent slots within live host admission and verified Free `swe-2-1-max` policy (`swe21_policy.py check --model swe-2-1-max`, `paidFallbackBlocked: true`).

## 4. Independent-First Selective Synergy Gate

Evaluate every Scira-inspired principle independently before merging:
- **P0 Tool Selection**: direct answers use 0 tools; load eligible tools lazily and converge in 1 round when grounded evidence is needed.
- **P1 Partial Success vs Stop/Budget**: preserve verified same-query/same-revision successes; separate parent cancel, timeout/budget exhaustion, confirmed empty, and unknown.
- **P2 Core + On-Demand Depth**: return concise conclusion, verified anchors, counterexamples, and open gaps first; expand depth only when requested.

Classify each candidate as `KEEP_EXISTING | TEST_INDEPENDENT | TEST_COMBINED | REJECT | HOLD`.
- Compare `Baseline A` vs `Adapter B` (selective trigger) vs `Adapter C` (failure recovery/handoff) vs forced `B+C` / `C->B` vs `Selective Switch` using `scripts/multi_agent_compare_eval.py`.
- Reject any merge that regresses permissions, Stop, citation truth, lease ownership, or answer contract (`A08`/`A09`), even if latency, step count, or a scalar score improves.

## 5. State Separation, Zero-Retry Fencing & Rollback

Emit one explicit verdict per item — never collapse:
`PASS` (all checks verified) · `PARTIAL` (verified subset + known open items) · `FAILED` (proven acceptance failure) · `EXHAUSTED` (confirmed budget/deadline halt) · `CANCELLED` (confirmed Stop/interrupt) · `UNKNOWN` (insufficient evidence).

- **Stop / `401` / `403` / `429` / `DELIVERY_UNKNOWN`**: fence the affected lane immediately with **zero automatic retries** and zero paid/cross-model fallbacks. Reconcile original run IDs read-only.
- **Late Results**: store under the original run/revision as evidence only; never treat as a new run or overwrite the current owner/verdict.
- **Compaction / Restart Resume**: carry `taskId`, `runIds`, `revision`, latest constraint, `PASS`/`HOLD` receipts, and lease owner/ID; recheck HEAD and SHA-256 hashes before resuming.
- **CAS Rollback**: rollback only owned files while holding the lease, after confirming live SHA-256 matches recorded postimage (or file absence for newly created files); restore saved preimage and verify. HOLD on mismatch or lease loss.

## 6. Progressive References

Read only the reference needed for the current phase:
- Evaluation matrix, A01–A12 acceptance specs, 6-state taxonomy & CAS rollback: [references/selective-evaluation.md](references/selective-evaluation.md)
- Pinned Scira URL anchors, verified AbandonWareAi Java seams & parallel track ownership: [references/source-map.md](references/source-map.md)
