---
name: demo1-vibe-git-auto-continue
description: >-
  use this when AbandonWare demo-1 vibe coding hits git lock, partial commit vs
  foreign staging, or conditional_local_git blockers and should continue without
  user quiz cards
---
# demo1 vibe Git auto-continue

Project Root: `C:\AbandonWare\demo-1\demo-1\src`

## Entry
- `python -B scripts/conditional_local_git.py` (`policy|check|scan|commit`)
- Policy SSOT: `.grok/rules/demo1-conditional-local-git.md`
- Secret guards: `scripts/git_secret_guard.ps1`, `scripts/git_staged_guard.py`
- Prefer `F:\git\cmd\git.exe` if PATH empty

## Soft AUTO (no user 1/2 questions; journal `AUTO:<reason>`)
1. Stale `.git/index.lock`: size 0, aged ≥1 day, no git writer process, index hash stable → move to `data/agent-handoff/<task>/index.lock.bak-<date>` then remove. Else keep + BLOCKED.
2. Foreign/unknown staged (e.g. SelfAskPlanner…): preserve; exclude from this commit; do not unstage.
3. Selective commit: commit only `--path` owned files; leave other staged untouched; keep default exact-match mode; additive feature OK.
4. Do not overwrite another session's conditional-git policy; reuse and sync AGENTS marker only if free.
5. Never ask “delete lock?” / “allow feature?” / “who owns staging?” for the soft cases above.

## Hard stop (ask or BLOCKED)
Secret values in log/commit; delete `.git`; history rewrite; `reset --hard`; `clean -fdx`; push/pull/fetch/merge/rebase without explicit user remote ask; force-delete others' leases; unstage others; `add -A` / `commit -a` / `--no-verify`.

## Intended main remote
`https://github.com/UnlimitedAbandonWare/AbandonWareAi` (do not force-push without explicit ask).

