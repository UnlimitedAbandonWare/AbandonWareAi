---
name: session-evidence-analysis
description: Analyze local Codex and registered Antigravity Desktop sessions, reconcile session claims with source and Git, and diagnose repeated tool, handoff, or Devin fleet failures before measuring changes.
---

# Session evidence and development review

Work from the demo-1 checkout. Pick the lanes and the acceptance checks that
answer the request. Stop before scanning when `AWX_SESSION_ANALYSIS_DISABLE=1`,
the user opts out, or the request asks only for help or an example.

## Collect one bounded snapshot per selected client

Confirm a project-only source first. Skip personal session trees and reuse an
existing snapshot for identical inputs and scope. Choose one Codex collector.

```powershell
python -B scripts/codex_session_friction.py --sessions-dir "<project-session-dir>" --tool-summary --days 3 --max-files 24 --tail-kib 1024 --incremental
python -B scripts/agy_desktop_session_patterns.py --days 7 --max-files 24 --max-bytes-per-file 1048576 --incremental
```

- **Codex** uses rollout filename dates. Report completed command and MCP events,
  failure classes, recorded command durations, repeated script calls and duplicate IDs.
  Use `codex_efficiency_audit.py --sessions-dir "<project-session-dir>" --json --days 3 --max-files 24 --tail-kib 1024` for compaction, waiting, repeat failures or doc reads. Classify failures via `python -B scripts/tool_failure_classifier.py audit-workspace --json`. Stop the affected provider on `401/403/429` without replay. See [CLI quickstart](../../../docs/kb/SESSION-CLI-QUICKSTART.md) for read proxies and token-snapshot coverage.
- **Antigravity** selects registered demo-1 transcripts by modification time.
  Report declared calls, positional step matches by status, missing matches,
  and repeated identical arguments for supported tools. A `RUNNING` status is
  an observation with an unknown eventual outcome. If a short window has no
  eligible files, report it and use a clearly labeled older sample when relevant.
  Use the official client and manual handoff for native actions.
- **Fleet** uses `python -B scripts/fleet_fallback_metrics.py baseline --exact-status
  --run-id <id> --out-dir <local-dir>` on the original IDs. Repeat `--run-id` for
  the same registration cohort. Report queued, native start, return, accepted,
  rework and queue wait with their own denominators. Ambiguous exact-ID rows
  reduce coverage. Use accepted work and matched timing for any efficiency claim.
  Divide independently accepted tasks by unique registrations. Record first
  submissions and rework separately. A failed run with a wrapper start counted
  twice before the fix. Replay gives one registration, one failure and zero
  acceptances. Require explicit native start evidence. Check the original ID
  after a timeout or uncertain delivery and count a late return once.

Treat `uses` as mentions. Report `linkedResults`, `linkedFailures` and
`unpairedCalls` separately. Two questions containing “invalid hunk” previously
opened a circuit. Replay keeps it closed while two linked failures still
trigger protection. Reject the rule if either control regresses. Keep the
latest valid cumulative token snapshot per session (100 then 160 gives 160).
Leave missing totals unknown and never apportion them by skill mentions.

Keep raw prompts, outputs, private paths, native session and tool IDs local.
Share counts, coverage, timing, hashes and structured failure classes. Report
cumulative tokens only from observed snapshots with coverage if requested.
Leave account charges, unobserved usage and work durations unknown.
The common `toolOutcomes` rates use only decided outcomes. Codex observes
completed event records and Antigravity observes declarations and positional
matches, so keep their denominators separate.

## Windows unattended task checks

For a delayed scheduler tick, compare the action, instance PID, process birth,
parent and last durable receipt across two observations. Check the interval,
multiple-instance policy and deadline. A running task or an old lock alone
cannot establish a hang. A windowed Python launcher can still have a console.
When the receipt is fresh but the process persists, inspect console selection
flags without reading screen contents. Reproduce blocked output in a fixture
and check the next scheduled exit and receipt. Preserve interactive and piped
output. Never automate input into a user's desktop session.

For cleanup, compare the current listener, creation time, registered owner,
live guards and lease generation again at the point of action. Keep unresolved
owners with the tracked reaper. Verify a live owner past TTL, a crashed owner,
a reused PID, a protected sibling and a stopped vacant lease independently.
Count repeated local hold records separately from provider attempts.

For overlapping launchers, compare actual worker receipts with the last and
next scheduled runs. Separate empty batches, active verifiers, late results and
periodic reconciliation. A launcher can exit successfully without a worker.
For an index lock, compare creation and last-write times with both desktops'
events. A nearby command alone cannot establish the writer. For a source
refresh, check the lease and compare the served asset, running release and
checkout hashes independently.

When looking up completion evidence, stream releases once per tick. Only read
sessions whose owner and changed postimage could match. Check missing files
explicitly and re-evaluate outstanding paths on the next tick. Distinguish
missing completion, a split log window, compressed history and an expired
discovery window. For a recent DEV root completion, recover only its matching
start, workspace and abort events in one bounded streaming pass. Test the
newline boundary, decoder exhaustion and interleaved distinct lease intervals.
Compare coverage, bytes, peak memory and CPU together. A historical match
cannot authorize a later replacement with the same hash.

Keep the build input digest, packaged assets, actual listener and browser
request together. Count assets present in only one version. Record search
hits, citable evidence and rendered citations separately. Preserve a safe
hold as its own outcome until the affected operation succeeds.

For long runs, match the boot and process creation times across observations.
Report exits separately. Keep earlier passing receipts when their inputs still
match. Reuse a SOL reviewer for a concrete counterexample and reserve Devin
for independent, authorized QA. An empty queue needs neither.

## Audit tool selection and artifact reuse

- Count Git path touches by exact ref and window. Record hosted Actions run IDs,
  step summaries and uploaded artifacts separately. Measure live tool executions
  from client-specific completion events. A tool recommendation marked
  `NOT_RUN` or a UAW `session-mention-proxy` contributes no executed or accepted
  outcome. Compare success, acceptance, elapsed time and rework on joined runs
  with the same task, command, inputs and acceptance criteria.
- Use either `codex_turn_start_cli.py --ask` for intake or `dot_tool_pick.py
  --task` for a standalone recommendation. Intake already calls the selector.
  For lessons from prior Git work, use `git_experience_recall.py --ask <query>
  --target <owned-path> --limit 3 --dedupe-provenance --compact` when the task
  needs recall. Keep lookup cost out of general intake. Use a configured
  fallback when the primary tool is unavailable and the fallback can answer
  the same request. Respect the source owner's failure and retry rules.
- Check the practical artifact reuse index before adding a tool. Keep scratch
  data in the task's local output directory, execution and ownership receipts
  with the managed run or journal, current instructions in their owning skill,
  and durable findings in the repository's report or reference location.
  For a prior validation, use `run_verified_command.py status --output <run-dir>` and
  verify the command and source bindings before citing it. Record reused
  evidence against its original run ID and fresh checks against their own IDs.

## Compare evidence, source and outcomes

1. Choose the strongest repeated pattern and one falsifying check. Record the
   sample window, limits, clipped files, missing outcomes and whether the
   observation is a count or a proxy. Keep tool durations separate from elapsed
   session time and use overlapping timestamped intervals for any concurrency claim.
2. Join through the same task, run and exact validated artifact. For an Orchestra
   continuation, run `python -B scripts/orchestra_resume.py check --receipt <file>
   --expect-sha256 <sender-sha256>`. For a Codex handoff use
   `python -B scripts/codex_work_checkpoint.py status --run <checkpoint>` and
   independently verify the linked source. Use `git --no-optional-locks diff
   --numstat --no-ext-diff <recorded-commit> HEAD -- <scoped-paths>` and then diff
   `HEAD` to the working tree over the same paths. Recheck the captured postimage
   SHA-256. With missing links, report what can be observed and mark attribution
   or continuity as unknown. Filename mentions alone establish neither a write
   nor its author.
3. Prioritize by reproducible impact and time lost. Keep an existing execution
   with its owner. Use `demo1-swe21-sol-orchestrator` only for distinct work that
   merits a managed assignment, with verified task scope and acceptance checks.
   Make the smallest authorized patch after reproducing the issue. Verify it with
   a fresh check and an independent reviewer where needed. Keep the original run,
   the last verified result and the remaining checks through a context restart.
4. Compare under the same input, acceptance criteria and budget. Save both
   aggregate outputs as UTF-8 JSON. To measure cache effectiveness, collect once
   without `--incremental`, then twice with it. Compare the uncached and warm
   samples using `python -B scripts/session_evidence_cache.py <before> <after>`.
   It checks a common input fingerprint, complete reads for the selected files,
   and aggregate equality before reporting physical bytes, files parsed and time.
   Elapsed time is measured inside the collector. A warm cache measures saved
   analysis I/O and processing. Measure downstream
   acceptance and rework separately for any workflow change.
5. Keep the verified result or the next falsifying check in the existing task
   checkpoint. The local cache lives under `var/session-evidence/cache/`.
   Each stable file is saved independently. On a change, the bounded tail is
   recomputed for that file; unchanged contributions survive interrupted runs.
