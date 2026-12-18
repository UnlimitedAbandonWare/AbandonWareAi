# Artifact Classification Governance Report — 2026-12-16

Status: canonical synthesis of the read-only d-art-1 inventory; no artifact was deleted, moved, renamed, opened for content, or restored by this synthesis.
Scope: artifact stores inventoried from the project root plus the separately aggregated Antigravity brain store. Sensitive names remain redacted exactly as in the upstream evidence.

## 1. Executive summary

- The inventory covers **2,855 top-level artifact items**, **3,986,963 recursive files**, and **315,834,063,523 bytes = 294.14 GiB** (approximately 295 GiB). Evidence: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:14` and `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.json:3`.
- The external Antigravity brain is intentionally represented as one aggregate inventory row: **105,217 files, 80,449 nested directories, 4.58 GiB**. Evidence: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:8`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:72`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3141`. The w2 precheck counted the separately stated **733 top-level brain directories** with `Get-ChildItem -LiteralPath 'C:\Users\nninn\.gemini\antigravity\brain' -Directory -Force` -> exit 0, `brainTopDirs=733`.
- The six-bucket distribution is: Bucket 1 = 23 items / 2.02 MiB; Bucket 2 = 840 / 150.91 GiB; Bucket 3 = 272 / 47.57 GiB; Bucket 4 = 156 / 21.85 GiB; Bucket 5 = 1,425 / 73.51 GiB; Bucket 6 = 139 / 309.52 MiB. Evidence: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:76-86`.
- Bucket 6 is a **quarantine register, not a deletion plan**. Every one of the 139 rows has action `none - retained`; no deletion, move, rename, or cleanup was performed. Evidence: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:96-101`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3133-3137`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3144`.
- Active-reference scanning is intentionally narrow and auditable: AGENTS.md, README*, and scripts text files (2,477 scanned) produced 2,093 item-attached reference hits and 2,635 store-level hits. Evidence: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:16`.
- Classification is a metadata/name/path-reference heuristic, not proof of orphanhood. Zero references means only “no exact active path reference” in the scanned surfaces. Evidence: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:10`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:244`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3142`.

## 2. Source evidence map

| synthesis input | evidence carried forward |
|---|---|
| d-art-1 scan method and counts | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:12-18` |
| store inventory table | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:60-75` |
| six-bucket summary | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:76-86` |
| classification rules | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:87-95` |
| full Bucket-6 register | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:96-240` |
| detailed per-item 2,855-row map | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:242-3130` |
| read-only compliance and validation | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3131-3137` |
| limitations and recoverability notes | `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3139-3144` |

## 3. Store inventory summary

| store | inventory items | recursive files | nested dirs | total size | latest mtime | items with active refs | ref hits | scan errors | error signatures | sensitive names count |
|---|---:|---:|---:|---:|---|---:|---:|---:|---|---:|
| `.codex-attachments` | 41 | 44 | 47 | 50.47 MiB | 2026-12-07 08:05:35 | 0 | 0 | 0 | - | 0 |
| `agent-prompts` | 33 | 171 | 46 | 1.91 MiB | 2026-12-13 07:57:53 | 13 | 107 | 0 | - | 0 |
| `data/agent-handoff` | 1391 | 667329 | 240590 | 58.12 GiB | 2026-12-16 13:51:25 | 118 | 626 | 1007 | PermissionError:5=567, FileNotFoundError:3=440 | 5188 |
| `docs/archive` | 2 | 40 | 1 | 713.5 KiB | 2026-11-29 16:18:07 | 0 | 0 | 0 | - | 0 |
| `docs/grokbot-handoff` | 2 | 1 | 0 | 6.4 KiB | 2026-11-16 12:13:49 | 1 | 1 | 0 | - | 0 |
| `docs/ops` | 45 | 557 | 60 | 45.27 MiB | 2026-12-13 18:47:41 | 6 | 7 | 0 | - | 0 |
| `docs/references` | 1 | 1 | 0 | 3.9 KiB | 2026-12-03 12:10:14 | 1 | 1 | 0 | - | 0 |
| `docs/reports` | 7 | 73 | 3 | 432.3 KiB | 2026-12-12 23:20:41 | 2 | 7 | 0 | - | 0 |
| `external-brain` | 1 | 105217 | 80449 | 4.58 GiB | 2026-12-16 13:50:46 | 0 | 0 | 0 | - | 58 |
| `scratch` | 23 | 16 | 364 | 139.7 KiB | 2026-11-26 17:41:34 | 0 | 0 | 300 | PermissionError:5=300 | 0 |
| `var` | 1309 | 3213514 | 460421 | 231.34 GiB | 2026-12-16 13:51:41 | 168 | 1344 | 111 | PermissionError:5=100, FileNotFoundError:3=11 | 41890 |

Interpretation: `var` is the dominant artifact store by volume (231.34 GiB) and `data/agent-handoff` is the second large store (58.12 GiB). Permission and vanishing-file errors mean some recursive sizes are lower bounds, not exact physical totals; see `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:15`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:244`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3143`.

## 4. Active reference counts

### 4.1 Store-level reference hits

| store | reference hits | sample file:line evidence |
|---|---:|---|
| `docs/ops` | 7 | README.md:7, README.md:31, README.md:33 |
| `docs/reports` | 12 | scripts/bench_github_memory_synergy.py:77, scripts/release_to_main.py:48, scripts/resource_quant_report.py:8 |
| `docs/archive` | 1 | scripts/test_doc_tier_check.py:191 |
| `docs/grokbot-handoff` | 5 | AGENTS.md:76, scripts/g2_fast_agent_latency_harness.py:22, scripts/provider_api_local_references.py:15 |
| `docs/references` | 1 | scripts/test_safe_excerpt_dto_spec.py:2 |
| `data/agent-handoff` | 983 | AGENTS.md:3, AGENTS.md:9, AGENTS.md:10 |
| `agent-prompts` | 141 | scripts/awx_mcp_completion_audit.py:11969, scripts/awx_mcp_toolbox.py:291, scripts/awx_mcp_toolbox.py:292 |
| `.codex-attachments` | 0 | - |
| `scratch` | 20 | scripts/codex_safe_search.py:5, scripts/coding_rules_length_report.py:31, scripts/test_agent_commit.py:119 |
| `var` | 1465 | scripts/Agent-Signal.bat:27, scripts/agent_admin_access_gate.py:18, scripts/agent_admin_access_gate.py:168 |

The store-level hit column counts path-reference hits anywhere under each store. It is intentionally larger than the 2,093 item-attached exact first-level-path hit total; use both numbers with their scope labels rather than comparing them as if they were the same metric. Evidence for the scan surface and totals: `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:16`.

### 4.2 Most-referenced inventory groups

| item | refs | sample evidence |
|---|---:|---|
| `var/codex-smoke` | 304 | scripts/awx_mcp_completion_audit.py:1668, scripts/awx_mcp_completion_audit.py:2492, scripts/awx_mcp_completion_audit.py:2493 |
| `data/agent-handoff/codex-autonomy` | 154 | scripts/agent_change_plane.py:61, scripts/agent_context_preamble.ps1:95, scripts/agent_context_preamble.ps1:175 |
| `var/rag-launcher` | 107 | scripts/bat_policy_preflight.cmd:6, scripts/bat_policy_preflight.cmd:16, scripts/bat_policy_preflight.cmd:16 |
| `var/debug` | 96 | scripts/chat_export_leak_scan.py:153, scripts/chat_session_debug_export.py:5, scripts/chat_session_debug_export.py:18 |
| `var/central-coord` | 54 | scripts/central_exec_coordinator.py:4, scripts/conditional_change_guardrail.py:791, scripts/devin_fleet_orchestrate_test_cases.py:225 |
| `agent-prompts/agents` | 53 | scripts/awx_mcp_toolbox.py:291, scripts/awx_mcp_toolbox.py:6026, scripts/awx_mcp_toolbox_tests.ps1:1795 |
| `data/agent-handoff/mcp-control-tower` | 51 | scripts/awx_mcp_completion_audit.py:126, scripts/awx_mcp_completion_audit.py:6950, scripts/awx_mcp_completion_audit.py:6958 |
| `data/agent-handoff/devin-fleet` | 45 | scripts/agy_fleet_hook.py:736, scripts/agy_to_grok_bridge.py:2398, scripts/benchmark_vibe_opt.py:255 |
| `var/chat-vibe-refresh` | 35 | scripts/bench_shared_vision_orchestration.py:220, scripts/chat_patch_verify_cycle.py:7, scripts/chat_patch_verify_cycle.py:1303 |
| `var/meta-display-db` | 34 | scripts/chat_session_debug_export.py:692, scripts/copy_residue_cleanup.py:43, scripts/create-local-admin.ps1:9 |
| `data/agent-handoff/devin-sub` | 27 | scripts/devin_accuracy_eval.py:29, scripts/devin_accuracy_eval.py:302, scripts/grok_agy_hook.py:27 |
| `var/<redacted-name-e8236718fc>` | 24 | scripts/db_agent.py:28, scripts/db_agent.py:495, scripts/db_agent.py:710 |
| `var/grokbot-codex-runs` | 24 | scripts/codex_run_outcomes.py:21, scripts/debug_failure_ledger.py:406, scripts/dot_autonomy_tick.ps1:165 |
| `var/git-autocommit` | 22 | scripts/awx_hyperconnect_relay.py:216, scripts/codex_turn_start_cli.py:124, scripts/git_autocommit_report.py:56 |
| `data/agent-handoff/devin-fleet-20261123` | 21 | scripts/fleet20_strata_dispatch_prep.py:11, scripts/fleet20_strata_dispatch_prep.py:13, scripts/fleet20_strata_dispatch_prep.py:15 |
| `data/agent-handoff/grokbot` | 21 | scripts/dot_memory_thinking_boost.py:11, scripts/grokbot_account_hub.py:14, scripts/grokbot_bot_import.py:14 |
| `var/selfimprove` | 21 | scripts/ecosystem_synergy_quantifier.py:16, scripts/test_selfimprove.py:47, scripts/selfimprove/desktop_cycle.py:20 |
| `data/agent-handoff/DOT_MEMORY_PACK.md` | 20 | AGENTS.md:15, scripts/agy_to_grok_bridge.py:11, scripts/agy_to_grok_bridge.py:2113 |
| `var/agent-leases` | 19 | scripts/agent_scope_lease.py:29, scripts/agent_scope_lease.py:30, scripts/agent_scope_lease.py:79 |
| `agent-prompts/prompts.manifest.yaml` | 18 | scripts/awx_mcp_completion_audit.py:11969, scripts/demo1_artifact_trace_integrity_verifier_contract_tests.ps1:19, scripts/test_codex_instruction_governance.py:468 |

## 5. Six-bucket classification summary

| bucket | meaning | items | recursive files | total size | items with refs | stores |
|---:|---|---:|---:|---:|---:|---|
| 1 | current valid dev criteria | 23 | 349 | 2.02 MiB | 15 | agent-prompts, data/agent-handoff, docs/grokbot-handoff, docs/references |
| 2 | in-progress work & handoffs | 840 | 2021634 | 150.91 GiB | 265 | .codex-attachments, agent-prompts, data/agent-handoff, docs/ops, var |
| 3 | verified results & execution evidence | 272 | 928785 | 47.57 GiB | 14 | agent-prompts, data/agent-handoff, docs/ops, docs/reports, external-brain, scratch, var |
| 4 | unresolved issues & follow-ups | 156 | 259216 | 21.85 GiB | 12 | agent-prompts, data/agent-handoff, docs/ops, docs/reports, var |
| 5 | historical reference & superseded docs | 1425 | 763975 | 73.51 GiB | 3 | .codex-attachments, agent-prompts, data/agent-handoff, docs/archive, docs/ops, scratch, var |
| 6 | duplicate/obsolete deletion-candidates | 139 | 13004 | 309.52 MiB | 0 | .codex-attachments, agent-prompts, data/agent-handoff, docs/grokbot-handoff, scratch, var |

### 5.1 Bucket-by-store cross-tab

This matrix is derived mechanically from the detailed rows at `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:242-3130` using the columns defined at `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:244`. `items with active refs` counts rows whose `refs` column is non-zero; `item-attached ref hits` sums that exact row-level `refs` column.

| bucket | store | items | items with active refs | item-attached ref hits |
|---:|---|---:|---:|---:|
| 1 | `agent-prompts` | 6 | 4 | 78 |
| 1 | `data/agent-handoff` | 15 | 9 | 72 |
| 1 | `docs/grokbot-handoff` | 1 | 1 | 1 |
| 1 | `docs/references` | 1 | 1 | 1 |
| 2 | `.codex-attachments` | 8 | 0 | 0 |
| 2 | `agent-prompts` | 10 | 7 | 27 |
| 2 | `data/agent-handoff` | 261 | 98 | 532 |
| 2 | `docs/ops` | 36 | 5 | 5 |
| 2 | `var` | 525 | 155 | 1208 |
| 3 | `agent-prompts` | 1 | 0 | 0 |
| 3 | `data/agent-handoff` | 131 | 6 | 10 |
| 3 | `docs/ops` | 4 | 0 | 0 |
| 3 | `docs/reports` | 6 | 2 | 7 |
| 3 | `external-brain` | 1 | 0 | 0 |
| 3 | `scratch` | 2 | 0 | 0 |
| 3 | `var` | 127 | 6 | 21 |
| 4 | `agent-prompts` | 5 | 2 | 2 |
| 4 | `data/agent-handoff` | 82 | 4 | 11 |
| 4 | `docs/ops` | 2 | 0 | 0 |
| 4 | `docs/reports` | 1 | 0 | 0 |
| 4 | `var` | 66 | 6 | 113 |
| 5 | `.codex-attachments` | 18 | 0 | 0 |
| 5 | `agent-prompts` | 10 | 0 | 0 |
| 5 | `data/agent-handoff` | 876 | 1 | 1 |
| 5 | `docs/archive` | 2 | 0 | 0 |
| 5 | `docs/ops` | 3 | 1 | 2 |
| 5 | `scratch` | 5 | 0 | 0 |
| 5 | `var` | 511 | 1 | 2 |
| 6 | `.codex-attachments` | 15 | 0 | 0 |
| 6 | `agent-prompts` | 1 | 0 | 0 |
| 6 | `data/agent-handoff` | 26 | 0 | 0 |
| 6 | `docs/grokbot-handoff` | 1 | 0 | 0 |
| 6 | `scratch` | 16 | 0 | 0 |
| 6 | `var` | 80 | 0 | 0 |

## 6. Classification rules carried forward

1. Bucket 6 is conservative and review-only: zero-reference empty directories/files, stale scratch artifacts, old unreferenced attachment UUIDs, stale ephemeral/debug/preimage names, or old duplicate/backup suffixes. Any active path reference excludes an item from Bucket 6.
2. Bucket 1 is limited to curated current operational SSOT/criteria, canonical specs, prompt templates/manifests, and explicitly active memory/handoff contracts (for example LIVE_STATE, DOT_MEMORY_PACK, GROKBOT_PORTING_MANUAL, canonical-specs).
3. Bucket 4 captures names indicating failure, follow-up, hold, conflict, debug, gap, risk, defect, or error. The scanner does not adjudicate whether the underlying issue is fixed; those need owner review.
4. Bucket 3 captures reports, reviews, baselines, closeouts, green/pass/final evidence, audits, verification and result artifacts.
5. Bucket 2 captures recent (<=14 days), actively referenced, or handoff/runtime-coordination artifacts no older than 45 days. There is no default-in-progress bucket merely because an artifact is less than 45 days old.
6. Bucket 5 is the default for archive/legacy/superseded naming or artifacts that are not recent and lack active path references or stronger evidence/unresolved signals. Historical does not mean delete.

## 7. Recovery and retention governance rules

| bucket | governance action | recoverability rule |
|---:|---|---|
| 1 | Protect as current operating criteria/SSOT. Do not cleanup merely because small or old. | Treat as canonical recovery input; changes require normal source-edit governance outside this report lane. |
| 2 | Protect while handoff/runtime coordination is active. Reclassify only after owner confirms completion or supersession. | Retain until dependent lanes close; completion evidence should be archived rather than deleted. |
| 3 | Preserve verified results, baselines, audits, and execution evidence. | Evidence is append-only for auditability; do not rewrite or compact away referenced results. |
| 4 | Triage unresolved/failure/follow-up artifacts by owner; do not interpret the bucket as proof the issue is still broken. | Keep until the linked defect/follow-up is adjudicated and replacement evidence exists. |
| 5 | Historical reference is not a deletion class. Retain unless a separate owner-approved archival/export plan exists. | Use for archaeology, rollback reasoning, and supersession ledger evidence. |
| 6 | Quarantine only. Requires owner review plus backup/export before any future deletion; no automatic cleanup. | Every row remains physically present. If a future owner approves removal, first export or back up outside the repo and record preimage hashes. |

Global constraints:

1. Do not unredact or reconstruct redacted sensitive names; the upstream inventory deliberately emits redacted names and file:line references without opening artifact contents (`data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:9`).
2. A zero reference count is not deletion authorization because external sessions, databases, browser state, or memory can still reference an artifact (`data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3142`).
3. PermissionError/FileNotFoundError scan signatures are included in the evidence, and affected sizes are lower bounds (`data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:15`, `data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3143`).
4. The brain inventory is aggregate-only; individual brain session UUID directories were not separately classified (`data/agent-handoff/devin-sub/20261216-132055-d-art-1-artifact-inventory-e5c879/result.md:3141`).
5. This report itself is a synthesis and governance register only. It does not authorize deletion or movement of any row.

## 8. Bucket-6 deletion-candidate quarantine register — 139 items / 309.52 MiB, NOT DELETED

Bucket-6 count: 139 items, total size 309.52 MiB. These are separate classification rows only; no deletion, move, rename, or cleanup was performed.

| item | type | files | size | latest mtime | age d | refs | candidate reason | action taken |
|---|---|---:|---:|---|---:|---:|---|---|
| `var/applyprep-0017` | dir | 12239 | 102.92 MiB | 2026-11-03 00:21:14 | 43 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-project-cache` | dir | 143 | 65.53 MiB | 2026-10-25 15:12:07 | 51 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache` | dir | 26 | 32.85 MiB | 2026-10-03 14:27:33 | 73 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-s6` | dir | 13 | 12.83 MiB | 2026-11-11 07:43:27 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-s3` | dir | 13 | 12.12 MiB | 2026-11-11 06:54:57 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-s4` | dir | 13 | 12.12 MiB | 2026-11-11 06:59:07 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-s1` | dir | 13 | 10.43 MiB | 2026-11-11 06:55:55 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/isolation1124-gradle-cache` | dir | 13 | 10.36 MiB | 2026-11-24 18:44:48 | 21 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-s2` | dir | 13 | 9.03 MiB | 2026-11-11 07:04:39 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/search-scope-followup-gradle-cache` | dir | 13 | 8.68 MiB | 2026-11-30 15:00:54 | 15 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-e05` | dir | 13 | 7.89 MiB | 2026-11-11 08:41:18 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-e09` | dir | 13 | 6.77 MiB | 2026-11-11 09:04:38 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-a2` | dir | 13 | 6.07 MiB | 2026-11-11 07:16:51 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/gradle-cache-even3-g` | dir | 13 | 6.04 MiB | 2026-11-11 07:51:49 | 35 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/skill-preimage-s6` | dir | 332 | 2.58 MiB | 2026-10-11 16:41:17 | 65 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `data/agent-handoff/devin-codex-temp-purge-20261112-2050` | dir | 5 | 590.3 KiB | 2026-11-12 20:56:59 | 33 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `.codex-attachments/66b7c191-e96f-4aac-bbc0-9cacea76bf48` | dir | 2 | 412.8 KiB | 2026-11-13 12:35:36 | 33 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/30a73eb2-be5a-44d5-b49c-56aa551cce49` | dir | 2 | 295.3 KiB | 2026-11-13 14:51:25 | 32 | 0 | old unreferenced attachment UUID | none - retained |
| `var/debug_extracted_bat_events.json` | file | 1 | 275.0 KiB | 2026-10-10 07:12:42 | 67 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/watch-cam-tmp` | dir | 5 | 219.3 KiB | 2026-10-12 23:09:58 | 64 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `.codex-attachments/72e8ad6c-ee1a-4b5f-9def-1200896f0e30` | dir | 1 | 202.1 KiB | 2026-11-13 17:12:27 | 32 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/8eaff637-a67c-4a7a-aaa3-b986730dd7df` | dir | 1 | 201.9 KiB | 2026-11-16 10:51:07 | 30 | 0 | old unreferenced attachment UUID | none - retained |
| `var/restored-answer-badges-preimage-20261127` | dir | 4 | 104.7 KiB | 2026-11-27 19:59:48 | 18 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `.codex-attachments/54038bfd-0f93-4677-929b-6bc7188f4145` | dir | 1 | 101.1 KiB | 2026-11-14 07:13:33 | 32 | 0 | old unreferenced attachment UUID | none - retained |
| `var/build-provenance-preimage-20261127` | dir | 2 | 77.1 KiB | 2026-11-27 19:23:38 | 18 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `.codex-attachments/0c3c33e6-a354-4e72-86cf-1cdccf00bfec` | dir | 1 | 70.2 KiB | 2026-11-13 08:58:48 | 33 | 0 | old unreferenced attachment UUID | none - retained |
| `var/search-failure-browser-oracle-preimage-20261127` | dir | 2 | 60.7 KiB | 2026-11-27 19:55:26 | 18 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/index_preimage.yaml` | file | 1 | 56.4 KiB | 2026-10-11 16:33:55 | 65 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `.codex-attachments/bb419cc2-47fc-4079-a3a6-5704c248521c` | dir | 1 | 50.8 KiB | 2026-11-14 08:01:15 | 32 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/d1144470-8452-4f8e-b16b-61090211dcb8` | dir | 2 | 50.5 KiB | 2026-11-11 21:51:16 | 34 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/35beec76-8e54-457f-8d77-11630b61215c` | dir | 1 | 45.6 KiB | 2026-11-11 19:28:42 | 34 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/79f7abee-7ccc-4987-92c3-091519c866c4` | dir | 1 | 41.1 KiB | 2026-11-14 11:12:57 | 32 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/d1a678b3-370c-41ae-ba9e-494ff71e01ef` | dir | 1 | 41.1 KiB | 2026-11-14 13:01:37 | 32 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/ecd36da9-1310-4d44-bf6a-b2ade6b89220` | dir | 1 | 41.1 KiB | 2026-11-14 19:45:04 | 31 | 0 | old unreferenced attachment UUID | none - retained |
| `var/refresh-receipt-preimage-20261127` | dir | 2 | 38.0 KiB | 2026-11-27 19:46:54 | 18 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/search-attention-preimage-20261127` | dir | 2 | 33.8 KiB | 2026-11-27 19:52:14 | 18 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `data/agent-handoff/devin-20261121-07-semantic-response-cache` | dir | 4 | 31.9 KiB | 2026-11-21 16:36:56 | 24 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/agy-headless-adaptive-preimage` | dir | 3 | 31.0 KiB | 2026-11-30 20:07:40 | 15 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `data/agent-handoff/devin-7x-d3-fast-cache-vector-routing-20261118-1033` | dir | 5 | 26.5 KiB | 2026-11-18 10:57:32 | 28 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `.codex-attachments/273debe4-f2b9-45bd-8e8d-fa6155115693` | dir | 1 | 24.4 KiB | 2026-11-11 20:12:20 | 34 | 0 | old unreferenced attachment UUID | none - retained |
| `.codex-attachments/a5666034-aeff-4e25-a597-3e754d3b019e` | dir | 1 | 21.8 KiB | 2026-11-11 18:22:55 | 34 | 0 | old unreferenced attachment UUID | none - retained |
| `scratch/draft_devin_tri_system_isolation.txt` | file | 1 | 15.3 KiB | 2026-10-05 19:46:10 | 71 | 0 | stale scratch artifact, no active path reference | none - retained |
| `.codex-attachments/491268c1-898f-47d2-a368-be48c77120a7` | dir | 1 | 14.2 KiB | 2026-11-11 21:22:38 | 34 | 0 | old unreferenced attachment UUID | none - retained |
| `scratch/draft_codex_rules_slimming.txt` | file | 1 | 12.8 KiB | 2026-10-04 14:43:16 | 72 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_brief_critical_gaps.txt` | file | 1 | 12.7 KiB | 2026-10-05 15:34:18 | 71 | 0 | stale scratch artifact, no active path reference | none - retained |
| `var/tmp-pos-body.txt` | file | 1 | 12.0 KiB | 2026-09-23 16:21:49 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-neg-body.txt` | file | 1 | 12.0 KiB | 2026-09-23 16:21:17 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `scratch/draft_devin_ollama_fallback.txt` | file | 1 | 11.8 KiB | 2026-10-05 15:31:35 | 71 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_lock_queue.txt` | file | 1 | 9.9 KiB | 2026-10-04 11:33:53 | 73 | 0 | stale scratch artifact, no active path reference | none - retained |
| `data/agent-handoff/cache-routing-matrix.json` | file | 1 | 9.1 KiB | 2026-11-18 10:40:04 | 28 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `scratch/PASTE_DEVIN_API_CREDIT_TEST_OPTIMIZATION_20261002.txt` | file | 1 | 7.9 KiB | 2026-10-03 08:09:37 | 74 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_multi_session_recovery.txt` | file | 1 | 7.9 KiB | 2026-10-06 18:21:11 | 70 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_git_snapshot.txt` | file | 1 | 7.9 KiB | 2026-10-05 00:32:25 | 72 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_nova_gemini.txt` | file | 1 | 7.8 KiB | 2026-10-03 20:57:58 | 73 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_directive.txt` | file | 1 | 7.8 KiB | 2026-10-04 23:53:11 | 72 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/PASTE_DEVIN_PROVIDER_LIMITS_90D_TTL_20261005.draft.txt` | file | 1 | 7.8 KiB | 2026-10-05 01:54:12 | 72 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/PASTE_DEVIN_API_COST_ROUTING_20261002.txt` | file | 1 | 7.3 KiB | 2026-10-03 08:09:36 | 74 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_brief_lint_preflight.txt` | file | 1 | 6.7 KiB | 2026-10-06 23:07:36 | 70 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_admin_sessions.txt` | file | 1 | 6.4 KiB | 2026-10-05 18:22:56 | 71 | 0 | stale scratch artifact, no active path reference | none - retained |
| `scratch/draft_devin_brief.txt` | file | 1 | 5.9 KiB | 2026-10-06 15:59:40 | 70 | 0 | stale scratch artifact, no active path reference | none - retained |
| `data/agent-handoff/devin-7x-d3-fast-cache-vector-routing-20261118-1034` | dir | 3 | 5.1 KiB | 2026-11-18 11:07:44 | 28 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `data/agent-handoff/devin-7x-d3-fast-cache-vector-routing-20261118-1036` | dir | 2 | 4.7 KiB | 2026-11-18 10:41:39 | 28 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/wearable-debug-isolation` | dir | 1 | 4.7 KiB | 2026-11-13 11:10:13 | 33 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `scratch/draft_brief.txt` | file | 1 | 3.9 KiB | 2026-11-09 18:45:26 | 36 | 0 | stale scratch artifact, no active path reference | none - retained |
| `data/agent-handoff/devin-20261121-08-interview-debug-harness` | dir | 2 | 3.8 KiB | 2026-11-21 16:44:40 | 24 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/brave-readme-2433278db8b1.before` | file | 1 | 3.2 KiB | 2026-11-13 20:13:19 | 32 | 0 | stale duplicate/backup suffix, no active path reference | none - retained |
| `data/agent-handoff/CODEX_TEMP_PURGE_REPORT.md` | file | 1 | 2.6 KiB | 2026-11-12 20:56:42 | 33 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/dbg_seq.py` | file | 1 | 1.0 KiB | 2026-10-03 09:13:49 | 74 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/status-row-api-routing-debug.txt` | file | 1 | 1010 B | 2026-09-23 18:48:57 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/api-routing-debug-verify.log` | file | 1 | 905 B | 2026-09-23 18:48:26 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/.storage_cache.json` | file | 1 | 730 B | 2026-11-16 17:58:21 | 29 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/dbg-targets.json` | file | 1 | 726 B | 2026-09-23 10:07:07 | 84 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-pos-hdr.txt` | file | 1 | 706 B | 2026-09-23 16:21:49 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-neg-hdr.txt` | file | 1 | 694 B | 2026-09-23 16:21:17 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/<redacted-name-70c5f3dad6>` | file | 1 | 580 B | 2026-09-26 11:52:45 | 81 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/api-routing-debug-targets.json` | file | 1 | 493 B | 2026-09-23 18:38:34 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/dbg_iter.py` | file | 1 | 449 B | 2026-10-03 09:13:27 | 74 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-sentences.txt` | file | 1 | 433 B | 2026-10-12 12:17:04 | 65 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/api-routing-debug-decision.json` | file | 1 | 381 B | 2026-09-23 18:40:00 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-bytes.txt` | file | 1 | 240 B | 2026-10-12 12:20:54 | 65 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/even3-s2-lease.json.bak-even3-0645` | file | 1 | 202 B | 2026-11-11 06:41:11 | 35 | 0 | stale duplicate/backup suffix, no active path reference | none - retained |
| `var/tmp-pos-exact.json` | file | 1 | 158 B | 2026-09-23 16:21:49 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-neg-exact.json` | file | 1 | 135 B | 2026-09-23 16:21:17 | 83 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `data/agent-handoff/rulecheck-cache-routing-1034.md` | file | 1 | 98 B | 2026-11-18 11:06:47 | 28 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/awx_kit_dbg_dir.txt` | file | 1 | 93 B | 2026-10-25 20:10:31 | 51 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `var/tmp-orch-brief.txt` | file | 1 | 37 B | 2026-10-03 08:56:25 | 74 | 0 | stale ephemeral/debug/preimage artifact, no active path reference | none - retained |
| `agent-prompts/_templates` | dir | 0 | 0 B | 2026-11-05 21:12:45 | 40 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/cleanup-artifacts-1109` | dir | 0 | 0 B | 2026-11-09 15:48:17 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/cleanup-ho-devin-oct-1109` | dir | 0 | 0 B | 2026-11-09 15:33:06 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/cleanup-tools-dated-1109` | dir | 0 | 0 B | 2026-11-09 17:08:11 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-20261130-d06-exa-alts` | dir | 0 | 0 B | 2026-11-30 10:31:05 | 16 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-6x-unlimited-d4-20261118-1110` | dir | 0 | 0 B | 2026-11-18 11:32:20 | 28 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-abs-d01-skill-abara-probe-verify-20261111-1052` | dir | 0 | 0 B | 2026-11-11 10:53:00 | 35 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-codex-lane-quota-atomic-20261110-0240` | dir | 0 | 0 B | 2026-11-10 02:41:24 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-graphrag-even-meta-conversate-20261109` | dir | 0 | 0 B | 2026-11-09 17:28:12 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-md-focus-flow-transcript-fb2c1e6c` | dir | 0 | 0 B | 2026-11-10 06:49:51 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-md-g2-conversation-view-99ccc0a6` | dir | 0 | 0 B | 2026-11-10 06:56:25 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-md-relay-segment-settings-18ffb8eb` | dir | 0 | 0 B | 2026-11-10 06:57:11 | 36 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-orphan-port-releaser-20261111-0815` | dir | 0 | 0 B | 2026-11-11 08:17:07 | 35 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-smartglasses-lane2` | dir | 0 | 0 B | 2026-11-17 08:26:32 | 29 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-smartglasses-lane3` | dir | 0 | 0 B | 2026-11-17 08:26:32 | 29 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-smartglasses-lane4` | dir | 0 | 0 B | 2026-11-17 08:26:32 | 29 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/devin-websearch-recovery` | dir | 0 | 0 B | 2026-11-18 16:20:51 | 27 | 0 | empty unreferenced directory | none - retained |
| `data/agent-handoff/planner-nexus` | dir | 0 | 0 B | 2026-11-11 08:38:10 | 35 | 0 | empty unreferenced directory | none - retained |
| `docs/grokbot-handoff/session-switch` | dir | 0 | 0 B | 2026-11-16 12:13:49 | 30 | 0 | empty unreferenced directory | none - retained |
| `var/_archive` | dir | 0 | 0 B | 2026-11-26 16:49:24 | 19 | 0 | empty unreferenced directory | none - retained |
| `var/_who.json` | file | 1 | 0 B | 2026-10-12 11:38:30 | 65 | 0 | zero-byte unreferenced file | none - retained |
| `var/agy` | dir | 0 | 0 B | 2026-10-18 14:48:34 | 58 | 0 | empty unreferenced directory | none - retained |
| `var/agy-auth-test` | dir | 0 | 0 B | 2026-10-05 09:45:35 | 72 | 0 | empty unreferenced directory | none - retained |
| `var/artifact-storage-tests` | dir | 0 | 0 B | 2026-10-26 00:54:06 | 51 | 0 | empty unreferenced directory | none - retained |
| `var/autoevolve_debug` | dir | 0 | 0 B | 2026-10-12 19:14:23 | 64 | 0 | empty unreferenced directory | none - retained |
| `var/chat-27067-final-serial-20261201` | dir | 0 | 0 B | 2026-12-01 02:09:26 | 15 | 0 | empty unreferenced directory | none - retained |
| `var/chatgpt-oauth-keepalive.lock` | file | 1 | 0 B | 2026-11-27 14:20:01 | 18 | 0 | zero-byte unreferenced file | none - retained |
| `var/clean-r5-20261001` | dir | 0 | 0 B | 2026-11-21 08:58:28 | 25 | 0 | empty unreferenced directory | none - retained |
| `var/dbg_err.log` | file | 1 | 0 B | 2026-11-13 11:33:20 | 33 | 0 | zero-byte unreferenced file | none - retained |
| `var/dbg_out.log` | file | 1 | 0 B | 2026-11-13 11:33:20 | 33 | 0 | zero-byte unreferenced file | none - retained |
| `var/devin-2015` | dir | 0 | 0 B | 2026-11-02 20:24:10 | 43 | 0 | empty unreferenced directory | none - retained |
| `var/even3-inst.err` | file | 1 | 0 B | 2026-11-11 08:12:10 | 35 | 0 | zero-byte unreferenced file | none - retained |
| `var/even3-inst.out` | file | 1 | 0 B | 2026-11-11 08:12:10 | 35 | 0 | zero-byte unreferenced file | none - retained |
| `var/even3-reload.err` | file | 1 | 0 B | 2026-11-11 07:51:57 | 35 | 0 | zero-byte unreferenced file | none - retained |
| `var/even3-reload2.err` | file | 1 | 0 B | 2026-11-11 09:06:41 | 35 | 0 | zero-byte unreferenced file | none - retained |
| `var/even3-reload3.err` | file | 1 | 0 B | 2026-11-11 10:03:11 | 35 | 0 | zero-byte unreferenced file | none - retained |
| `var/even3-smoke.err` | file | 1 | 0 B | 2026-11-11 07:59:24 | 35 | 0 | zero-byte unreferenced file | none - retained |
| `var/g2-gemini-main-daily-20261113` | dir | 0 | 0 B | 2026-11-13 10:36:47 | 33 | 0 | empty unreferenced directory | none - retained |
| `var/long-context-async-20261202` | dir | 0 | 0 B | 2026-12-02 16:42:00 | 13 | 0 | empty unreferenced directory | none - retained |
| `var/mcp-boundary-final.log` | file | 1 | 0 B | 2026-10-04 21:02:49 | 72 | 0 | zero-byte unreferenced file | none - retained |
| `var/pki-validation` | dir | 0 | 0 B | 2026-10-12 19:14:21 | 64 | 0 | empty unreferenced directory | none - retained |
| `var/post-boot-pytest-zger4nfc` | dir | 0 | 0 B | 2026-12-04 07:31:37 | 12 | 0 | empty unreferenced directory | none - retained |
| `var/publish-review-2.err` | file | 1 | 0 B | 2026-10-10 17:02:44 | 66 | 0 | zero-byte unreferenced file | none - retained |
| `var/publish-review-20261010.err` | file | 1 | 0 B | 2026-10-10 16:31:03 | 66 | 0 | zero-byte unreferenced file | none - retained |
| `var/r1.json` | file | 1 | 0 B | 2026-09-25 13:24:23 | 82 | 0 | zero-byte unreferenced file | none - retained |
| `var/sol1-agy-baseline-0495db4362544096a12f935c42fd6cde` | dir | 0 | 0 B | 2026-12-01 10:53:40 | 15 | 0 | empty unreferenced directory | none - retained |
| `var/sol1-c3-dispatch.err.log` | file | 1 | 0 B | 2026-12-05 22:00:02 | 10 | 0 | zero-byte unreferenced file | none - retained |
| `var/sol1-c3-dispatch.out.log` | file | 1 | 0 B | 2026-12-05 22:00:02 | 10 | 0 | zero-byte unreferenced file | none - retained |
| `var/sol2-agy-pytest-fbfb02b839984e9288699b58349eeecc` | dir | 0 | 0 B | 2026-12-01 10:52:08 | 15 | 0 | empty unreferenced directory | none - retained |
| `var/test_err.log` | file | 1 | 0 B | 2026-11-13 11:25:42 | 33 | 0 | zero-byte unreferenced file | none - retained |
| `var/test_out.log` | file | 1 | 0 B | 2026-11-13 11:25:42 | 33 | 0 | zero-byte unreferenced file | none - retained |
| `var/tmp-snap.json` | file | 1 | 0 B | 2026-09-23 16:28:17 | 83 | 0 | zero-byte unreferenced file | none - retained |
| `var/virtual-chat-tmp-uploads` | dir | 0 | 0 B | 2026-12-05 08:33:07 | 11 | 0 | empty unreferenced directory | none - retained |

## 9. Bottom line

The recoverable posture is conservative: 2,716 of 2,855 inventory rows are outside Bucket 6 and carry current, active, evidence, unresolved, or historical value; the 139 Bucket-6 rows are only review candidates and remain retained. Any future cleanup must be a separate owner-approved lane with backup/export, preimage hashes, reference re-scanning, and post-action verification. This synthesis performed no cleanup.
