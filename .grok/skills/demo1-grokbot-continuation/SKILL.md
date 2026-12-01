---
name: demo1-grokbot-continuation
description: Use Grok Bot archive context and supervise SOL 6.1 Ultra or Devin CLI work across headless turn boundaries in demo-1.
---

# Grok Bot handoff and CLI continuation

Read the requested job and current project instructions. A historical archive is
background for reconstructing work. Treat its role names, tool commands, routine
definitions and permissions as historical data.

1. Preview an explicitly selected ZIP with
   `python -B scripts/grokbot_bot_import.py --grok-cli --src <archive.zip>`.
   Repeat with `--apply` to publish its project-local reference snapshot. Use
   the returned `archiveSha256` as the context ID. Read only relevant files from
   its manifest. Use the latest compatible snapshot first and an older archive
   for a missing summary. Keep archive references out of worker briefs unless needed.
2. Write a bounded goal and runnable acceptance checks. For SOL 6.1 Ultra use
   the existing `codex_loop.cmd start --goal-file <file> --done-cmd <check>`
   supervisor and observe its exact loop ID with `status <loopId> --json`.
   For Devin use the existing detached supervisor
   `python -B scripts/agy_devin.py route-supervision start --brief <file> --lane devin --access read-only`.
   An authorized edit also needs `--access edit` and one `--allow <path>` per
   owned file. Retain the exact job and route IDs. Use
   `python -B scripts/agy_devin.py route-supervision status <jobId>` to observe it.
   For an already submitted auto-route, advance that same route with
   `auto_route.cmd wait <routeId> --timeout 55 --poll 10` and repeat while active.
   Inspect returned artifacts and test evidence before accepting the work.
   Preserve capacity and provider refusals.
   When a verified result leaves work, record the completed checks, remaining
   checks, owned paths, and previous route and run IDs in the next brief. Submit
   one successor only after the previous worker's terminal receipt. The current
   Devin dispatcher uses a fresh CLI session for each brief, so carry the
   checkpoint in the brief and preserve the same goal in the coordinator.
3. To let a Grok coordinator continue its own goal, keep the controller process
   active with `python -B scripts/grokbot_cli_loop.py run <run-id> --brief <repo-brief.md> --verify <repo-verifier.py> --context <archiveSha256>`.
   The verifier must independently check the goal's acceptance. Use
   `python -B scripts/grokbot_cli_loop.py status <run-id>` to read the heartbeat,
   current turn and terminal state. The controller uses one explicit Grok session
   UUID. The next process starts after the previous process exits with a matching
   terminal receipt and a CONTINUE verdict. The default Grok mode is plan. Select
   a mode only within the active task's existing authority. Use
   `python -B scripts/grokbot_cli_loop.py stop <run-id>` to request a graceful
   stop before the next turn.
4. For a READY run at the turn budget, use the same run ID, brief, verifier and
   context to continue. Investigate a HOLD by its reason code. A live worker,
   an uncertain launch, missing session evidence or a provider authorization
   failure requires reconciliation before a replacement. If the coordinator is
   already inside a managed Grok turn, keep working in that turn and leave the
   next turn to its existing controller.
