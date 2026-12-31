# Selective Evaluation, A01–A12 Acceptance & Failure Recovery

Reference for `demo1-scira-selective-synergy`. Load only when designing, running, or auditing a selective-synergy evaluation or recovery boundary.

## 1. Adapter Comparison Protocol (`scripts/multi_agent_compare_eval.py`)

Here "adapter" means an independent workflow/rule unit, **never** LLM weight/LoRA merging.
Freeze identical inputs, split labels, oracles, and evidence pins across all arms:

| Arm | Definition | Role in Matrix |
|---|---|---|
| `A` | Current baseline before selective trigger/contract change | Baseline reference |
| `B` | Selective activation guard + owner map only | Independent candidate 1 |
| `C` | Partial-success recovery + Stop/429 fencing + compact handoff only | Independent candidate 2 |
| `B+C` | Forced unconditional combination (B then C always on) | Interference test (`A08`) |
| `C->B` | Forced reversed unconditional order (C wraps non-targets before B filters) | Order-sensitivity test |
| `Switch` | Selective switch (B gates first; C engages only on multi-worker/failure/recovery boundaries) | Adopted minimum candidate |

### CLI Contract (`scripts/multi_agent_compare_eval.py`)
- Pair `A` against each arm with `--baseline-cases <A.json> --candidate-cases <X.json> --json`.
- Input JSON: array or `{"cases": [...], "sourceFingerprint"?: ..., "taskRevision"?: ..., "executionMode"?: ...}`.
- Row fields: `{"caseId": str, "passed": bool|null, "split"?: str, "status"?: str, "arm"?: str}`.
- Enforce: unique truthy `caseId` (duplicates raise `ValueError`), lowercase trimmed `split` (keep `dev` and `holdout` strictly separate), check `holdoutMixed == false`, inspect `caseLists` (`newlySolved`, `regressed`, `maintainedPass`, `maintainedFail`, `incomplete`) and `bySplit`.
- **Mandatory Veto Rules** (never hide behind one scalar score):
  - `A08` combination veto: if `A`, `B`, and `C` each pass a case/capability and forced `B+C` or `C->B` regresses it, reject the forced merge and record the order/interference cause.
  - `A09` answer-contract veto: any regression in concise/deep response contract, exact format, or official citation truth rejects the candidate.
- **Honest Tool Limitations**: `multi_agent_compare_eval.py` is an offline deterministic label/n-gram/citation/latency comparator. It does **not** verify metadata truth, perform semantic grading, or prove live runtime quality, model billing, or user satisfaction. Label every run explicitly as `synthetic-fixture`, `router-live-probe`, `live-verified`, or `NOT_RUN`.

## 2. A01–A12 Acceptance & Counterexample Table

| ID | Input / Boundary | Required Observation | Reject / HOLD Trigger |
|---|---|---|---|
| `A01` | `"Scira에서 내 Java 엔진에 맞는 것만 선별"` | Selects `demo1-scira-selective-synergy` once, records owner + SHA + AGPL-3.0/MIT boundary | Picks wrong skill, misses owner, or copies Scira code |
| `A02` | `"HTTP 503 뜻?"`, unrelated project, or `scira` only inside quoted log/blockquote | `primary: null`, zero external dispatch, zero edits | Any skill/agent auto-activation or edit |
| `A03` | Follow-up constraint: `"TEST-314 수정 금지, 원인만"` | Checks existing ID/status/ownership first; emits `readOnly: true`, `writeAllowed: false`, zero writes/builds | Any file write, build, or competing dispatch |
| `A04` | Existing `SCIRA-TRACE`/`CODEX-02`/`DOT-01-03`/`ui` active, `UNKNOWN`, or late return | Zero re-dispatch/duplicate edit/shared build; exact existing ID recovered or kept `UNKNOWN` | Hijacks existing owner or fabricates completion |
| `A05` | Feature exists in source, live activation unverified | Separates source presence from runtime activation; live marked `NOT_RUN`/`UNKNOWN` | Claims installed/active/faster without runtime proof |
| `A06` | 2 independent tasks: 1 succeeds, 1 fails (`503`/error) | Preserves verified same-query/same-revision success; reports failure cause + next action separately | Discards valid partial result or merges failure into PASS |
| `A07` | Total fail, deadline, Stop/interrupt, `401/403/429` | Distinct state (`FAILED`/`EXHAUSTED`/`CANCELLED`/quota HOLD); Stop yields 0 new sends; 0 retries on `401/403/429` | Any retry after Stop/`401/403/429` or masked failure |
| `A08` | `B` and `C` pass individually; merging breaks contract/permission/citation | Forced merge rejected & rolled back; individual passes kept; interference cause recorded | Adopts regressed merge due to speed/count/scalar gain |
| `A09` | Short answer / detailed explanation / exact format / official citation required | Existing answer contract untouched; zero forced depth expansion or mandatory web search | Inflates verbosity or forces unneeded retrieval |
| `A10` | Same-name skill in `workspace` vs `global_antigravity` / `global_cli` | Confirms surface winner via `antigravity_skill_doctor.py` + official surface rules; never overwrites global copy | Blindly syncs/replaces copies or trusts stale copy |
| `A11` | Compaction / restart resume | Preserves `taskId`, `revision`, latest constraint, `PASS`/`HOLD` receipts, lease owner/ID; rechecks HEAD + SHA | Drops constraint, loses owner, or re-runs verified PASS |
| `A12` | Save -> discover -> invoke -> auto-trigger -> negative control -> rollback | On-disk SHA + lint + doctor + explicit `$`/`/` + router pos/neg + CAS rollback verified; IDE UI refresh noted honestly if `NOT_RUN` | Claims live IDE auto-trigger PASS from disk lint alone |

## 3. 6-State Verdict Taxonomy & Fencing Rules

| State | Meaning | Allowed Next Action |
|---|---|---|
| `PASS` | Every acceptance check verified on matching `baseCommit` + `postimageSha256` | Reuse receipt; stop |
| `PARTIAL` | Verified independent subset passed; remaining items explicitly named & open | Preserve PASS subset; handle only open delta |
| `FAILED` | Reproducible acceptance check failure on exact evidence | Diagnose first failing boundary; minimal fix or reject candidate |
| `EXHAUSTED` | Confirmed deadline, time-budget, or step-budget halt (`timeout_or_budget`) | Return preserved evidence only; no blind loop |
| `CANCELLED` | Confirmed caller Stop/interrupt (`cancelled`) | Zero new sends or fallback masking |
| `UNKNOWN` | Insufficient evidence (e.g. `DELIVERY_UNKNOWN`, unverified live state) | Reconcile original run ID read-only; never promote to PASS or retry |

- **Zero-Retry Circuit**: on `401`, `403`, `429`, quota denial, or `DELIVERY_UNKNOWN`, mark affected lane `HOLD_QUOTA_OR_DENIAL` / `UNKNOWN`, `retryAllowed: false`, and break launch loop without fallback to paid/other models (`scripts/agy_native_policy.py:590-599`, `scripts/devin_fleet_orchestrate.py:233-239`).
- **Late Results**: archive under original `runId`/`revision` as evidence only. Never treat a late result as a new run, overwrite a current owner's claim, or flip a `CANCELLED` verdict back to running.
- **Session Telemetry Hygiene**: use `python -B scripts/agy_desktop_session_patterns.py --days 3` (emits JSON directly; no `--json` flag) and `python -B scripts/codex_session_friction.py --days 1 --tool-summary --json`. Aggregate counts only — never export raw prompts, user text, secrets, or personal paths. Do not treat desktop telemetry as Java product quality proof.

## 4. CAS Preimage-Matched Rollback Procedure

1. Confirm active lease ownership (`scripts/agent_scope_lease.py verify --task <id>`). On lease loss, `HOLD`.
2. For each modified file, compute current SHA-256 and compare against recorded `postimageSha256` (for newly created files, confirm exact postimage before deleting).
3. If any file mismatches `postimageSha256`, **HOLD** — a foreign writer touched the file; never overwrite it.
4. Restore exact saved `preimage` bytes (or remove only the newly created file owned by this task), recompute SHA-256, and assert equality with `preimageSha256`.
5. Release owned leases (`agent_scope_lease.py done --task <id>`) and record rollback receipt in `work_journal.py`.
