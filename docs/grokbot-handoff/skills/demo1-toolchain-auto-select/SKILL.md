---
name: demo1-toolchain-auto-select
description: >-
  use this when starting vibe-coding or verification on a multi-stack repo:
  detect existing build/test/runtime markers, pick the smallest matching in-repo
  command, verify, and reuse—never install new deps when an equivalent already
  exists.
---
# Toolchain auto-select (generic)

## Loop

1. **Detect** build/runtime/test markers already in the tree (wrapper scripts, package.json scripts, smoke/verify helpers).
2. **Select** the smallest matching path for the change class.
3. **Run** that one path.
4. **Verify** with its native proof (task exit, reload log, script exit).
5. **Reuse** the same path for the rest of the goal.

## Prefer existing over new

- Prefer project wrappers (`gradlew`, `npm` scripts, `scripts/*smoke*`, `scripts/*verify*`) over installing linters, formatters, or E2E frameworks.
- Do not invent gates (e.g. `npm run typecheck`) when no script exists.
- Do not add hot-reload frameworks if the repo already has a restart/watch path.

## Change-class heuristics

- Compiled language edit → project compile/rebuild then process recycle; never claim success from a stale process HTTP 200.
- Narrow unit → focused test filter, not full suite by default.
- Named subsystem → matching smoke/verify script if present.
- Static assets without a package manager → eyeball + existing contract tests only.

## Project-specific maps

Keep concrete paths and ports in the repo `AGENTS.md` / project skill (for demo-1: `DEMO1-TOOLCHAIN-AUTO-SELECT` and `.agents/skills/demo1-toolchain-auto-select`).

