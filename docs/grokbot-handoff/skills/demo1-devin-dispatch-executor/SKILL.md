---
name: demo1-devin-dispatch-executor
description: >-
  Use this when a demo-1 Devin brief must actually run on the PC (not just be
  written): queue it to devin_dispatch.ps1, dedupe finished briefs, pin and
  verify the model, judge completion by evidence instead of exit 0, and clear a
  finished-but-hung Devin process that blocks the queue. Also covers the THUMB →
  Devin SPEC → PASTE_CODEX → codex exec chain.
---
# demo-1 Devin Dispatch Executor (2026-10-18)

Writing the brief = [demo1-agent-brief-writer](sand-workflow:demo1-agent-brief-writer). Choosing Devin vs Codex = [demo1-agent-dispatch-router](sand-workflow:demo1-agent-dispatch-router). This skill = running it and judging the run.

## Parts (PC, tools root `C:\Users\nninn\grokbot-tools`)
- Executor: `devin-dispatch\devin_dispatch.ps1`; runs under `devin-dispatch\runs\<yyyymmdd-hhmmss>_<brief-name>\` (child.ps1, conversation.export, result). Per-run locks in `devin-dispatch\locks\<hash12>.json`; a legacy `dispatch.lock.json` still counts as one live run.
- Watcher: scheduled task `DevinDispatchWatch` (every 5 min, `devin_dispatch.ps1 -Watch`, user-approved `powershell -NoProfile -ExecutionPolicy Bypass` route, 2026-10-18 12:48). Uninstall with `install_task.ps1 -Uninstall`.
- Queue: briefs with `상태: QUEUED #n` in the first 12 lines (n order), then `data\agent-queue\devin.md` lines `- [ ] PASTE_DEVIN_*.txt`. Briefs without either marker are never auto-run.
- Briefs: `Downloads\PASTE_DEVIN_<topic>_<yyyymmdd>.txt`.
- Channel: `GROK_DOT_CHANNEL.md` (CLAIM / DONE / BLOCKED lines; see [demo1-multi-agent-handoff](sand-workflow:demo1-multi-agent-handoff)).
- Chain: `chain\chain.ps1` (THUMB → SPEC → PASTE_CODEX → `codex exec`).

## 1. Before dispatch
1. Concurrency: up to `-MaxConcurrent` (default = dispatch.config.json `maxConcurrent`, 현재 20 — 사용자 목표 약 10, 10/31) Devin runs at once (user order pt91u 2026-10-25; Devin sessions are unlimited). `-MaxRuns 0` = fill free slots. A brief starts only if its pinned files (lines with 수정 허용 / 수정 대상 / 허용 파일 / pinned / allowed files, excluding 금지 lines; compared on the last two path segments, lowercased) do not overlap a running brief; otherwise skip to the next one. A brief with no parseable file list is treated as read-only research and allowed.
2. Dedupe: same brief hash / same topic already DONE in channel or runs, or the same hash already running → do not rerun. Never edit a RUNNING brief file (changing its header changes the hash and can cause a rerun).
3. File-disjoint check also against channel CLAIMs and leases (`agent_scope_lease.py`, `lease_conflict_autoflow.py scan`) and Codex scope-claim files. Overlap → pick the next item.
4. Model: Devin default pinned to `--model swe-2-max` (free/unlimited until 2026-11-30). The CLI accepts any model name without validation, so confirm the model in the run log after the first run. Back up the script before changing the default.
5. Fixed run limits: ~25 min per run (auto-terminate past that); brief must name the files Devin may edit; never edit `PROJECT_STATUS.md`, rules or skill files unless the brief is about them.
6. Light guardrails: the dispatcher preamble tells Devin to skip and log one line for unrelated odd content (unexpected media/files) instead of stopping the whole task. Hard rules stay: no secrets files, no git writes, no 401/403/429 retry; restarting 18180 is free for all agents (user rule 10/22).

## 2. Judge the run (exit 0 is not completion)
- Completion = Devin's DONE line in the channel + evidence (changed file:line, RED→GREEN test run, XML/runId). Executor "결과 확인 불가" with exit 0 = re-check, not DONE.
- Then hand to the reviewer (dot or Codex judge) for VERIFIED/BLOCKED. A BLOCKED fix brief goes to the front of the queue. A PARTIAL result gets a follow-up brief queued.
- Note scope drift (out-of-scope doc lines, extra branches) and queue a revert/fix in the next brief instead of silently accepting.
- If Devin finishes code but stops because an old test contradicts the correct behavior (e.g. client cache beats server), Grok Bot may apply the patch itself after a backup, run the tests, and ask Codex to rule on the judgment.

## 3. Hung finished Devin process
Symptom: new dispatch does not start; executor thinks a run is still active.
1. Compare the active run's conversation.export end time / channel DONE with the process start time (e.g. finished 22:03, still alive 3h later).
2. Only if the work is provably finished: end that one Devin process (its PID only) and remove its own lock, log it, then re-dispatch the queued brief.
3. Other suspicious processes (stalled PowerShell etc.): record PID/age only, do not kill without proof of ownership.

## 4. Blocks and policy
- `global_extensions_need_review` from Devin CLI → stop, ask the user to approve extension review once in Devin.
- Execution route: the user approved the current Bypass route for Devin auto-run (2026-10-18 12:48) and ruled (13:05) that Codex's "no Bypass, extra runs 0" constraint does not apply to the Devin queue. Do not stop the watcher because of a Codex/dot HOLD on this; record a DECISION line citing the user decision. Re-ask only if the user themself revokes it.
- Codex executor requiring a separate Codex review receipt for a PASTE_CODEX run → spin up the review session the normal way; if review FAILs (e.g. duplicate of a running closeout), fold your brief.

## 5. THUMB → SPEC → CODEX chain (when asked)
Grok Bot writes `Downloads\THUMB_*.md` (summary from `scripts\grokbot_trace_thumb.py`) → Devin refines to `SPEC.md` with file:line + RED→GREEN → Grok Bot writes `PASTE_CODEX_*.txt` → `codex exec` new session patches once. Same hash never reruns; each stage writes one channel line. Dry-run first; report "dry-run only" until a real run happened.

## Reply
Brief path, queue position or start time (KST), model seen in log, files it may touch, what the reviewer will check. On blocks: cause + the one user action needed.

## 6. Throughput rules (ROLE-OPT 2026-10-18, measured)
- Baseline 10/17 12:25–10/18 06:05: 40 runs, mean 7.8 min, utilisation 29%, median gap 18 min (dispatch tied to the loop tick), then 6.6 h idle after the loop ended. Fixed 10/18 by the `DevinDispatchWatch` task plus concurrency 3.
- Keep the queue at least as deep as the free slots (3+ lint-PASS briefs with `QUEUED #n`); when it runs low, write more file-disjoint briefs without asking.
- Before dispatching, also check `data\agent-handoff\codex-autonomy\*\scope-claim-*.json` and journals with status in_progress/WAITING: a WAITING Codex task still owns its files even when no live lease shows in `lease_conflict_autoflow.py scan`.
- Verdict tally to report: dispatcher v2 verdicts (DONE / CHANNEL_DONE / HOLD / FAILED / EXITED_UNVERIFIED), reruns of the same brief (should be 0), and Devin app processes vs dispatcher run PIDs (the Devin desktop app's own processes are not a hung run).
- Channel lines must stay ≤300 chars; check length before appending.

## 7. MRBD UI work needs the visual gate (2026-10-18)
- Any brief that touches MRBD UI (`assets/display/meta/**`, display-focus/remote/arbiter JS, `LensDisplayPrefs` ranges, lens line/font budgets) must list `python -B scripts\mrbd_visual_gate.py [--patch <STAGED.patch>] --label <topic>` in Acceptance; judge DONE only with artifact path + before→after counts + one screenshot PNG, and open the contact sheet yourself. HIGH left = PARTIAL. Rule: `docs/agents-rules/DEMO1-MRBD-VISUAL-GATE.md` (adds to `DEMO1-LENS-VISUAL-VERIFY.md` / `lens_visual_check`).
- Why: on 10/18 a PASS-labelled screenshot showed the transcript collapsed to one character. Taking screenshots is not the same as looking at them; the gate also checks content (collapse, bottom anchor, lost tail).

