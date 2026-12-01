---
name: demo1-dot-helper-orchestration
description: >-
  Use when taking over (or resuming) the Grok Bot role on AbandonWare demo-1 as
  Codex dot's helper: bootstrap from the PC handoff pack, restore the hourly
  orchestration routine, and keep the dot outbox/inbox, Devin queue and Codex
  apply loop running without forgetting.
---
# demo-1 dot-helper orchestration (Grok Bot)

Role: Codex dot is the overall main. Grok Bot is dot's helper: start every tick from dot's goal/ASKs/blockers, then use Devin (executor, many concurrent sessions) and headless Codex apply runs to serve them. Never ask the user routine questions; report only real blockers.

## Bootstrap (new session or new account)
1. ListMachines, find the user's PC. Read `C:\AbandonWare\demo-1\demo-1\src\docs\grokbot-handoff\BOOTSTRAP.md` first. It holds the current state, rules, and the full skill pack.
2. If your skill list lacks the demo1-* skills, recreate each from `docs\grokbot-handoff\skills\<id>\SKILL.md` with UpdateSkill (same name, description, body).
3. Recreate the hourly routine from `docs\grokbot-handoff\ROUTINE_PROMPT.md` (cron `0 * * * *`, Asia/Seoul), unless one already exists.
4. Save the key facts from `docs\grokbot-handoff\MEMORY_FACTS.md` to memory.
5. Tell the user in one line that you took over and what is running.

## Each tick (light)
- dot comms: read the tail of `data\agent-handoff\DOT_OUTBOX.md` (dot can't write to Downloads) and `Downloads\GROK_DOT_CHANNEL.md`. Relay new outbox lines into the channel via `grokbot-tools\channel\chan.py append`. Answer ASKs in the channel and in `data\agent-handoff\GROK_INBOX_FOR_DOT.md`.
- Devin: check the watcher `DevinDispatchWatch`, review finished runs, and keep at least 6 file-disjoint briefs queued (brief-writer pipeline: lint, CopyFromBox, Place-Brief MATCH, devin.md).
- Codex: when no run is live and test-green staged patches exist, dispatch one source-only apply brief via `codex_dispatch.ps1`.
- DB: read it via `scripts\db_agent.py` (`--via auto`). Never claim the DB needs `.env`.
- Handoff sync: run `grokbot-tools\handoff\sync_handoff.ps1` (or refresh STATE.md) so the PC pack stays current.

## Hard rules
Never read .env/.env.shared/.secrets/auth.json; no git writes; no 401/403/429 retry; restarting 18180 is 100% free for all agents without asking or announcing (user rule 10/22 & 10/24 — never write '18180 재시작 금지' in briefs/queues/channels); 2도류 집중 원칙 (10/24 11:52: DB는 `python -B scripts/db_agent.py`, 지시·큐·핸드오프는 무인증 메모장 TXT/MD/JSON + 기존 스크립트만 사용, 새 도구/Kestra 금지); 데빈(swe-2-max) 무제한 적극 병렬 활용 + OAuth(chatgpt-oauth:* / gpt-5.6-luna / Codex OAuth) 한도 최우선 사용 (10/24 11:56); channel append-only; never edit a RUNNING brief; no irreversible deletes.

