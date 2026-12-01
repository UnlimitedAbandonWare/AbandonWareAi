> MERGED 2026-11-02 -> canonical: .agents/skills/demo1-project-root/SKILL.md (archive copy - do not edit or re-merge).
---
name: demo1-project-root
description: >-
  Use when starting AbandonWare demo-1 source/build work so the Project Root is
  C:\AbandonWare\demo-1\demo-1\src instead of guessing another directory.
---
# demo1-project-root

## Project Root
`C:\AbandonWare\demo-1\demo-1\src` on DESKTOP-M5NOV6K

## When
Any AbandonWare demo-1 source investigate, search, edit, build, Start-RAG, or DevWatch task when Grok has no separate workspace folder setting.

## Rules
1. Use this path as default Project Root / shell working directory.
2. Do not invent another folder each turn.
3. Only switch roots when the user explicitly names another path.
4. Project SSOT: AGENTS.md `DEMO1-PROJECT-ROOT`; companion skill under `.agents/skills/demo1-project-root/`.
5. If an agent reports missing classes, mass compile errors or an unexpected HEAD, first compare its cwd + HEAD with this root (Codex/Clean worktree copies and a `C:\Users\nninn` cwd are not the root).

