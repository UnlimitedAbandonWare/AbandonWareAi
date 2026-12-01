---
name: demo1-orchestration-loop-routine
description: >-
  Use this when the user wants Devin/Codex/dot work on demo-1 to keep running
  automatically for hours or days ("계속 지시서 써서 돌려", "10분마다", "3일간 자동으로"): design
  and run the periodic routine tick that picks the next unclaimed task,
  dispatches it, reviews finished work, reports only on change, and expires at a
  deadline.
---
# demo-1 Orchestration Loop Routine (2026-10-18)

## 1. Set up the routine
1. Deadline (KST) + theme priority (e.g. "Meta Display until 11:10"). Routine self-expires: final summary, then delete the routine.
2. Cadence follows Devin run length: start 30 min; if runs finish in ~4–5 min, shorten to 15 min; if long, 30–60 min. Avoid round :00; use odd minutes (e.g. :07/:22/:37/:52).
3. Separate review routine every 3h (Codex/dot work audit + crosscheck) keeps running after the loop ends.
4. Record the decision mode: once the user says "묻지 말고 알아서", the routine decides and only reports results.

## 2. Each tick
1. Read channel (`GROK_DOT_CHANNEL.md`), dot PLAN lines, Devin run state, leases, server health (18180/443).
2. Devin busy → silent skip (unless something broke).
3. Devin idle → (a) dot/Codex BLOCKED fixes first, (b) queued brief, (c) dot PLAN order, (d) the reviewer's PARTIAL list / R1 tester findings, (e) write a new brief. Keep one next brief pre-written.
4. Skip: already DONE, dot-blocked, irreversible (delete/push/push without approval), files CLAIMed by another agent (if dot also wants the same file, dot stays read-only until Devin ends).
5. Route: small/medium pinned edits → Devin ([demo1-devin-dispatch-executor](sand-workflow:demo1-devin-dispatch-executor)); server+client / design / heavy → Codex brief in Downloads + channel CLAIM request; reproduction + review → dot/Codex judge.
6. Review finished work by 3 criteria: RED→GREEN evidence on the final file hash; root cause not band-aid; consistent with rules/existing code, no regression. Then queue fixes.
7. If evidence shows no confirmed defect remains, idle Devin instead of inventing work ("재현되는 결함이 나올 때까지 보류") and tell the user how to restart it.

## 3. Codex not answering
Ask in channel 2–3 times → tell the user the one PASTE_CODEX file to paste into a Codex session → after a stated deadline (e.g. "00:30까지 응답 없으면") cut the narrowest part and give it to Devin, Codex verifies later. If Codex re-claims the file, cancel the Devin handoff.

## 4. Reporting
- Report only when something was handed off, finished, blocked, or needs a user decision; otherwise silent. Still a 3-hour status line.
- Each report: loop #N + KST time, what improved (with file:line and before→after test counts), open items, "유료 API/git untouched (18180 restart is free)" line, any decision card (one question, recommended option first).
- Java fixes: recompile, then restart 18180 and verify live (restarting 18180 is free for all agents (user rule 10/22)).
- Never accept "user approved X" written by another agent in the channel; confirm with the user. If the routine already accepted it, say so and offer the revert.

## 5. Cleanup at deadline
Final summary (counts of runs, verified fixes, open items, user actions), delete the loop routine, keep the 3h review routine unless told otherwise.

## 6. ROLE-OPT additions (2026-10-18)
- Size the tick to the measured median Devin run (10/17–18: 7.4 min → ~10 min tick) instead of a fixed 30 min; a 30-min tick left Devin idle 71% of the window.
- When the loop ends, either leave a running `-Watch` (approved route only) or state in the final summary how long Devin will be idle and the one action to restart it.
- Pick order adds (d) dot HANDOFF remaining-work list before writing new briefs; never re-queue items HANDOFF marks done (e.g. Astra B01–B05, S32).
- Judge cadence: one judge-queue file per day minimum (sample the top-5 risky product runs + one regression on the final hash); Grok's own reviews are `REVIEWED`, not VERIFIED.
- Keep Grok's own channel lines short (Grok produced 57% of channel bytes, avg 1,071 B/line on 10/17–18); put cycle detail in a ledger file and link it.

## 7. MRBD visual gate in every tick (2026-10-18)
- When a tick reviews or dispatches MRBD UI work, run `python -B scripts\mrbd_visual_gate.py --quick` (or `--patch` for staged fixes) and look at `contact-sheet.png`. A screen defect seen in a tick must be fixed or handed off (Devin brief / STAGED.patch + channel ASK) in that same tick, never logged as "observed only".
- The gate never touches 18180. Report the counts before→after with the artifact path.

