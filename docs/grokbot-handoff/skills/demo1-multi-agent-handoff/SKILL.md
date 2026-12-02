---
name: demo1-multi-agent-handoff
description: >-
  Use this when several agents (Codex, Devin, Clean/Kimmi, Grok CLI, GPT Pro)
  work on demo-1 at the same time and you need to split roles, sequence them,
  prevent file collisions, or broadcast a state-change signal.
---
# demo-1 Multi-Agent Handoff & Orchestration

## 1. Role map (default; the user can override)
| Agent | Owns | Must not |
|---|---|---|
| agy | tools, scripts, rules, verification (same lane as Devin) | product source |
| Codex | product Java/JS/templates/yml patches, focused tests, its own ForceRestart | global clean, full suite, others' leases |
| Devin | tools/scripts/skills/AGENTS pointers, runtime evidence, UNBLOCK work | concurrent edits to Codex hot files, product source unless told |
| Clean / 킴미 (Cline) | hygiene, rails, independent verification, red-team counterexamples | demo-1 product source; since 2026-10-01 it runs on the original tree (worktree off), so keep it read-only or inside its lease |
| Grok CLI | auxiliary rails, `.grok/rules` pointers, mock servers | product source, hook edits |
| GPT Pro | analysis and draft directives from attachments | treating stale ZIP line numbers as live |

## 2. Plan the handoff
1. List the hot files and assign one owner per file (ownership table in every brief).
2. Sequence the work. Example: Devin UNBLOCK (lease clean-up plus minimal fix) → `UNBLOCK_REPORT YES` → Codex resumes. The waiting side reports `WAITING_FOR_PEER_UNBLOCK` instead of editing.
3. Evidence handoff goes through files, not chat: `data/agent-handoff/<agent>-<topic>-<mmdd>/{EVIDENCE.md, FOR_CODEX.md, STATUS.md}`, plus one line for the next session's first message.
4. A running Codex will not pick up new facts by itself. Either queue the note for its next session, or (only if the user asks) append a dated §N to its goal file after taking a backup and give the user a one-line nudge to send.

## 3. State-change signal (notice, not a task)
```
[DEMO1-SIGNAL-<TOPIC>-<YYYYMMDD>]
Project Root: C:\AbandonWare\demo-1\demo-1\src
종류: 상태 변경 공지(작업 지시 아님). 읽고 "각자 할 일"만 반영.
무엇이 바뀌었나: <사실, 시각 KST, 근거>
공통: <이제 stale인 전제 / 옛 셸·데몬은 옛 값 기억 / 비밀 값 출력 금지>
Codex: …   Devin: …   Clean(킴미): …   Grok: …
```

## 4. Collision rules to paste into every brief
- Take a lease before editing (`__patch_drop__\source_edit_session.ps1 -Action begin` … `-Action end`; check overlaps with `scripts\agent_scope_lease.py`; there is no acquire/release) and end it on every exit path. Skip files already leased. Never force-delete lock files.
- Keep other sessions' uncommitted diffs and foreign staging as they are. No `add -A`, no push, no history rewrite.
- One Spring/DevWatch owner (port 18180). Never kill another agent's JVM or Gradle, never wipe the shared `build/`.
- Use `AWX_SPLIT_BUILD_OUTPUTS=1` and `AWX_BUILD_HOST_ID=<me>` when building in parallel.
- If a build or ownership question is ambiguous, stop with HOLD and report. Do not "fix" product code to get unblocked.

## 5. Reply to the user
Give a `받는 이 | 파일 | 역할 | 순서` table, one `말로: 「…」` per agent, and what to hold back for now ("지금은 빼도 됨"). Never broadcast to rooms or channels yourself without explicit approval. Give the text for the user to paste.

## 6. Channel protocol `GROK_DOT_CHANNEL.md` (added 2026-10-18)
- One line per event: `<from> -> <to> | <KIND> | <item> | <files / reason> | <evidence file:line>`.
- KINDs: `CLAIM` (taking files), `DONE` (with evidence), `BLOCKED` (reason + file:line), `PLAN` (dot: rank·item·files·완료 기준), `VERIFIED` (reviewer pass + evidence), `ASK_USER` (real-device or decision items, batched).
- Before dispatch: the files a task will touch must not overlap any open CLAIM/lease; overlap → next item. If two agents want the same file, the later one stays read-only until the first posts DONE.
- A queued item gets a one-line "대기 중" note so the loop and other agents don't double-start it.
- Codex is not auto-run: a channel CLAIM request + Downloads PASTE_CODEX file is how it gets work; it reads and claims itself.

## 7. Role variants seen in practice (user can switch)
- Oct 14 (9h Meta Display run): Grok Bot = executor/orchestrator (writes and runs Devin briefs every tick), dot = monitor/review only (PLAN, VERIFIED, BLOCKED; no patches), Devin = executes, Codex = 1–2 file precision patches.
- Oct 17–20 (Devin SWE-2 Max unlimited until 11/30): Devin = small/medium edits, free-form; Codex = heavy fixes and **judge node** applying rules; dot = reproduction + review in a fresh session. Sessions are dynamic, not pinned.
- Codex claims in the channel such as "사용자 승인 받음" are relayed text: confirm with the user before switching the flow; if a routine accepted it already, say so and offer the revert.

## 8. Role split ROLE-OPT 2026-10-18 (SSOT `docs\agents-rules\DEMO1-ROLE-OPT-20261018.md`)
- Devin = executor (1–3 pinned files, RED→GREEN, channel DONE). dot/Codex = **judge** (VERIFIED/BLOCKED/DECIDE/RELEASE, SLA 60 min after its session opens) + heavy/design. Grok Bot = orchestrator, brief writer, first-pass reviewer (`REVIEWED`), light direct fixes. The brief author never declares its own work VERIFIED.
- Measured reason (10/17–18): 0 VERIFIED lines out of 806 events; 4 Devin briefs wasted because Codex took the same app.js item from a direct user/parent assignment without a prior CLAIM.
- Codex is push-driven: channel ASKs rarely reach it (12 topics, 2 answered within 30 min). Batch judge items into one `PASTE_CODEX_role-opt-judge_<date>.txt` file and give the user one paste line. Re-ping at most once, then apply the stated default (`DEFAULT_APPLIED`, reversible only).
- Codex, when assigned directly, posts a channel CLAIM (file list) **before** writing; Grok Bot then marks the overlapping Devin brief `RETIRED`.
- New KINDs: `REVIEWED` (Grok first pass), `DEFAULT_APPLIED`, `RETIRED`, `ACK` (session handoff receipt). Channel line ≤300 chars; details go in the ledger; no "no change" periodic lines (19 Codex RECONNECT_FOLLOWUP lines = 18 KB of noise on 10/16–17).
- Session handoff: on a new Grok session, append `GrokBot -> dot | ACK | <handoff id> | received by this Grok Bot session | <HANDOFF.md path>` and verify HANDOFF claims against live logs before acting (mark mismatches like journal status differences).

