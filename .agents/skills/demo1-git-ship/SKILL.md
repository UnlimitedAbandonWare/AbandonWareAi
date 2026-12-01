---
name: demo1-git-ship
redirect: demo1-git-vibe-workflow
description: >-
  Redirect alias → demo1-git-vibe-workflow — 커밋·git 정리 진입(git_ship_easy).
---

# demo1-git-ship

SSOT: `docs/agents-rules/demo1-git-ship.md` — read it before running.

Agent entry: `python -B scripts/git_ship_easy.py <subcommand>`; usage:
`docs/agent-tooling/git-tools-unified-ko.md`. Named `ship` delegates only to
`agent_git_vibe_commit.py` and defaults to dry-run; `pr`/`ci` are read-only.
The legacy BAT/menu examples below retain their existing user workflow.

```
Git-Ship.bat status          # branch/upstream/staged/index.lock
Git-Ship.bat junk            # junk candidates (add --apply to unstage)
Git-Ship.bat scan --staged   # secret shapes -> real/fake/word
Git-Ship.bat ship            # dry-run plan; first line "DRY-RUN: ..."
Git-Ship.bat ship --apply --message "m"   # needs AWX_PUBLISH_APPROVED=1 to push
```

Dry-run by default. Push is new-branch only (never main/master, never
force). index.lock is waited on, never deleted.
