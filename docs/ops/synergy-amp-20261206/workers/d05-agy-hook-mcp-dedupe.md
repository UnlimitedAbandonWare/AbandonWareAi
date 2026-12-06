# D05 — Antigravity hook and duplicate MCP server analysis

Status: analysis and isolated design verification complete. No live hook configuration, MCP configuration, application source, or git state was mutated by this worker.

Evidence snapshot, read-only: `.agents/hooks.json` sha256 `696fea5d6520a854b27c96b321d065bced6026aa3ff43c617e0bf060e94806c1`; `.agents/plugins/demo1-agy-fleet-orchestrator/hooks.json` sha256 `0bf077c8b2e52f36f0db92c3c973609918f3f18c2e6a4830e7398b909a42fd50`; `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json` sha256 `08019143875828a798734f90f85f2a227a1cee8c33f5a0fd715af6269a9c1546`; `scripts/task_completion_gate.py` sha256 `0707be5288618c0e8650da6b186a2afdcf2386572d54acc376bbcdb5d7851177`; `scripts/agy_fleet_hook.py` sha256 `d566420bbea7850df46ee336356b036e0a0dfda4b3c114d18eabf5485b1c03cd`; `C:/Users/nninn/.gemini/config/mcp_config.json` sha256 `8049c8a305a358425aa0ddde4ee0d6241f74512aa99621e968cb7a4bed4fd908`.

## 1. Duplicate `agy_fleet` stdio MCP mount — confirmed

- The user-global Antigravity MCP configuration mounts `agy_fleet` at `C:/Users/nninn/.gemini/config/mcp_config.json:10-15` with the Hermes Python executable and `C:\AbandonWare\demo-1\demo-1\src\scripts\agy_fleet_mcp.py` as its target.
- The project plugin mounts the same server name, executable, and script at `.agents/plugins/demo1-agy-fleet-orchestrator/mcp_config.json:3-8`; the plugin manifest is enabled with `"disabled": false` at `.agents/plugins/demo1-agy-fleet-orchestrator/plugin.json:6`.
- Neither JSON entry declares a transport, but the implementation is explicitly a stdio server in `scripts/agy_fleet_mcp.py:1` and calls `mcp.run(transport="stdio")` at `scripts/agy_fleet_mcp.py:777-780`.
- The isolated canonicalization check treats missing transport as stdio and compares normalized executable plus script target at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/dedupe_check.py:32-39`. It found one identical identity across the global and plugin mounts; see `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:5-15`.
- Therefore, when the plugin is enabled in this project, Antigravity has two independent registrations for the same stdio server implementation. Even if plugin tool exposure is namespaced by the host, the underlying server target is duplicated.
- The separately observed Codex host registration at `C:/Users/nninn/.codex/config.toml:133-137` is not part of the Antigravity global+plugin duplicate and should not be removed by this Antigravity-specific cleanup.

## 2. Duplicate PreInvocation agy-intake emission — confirmed, with precise scope

- `.agents/hooks.json:4-10` registers `demo1-desktop-workflow` PreInvocation as `python -B ../scripts/agy_fleet_hook.py --managed-pre`.
- The same file registers a second PreInvocation path, `demo1-task-completion`, as `python -B ../scripts/task_completion_gate.py agy-intake` at `.agents/hooks.json:24-29`.
- `.agents/plugins/demo1-agy-fleet-orchestrator/hooks.json:3-9` contains only a SessionStart cockpit hook. It has zero PreInvocation entries, so the plugin hook file is not the source of the PreInvocation duplicate; the overlap is inside the project hook file.
- The direct path exposes the `agy-intake` subcommand at `scripts/task_completion_gate.py:847`, dispatches it at `scripts/task_completion_gate.py:866-867`, and `announce_agy` emits the managed completion identity `systemMessage` for invocation zero at `scripts/task_completion_gate.py:292-298`.
- The managed path validates the same event shape and derives the same key through `agy_intake_event`/`agy_key` at `scripts/agy_fleet_hook.py:275-284`, then emits managed orchestration `ephemeralMessage` output at `scripts/agy_fleet_hook.py:319-342`.
- In the isolated in-memory exercise, one synthetic invocation-zero event produced one direct `systemMessage` and one managed `ephemeralMessage`; see `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:32-46` and the test implementation at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/dedupe_check.py:73-109`.
- This is not byte-identical payload duplication. It is duplicate competing agy-intake ownership: two PreInvocation processes consume the same conversation/invocation/prompt identity and independently inject output on the first invocation.

### Self-dedupe mitigation observed, but it is not cross-hook dedupe

- The direct hook now has self-dedupe in `_intake_prehook_duplicate` at `scripts/task_completion_gate.py:257-289`, called only for repeated direct `agy-intake` invocations at `scripts/task_completion_gate.py:866-867`.
- The managed hook has separate self-dedupe in `_cli_prehook_duplicate` at `scripts/agy_fleet_hook.py:156-197`, called at `scripts/agy_fleet_hook.py:391-397`.
- The isolated test showed both first-fire paths unsuppressed, both second-fire self-paths suppressed, and two distinct stamp files (`742f...stamp` versus `intake-725...stamp`) with `crossHookSharedStamp=false`; see `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:47-58` and `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:62-76`.
- Because the stamp namespaces are disjoint, these mitigations prevent repeated fires of each individual hook but do not prevent the first simultaneous dual emission across the two hooks.

## 3. Clean zero-duplicate design

### MCP ownership

Keep the repository-versioned project plugin as the single Antigravity owner of `agy_fleet`; remove only the user-global Antigravity `agy_fleet` block and preserve user-global `devin_sub`. The exact review-only unified diff is at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/config-diff-spec.md:6-27`, and the postimage fixture preserves only `devin_sub` at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/mcp_config.global.zero-dup.json:1-11`.

Rationale: the plugin is project-scoped, versioned with the orchestrator rules/skills/hooks, and already carries the complete target. The user-global copy drifts independently. The Codex host registration remains a separate integration surface and is outside this cleanup.

### Hook ownership

Final hook ownership should be exactly one PreInvocation command: `demo1-desktop-workflow` -> `agy_fleet_hook.py --managed-pre`. The separate direct `task_completion_gate.py agy-intake` PreInvocation block is removed only after composition lands; all existing Stop hooks remain unchanged. The exact review-only unified diff is at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/config-diff-spec.md:29-50`; the postimage keeps the single managed PreInvocation at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/hooks.zero-dup.after-compose.json:2-10` and preserves all three Stop entries at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/hooks.zero-dup.after-compose.json:22-40`.

Required precondition, outside this worker's write scope: `agy_fleet_hook.py --managed-pre` must first merge the invocation-zero `task_completion_gate.announce_agy(root, event)` `injectSteps` into its own return value, placing the completion identity `systemMessage` at most once before any advisory `ephemeralMessage`. This contract is recorded at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/config-diff-spec.md:52-54`. Applying the hook configuration diff before that source composition would lose the managed completion identity and is explicitly unsafe.

Rejected alternatives:

- Keeping only the direct completion hook is configuration-only but drops the managed orchestration/advisory path.
- Keeping both hooks with disjoint invocation numbers still runs two competing intake processes and loses invocation-zero orchestration guidance.
- Sharing only a stamp file suppresses repeated executions but does not solve first-fire split ownership or output ordering; a single composed hook is cleaner.

## 4. Isolated verification performed

- `python -B var\synergy-amp-poc\d05-agy-hook-mcp-dedupe\dedupe_check.py` -> exit 0. The machine-readable result is `PASS` at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:1-2`; all five checks are PASS at `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:5-6`, `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:18-19`, `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:63-64`, `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:79-80`, and `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/test-results.json:89-90`.
- `python -B var\synergy-amp-poc\d05-agy-hook-mcp-dedupe\make_diff_spec.py` -> exit 0; generated `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/config-diff-spec.md:1-58`.
- The test uses a synthetic event and temporary roots beneath `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/isolated-root`; see `var/synergy-amp-poc/d05-agy-hook-mcp-dedupe/dedupe_check.py:80-99`. It does not write live hook stamps, live MCP configuration, `.env`, secrets, or git state.
- No Gradle build was required because this worker produced analysis/configuration fixtures only and changed no application source.

## 5. Concurrent drift note

During this analysis, `.agents/hooks.json` expanded from 39 to 49 lines and now includes additional Stop registrations at `.agents/hooks.json:31-46`; `scripts/task_completion_gate.py` also gained the direct self-dedupe described above. The final zero-duplicate hook fixture was regenerated after that drift and preserves those Stop hooks rather than rolling them back.
