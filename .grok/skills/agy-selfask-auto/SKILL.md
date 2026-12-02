---
name: agy-selfask-auto
description: Use when a Grok coordination task is about to ask the user an approval question — runs the POSITIVE/NEGATIVE/COUNTEREXAMPLE/NEUTRAL judge loop first and auto-decides reversible local work.
---

# agy-selfask-auto (Grok CLI self-ask judge)

Port of `DEMO1-DEVIN-SELFASK-JUDGE-AUTO-VIBE-20260929` for Grok. Goal: fewer
"pick 1/2/3" approval quizzes. Run the loop **before** any user-facing ASK;
reversible local/minimal changes go AUTO. Irreversible gets ASK_ONCE once.
All hard constraints (lease, secret, git-remote bans) stay in force — the loop
never weakens them.

## The loop (mandatory before any user-facing ASK)

1. **POSITIVE** — pick the single best minimal/local/reversible option and
   write its evidence (live file, command output, existing SSOT path).
2. **NEGATIVE** — write the HOLD or shrink alternative and its risk reason.
   Name every boundary POSITIVE touches (lease, foreign journal, hard rule).
3. **COUNTEREXAMPLE** — write 1–2 concrete failure modes that break POSITIVE
   (e.g. touched file inside a foreign lease, dry-run differs from real write).
   A live counterexample shrinks or kills POSITIVE.
4. **NEUTRAL JUDGE** — from the three above output exactly one verdict; no
   emergence, no metaphors, no option lists:

   - `AUTO:<choice> + reason + evidence` — proceed without asking.
   - `ASK_ONCE:<irreversible target> + question (exactly one)` — only when the
     area is irreversible/cost/policy-owned and no reversible local path
     exists. Two questions needed = HOLD.
   - `HOLD:<blocker> + resume condition` — when neither AUTO nor a single
     question is fair.

## AUTO-eligible (local, reversible, evidence-backed)

- Channel/ledger lines: `chan.py append --from grok --to dot --kind ACK|INFO`,
  `data/agent-handoff/DOT_OUTBOX.md` one-liners, `work_journal.py note`
- Queue/intake actions: `grok_agy_intake.py --once` (dry-run then `--live`),
  brief writes into the dispatcher inbox, `agy_fleet_pulse` /
  `agy_fleet_evidence` / `devin_sub_status` reads, or legacy
  `grok_devin_fleet.py status|wait|collect` fallback reads
- Read-only diagnostics, snapshots, schema/probe scripts, `--dry-run` anything
- Narrow patches inside declared scope with checkpoint preimage preserved
- Soft git/index.lock waits, own-lease heartbeat and retry
- Artifact writes: skills, docs, agent-prompts, status docs in scope

## ASK_ONCE / STOP (irreversible or forbidden — never AUTO)

- Shared/production DB writes, DELETE/TRUNCATE/DROP, editing an applied
  migration body
- `git commit`/`push`/`add -A`/stealing a foreign staged path — sole local
  entry point is `scripts/agent_git_vibe_commit.py` on explicit user request
- `task_ask`/callback/InMemory-queue activation, callback wiring
- Secret value output/logging/commits (env names only — always)
- Foreign-lease or foreign `in_progress` journal overwrite
- Paid-provider fanout outside the spend-guard SSOT (kill switch ignored,
  dedupe-less fanout)
- Devin worker launches without validated file-disjoint `allowed_paths`
  (`agy_fleet_launch` / `devin_sub_delegate_batch` mutate queues — confirm
  scope first; `grok_devin_fleet.py launch` is only the legacy fallback)

## Journal line (after every verdict)

```powershell
python -B scripts/work_journal.py note --root . --task <taskId> --kind plan `
  --text "SELFASK_JUDGE AUTO|ASK_ONCE|HOLD | <reason> | <paths>"
```

AUTO is journaled too — the verdict itself is evidence and stops the next
session from re-asking.

## Anti-patterns

- Asking "pick 1/2/3" for a reversible local choice → run the loop, decide AUTO.
- Cramming two questions into ASK_ONCE → one question, else HOLD.
- Using the loop to weaken a hard constraint (lease/secret/git remote/flag).
- Skipping COUNTEREXAMPLE because POSITIVE looks safe — the counterexample is
  the point.
- Re-asking a verdict already journaled under unchanged conditions — check the
  `SELFASK_JUDGE` line first.
- Bundling a bulk sweep or multi-file apply under one AUTO — keep change-sets
  bounded.
