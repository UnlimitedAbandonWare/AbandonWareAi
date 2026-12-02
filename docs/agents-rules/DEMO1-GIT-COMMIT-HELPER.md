# DEMO1-GIT-COMMIT-HELPER — agent_commit.py

- ID trigger: an agent needs one command for "commit only my owned paths" →
  `python -B scripts/agent_commit.py`. Thin wrapper over
  `conditional_local_git.commit_selected` (policy gate) + `git_staged_guard`
  rules. Default is a dry-run plan — pass `--apply` to commit. Never pushes;
  foreign staged entries stay byte-identical.

## Usage

```
python -B scripts/agent_commit.py --repo . [--path p ...] [--paths-file f]
    --message-file msg.txt [--task-id id] [--apply]
```

- `--paths-file`: UTF-8 **no BOM** (else `paths-file-bom`, exit 2); LF/CRLF
  lines, `#` comments/blanks skipped; NUL-separated also accepted. Unioned and
  deduped with `--path`.
- `--message-file`: Reason/Verify/Constraint (or 이유/검증/제약) labels required
  → else `message-missing-reason-verify-constraint` exit 2 with a `hint`.
  `--task-id` appends a `Task-Id:` trailer.
- Pre-staging exclusions, reported in `excludedPaths[{path,rule}]` (never file
  contents): `scratch/` `w6f257/` `_rescue/` `backups/` prefixes, any
  `__pycache__` segment, leaf `*.bak`/`*.bak-*`/`*.bak_*`/`*.bak.*`, worktree
  file >5,000,000 B (`oversized-candidate`), NUL in first 8 KB
  (`binary-candidate`, `docs/reports/` ≤1 MB image carve-out honored), plus
  `path_forbidden` (`forbidden-path`) and guard `path_rule`
  (e.g. `runtime-data-path`).
- Guard secret patterns are applied to worktree bytes before staging; flagged
  own paths drop out with path+rule. On `--apply`, a staged-scan finding is
  mapped back via pathHash, dropped, and the commit retried — foreign staged
  paths are never unstaged, altered, or committed.
- `var/git-commit-window.flag` open → deferred `user-commit-window-open`
  exit 4 in plan and apply modes.
- Outcome JSON on stdout: `plan` (exit 0) · `committed` (0) · `deferred`
  (gate exit 2/3/4) · `error` (2). Fields: `candidatePaths`, `excludedPaths`,
  `pathsFileCount`, `foreignStagingPreserved`, `commit`,
  `publish:"not-in-scope; AWX_PUBLISH_APPROVED-gated lane = git_ship.py push --apply"`.
- Unchanged prohibitions (DEMO1-GIT-LOCAL-FIRST): push/pull/fetch/merge/
  rebase/reset/clean, `add -A`/`add .`/`commit -a`, `--amend`, `--no-verify`,
  unstaging foreign paths, deleting `.git` or `index.lock`.
