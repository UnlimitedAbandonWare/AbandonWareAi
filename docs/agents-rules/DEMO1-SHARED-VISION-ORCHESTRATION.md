# Shared Vision Orchestration

> Operational guidance (classified T1 under `docs/agents-rules/*` in doc-tier-registry.yaml).
> Existing source-edit leases, verification gates, and runtime ownership determine who can act.

1. **Register and decide before editing.** Record the task, scope and symbols,
   plans and dependencies, ownership, build/test/restart intent, failure status,
   completion evidence, and base/preimages with `shared_vision_hub.py register`
   and `update`. Run `shared_vision_hub.py snapshot --json` and use the resulting
   projection for the pre-edit check.

   ```text
   python -B scripts/shared_vision_arbiter.py decide --store var/shared-vision/snapshot.json --agent AGENT --task-id TASK --goal "GOAL" --path PATH --symbol "PATH::SYMBOL" --base-commit SHA --json
   ```

   Repeat `--path` and `--symbol` for the actual scope. Add `--needs-restart`
   when needed. Review the JSON verdict before acquiring the existing lease.
   Resolve overlaps with the current owner, reuse work on `BLOCK_DUPLICATE`,
   and follow the lease and preimage checks on `PARALLEL_OK`.
2. **Follow cooperative verification events.** Run
   `shared_vision_triggers.py evaluate --json` on the owned shared store when it
   contains a cooperative ticket/writer projection. Use `history --json` to
   inspect events and `drain-inbox --agent AGENT --json` to consume messages.
   T1 defers for an overlapping writer and T2 for a busy verifier. T3 records
   duplicate coverage. T4 signals writer release with verification pending.
   T5 calls for owner review. Verify process identity before recording a reclaim.
   T6 invalidates changed inputs. For T7, act on `INTEGRATION_READY` or `FAILED`
   as reported.
3. **Checkpoint and revalidate.** Record pending checks, receipt references, and
   the next action with `shared_vision_hub.py checkpoint --agent AGENT --task-id TASK`
   before compaction or handoff. Recover with
   `shared_vision_hub.py resume-packet --task-id TASK --json` and compare the
   checkpoint with current ownership and base evidence. Run
   `shared_vision_arbiter.py pre-integrate-check --task-id TASK --base-commit SHA --json`
   before integration. Exit 7 indicates a blocked base or preimage check.
4. **Coordinate RAG changes.** Run `rag_server_coord.py verify-source-match --json`
   and read `classification` with its evidence. Health, artifact identity, and
   source digests are separate checks. Use `preflight-stop --json` before an
   authorized stop. Defer when active work blocks it. `request-restart --json`
   queues intent and coalesces pending requests with the same packaged source
   digest. The runtime owner executes authorized actions and checks the resulting
   runtime and source match.

Use `python -B scripts/bench_shared_vision_orchestration.py --json` to compare
policies on isolated fixtures. Throughput uses logical ticks. Live runtime
decisions require current coordination and runtime receipts.

5. **Symmetric Codex-Antigravity Protocol & Global Pool (`80` candidates).**
   Use `shared_vision_hub.py commander protocol-status` and `agent_obs_cli.py summary --cap-bytes 1360`
   to share 11 factual fields symmetrically across `codex-01..03` and `agy-01` via
   `var/shared-vision/commanders/protocol.sqlite3` (`journal_mode=DELETE`, `BEGIN IMMEDIATE`).
   Keep candidate capacity (`4 x 20 = 80`) strictly decoupled from live native execution headroom,
   treat peer conclusions as advisory only unless backed by independent verification receipts,
   isolate polluted attempts with `continuity_handoff.isolate_polluted_attempt(...)`, and
   consult [.agents/skills/demo1-symmetric-vision/SKILL.md](../../.agents/skills/demo1-symmetric-vision/SKILL.md)
   as the unified SSOT replacing external `route-coding-agents` / `adapt-web-prompt-effort` rules.
