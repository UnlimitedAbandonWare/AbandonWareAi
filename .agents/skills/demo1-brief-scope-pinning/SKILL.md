---
name: demo1-brief-scope-pinning
description: "Use when writing a devin-dispatch brief so the scope parser binds the right files — folder paths and missing trigger lines silently degrade a run to read-only · 스코프 핀"
---

# demo1-brief-scope-pinning

The dispatcher starts a brief only when its pinned files do not overlap a
running brief; parsing is mechanical, so phrasing decides whether the run
binds at all. Repeated failure: a brief scoped by a folder path parses to
zero files and is treated as read-only research (it runs but mutates
nothing -> PARTIAL/no-op).

## Parser contract (docs/grokbot-handoff/skills/demo1-devin-dispatch-executor/SKILL.md:23)

- Pinned files come ONLY from lines starting `수정 허용` / `수정 대상` /
  `허용 파일` / `pinned` / `allowed files` (금지 lines are excluded).
- Overlap is compared on the last two path segments, lowercased —
  `src/a/b/C.java` and `x/y/b/C.java` collide; pin deeper or rename.
- A brief with NO parseable file list = read-only research (allowed to
  run, cannot mutate).

## Rules for writers

1. Pin files, not folders: expand every folder scope to a concrete file
   list (`data/agent-handoff/<task>/REPORT.md`, not the folder). If a
   folder genuinely is the scope, still list at least one anchor file.
2. One file per line, repo-relative paths.
3. Put forbidden paths on separate `변경 금지`/`금지` lines — they are
   not pinned and not checked for overlap.
4. Keep the last two segments unique vs other queued briefs.
5. Verify with `python -B scripts/devin_brief_lint.py <file>` before
   queueing (FIT GOOD/SPLIT, not HANDOFF).
