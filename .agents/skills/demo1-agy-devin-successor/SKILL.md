---
name: demo1-agy-devin-successor
description: Use when a Devin session/dispatch is unavailable in the current environment and agy must execute a PASTE_DEVIN brief or a free-form "find the cause on the live server" task itself, with evidence-gated steps to curb hallucination.
---
# agy executes Devin work

## Loop (one template per task, fill in data\agent-handoff\agy-<topic>-<hex>\STATUS.md)
1. INTAKE: read the whole brief; list Goal, allowed files, banned files, Acceptance A1..An, live-call cap. Write them to STATUS.md before touching code.
2. LEASE: `fk.cmd check <brief>` then `__patch_drop__\source_edit_session.ps1 -Action begin`. QUEUED_BEHIND = do only new-file parts.
3. PROBE (no edits): rg the symbols the brief names; record each as `file:line — what it does`. Anything the brief claims that you cannot find = BRIEF_DRIFT, report it, do not create it blindly.
4. REPRO: smallest failing test or live request (18190+). Save output path. No repro = HOLD unless the brief is additive.
5. PATCH: re-read target lines → minimal edit → `.\gradlew.bat compileJava -q` → focused test. Repeat per change.
6. LIVE: start/reuse second instance `scripts\start_second_instance.ps1 -Action start`; ≤3 requests; record id, status, observed model.
7. REPORT (exact shape):
   외부 API: n회 / 상태: DONE|PARTIAL|HOLD / A1..An PASS|FAIL|NOT_RUN + 근거 / FILES_TOUCHED / BRIEF_DRIFT / NEXT 1줄
8. END: `source_edit_session.ps1 -Action end`, work_journal entry.

## Self-check before saying DONE
- Did every PASS cite a command+exit or file:line produced in THIS session?
- Any name/version I typed that I did not see in the repo? → verify or remove.
- Did I touch a banned file? count must be 0.

## Long tasks
Segment every ~45 min: summary + "이어서 할까요?". Same goal PARTIAL 3 times → stop and write a ticket in data/agent-queue/devin.md for later.
