BREADCRUMB: pex tree devin 20261109

# RESULT — lane `tree` status DONE

Files: `tree/tree.py`, `tree/tests/test_tree.py`, `tree/__init__.py`,
`tree/tests/__init__.py`, `tree/README.md` (27 lines), `tree/RESULT.json`.

## Acceptance evidence (all run from `proc-toolkit\pex`, python -B)

- snap_a orphan/chain: devin.exe 3000 (ppid 9999 missing) in orphans;
  java 2100 <- pwsh 2000 <- explorer 1000 <- System 4.
  tree.py:62 `_resolve_parent`; tests test_orphan_missing_ppid:32,
  test_chain_explorer_pwsh_java:37. CLI render shown below.
- `ancestors(snap_a,3100) == [devin.exe]` — tree.py:199 `ancestors`;
  test test_snap_a_cmd_ancestor_is_orphan_devin:93.
- pid==ppid and 6<->7 cycle terminate; cycle member surfaces as orphan root —
  tree.py:113-131 visited post-pass; tests :64,:72.
- render deterministic (same output twice, test :121) + max_depth honored
  (test :132; depth1 = 2 root lines).
- malformed.json -> `{"ok":false,"error_class":"schema",...}` exit 0 —
  `python -B tree\tree.py --from _contract\fixtures\malformed.json` exit 0.
- `python -B -m unittest discover -s tree/tests -t .` exit 0:
  `Ran 25 tests in 1.843s / OK` (green.log).
- `python -B tree\tree.py --help` exit 0.
- README.md 33 lines (<=40); RESULT.json status DONE, tests_run 25, failed 0.

## Design notes (추정 표기)

- 사실: ports lane's `_ancestor_names` drops the snapshot-boundary root; tree
  keeps it — required by the `ancestors(snap_a,3100)==[devin.exe]` acceptance.
- 사실: PID reuse handled by `parent.create_time <= child.create_time`; when
  either side is null the parent is accepted (cannot disprove).
- 추정: `--depth` counts levels from 1; depth<1 renders empty.
- 추정: multiple procs sharing a pid -> newest create_time wins (subtree,
  ancestors, parent resolution).

## Verified CLI render (snap_a)

```
4 System 50MB [0%]
\- 1000 explorer.exe 150MB [0%]
   \- 2000 pwsh.exe 90MB [0%]
      |- 2100 java.exe 1500MB [35%]
      |- 2200 node.exe 300MB [5%]
      \- 2300 python.exe 30MB [0%]
3000 devin.exe 120MB [0%]
\- 3100 cmd.exe 10MB [0%]
```

Evidence: `data/agent-handoff/pex-tree/green.log`.
