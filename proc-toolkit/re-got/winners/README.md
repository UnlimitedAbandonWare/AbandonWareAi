# proc-toolkit winner selection

Usage from the repository root:
```text
python -B proc-toolkit/re-got/winners/select.py
python -B proc-toolkit/re-got/winners/select.py --tool portscan
python -B -m unittest discover -s proc-toolkit/re-got/winners/tests -p "test_*.py"
```
No arguments prints `{tool: {impl, score, run_py}}`; paths are absolute.
Only portscan, proctree, textparse and errnorm are accepted.
`--tool X` prints the selected run.py path, or an empty line.
Missing, unreadable or unusable score sources produce `{}` (exit 0).
JSON score reports also work without SCOREBOARD.md.
Exit codes: 0 = selection/help, 2 = invalid CLI arguments.

Import select.py by file location or as a namespace module.
`select_winners(scores_dir=None)` optionally accepts isolated score storage.
`invoke(tool, case, fixture, out, timeout_ms=800)` returns a parsed JSON object,
or None for a missing runner/fixture, invalid input, timeout, spawn failure,
nonzero child exit, or absent/malformed result. No retry is performed.
The child gets INTERFACE.md arguments; its output streams are discarded.
A previous generated out/result.json is removed before invoking a winner.
Timeouts apply only to the child launched by this helper.

Reused: _shared/scorer.py table/summary/JSON formats and elapsed-time tie break;
_shared/INTERFACE.md runner arguments and result.json location; CONTRACT.md.
No source copied from implementation lanes; Python stdlib only.
Tests create synthetic scores/runners under this folder and clean them up.
No live probes, model calls, package installs, or external process operations.
The draft re-backtrack-got-sol61 skill was absent; CONTRACT.md was used.
Goal tracking unavailable: get_goal requires a persistent thread.
BLOCKED: none
