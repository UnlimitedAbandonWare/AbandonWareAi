# Automation + MCP consolidation map — legacy refinement Cycle 1

D11 provides a point-in-time inventory of scripts, skill sources, and MCP wiring. This Cycle 1 map records the decisions for future implementation waves.

## 1. Evidence baseline

| evidence | value |
|---|---:|
| target scripts in d11 snapshot | 2,297 |
| Python / PowerShell / CJS counts | 1,904 / 338 / 55 |
| physical skills / files under `.agents/skills` | 58 / 101 |
| active SSOT scripts | 130 |
| extractable utility scripts | 1,794 |
| confirmed dead one-offs | 5 |
| dead one-off candidates | 12 |
| zero-reference unproven scripts | 356 |
| duplicate-stem clusters / files | 26 / 66 |
| exact content duplicate group | `scripts/agy_auth_switch.ps1` = `scripts/agy_deep.ps1` |

Primary evidence: `data/agent-handoff/devin-sub/20261205-160042-read-only-inventory-mcp-bridges-e3dda7/result.md:9-12` (scan boundary and caveat), `:29-40` (classification summary), `:115-148` (duplicate clusters), `:191-200` (retired/death evidence), and `:202-227` (MCP/automation/recovery synergy verdict). Machine-readable disposition: `data/agent-handoff/legacy-refinement-20261205/scripts-inventory.json`.

## 2. Non-negotiable conflict boundaries

1. **fixed_core is excluded from every consolidation selector.** `configs/orchestration-zones.yaml:7-29` locks 15 paths; 10 are repo scripts, including `scripts/devin_fleet_orchestrate.py`, `scripts/devin_fleet_rebalancer.py`, `scripts/central_exec_coordinator.py`, `scripts/agy_fleet_mcp.py`, and `scripts/agy_fleet_hook.py`. Any future exception requires explicit user/SOL-architect scope, scoped lease, preimage SHA-256, safe structured edit, SOL #2 verification, and rollback.
2. **One writer per seam.** `central_exec_coordinator.py` remains the write/verify serializer. No consolidation wave may introduce a parallel orchestration framework, duplicate watcher, or second mutation queue.
3. **MCP role separation.** `agy_fleet` owns fleet plan/manifest control; external `devin_sub` owns scoped Devin delegation and exact run IDs; AWX MCP owns local operational tools. These planes may reference each other but must not absorb each other.
4. **Recovery preserves, it does not recreate.** `post_boot_recover.py` and startup recovery preserve existing dispatcher/ticker/process state. Worker creation remains with `devin_dispatch`/`devin_sub`; recovery must not synthesize work or bypass ownership.
5. **Antigravity stays manual at the account boundary.** Use official user sessions plus `orchestra_paste.py --continuation` handoff. No hidden OAuth reuse, auto-paste/submit, account switching, or auth recovery automation.
6. **D-drive extraction is copy-only and provenance-first.** `D:/Auto/Extracted` receives standalone reusable copies only after dry-run validation, dedupe against `D:/auto/LegacyArchive/Manifest/CATALOG.jsonl`, dependency proof, secret scan, SHA-256, and restore metadata. Do not collide with `D:/auto/공사` or duplicate the 948-file LegacyArchive.
7. **Zero references are not death proof.** d11 counted unique citing files in a bounded active corpus. Dynamic imports, generated command strings, external skill copies, and dotted package resolution remain ambiguity sources.

## 3. Six-tier disposition contract

- **KEEP_CORE** — Preserve in the active automation core. This does not by itself mean fixed_core; use fixedCoreProtected for the lock flag.
- **IMPROVE** — Keep but improve routing, batching, ownership, or recovery behavior in-place under existing contracts.
- **CONSOLIDATE** — Merge duplicate/facade behavior into one SSOT only after caller and owner verification.
- **EXTRACT** — Copy standalone reusable automation to D:/Auto/Extracted after provenance, dependency, dedupe, and secret gates; never move in this task.
- **ISOLATE** — Quarantine or hold retired/unproven assets with provenance while preventing accidental execution; no deletion implied.
- **REMOVE** — Removal candidate only. Actual deletion requires owner/history proof, archive/provenance, rollback, and explicit scoped authorization.

The inventory uses `fixedCoreProtected` independently of tier. Therefore `KEEP_CORE` means “preserve active contract”; only `fixedCoreProtected=true` means “locked invariant”.

## 4. Conflict-free target control-plane contract

| seam | canonical owner | conflict-free rule | evidence |
|---|---|---|---|
| fleet plan/manifest control | `scripts/agy_fleet_mcp.py` | Single fixed-core control plane; exact plan + manifest required; use compact cockpit/evidence APIs. | d11 `result.md:107-113`, `:204-213` |
| scoped Devin execution | external `devin_sub` / `devin_sub_mcp.py` | Exact-ID delegate/status/result/verify; batch APIs preferred; mutation remains single-writer. | d11 `result.md:111-112`, `:217-220` |
| local operational tools | `scripts/awx_mcp_stdio_server.py`, `scripts/awx_mcp_toolbox.py` | Keep AWX control-plane integration distinct from delegation/fleet bridges. | d11 `result.md:113` |
| write/verify serialization | `scripts/central_exec_coordinator.py` | Disjoint source-edit claims, port restart authority, verify queue; overlap blocks. | d11 `result.md:211` |
| independent verdicts | `scripts/agy_codex_sol.py`, `scripts/devin_fleet_rebalancer.py` | SOL execution and SOL #2 independent verification are receipt-backed, not fire-and-forget. | d11 `result.md:210`, `:221` |
| boot/service recovery | `scripts/post_boot_recover.py`, `configs/startup.json` | Preserve existing processes/ticker; never create replacement workers from recovery. | d11 `result.md:212`, `:222` |
| Antigravity handoff | `scripts/agy_fleet_hook.py`, `scripts/orchestra_paste.py` | Bounded intake/yield plus manual official-session continuation. | d11 `result.md:206`, `:220` |

## 5. Consolidation waves

### Wave 0 — protect fixed_core and active contracts

- Scope: `fixed-core-control-plane` (10 repo scripts), active caller-backed automation, and referenced utilities not selected for another wave.
- Steps: read the protected list before scoping; exclude protected paths from move/extract/delete selectors; record preimage hashes before any separately authorized future exception; verify `0/15` fixed_core mutations at every wave boundary.
- Exit: active automation behavior unchanged; no consolidation write has crossed a protected path.

### Wave 1 — consolidate MCP + automation + recovery control-plane roles

1. Validate the plan and bind it at launch through `agy_fleet`. Advance the same manifest with pulse, rebalance, and finalize. Use its recorded run IDs for batch evidence. On plan or settings drift, hold the affected operation until the binding is reconciled.
2. Route Devin execution through `devin_sub` exact-ID APIs; use compact status, one-call wait batch, results batch, and verify batch instead of N sequential polling loops.
3. Keep mutation delegation single-writer. Before any future MCP shutdown/restart, drain active mutation dispatches rather than blindly cancelling futures.
4. Keep `central_exec_coordinator.py` as the write/verify serialization point; consolidation may narrow callers but must not bypass claims.
5. Check the dispatcher, ticker receipt, and PID identity. Reattach or repair the owned service via its canonical launcher. Reconcile existing work by exact run ID. Hold ambiguous IDs and preserve the terminal no-replay decision for 401/403/429.
6. Validate with static wiring checks plus read-only exact-ID status smoke in a future scoped run; this compile task did not perform live service mutations.

### Wave 2 — Python SSOT + PowerShell compatibility facades

- Confirmed facade stems: `agent_scope_lease`, `agent_work_guard`, `codex_parallel_preflight`, `codex_lane_plan`, `agent_machine_context`, `awx_mcp_toolbox`, `lease_conflict_autoflow`. d11 evidence says the `.ps1` files are compatibility shims and Python is SSOT (`result.md:118`).
- Steps: select one stem per scoped edit; refresh inbound callers; migrate direct callers to the Python SSOT; keep the `.ps1` facade thin until caller migration is proven; only then isolate the facade under a separate approved cleanup.
- Hard stop: if the facade has independent behavior, local callers, or a fixed_core sibling, treat it as ambiguous and move it to Wave 3 rather than merging.

### Wave 3 — owner-review ambiguous duplicate stems

- Ambiguous/independent stems: `agent_port_lease`, `brief_save`, `db_gap_scanner`, `local_debug_token`, `run_admin`, `script_doctor`, `verify_codex_recent_hotspots`. `mrbd_visual_gate.py` vs `mrbd_visual_gate.cjs` is cross-runtime and must not be merged by name alone (`result.md:119`).
- Wave 0 preserves both `devin_pre_edit_guard` entry points and all 13 package initializers. The JSON map includes these members in the 26 per-stem groups, using the D11 appendix for the `__init__` group omitted from the prose table.
- Package-internal repeated names (`collect`, `common`, `core`, `__main__`, `contracts`, `measure`, `report`, `run`, `ablation_bench`) are not automatically duplicates; classify them as canonical, facade, package-local, or extraction candidate only after behavior and caller comparison.
- Exit evidence per stem: owner/history proof, behavior matrix, inbound reference diff, fixed_core overlap check, and either a canonical-owner decision or a documented reason to keep both.

### Wave 4 — copy high-reuse standalone automation to `D:/Auto/Extracted`

D11 reference counts measure reuse. These two candidates also have a standard-library CLI with explicit inputs. Both passed `--help` with Python isolation and site packages disabled. The other 22 draft candidates remain at their repository paths pending evidence of standalone dependencies.

| candidate | d11 refs | standalone inputs | proposed copy destination |
|---|---:|---|---|
| `scripts/pair_brief_assist.py` | 27 | Explicit `--root` and `--spec`. Use a synthetic spec outside the checkout because the default spec is repo-local. | `D:/Auto/Extracted/agent-orchestration/pair_brief_assist.py` |
| `scripts/log_redact.py` | 18 | Explicit `--in` and `--out` with optional `--report`. Use synthetic input for the curator check. | `D:/Auto/Extracted/observability-policy/log_redact.py` |

For a later approved copy, the d19 curator first checks both CLIs on synthetic inputs from outside the checkout. Check dependency isolation, archive dedupe, digest, and provenance before copying. Record original path, commit, reuse conditions, SHA-256, and restore command. Preserve the repository entry point.

### Wave 5 — isolate confirmed retired entry points

Verify remaining callers before excluding the five retired paths from future execution selectors. Preserve archival provenance and restore instructions. D11 found identical bytes in the first two entries. Archive one payload with both original paths after confirming their hashes. Any repo-side move or inerting requires a separately authorized lease.

| retired asset | refs | evidence | disposition |
|---|---:|---|---|
| `scripts/agy_auth_switch.ps1` | 3 | scripts/agy_auth_switch.ps1:1 self-declares retired project entry point | ISOLATE |
| `scripts/agy_deep.ps1` | 1 | scripts/agy_deep.ps1:1 self-declares retired project entry point | ISOLATE |
| `scripts/agy_headless.py` | 1 | scripts/agy_headless.py:1 self-declares retired managed worker | ISOLATE |
| `scripts/api_key_health_probe.py` | 1 | scripts/api_key_health_probe.py:5 self-declares deprecated/absorbed | ISOLATE |
| `scripts/devin_fleet_sol62_orchestrator.py` | 1 | scripts/devin_fleet_sol62_orchestrator.py:5 self-declares historical deprecated one-off | ISOLATE |

### Wave 6 — triage zero-reference unproven tail

- Scope: 334 inventory rows currently assigned to `zero-ref-unproven-triage` after duplicate/facade precedence; d11 measured 356 zero-reference-unproven rows before consolidation mapping. Zero means no bounded active-corpus inbound reference, not proof of death.
- Steps: bucket by top-level directory; check owner/history and dynamic import/generated-command paths; check external home-directory skill copies; then reclassify each row to KEEP_CORE, CONSOLIDATE, EXTRACT, ISOLATE, or REMOVE with evidence.
- Hard stop: no mass deletion and no filename-only death claims.

### Wave 7 — review strong dated one-off removal candidates

These 12 rows have zero bounded-corpus references plus dated/backup/scratch/one-off naming. `REMOVE` is a candidate tier, not authorization. Actual deletion requires archive/provenance, dependency proof, security/data-integrity/rollback gates, and explicit scoped approval.

| removal candidate | refs | current evidence |
|---|---:|---|
| `scripts/answer_search_export_lineage_assist_20261010.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/auto_search_budget_assist_20261008.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/cleanup_stale_backups.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/context_pack_jev_assist_20261008.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/fold6_reload_resume_assist_20261009.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/jev_main_shadow_assist_20261009.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/lens_fold6_assist_20261008.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/naver_apihub_assist_20261008.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/naver_apihub_hubmock_20261008.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/nightly_review_assist_20261008.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/nova_answer_prompt_assist_20261009.py` | 0 | zero-ref plus one-off naming in d11 |
| `scripts/nova_stability_assist_20261009.py` | 0 | zero-ref plus one-off naming in d11 |

### Wave 8 — repair skill routing and consolidate shared guidance

- d11 found 58 physical skills but 101 files under `.agents/skills`; `.agents/skills/INDEX.md` has 77 canonical IDs with 25 marked active, yet only 8 of those active sources exist and 17 are missing (`result.md:27`). The index itself carries a stale/obsolete warning (`result.md:199`).
- Use `.agents/skills-intent-index.yaml` as the routing SSOT while repairing index metadata. Do not delete physical `SKILL.md` files during metadata cleanup.
- Missing active IDs requiring source-existence review: `demo1-stepwise-ask-report`, `demo1-triad-deliberation`, `demo1-api-spec-drift-guard`, `demo1-vibe-skill-router`, `demo1-agent-dispatch-router`, `demo1-tool-placement-scan`, `demo1-codex-selfask-triad`, `demo1-adaptive-rule-lab`, `demo1-meta-display-simple-caption`, `demo1-uaw-source-reconciliation`, `demo1-search-recovery`, `agent-session-watchdog`, `demo1-conversate-hint-context`, `demo1-nova-focus`, `demo1-chat-session-debug`, `demo1-mutable-spec-policy`, `demo1-relay-collector`.
- Review the overlapping skills one group at a time. The JSON map carries 58 physical skill rows with D11 reference counts and flags.

| group | shared guidance | routes to preserve |
|---|---|---|
| `directive-draft-and-review` | `demo1-agy-directive-writer` and `demo1-agy-report-review` reuse the `demo1-devin-directive-loop` evidence contract where applicable. | New directive, reply to an implementation report, and acceptance verdict. |
| `lease-and-blocker-recovery` | `agent-scope-lease` owns claim/release. `demo1-lease-conflict-autoflow` owns overlap triage. `scoped-blocker-recovery` links to both. | Routine claim, live overlap, and recurring blockers including non-lease failures. |
| `fleet-dispatch-and-resume` | `demo1-devin-source-orchestrator` and `demo1-swe21-sol-orchestrator` share the managed queue guidance documented by `demo1-devin-offload-orchestrator`. | Multi-seam plan, scoped offload, and existing-fleet resume or manual client handoff. |

- Exit: check that each representative trigger reaches its intended skill. Every active index entry must resolve to an existing source or be explicitly marked preserved/archived with evidence. Preserve the physical skill entry points.

## 6. Cluster rollup in machine inventory

| cluster | members | primary tier | fixed_core protection | summed member refs |
|---|---:|---|---|---:|
| `active-automation-core` | 113 | KEEP_CORE | none | 1506 |
| `dated-oneoff-removal-review` | 12 | REMOVE | none | 0 |
| `ddrive-high-reuse-extraction` | 2 | EXTRACT | none | 45 |
| `duplicate-stem-owner-review` | 16 | CONSOLIDATE | none | 90 |
| `fixed-core-control-plane` | 10 | KEEP_CORE | all | 262 |
| `mcp-automation-recovery-synergy` | 11 | IMPROVE | none | 230 |
| `package-internal-duplicate-stems` | 21 | CONSOLIDATE | none | 23 |
| `python-ssot-ps-facades` | 14 | CONSOLIDATE | none | 208 |
| `referenced-utility-longtail` | 1772 | KEEP_CORE | none | 2987 |
| `retired-entrypoint-isolation` | 5 | ISOLATE | none | 7 |
| `zero-ref-unproven-triage` | 321 | ISOLATE | none | 0 |

Member sums can overlap because one citing file can reference multiple members. Per-file surface counts are authoritative in `scripts-inventory.json` under `assets[].inboundReferences`.

## 7. Conflict-free execution sequence for future implementation waves

1. **Intake:** classify the job and confirm it is not fixed_core, secret-bearing, or another agent's live lease.
2. **Scope:** open the narrowest lease/claim; record preimage SHA-256 for any mutable non-core file.
3. **Control plane:** validate or advance the exact fleet plan/manifest through `agy_fleet`; do not create a parallel queue.
4. **Execution:** delegate scoped implementation through `devin_sub` exact IDs; use batch/compact status and results APIs.
5. **Serialization:** acquire a central write claim before source mutation and reserve verification through the central queue. Record owner, preimage, and rollback before changing a file. Release owned claims on completion or failure.
6. **Recovery:** if a process/ticker is interrupted, use post-boot recovery only to preserve/reattach owned state; never replay auth failures or recreate lost work as new work.
7. **Verification:** run focused offline checks for exact-ID continuation after ticker interruption, a foreign-lease overlap, and terminal no-replay. An independent SOL #2 checks the same manifest, run IDs, acceptance receipts, and postimages before closeout.
8. **Closeout:** record exact commands, exit codes, counts, postimage hashes, and remaining NOT_RUN items; extraction/removal waves also record restore commands.

## 8. Verification gates before any destructive or externally visible action

| gate | required evidence |
|---|---|
| fixed_core | 0/15 protected paths mutated; any exception has explicit scope + SOL #2 rollback evidence |
| reference freshness | refreshed inbound-reference scan for the exact stem/path being moved or isolated |
| dependency proof | dynamic import/generated-command/external-copy search completed; unresolved means ISOLATE/KEEP, never REMOVE |
| extraction provenance | commit SHA, original path, reason, dependencies, reuse condition, SHA-256, Copy-Item restore command |
| archive dedupe | no duplicate against `D:/auto/LegacyArchive/Manifest/CATALOG.jsonl` |
| secret hygiene | no `.env*`, key, auth config, token, credential, or user payload copied or printed |
| focused regression | owner-selected focused tests or static checks only; no global suite unless separately approved |
| runtime safety | no port kill/restart/promotion as a side effect of inventory or documentation consolidation |

## 9. Evidence limits

- d11 is a point-in-time shared-tree snapshot; concurrent additions can change exact counts.
- Reference counts may miss dynamic imports, generated shell strings, external copies, and dotted package-leaf resolution.
- `devin_sub` is an external canonical dependency; vendoring or rewriting it from this repo would create ownership drift.
- Mutations are serialized even though read-only batch APIs scale; do not optimize polling by widening write concurrency.
- Skill index cleanup can break routing if missing-source entries are archived before checking external synchronized copies.
- Extraction of provider/OAuth-adjacent automation must never include credentials or auth configs and needs provider-policy review even when code itself is secret-free.
