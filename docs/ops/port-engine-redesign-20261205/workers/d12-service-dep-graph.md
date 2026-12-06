# D12 — service dependency graph from existing graph/registry artifacts

Date: 2026-12-05 KST. Scope: read-only analysis of `configs/startup.json`, `configs/shared_vision_domains.json`, `configs/orchestration-zones.yaml`, `scripts/port_reload/port_registry.json`, and `scripts/port_reload/lanes/*.ps1`. No service was touched.

## Verdict

**GAP.** The existing artifacts collectively contain a service inventory, startup ordering, one hard `dependsOn` edge, several indirect proxy/serving/conflict/restart-delegation relationships, and a separate change-impact graph. They do **not** already express a sufficient machine-readable service dependency graph across server, workers, MCP, models, Caddy, watchdog/recovery, and agents.

Minimal addition proven by the gaps below: add **one canonical typed edge-list field** (for example `dependencyEdges`) to the active startup/service-registry composite, while continuing to populate the existing `dependsOn` arrays for hard readiness dependencies. Do not create a new orchestrator or duplicate hand-maintained graphs in every file.

## Input boundary and overlapping fleet inputs

- The directive requires WP1 workers to cite overlapping fleet outputs and not repeat their analysis (`docs/ops/port-engine-redesign-20261205/DIRECTIVE_CODEX.md:68-71`); SOL-03 specifically consumes D09/D11/D12 for Spring/Caddy/Python/MCP integration (`docs/ops/port-engine-redesign-20261205/DIRECTIVE_CODEX.md:60-63`).
- `startup.json` is a post-boot manifest with drop-in loading enabled (`configs/startup.json:6-12`), a recovery task (`configs/startup.json:20-45`), phases (`configs/startup.json:46-55`), tiers (`configs/startup.json:56-82`), and a 32-entry service array beginning at `configs/startup.json:106`.
- The active runner additionally loads enabled service drop-ins from `configs/post-boot.d` then `configs/startup.d` (`scripts/post_boot_recover.py:256-286`) and appends non-duplicate drop-ins to the base specs (`scripts/post_boot_recover.py:2011-2020`). Those adjacent drop-ins were inspected only to avoid a false negative; they do not close the gaps.
- Overlapping fleet evidence consumed, not repeated:
  - `agy-5f92dfe3` D13 is fleet-PASS and maps the current canonical 18180 control plane plus stale/conflicting restart documentation (`data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:7-14`, `:151-153`).
  - `agy-8e4160d3` D09 is fleet-PASS and maps scheduler/runtime ownership; it found structural duplicate restart entrypoints converging on serialized owners, not concurrent owners (`data/agent-handoff/devin-sub/20261205-193641-read-only-devin-09-sol-03-map-po-e9971d/result.md:24-35`, `:54-58`).
  - `agy-e310ed71` D09 is fleet-PASS for coordination/lease hazards (`data/agent-handoff/devin-sub/20261205-163624-read-only-devin-09-audit-inter-a-bfb205/result.md:9-14`); D18 is fleet-PASS for late-writer/quarantine evidence (`data/agent-handoff/devin-sub/20261205-191432-read-only-devin-18-verify-failur-0f678b/result.md:41-49`).
  - `agy-5f92dfe3` D12 fallback self-reports DONE (`data/agent-handoff/devin-fleet/sol62-fallback/agy-5f92dfe3d6ea7d911ac58164/fc-4f6d9f63ed6e3066-d12-mcp-script-consolidation-map/result.md:1-4`) but the fleet marks it `FAIL` with `sol2_verify_FAIL` (`data/agent-handoff/devin-fleet/agy-5f92dfe3d6ea7d911ac58164.fleet-progress.json:538-629`), so it is not relied on as verified evidence here.
  - `agy-5f92dfe3` D14 fallback self-reports DONE (`data/agent-handoff/devin-fleet/sol62-fallback/agy-5f92dfe3d6ea7d911ac58164/fc-4f6d9f63ed6e3066-d14-runtime-lifecycle-hygiene/result.md:1-4`) but remains `SOL_DELIVERY_HOLD`/`REVIEW_UNCONFIRMED` (`data/agent-handoff/devin-fleet/agy-5f92dfe3d6ea7d911ac58164.fleet-progress.json:631-668`), so it is treated as unverified input only.

## Artifact capability matrix

| Artifact | What it already expresses | Evidence | Dependency limitation |
|---|---|---|---|
| `configs/startup.json` | Service inventory, phase/order/tier, ports, health, launcher, network/auth conditions, and a `dependsOn` field. | Phases `configs/startup.json:46-55`; phase details `:1581-1628`; service array starts `:106`. | 32 services but only one non-empty `dependsOn`; command scan -> exit 0 produced `services=32 nonemptyDependsOn=1` (`memhub-waverunner -> memhub`). |
| `configs/post-boot.d` / `startup.d` adjacent drop-ins | Same style of service/hub metadata; duplicates the MemHub WaveRunner dependency. | `configs/post-boot.d/hubs.json:53-63`, `:84-94`. | Still only one logical hard dependency; the hub controller consumes it, but the generic service drop-in path does not (gap 9). |
| `configs/shared_vision_domains.json` | Nine domain-level `impactsEdges` groups for change impact/blast radius. | `configs/shared_vision_domains.json:39-43`, `:76-81`, `:116-121`, `:155-162`, `:187-195`, `:222-226`, `:254-257`, `:287-291`, `:323-326`. | These are source/config change-impact edges, not runtime readiness/upstream/restart dependencies; no Caddy, MCP endpoint, watchdog, or individual agent nodes. |
| `configs/orchestration-zones.yaml` | Mutability zones, protected files, tuning boundaries, experimental promotion gates. | `configs/orchestration-zones.yaml:6-14`, `:40-48`, `:66-77`. | Keyword scan -> exit 0 found `dependsOn/dependencies/upstream/impactsEdges` count 0 in this file. |
| `scripts/port_reload/port_registry.json` | Nine service port/owner/restart-policy/health entries. | Schema/generated/source at `scripts/port_reload/port_registry.json:1-5`; entries `:7-115`. | Keyword scan -> exit 0 found no `dependsOn`, `dependencies`, `upstream`, or `impactsEdges`; command scan -> exit 0: 9 registry ids vs 26 enabled startup services, exact-id intersection only `memhub,rationale-hub`. |
| `scripts/port_reload/lanes/*.ps1` | Operational lane behavior: observation, restart delegation, restart arbitration, static serving, and port-conflict handling. | Llm lane `scripts/port_reload/lanes/LlmRagLane.ps1:1-7`; Meta lane `scripts/port_reload/lanes/MetaDisplayLane.ps1:1-13`; G2 lane `scripts/port_reload/lanes/G2Lane.ps1:1-24`. | Lane logic hard-codes relationships in executable PowerShell rather than a declarative dependency graph. |

## Dependency/relationship edge list present today

Edge semantics are preserved exactly as the artifacts encode them. `impact` edges are **not** runtime dependencies; they are included because they are the only graph-like edges in `shared_vision_domains.json`.

### Runtime/orchestration edges explicitly or indirectly present

| # | Edge | Type today | Evidence |
|---:|---|---|---|
| R1 | `AWX-PostBootRecovery` -> `scripts/post_boot_recover.py` | scheduled recovery launcher | `configs/startup.json:20-29` |
| R2 | `network_auth`/`locks_ports` -> `services` -> `bridges` -> `health` -> `resume` | startup phase ordering, not service readiness | `configs/startup.json:46-55`, `:1592-1620` |
| R3 | `memhub-waverunner` -> `memhub` | hard `dependsOn` / requires healthy MemHub | `configs/startup.json:1135-1144`, `:1164-1185`; duplicate adjacent evidence `configs/post-boot.d/hubs.json:84-94` |
| R4 | `caddy-https` -> `meta-display-spring` (alias `spring-main`) | reverse-proxy upstream implicit in owner text | `scripts/port_reload/port_registry.json:7-8`, `:46-48`; startup ids/ports `configs/startup.json:108-120`, `:172-183` |
| R5 | `g2-display-static` -> `meta-display-spring` | static assets served by Spring | `scripts/port_reload/port_registry.json:82-91`; lane confirmation `scripts/port_reload/lanes/G2Lane.ps1:3-6`, `:18-21` |
| R6 | `g2-preview-18790` <-> `memhub` | same-port conflict / foreign-owner block | `scripts/port_reload/port_registry.json:58-79`; `scripts/port_reload/lanes/G2Lane.ps1:7-10`, `:253-268` |
| R7 | `awx-mcp-http` -X-> `caddy-gateway` port 80 | conflict avoidance / negative claim, not dependency | `configs/startup.json:969-995`; stronger adjacent invariant `configs/post-boot.d/awx-mcp.json:81-91` |
| R8 | `LlmRagLane` -> `ollama-llm` | read-only health observation of external model endpoint | `scripts/port_reload/lanes/LlmRagLane.ps1:3-6`, `:82-86`, `:160-174`; registry `scripts/port_reload/port_registry.json:22-31` |
| R9 | `LlmRagLane` -> `MetaDisplayLane` | Spring restart delegation | `scripts/port_reload/lanes/LlmRagLane.ps1:5-6`, `:167-169` |
| R10 | `MetaDisplayLane` -> `ForceRestart-RAG.bat` / `Request-Reload.ps1` | restart execution delegation | `scripts/port_reload/lanes/MetaDisplayLane.ps1:1-4`, `:267-300` |
| R11 | `MetaDisplayLane` -> `dev_reload_watch` | restart arbitration / no double restart | `scripts/port_reload/lanes/MetaDisplayLane.ps1:216-219` |
| R12 | `grok-bot` -> network+auth | environmental precondition | `configs/startup.json:391-399`, `:418-427` |
| R13 | `codex-desktop` -> network+auth | environmental precondition | `configs/startup.json:431-439`, `:454-464` |
| R14 | `devin` -> network+auth | environmental precondition | `configs/startup.json:468-476`, `:499-505` |
| R15 | `grok-telegram-bridge` -> network+auth | environmental precondition | `configs/startup.json:508-516`, `:541-547` |
| R16 | `devin-dispatch-watch` -> network+auth | environmental precondition | `configs/startup.json:566-574`, `:593-608` |
| R17 | `devin-sub-tick` -> network+auth | environmental precondition | `configs/startup.json:617-625`, `:644-654` |
| R18 | `hermes-gateway` -> network+auth | environmental precondition | `configs/startup.json:663-671`, `:687-693` |
| R19 | `uaw-autolearn` -> network+auth | environmental precondition | `configs/startup.json:1021-1029`, `:1045-1051` |
| R20 | `exa-mcp` -> network+auth | environmental precondition | `configs/startup.json:1071-1079`, `:1090-1093` |
| R21 | `playwright` -> network (not auth) | environmental precondition | `configs/startup.json:1103-1111`, `:1122-1125` |

### Change-impact edges present in `shared_vision_domains.json` (not runtime dependencies)

| # | Impact edge group | Evidence |
|---:|---|---|
| S1 | `rag-chat-core` impacts `rag-runtime-18180`, `mrbd-display`, `g2-runtime` | `configs/shared_vision_domains.json:39-43` |
| S2 | `rag-prompt-llm` impacts `rag-chat-core`, `rag-runtime-18180`, `mrbd-display`, `g2-runtime` | `configs/shared_vision_domains.json:76-81` |
| S3 | `rag-search-providers` impacts `rag-chat-core`, `rag-runtime-18180`, `mrbd-display`, `g2-runtime` | `configs/shared_vision_domains.json:116-121` |
| S4 | `rag-spring-config` impacts `rag-runtime-18180`, `rag-chat-core`, `rag-prompt-llm`, `rag-search-providers`, `mrbd-display`, `g2-runtime` | `configs/shared_vision_domains.json:155-162` |
| S5 | `gradle-deps` impacts `rag-runtime-18180`, `rag-chat-core`, `rag-prompt-llm`, `rag-search-providers`, `rag-spring-config`, `mrbd-display`, `g2-runtime` | `configs/shared_vision_domains.json:187-195` |
| S6 | `rag-runtime-18180` impacts `rag-chat-core`, `mrbd-display`, `g2-runtime` | `configs/shared_vision_domains.json:222-226` |
| S7 | `mrbd-display` impacts `rag-chat-core`, `rag-runtime-18180` | `configs/shared_vision_domains.json:254-257` |
| S8 | `g2-runtime` impacts `rag-runtime-18180`, `rag-chat-core`, `mrbd-display` | `configs/shared_vision_domains.json:287-291` |
| S9 | `coord-orchestration` impacts `rag-runtime-18180`, `gradle-deps` | `configs/shared_vision_domains.json:323-326` |

## Proven gaps

1. **Hard service dependencies are almost entirely absent.** `startup.json` has 32 services but only one non-empty `dependsOn` (command scan -> exit 0: `services=32 nonemptyDependsOn=1`). Examples with explicit empty arrays include `spring-main` (`configs/startup.json:108-115`), `caddy-gateway` (`:172-179`), `ollama-embed-11435` (`:234-241`), `spring-dev` (`:334-341`), `awx-mcp-http` (`:969-976`), `exa-mcp` (`:1071-1078`), and the agent/bridge rows (`:391-399`, `:468-476`, `:566-574`, `:617-625`).
2. **Caddy's real upstream is outside the startup dependency model.** `caddy-gateway` has `dependsOn: []` (`configs/startup.json:172-179`) even though the registry states that Caddy reverse-proxies to `127.0.0.1:18180` (`scripts/port_reload/port_registry.json:46-48`) and `meta-display-spring` owns 18180 (`scripts/port_reload/port_registry.json:7-8`). Phase/order (`configs/startup.json:175-180`) is only ordering evidence, not a readiness dependency.
3. **Server-to-model dependency is not represented.** Startup has three Ollama endpoints (`configs/startup.json:234-241`, `:865-872`, `:917-924`) and the tier1 description mentions a critical local model endpoint (`configs/startup.json:56-61`), but `spring-main` is empty at `configs/startup.json:115`; the LLM lane only observes `ollama-llm` and never encodes whether Spring requires it (`scripts/port_reload/lanes/LlmRagLane.ps1:3-6`, `:160-174`).
4. **MCP producer/consumer dependencies are absent.** `awx-mcp-http` is explicit only about not claiming Caddy's port 80 (`configs/startup.json:969-995`; `configs/post-boot.d/awx-mcp.json:81-91`); it has `dependsOn: []` (`configs/startup.json:976`). `exa-mcp` is a task-scoped helper with `dependsOn: []` (`configs/startup.json:1071-1093`). No artifact declares which server/agent/worker consumes which MCP endpoint.
5. **Watchdog/agent control-plane edges are absent.** Devin recovery notes say worker creation remains owned by `devin_dispatch/devin_sub` (`configs/startup.json:477-484`), but `devin`, `devin-dispatch-watch`, and `devin-sub-tick` all have empty dependencies (`configs/startup.json:475`, `:573`, `:624`). Grok coordination rows likewise have empty dependencies (`configs/startup.json:398`, `:515`).
6. **Worker/task dependencies are absent.** `uaw-autolearn`, `exa-mcp`, `playwright`, `hashverify`, `sandboxdoctor`, `mouse-nudge`, and `doc-refresh` all have empty `dependsOn` arrays (`configs/startup.json:1028`, `:1078`, `:1110`, `:1195`, `:1238`, `:1292`, `:1334`). Network/auth conditions exist for some rows, but they do not identify the service that satisfies the condition (for example `oauth-keepalive`).
7. **Edge types cannot be represented by the current bare field.** Today's evidence includes readiness (`dependsOn`), upstream proxying, static-serving, port conflict, observation, restart delegation, restart arbitration, and change impact. A bare string array cannot distinguish these semantics; examples span `configs/startup.json:1142-1144`, `scripts/port_reload/port_registry.json:46-48`, `:82-91`, and `scripts/port_reload/lanes/MetaDisplayLane.ps1:216-219`.
8. **Canonical node IDs drift across artifacts.** The same main server appears as `spring-main` (`configs/startup.json:108`), `meta-display-spring` (`scripts/port_reload/port_registry.json:7`), and `rag-backend-18180` in the active runner (`scripts/post_boot_recover.py:292-295`). MemHub appears as `memhub` in startup (`configs/startup.json:766`) but `MemHub` in the hub drop-in (`configs/post-boot.d/hubs.json:53-55`). Exact-ID scan -> exit 0: only `memhub,rationale-hub` intersect between enabled startup services and port-registry services; 24 enabled startup ids are absent from the registry by exact id.
9. **Dependency consumption is fragmented rather than graph-wide.** The hub controller does consume hub `dependsOn`: it validates unknown dependency names (`scripts/post_boot_hubs_ctl.ps1:340-345`), topologically orders hubs (`scripts/post_boot_hubs_ctl.ps1:348-366`), and checks dependency health (`scripts/post_boot_hubs_ctl.ps1:1190-1203`). In contrast, the generic service-drop-in runtime `ServiceSpec` has no dependency field (`scripts/post_boot_recover.py:73-91`) and `_dropin_spec` constructs the spec without reading `dependsOn` (`scripts/post_boot_recover.py:210-237`) even though the loader reads service drop-ins (`scripts/post_boot_recover.py:256-286`, `:2011-2020`). Thus the one logical hard dependency is operational only in the hub lane, not as a general service graph mechanism.
10. **The port registry is too narrow to be the graph SSOT today.** It has 9 services (`scripts/port_reload/port_registry.json:5-115`) versus 26 enabled startup services (command scan -> exit 0), and its generated date is 2026-11-10 (`scripts/port_reload/port_registry.json:1-4`). It lacks MCP HTTP, agent control planes, watchdog/recovery rows, most workers, and the OAuth keepalive node.
11. **`orchestration-zones.yaml` is not a runtime graph.** It defines change-control zones and protected paths such as orchestration scripts (`configs/orchestration-zones.yaml:6-29`) plus invariants (`:30-38`), not service readiness/upstream relationships.
12. **`shared_vision_domains.json` is an impact graph, not a dependency graph.** Its domain nodes and `impactsEdges` describe what source/config changes affect (`configs/shared_vision_domains.json:293-326` for orchestration; `:197-226` for runtime). They do not encode whether a service must be healthy before another starts, nor do they include Caddy/MCP/watchdog/individual agents as nodes.

## Minimal field addition proposal

Do not replace the existing artifacts and do not build a new orchestration framework. Add one canonical typed edge list to the active startup/service-registry composite and make the runner consume it:

```json
"dependencyEdges": [
  {
    "from": "caddy-gateway",
    "to": "spring-main",
    "kind": "upstream",
    "requiresHealthy": true,
    "effect": "hold-start-or-mark-degraded"
  }
]
```

Minimum viable keys are `from`, `to`, and `kind`; `requiresHealthy` and `effect` are the smallest operational additions needed for port-engine decisions. Recommended `kind` values from the proven edge types: `readiness`, `upstream`, `served-by`, `conflicts-with`, `observes`, `restart-owner`, `restart-delegation`, `restart-arbitration`, `impact`.

Population rule:

- Keep using existing `dependsOn` for hard readiness edges where a bare string is enough (for example `memhub-waverunner -> memhub`).
- Use `dependencyEdges` for typed relationships that bare `dependsOn` cannot represent.
- Canonicalize node IDs once (`spring-main` as the startup id, with aliases recorded rather than divergent node identities) and generate any registry projections from that single edge list rather than hand-editing parallel graphs.
- Initial edges to populate, already evidenced above: R3-R11 plus explicit server/model edges only after a separate runtime-truth check proves which Ollama endpoint each server path actually requires.

## Acceptance conclusion

- Acceptance 1: PASS — the edge list above is built only from existing files and carries file:line evidence per edge.
- Acceptance 2: PASS — the gap list above enumerates dependencies not representable or not represented today.
- Acceptance 3: PASS — verdict is **GAP** with the minimal `dependencyEdges` field addition above.
