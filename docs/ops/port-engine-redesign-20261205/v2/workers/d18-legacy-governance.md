# D18 legacy governance — 50 BAT files and 25 scheduled tasks

**Verdict: DONE as a read-only governance/classification worker.** This run produced the complete classification JSON, a staged de-confliction/rollback plan, and this report. It disabled **0** scheduled tasks, deleted **0** files, stopped/restarted **0** processes, edited **0** product/source files, opened **0** secret files, and did not touch MAIN `18180-18182` or system Caddy `80/443`.

## Executed commands and artifacts

| Item | Evidence |
|---|---|
| Root BAT inventory | `Get-ChildItem -LiteralPath . -Filter *.bat -File` -> exit `0`, observed exactly `50`; machine receipt `var/port-engine-poc/v2/d18-legacy-governance/validation.json:5-9` |
| Scheduled-task readback | bounded `Get-ScheduledTask`/`Get-ScheduledTaskInfo` readback for the 25 d03 census names -> exit `0`, `25/25` present; machine receipt `validation.json:10-16`; sanitized artifact `var/port-engine-poc/v2/d18-legacy-governance/live-scheduled-task-readback.json` |
| Classification generator | `python -B var\port-engine-poc\v2\d18-legacy-governance\build_d18_classification.py` -> exit `0`; validation `allPassed=true` at `validation.json:60` |
| Complete JSON | `var/port-engine-poc/v2/d18-legacy-governance/d18-active-path-classification.json` (`4092` lines): BAT entries begin at `:98`, scheduled tasks at `:2197`, hazardous actors at `:3906`, separation summary at `:4020`, approval gate at `:4079` |
| Staged plan | `var/port-engine-poc/v2/d18-legacy-governance/d18-deconfliction-rollback-plan.md` (`94` lines) |

## Input cross-check scope

The classification consumed, without repeating their work, the inherited Wave-1 evidence: the original 50-BAT audit table at `data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:31-110`, the d03 25-task census at `docs/ops/port-engine-redesign-20261205/workers/d03-ps-bat-schedtask-deps.md:18-42`, the SOL03 BAT disposition table at `docs/ops/port-engine-redesign-20261205/sol03-integration.md:102-117`, and the SOL04 scheduled-task conflict analysis at `docs/ops/port-engine-redesign-20261205/sol04-recovery-perf.md:39-58`.

Fresh cross-checks in this worker:

- `configs/startup.json`: 32 service definitions, 26 enabled and 6 excluded; count validation `validation.json:50-53`.
- `configs/post-boot.d/*.json`: 8 JSON files, 12 extracted service/hub/singleton definitions; count validation `validation.json:24`, `:54`.
- `configs/post_boot_legacy_tasks.json` was used only as supplemental legacy-cutover evidence, not as an additional live-task census.
- d03 census rows found: `25/25`; validation `validation.json:21`.

## 50-BAT classification result

Machine validation confirms the SOL03-compatible totals **Keep 44 / Merge 2 / Archive 4** and all expected file names present (`validation.json:18-20`, `:27`, `:41-45`). Governance separation in the JSON:

| Bucket | Count / files | Evidence |
|---|---|---|
| Active canonical lifecycle path | 2: `Start-RAG.bat`, `ForceRestart-RAG.bat` | summary `d18-active-path-classification.json:4022-4026`; entries `:1587`, `:629` |
| Compatibility delegates / indirect entries | 4: `Close-RAG.bat`, `Port-Aware-Reload.bat`, `Start-Vibe.bat`, `Vibe.bat` | summary `d18-active-path-classification.json:4027-4031`; examples `Close-RAG` `:299`, `Vibe` `:2068` |
| Duplicate/hazardous root BAT actors | 0 | summary `d18-active-path-classification.json:4032-4033` |
| Archive-preserved disabled stubs | 4: `Agy-Auth.bat`, `Start-Agy-CLI-Yolo.bat`, `Start-Agy-CLI.bat`, `Start-Agy-GrokBot.bat` | summary `d18-active-path-classification.json:4034-4039`; first entry `:181` |
| Approved supporting paths | 40 utility/display/verification/build/monitor files | count `validation.json:37-40` |

Important nuance: **zero root BAT is classified as a duplicate/hazardous actor**, but `Port-Aware-Reload.bat` remains a high-risk legacy/conflicting compatibility delegate because its normal path delegates to the serialized bridge while the entrypoint is still outside the core deployment path. That distinction is preserved in its JSON entry at `d18-active-path-classification.json:1024`.

## 25 scheduled-task classification result

The fresh readback found all 25 census tasks present. `Demo1-ElevatedReload` is `Ready` with **zero triggers**, correcting the raw-count pitfall in the first transient artifact; the final artifact records `triggerCount=0` at `live-scheduled-task-readback.json:298`. Machine counts (`validation.json:46-49`):

| Bucket | Count | Tasks |
|---|---:|---|
| Active canonical path | 10 | `AWX-G2-Dev-Recovery`, `AWX-G2-Main-Recovery`, `AWX-PostBootRecovery`, `AWX-Preview-Refresh`, `AWX-HermesEnsure`, `AWX-HubsEnsure`, `AWX-RuleBreakerEnsure`, `OpenClaw Gateway`, `AWX-OAuthKeepalive`, `DevinDispatchWatch` |
| Active serialized duplicate | 5 | `GrokTelegramBridge-Recovery`, `AWX-Chat-Source-Refresh`, `AWX-G2-Main-Daily-Refresh`, `Demo1-ExistingService-AtLogon`, `DevinSubTick` |
| Compatibility delegate | 2 | `MemHub`, `GrokBot-RationaleHub` |
| Duplicate/hazardous actor | 6 | `MemHubWatchdog`, `Demo1-ElevatedReload`, `Hermes_Gateway`, `MemHubWaveRunner`, `TwinOllama-11435-3060`, `AWX_ChatGPT_OAuth_Keepalive` |
| Monitor or stop-only | 2 | `GrokBot-ZombieWatch-Watchdog`, `Demo1-StaleProcReaper` |

The exact lists are machine-readable at `d18-active-path-classification.json:4042-4077`.

### Duplicate/hazardous actors requiring the approval gate

| Actor | Why hazardous / duplicate | Fresh state evidence |
|---|---|---|
| `Demo1-ElevatedReload` | Manual legacy 18180 reload can stop Java/DevWatch before managed serialization; inherited evidence `d03-ps-bat-schedtask-deps.md:31`, `:60`, SOL04 `:53` | `Ready`, zero triggers, last result `7`: `live-scheduled-task-readback.json:298` |
| `TwinOllama-11435-3060` | Duplicate direct 11435 launcher despite the unified-owner descriptor marking it `disable-after-cutover` (`configs/post-boot.d/ollama.json:136-143`) | `Ready`, Logon trigger: `live-scheduled-task-readback.json:455` |
| `AWX_ChatGPT_OAuth_Keepalive` | Legacy cmd-wrapped OAuth keepalive overlaps the unified hidden owner; replacement metadata `configs/post-boot.d/oauth.json:67-82` | `Ready`, Time trigger: `live-scheduled-task-readback.json:500` |
| `MemHubWatchdog` | Can stop/start the MemHub task outside `Global\memhub-supervisor`; inherited evidence `d03-ps-bat-schedtask-deps.md:26`, `:69` | `Ready`, Time trigger: `live-scheduled-task-readback.json:187` |
| `Hermes_Gateway` | Direct CMD path lacks the verified pid-file/mutex guard of `AWX-HermesEnsure`; replacement contract `configs/post-boot.d/hermes.json:82-98` | `Running`, Logon trigger: `live-scheduled-task-readback.json:343` |
| `MemHubWaveRunner` | Direct Boot+Logon worker path bypasses hub-owner serialization; dependency/replacement evidence `configs/post-boot.d/hubs.json:83-111` | `Running`, overlapping Boot+Logon triggers: `live-scheduled-task-readback.json:388` |

`MemHub` and `GrokBot-RationaleHub` are lower-risk compatibility delegates, not immediate hazardous kills: both are live direct tasks, but `MemHub` uses the supervisor path and `GrokBot-RationaleHub` has health/reuse checks. Their consolidation remains approval-gated because overlapping trigger/task ownership is still real (`configs/post-boot.d/hubs.json:39-49`, `:70-81`, `:113-143`).

## Named non-scheduled hazard: `orphan_port_releaser.py`

`scripts/orphan_port_releaser.py --apply` is included as a hazardous actor even though it is neither a root BAT nor one of the 25 scheduled tasks. Its header targets `18180`/`18190`-class ports (`scripts/orphan_port_releaser.py:1-12`), live mode uses `taskkill /PID <pid> /F /T` (`scripts/orphan_port_releaser.py:71-83`), and `--apply` enables that live termination (`scripts/orphan_port_releaser.py:102-105`). The JSON therefore classifies it as a script-only critical kill path at `d18-active-path-classification.json:3908`. The correct governance action is zero deletion plus diagnostic-only treatment until a separate integration brief implements owner-delegated, ownership/lease/generation-checked stop behavior.

## Staged de-confliction and rollback plan

The complete proposal is `var/port-engine-poc/v2/d18-legacy-governance/d18-deconfliction-rollback-plan.md`. Its hard gate is explicit: **no live task disable without user approval naming the exact task/action/window** (`d18-deconfliction-rollback-plan.md:5-9`). The plan requires evidence freeze and XML export before approval (`:15-23`), canonical health gates before each approval request (`:28-39`), one-task-at-a-time execution (`:41-54`), observation after each action (`:56-64`), and per-task rollback constraints (`:66-79`).

Recommended order after approval:

1. `AWX_ChatGPT_OAuth_Keepalive` (no service port; auth duplication risk).
2. `Hermes_Gateway` (direct CMD duplicate).
3. `Demo1-ElevatedReload` (zero-trigger manual hazard; disabling prevents accidental use without interrupting an automatic loop).
4. `TwinOllama-11435-3060` (only after unified `11435` owner proof).
5. `MemHubWatchdog` (remove out-of-mutex stop/start authority).
6. `MemHubWaveRunner`, then `MemHub`, then optional `GrokBot-RationaleHub` (hub-by-hub only after owner proof).

No live execution of that order was performed here.

## Acceptance mapping

| Acceptance check | Result | Evidence |
|---|---|---|
| Complete 50-BAT + 25-task classification JSON in `var/port-engine-poc/v2/d18-legacy-governance/` | **PASS** | `d18-active-path-classification.json`; counts and `allPassed=true` at `validation.json:18-30`, `:60` |
| Staged de-confliction & rollback plan requiring user approval before live task disable | **PASS** | `d18-deconfliction-rollback-plan.md:5-9`, stages at `:15-64`, rollback matrix at `:66-79` |
| Report in `docs/ops/port-engine-redesign-20261205/v2/workers/d18-legacy-governance.md` | **PASS** | this file |

## NOT_RUN / boundaries

- Live task disable/enable/delete/export-for-change: **NOT_RUN** by design; only read-only scheduler inspection was run.
- Canonical endpoint health probes, OAuth receipt freshness evaluation, process-owner verification beyond sanitized task metadata, and any 18180/18190/Caddy mutation: **NOT_RUN**.
- Product-source conversion of `orphan_port_releaser.py` or legacy `start_rag_stack.ps1` fallback behavior: **NOT_RUN**; ownership belongs to the main integration lane.
