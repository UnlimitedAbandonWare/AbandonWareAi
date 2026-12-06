# D09 — Scripts, Tools & Scheduled Tasks Legacy 6-Tier Triage

- **Verdict**: analysis complete; no scheduler, source, or runtime state was mutated.
- **Matrix**: `var/synergy-amp-poc/d09-legacy-scripts-triage/legacy_matrix.json` (`awx.d09-legacy-scripts-triage.v1`). The matrix records input hashes, row-level caller/dependency proof, duplicate groups, protection flags, and limitations. `legacy_matrix.json:2`, `legacy_matrix.json:5-25`
- **Inputs actually analyzed**: 28 registry modules, 61 scheduled tasks, 1,614 root `scripts/*.py` files, and 15 top-level `tools/*` entries. `legacy_matrix.json:5-25`
- **Scan**: 3,228 text files / 953,701 lines across `scripts`, `tools`, `configs`, `.agents`, `.codex`, `.windsurf`, `.github`, and `docs`, plus scheduled-task action rows. Secret/token/credential-like filenames were not opened; only the count (25) is recorded. `legacy_matrix.json:71-84`

## 1. Six-tier model used

The operational tier is the decision axis. Each row also carries the six-label crosswalk used by `scripts/ecosystem_synergy_quantifier.py` (`CORE_KEEP_ENHANCE` through `ARCHIVE_OR_RETIRE_CANDIDATE`). `scripts/ecosystem_synergy_quantifier.py:38-45`, `legacy_matrix.json:59-70`

| Tier | Meaning in this report | Quantifier crosswalk |
|---:|---|---|
| 1 | Canonical active owner/runtime contract | `CORE_KEEP_ENHANCE` |
| 2 | Conditional utility, verification support, API/provider client, or on-demand CLI | `SYNERGY_AMPLIFY` when executable caller/config evidence is strong, otherwise `ON_DEMAND_ONLY` |
| 3 | Compatibility facade whose implementation moved elsewhere | `IMPROVE_THEN_REEVALUATE` |
| 4 | Emergency recovery, watchdog, backup, auth-recovery, or integrity control | normally `CORE_KEEP_ENHANCE`; nonzero-result attention rows become `IMPROVE_THEN_REEVALUATE` |
| 5 | Duplicate/overlap candidate requiring replacement-equivalence and consumer proof before consolidation | `CONSOLIDATE_DUPLICATE` |
| 6 | Disabled, expired, cancelled, or explicitly deprecated archive | `ARCHIVE_OR_RETIRE_CANDIDATE` |

## 2. Inventory counts

| Inventory | T1 | T2 | T3 | T4 | T5 | T6 | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| Registry modules | 11 | 0 | 3 | 0 | 0 | 14 | 28 |
| Scheduled tasks | 5 | 12 | 0 | 20 | 7 | 17 | 61 |
| Root scripts | 10 | 1507 | 0 | 72 | 16 | 9 | 1614 |
| Tools | 2 | 8 | 0 | 2 | 2 | 1 | 15 |

Evidence: `legacy_matrix.json:86-139`. The zero T3 count in root scripts is expected rather than a missing scan: the registry's compatibility facades live under `scripts/orch/`, not the requested root `scripts/*.py` inventory, and are represented in registry rows. `configs/orchestration-legacy-registry.json:98-113`, `legacy_matrix.json:102526-102530`

Protection overlay counts: 73 recovery-pattern scripts, 125 provider/API-pattern scripts, 20 recovery-pattern tasks, 6 provider/API-pattern tasks, and 1 independent integrity task. These are protective flags, not deletion permissions. `legacy_matrix.json:131-137`

## 3. Duplicate/superseded findings

1. **OAuth keepalive duplication — T5 for the two legacy triggers, T1 for the canonical owner.** The snapshot has all three OAuth-related tasks Ready: `awx-oauth-refresh-aef5b5fde3` at `var/session-evidence/scheduled_tasks_snapshot_20261206.json:585`, canonical `AWX-OAuthKeepalive` at `:606`, and `AWX_ChatGPT_OAuth_Keepalive` at `:777`. The post-boot drop-in names a single hidden owner and says it replaces the legacy task, limited refresh task, and Startup shortcut. `configs/post-boot.d/oauth.json:9`, `configs/post-boot.d/oauth.json:17-20`, `configs/post-boot.d/oauth.json:67-81`. Action: preserve the canonical keepalive; verify redacted receipt coverage; only then disable/quarantine the two legacy triggers. Never open credential files. `configs/post-boot.d/oauth.json:52-60`, `legacy_matrix.json:4100-4117`
2. **`GrokBot-Devin10-SOL3-AutoChain` — T5, drain then migrate new intake only.** It is Ready with last result 0 and invokes `auto-chain.ps1`. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:1033-1052`. That script implements an inbox → Devin pool → SOL confirm chain. `C:/Users/nninn/grokbot-tools/agent-pool/auto-chain.ps1:3-10`, `auto-chain.ps1:97-113`. The registry instead makes `devin_fleet_orchestrate.py` and `devin_fleet_progress.py` the canonical managed fleet and now explicitly marks the AutoChain task deprecated after draining active run IDs. `configs/orchestration-legacy-registry.json:68-77`, `configs/orchestration-legacy-registry.json:206-209`. Action: harvest in-flight run IDs; do not delete the chain or start a parallel owner. `legacy_matrix.json:4120-4135`
3. **Duplicate legacy orchestrators — T6.** `devin_fleet_sol62_orchestrator.py`, `devin_4x_orchestrator.py`, `devin_codex_spooler_orchestrator.py`, `meo_orchestrator.py`, `stochastic_evolution_orchestrator.py`, and `uam_mimic_orchestrator.py` are explicitly `DEPRECATED_HISTORICAL` with named replacements. `configs/orchestration-legacy-registry.json:140-173`, `legacy_matrix.json:4153-4171`. Action: no new routes; retain only offline regression/historical evidence.
4. **GrokFleet disabled scheduler family — T6.** Twelve `AWX-GrokFleet-*` tasks share `grok_fleet_schedule.ps1` with different `TaskId` values and are all Disabled. First/last row evidence: `var/session-evidence/scheduled_tasks_snapshot_20261206.json:279`, `:521`; group evidence `legacy_matrix.json:4174-4196`. Action: archive; do not re-enable without a new owner brief.
5. **Timestamped disabled RAG limited run-stacks — T6.** Both run-stack tasks are disabled; one has last result 1. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:671`, `:692`, `legacy_matrix.json:4199-4209`. Action: historical evidence only.
6. **Expired G2 learning schedule — T6 even though still Ready.** The task invokes `scripts/tool_learning_rag.py g2-cycle --launch`. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:756-774`. The implementation's `G2_END` is 2026-12-01 KST and the cycle returns `EXPIRED` after that boundary. `scripts/tool_learning_rag.py:924`, `scripts/tool_learning_rag.py:1212-1213`. Action: exclude new dispatches; keep evidence.
7. **PC audit/digest overlap — T5 for audit+digest only.** `DEMO1PcAudit` and `DEMO1PcDigest` call the same `audit.py` with different arguments; `DEMO1PcJanitor` is a separate mutating cleanup path and must not be merged into read-only audit without explicit destructive-boundary proof. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:905`, `:926`, `:947`, `legacy_matrix.json:4212-4225`
8. **Rationale pipeline overlap — T5 for hourly/Codex queue, keep the running hub until ownership proof.** Rows are Ready/Ready/Running respectively. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:1077`, `:1099`, `:1121`, `legacy_matrix.json:4228-4240`
9. **H2 artifacts — T5, not a proven binary duplicate.** `tools/h2-2.2.224.jar` is a binary artifact, while `tools/h2.jar` is currently inventory-visible as a directory/placeholder rather than a readable duplicate jar. A prior H2 export manifest points at the Gradle-cache H2 2.2.224 jar. `var/meta-display-db/export/from-20260923-133625/manifest.json:6`, `legacy_matrix.json:4243-4254`. Action: verify consumers/packaging before consolidation.

## 4. Protected rows that must not be treated as ordinary duplicates

- **Recovery/watchdogs stay T4.** Examples: `AWX-PostBootRecovery` (`var/session-evidence/scheduled_tasks_snapshot_20261206.json:628`), `AWX-G2-Main-Recovery` (`:257`), `GrokTelegramBridge-Recovery` (`:1292`), `Demo1-StaleProcReaper`, Hermes/Hubs ensure, and desktop recovery paths. Their matrix rows carry `protection.emergencyRecovery=true`. `legacy_matrix.json:2047-4096`
- **`GrokBot-HashVerify` is T4 despite `lastTaskResult=1`.** The nonzero result is an owner-review signal, not evidence that independent integrity verification is disposable. The snapshot row is `var/session-evidence/scheduled_tasks_snapshot_20261206.json:1055-1073`; the implementation verifies against a rolling baseline and only then rotates it. `C:/Users/nninn/grokbot-tools/hashverify/hv_auto.py:182-192`. Overlap with postimage gates remains unproven until target, baseline, and report scopes match. `legacy_matrix.json:4138-4150`
- **`Demo1-ElevatedReload` is also protected but attention-required** because it is Ready with last result 7. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:819`. It remains T4 because it is a recovery path, but the owner should diagnose before any consolidation.
- **Provider/API/client tooling remains protected.** The matrix flags 125 provider/API-pattern scripts and 6 provider/API-pattern tasks; these rows must fail soft under existing owners rather than gaining new fallback routes. `legacy_matrix.json:131-136`
- **`tools/lens_visual_check` is T1 verification tooling**, because the lens rule requires real 600x600 render evidence for Meta Display changes. `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md:12-18`, `legacy_matrix.json:101688-102525`
- **Canonical orchestration remains T1.** The registry names the main continuous engine, MCP/hook, central coordinator, canonical Devin orchestrator/progress engine, dynamic `orch/dyn`, and `orch/eye` as active canonical rows. `configs/orchestration-legacy-registry.json:50-95`

## 5. Script/tool inventory interpretation

- Root script rows are deliberately conservative: 1,507 rows are T2 because they are tests, bounded CLIs, libraries, provider clients, or utilities with no proof of being superseded. This is **not** a claim that every one is actively used; it means the bounded scan did not prove archive eligibility. `legacy_matrix.json:109-119`, `legacy_matrix.json:102526-102530`
- Eight non-test root scripts are T5 archive/consolidation candidates: `_archive_stale_bak.py`, `agent_archive.py`, `batch10_supervisor.py`, `codex_thread_spooler.py`, `db_migration_ledger.py`, `failure_archive.py`, `fleet_orchestrator_watcher.py`, and `vibe_autonomous_away_orchestrator.py`. Their row-level caller samples are in `legacy_matrix.json:4257-101687`.
- Six non-test root scripts are T6 because the registry explicitly deprecates them; three deprecated-target test files inherit T6 as offline regression evidence. `legacy_matrix.json:109-119`
- Test files are classified as `test-support`, not runtime duplicates. Where the implementation target is canonical/conditional, the test remains T2; where the target is compat/recovery/archive, the test follows that evidence role. `legacy_matrix.json:4257-101687`
- Tool rows are top-level `tools/*` entries. Directory rows summarize recursive file counts and representative files without opening binary artifacts. `legacy_matrix.json:101688-102525`

## 6. Limits and required next verification

1. Static caller evidence is not runtime reachability proof; destructive action still requires owner/process verification. `legacy_matrix.json:102526-102528`
2. Tier 5 is **verify-then-consolidate**, never delete-now. This applies especially to OAuth, AutoChain, PC audit/digest, rationale schedules, H2 artifacts, and unreferenced one-off scripts. `legacy_matrix.json:71-75`
3. Secret/token/credential-like filenames were skipped count-only (25), so OAuth/security helper rows can have fewer static caller references; scheduler/config evidence is used instead. `legacy_matrix.json:76-84`, `legacy_matrix.json:102530`
4. The two Running tasks with result `267009` (`GrokBot-RationaleHub`, `GrokBotMouseNudge`) are treated as running/incomplete observations, not proof of failure. `var/session-evidence/scheduled_tasks_snapshot_20261206.json:1121`, `:1249`
5. No Gradle build, server restart, scheduler change, git write, or provider call was part of this read/analysis-only worker brief.
