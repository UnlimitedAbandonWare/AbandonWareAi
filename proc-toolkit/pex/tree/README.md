# pex tree — parent/child process tree (Process Explorer left pane)

Public API (`tree.py`, stdlib only):

- `build_tree(snap) -> {"roots":[node], "orphans":[uid]}` — node =
  `{uid,pid,name,ppid,create_time,rss_mb,cpu_pct,children}`. Orphan = ppid
  absent, only self-candidate (pid==ppid), or parent create_time > child
  create_time (PID reuse). Orphans stay visible as roots; cycle members are
  surfaced as orphan roots, so nothing is ever dropped or recursed forever.
- `render_text(tree, max_depth=None) -> str` — ASCII `|-` / `\-` branches,
  line `<pid> <name> <rss_mb>MB [<cpu>%]` (`-`/`[-]` for null metrics).
  Deterministic: sorted by (pid, create_time, uid). max_depth 1 = roots only.
- `subtree(snap, pid) -> tree` — tree rooted at the newest proc with pid.
- `ancestors(snap, pid) -> [proc]` — parent-first chain incl. the orphan root.
- `filter_name(tree, substr) -> tree` — keeps name matches + their ancestors.

CLI (run from `proc-toolkit\pex`):

    python -B tree\tree.py --from _contract\fixtures\snap_a.json
    python -B tree\tree.py --from snap.json --pid 2000 --depth 2 --json
    python -B tree\tree.py --from snap.json --name java

`--from` omitted falls back to live collect via the sibling collect lane.
Malformed/unreadable input prints `{"ok":false,"error_class":"schema",...}`
and exits 0; `--pid` not found exits 2. Tests:

    python -B -m unittest discover -s tree/tests -t .
