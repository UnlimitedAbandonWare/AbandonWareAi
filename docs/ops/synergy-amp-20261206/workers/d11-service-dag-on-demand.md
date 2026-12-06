# D11 dependency-ordered service and MCP recovery vs on-demand separation

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0.

## Verdict

**Strict separation as phrased in the brief is not confirmed.** The current tree has strong duplicate-spawn guards, and the MCP/Ollama/OpenClaw Tier-3 descriptors are observe-only when untargeted. However, `spring-dev` on 18190 and `rule-breaker` are not Tier-3/4 on-demand services in the active post-boot recovery path: both are always evaluated recovery lanes (`rule-breaker` is explicitly `tier2_high`). In addition, `post_boot_recover.py` enforces the phase DAG but does not consume service-level `dependsOn` edges.

The isolated harness completed 8/8 characterization tests with no failures. Its strict mode exited 2 because it found three separation contradictions and two warnings. Evidence: `var/synergy-amp-poc/d11-service-dag-on-demand/test-results.json:1-52`, `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:3-28`, `var/synergy-amp-poc/d11-service-dag-on-demand/run-normal.log:1`, `var/synergy-amp-poc/d11-service-dag-on-demand/run-strict.log:1`.

## What is correctly separated

- The always-loaded critical port lanes are Caddy 443, RAG 18180, and Ollama embedding 11435 in `scripts/post_boot_recover.py:292-294`. OAuth keepalive is also always loaded at `scripts/post_boot_recover.py:299`, while its declarative drop-in says Tier 1 at `configs/post-boot.d/oauth.json:6`.
- Tier definitions in the master startup manifest say Tier 1 is `always-recover`, Tier 3 is `probe-or-start-on-demand`, and Tier 4 is `run-only-when-task-requires`: `configs/startup.json:56-80`.
- AWX MCP HTTP is Tier 3/on-demand on loopback 8765, not port 80/443, with mutex and listener reuse metadata: `configs/post-boot.d/awx-mcp.json:6-17`, `configs/post-boot.d/awx-mcp.json:76-80`.
- Unified Ollama marks only 11435 as default/critical and 11434/11438 as on-demand: `configs/post-boot.d/ollama.json:56-67`, endpoint tiers at `configs/post-boot.d/ollama.json:69-117`, and owner-reuse/never-kill readiness at `configs/post-boot.d/ollama.json:118-127`.
- OpenClaw is Tier 3/on-demand with verified live-PID reuse and IgnoreNew task metadata: `configs/post-boot.d/openclaw.json:8-13`, `configs/post-boot.d/openclaw.json:80-88`, `configs/post-boot.d/openclaw.json:103-115`.
- In the measured runtime catalog, all four expected on-demand rows (`awx-mcp-http`, `Ollama-11434`, `Ollama-11438`, `openclaw-gateway`) were `tier3_on_demand`, `startPolicy=on-demand`, and `observeOnly=true`: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:73-98`, `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:112-124`, `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:239-252`.

## Contradictions to the requested strict separation

1. **18190 is not Tier-3/4 on-demand.** `spring-dev` is a default `post_boot_recover.py` service on port 18190 at `scripts/post_boot_recover.py:295`; `configs/startup.json:334-341` explicitly classifies it `tier2_high` with `attach-if-alive-else-start`. The env-session characterization row stayed `down`/tier 2 rather than `on_demand_inactive`: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:318-329`.
2. **Rule Breaker is not Tier-3/4 on-demand.** Its post-boot descriptor is `tier2_high` and owns 18290/11437/11438: `configs/post-boot.d/rule-breaker.json:3-11`. In the runtime catalog it is `observeOnly=false`; a down fixture caused exactly one canonical launcher invocation in the isolated runner: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:266-280`, `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:376-382`.
3. **Service-level dependency ordering is not consumed by the post-boot runtime.** `post_boot_recover.py` has the phase DAG `boot_id -> env -> network_auth -> locks_ports -> services -> bridges -> health -> resume` at `scripts/post_boot_recover.py:34`, but its `ServiceSpec` fields end at `http_path` with no dependency field (`scripts/post_boot_recover.py:73-91`). The service loop iterates specs in input order at `scripts/post_boot_recover.py:1664-1742` and stage execution simply calls that loop for `services` then `bridges` at `scripts/post_boot_recover.py:2103-2111`.
4. The dependency-aware manifest layer is separate: `startup_manifest.py` reads `configs/startup.json` plus `configs/startup.d` only (`scripts/startup_manifest.py:426-444`) and performs topological dependency validation at `scripts/startup_manifest.py:462-522`. The actual manifest validates, but its source list contains no `post-boot.d` file: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:425-459`.
5. Fixture proof: `startup_manifest.py` ordered `parent-service` before `child-service`, while `post_boot_recover.py` loaded and launched `child-first` before `parent-second` despite the child declaring `dependsOn=['parent-second']`: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:360-375`, `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:461-464`.

## Duplicate-process prevention evidence

- `env_session_ensure.py` is a bounded probe and spawns at most one detached watchdog recovery child only when a down row exists and the recovery lock is not held: `scripts/env_session_ensure.py:773-827`, detached spawn construction at `scripts/env_session_ensure.py:716-740`.
- `post_boot_recover.py` serializes mutation through `recover.lock`; the isolated nested process exited 3 with `ALREADY_RUNNING`/`single-instance-lock-held`: `scripts/post_boot_recover.py:385-424`, measurement at `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:413-418`.
- A healthy service is attached before any launch and consumes no retry budget: `scripts/post_boot_recover.py:1710-1714`. Observe-only rows are classified before mutation at `scripts/post_boot_recover.py:1678-1683`. The harness recorded zero runner calls for a healthy active service and for untargeted AWX MCP: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:419-424`.
- Config-level single-instance contracts are present for AWX MCP, unified Ollama, OpenClaw, and OAuth: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:383-412`.
- Rule Breaker's own launcher adds a global mutex and exclusive lock (`scripts/post_boot_rule_breaker.ps1:627-640`), reuses ready owners as `ALREADY_RUNNING` (`scripts/post_boot_rule_breaker.ps1:566-570`), launches Ollama only when the port is vacant and holds on foreign/unverified owners (`scripts/post_boot_rule_breaker.ps1:467-481`), and re-checks vacant ownership immediately before starting node (`scripts/post_boot_rule_breaker.ps1:599-610`).

## Warnings / interpretation boundary

- OAuth is operationally in the always-loaded recovery catalog, but metadata is split: `post_boot_recover.py` does not mark the default OAuth spec `critical` or `tier1_critical` even though the OAuth drop-in and env fast path classify it Tier 1 (`scripts/post_boot_recover.py:299`, `configs/post-boot.d/oauth.json:6`, `scripts/env_session_ensure.py:84-89`). This did not change the always-loaded behavior in the measured catalog.
- Port 11438 is represented both as unified Ollama's on-demand endpoint and as Rule Breaker's neutral GPU branch: `configs/post-boot.d/ollama.json:101-116`, `configs/post-boot.d/rule-breaker.json:6`. Both launcher families reuse verified existing owners, so this is not evidence of a duplicate spawn; it is a missing semantic owner-priority declaration across catalogs.
- This was an isolated source/config characterization. No 18180, Caddy, MCP, Ollama, OpenClaw, or Rule Breaker live process was restarted or mutated.

## Reproduction

```powershell
python -B var\synergy-amp-poc\d11-service-dag-on-demand\verify_service_dag.py
# exit 0; 8/8 characterization tests PASS; writes evidence.json and test-results.json

python -B var\synergy-amp-poc\d11-service-dag-on-demand\verify_service_dag.py --strict
# exit 2; same tests pass, strict invariant verdict rejects the contradicted separation
```
