---
name: demo1-r1-scenario-tester
description: >-
  Use this when the user wants demo-1 UI (Meta Display settings/receiver)
  bug-tested "as if a user were using it" by AI: build or extend the R1 scenario
  tester against a fake server, rank findings by severity, feed them to
  Devin/Codex, and re-run to confirm the count drops.
---
# demo-1 R1 Scenario Tester Loop (2026-10-18)

## Idea
An AI user-simulator that drives the display page logic (e.g. `assets/display/app.js`, `meta/receiver.js`) against a fake server, no new installs, no product edits, no 18180 touch. It replaces "the user tests by hand first".

## Steps
1. Scenarios (start ~6, grow each round; 23+ is normal): save→reopen→refresh; new device; reset/defaults; two tabs editing; server restart / session change; out-of-range and empty inputs; offline/pre-connect apply; apply during save/pairing/copy; server rejects; another device changes a value; corrupted stored value; encoding of uploaded TXT (CP949/UTF-16); hint/transcript auto-hide timing; fixed 600×600 layout check.
2. Each finding: severity (심각/중간/가벼움), file:line, repro steps, expected vs actual.
3. Group by root cause before routing (several "심각" often share one cause, e.g. stale local value overwriting server value on reopen → settle source-of-truth design via Codex).
4. Route: one-file pinned fix → Devin; server+client or design → Codex; record in channel.
5. After each fix, re-run R1; report severity counts before→after (e.g. 심각 3·중간 1 → 심각 0·중간 1), add a regression scenario for the fixed bug.
6. Guard tests: when adding protection tests, prove them by mutation (broken code makes N fail, good code all pass).

## Efficient methods to propose
- Random setting-change sequences + shrink to the shortest failing sequence.
- Record one real session, replay for regressions.
- Screenshot at device resolution (600×600) and pixel-diff for clipping/blank areas (Playwright browser already on PC).

## Domain invariants (Meta Ray-Ban Display)
- Canvas fixed 600×600 (single right lens); never change it — mis-sized output shows nothing. Even G2 (640×350, both lenses) is reference only.
- Layout by pixel height, not line count: hints top, transcript bottom with newest line last; transcript grows when hints hide; status/error in one fixed line.
- Transcript persists; hints hide after the configured idle time and reappear on next speech.
- Server is the source of truth for settings; local cache only after server ack.

## Reply
Top findings with severity counts, which agent got which, what needs the user (real-device check, a product decision card).

