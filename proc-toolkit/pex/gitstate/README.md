# pex gitstate — git-backed process-state store

Snapshots live on an orphan branch `proc-state` in a dedicated worktree
(default `<repo>/../../worktrees/pex-proc-state`; `PEX_STATE_DIR` overrides).
The caller's branch, index and working tree are never touched.

## API
- `ensure_store(repo, store_dir=None, branch="proc-state")` — create/verify the
  store worktree; bootstrap commit on first use. Refuses a store inside the
  repo tree.
- `normalize(snap)` — deterministic copy: procs sorted by (name,pid), conns by
  (lport,pid), `cpu_pct` rounded to nearest 5, `rss_mb` to nearest 10,
  `meta.elapsed_ms` dropped.
- `commit_state(snap, repo, store_dir=None, message=None, diff_summary=None)`
  — writes `hosts/<host>/{snapshot.json,tree.txt,ports.txt}`, appends
  `history.ndjson`, commits as `pex <pex@localhost>`; identical normalized
  snapshot returns `{"commit": None, "unchanged": True}` with no commit.
- `log(store_dir, n=20)` — `[{commit,date,subject}]`.
- `show(store_dir, rev)` — persisted normalized snapshot at `rev`.

## Isolation
Every git call uses explicit `-C`, a 20s timeout and a child env stripped of
`GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE/GIT_COMMON_DIR/GIT_OBJECT_DIRECTORY/
GIT_CONFIG_*`. Before any write the store is re-verified (toplevel == store,
branch == proc-state, common-dir shared with the repo, git-dir distinct from
the caller's). Writes+add+commit run under `store/.pex.lock` (O_EXCL, 30s
stale). No checkout/reset/push/--force ever runs in the caller repo.

## CLI
`gitstate.py ensure-store|commit-state|log|show|normalize` — see `--help`.
Tests: `python -B -m unittest discover -s gitstate/tests -t .` from `pex/`.
