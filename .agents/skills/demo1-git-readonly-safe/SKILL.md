---
name: demo1-git-readonly-safe
description: "Use for bounded demo-1 repo-state checks. For an authorized conditional auto-commit, route to demo1-conditional-auto-commit."
---

# demo1-git-readonly-safe

Raw `git status`/`diff` scans big untracked `data/` trees and can block on
the optional index lock (2026-09-29: 9 failures, 457s wall). Inspect via
`scripts/codex_git_inspect.py` — `git -c core.fsmonitor=false
--no-optional-locks` under a hard `--timeout` (default 10s), read-only only.

For explicit commit authorization or an existing approved desktop scope, use
the [conditional auto-commit skill](../demo1-conditional-auto-commit/SKILL.md).
Its orchestrator performs verification and invokes `agent_git_vibe_commit.py`.

## Do

```powershell
python -B scripts/git_experience_recall.py --ask "<topic>" --target <repo-rel> --compact  # prior commits/pitfalls first
python -B scripts/codex_git_inspect.py commit-experience --limit 10 --path <repo-rel> --json
python -B scripts/codex_git_inspect.py head-rev               # HEAD sha + branch
python -B scripts/codex_git_inspect.py diff-names --untracked # changed paths vs HEAD
python -B scripts/codex_git_inspect.py diff-names --cached --path <repo-rel>
python -B scripts/codex_git_inspect.py diff-stat --base HEAD
python -B scripts/codex_git_inspect.py file-hash <repo-rel>
python -B scripts/codex_git_inspect.py changed-since <ref> --json
```

Exit 0 ok · 2 usage/policy · 3 repo/env/timeout — on 2/3 report the reason,
no retry loop, no raw-git fallback. `.env*`/`.secrets`/`auth.json`/`.git`
paths are refused by design. Note: `commit-experience` marks `sourceFreshness`
(`current|drifted|deleted`); always prefer live source when drifted.

## Commit

Within an authorized commit scope, use the conditional auto-commit skill or
invoke the same commit helper directly with a verified, owned path list:

```powershell
python -B scripts/agent_git_vibe_commit.py --repo . --path <owned-path> --message-file <file> --task-id <taskId> --agent "<role>" --acceptance "<summary>" --pattern "<reusable>" --failed-approach "<pitfall>" --follow-up "<next>"
```

One JSON line (`committed|noop|deferred|plan`); `--dry-run` plans without
touching the index. Never pushes, never unstages foreign paths.

## Do not

No `git status`/`diff`, `add`(`-A`/`.`), `commit`, `push`, `pull`, `fetch`,
`merge`, `rebase`, `reset`, `checkout`, `restore`, `stash`, `clean`.
No commit unless asked; no retries on timeout/lock.
