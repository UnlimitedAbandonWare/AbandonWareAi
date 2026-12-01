# re-got graph (judge-graph lane)

Builds the CONTRACT.md graph using Python 3.11 stdlib only.
Run from the demo-1 root:

```text
python -B proc-toolkit/re-got/got/graph/graph.py --probes <dir> --out <graph.json> [--attempt N] [--run-id ID]
```

`--attempt` defaults to 0; `--run-id` defaults to the probes directory name.
Each immediate child directory represents one probe, including missing files.
Missing, unreadable, invalid UTF-8, invalid JSON, or malformed records produce
a probe node with `error_class: "schema"`; valid suspects remain available.
Suspect IDs use PID when present, otherwise port; duplicate nodes retain the
maximum score, and repeated edges are emitted once. Unidentified suspects
remain in their probe node without a fabricated suspect identity.
Output keys: `run_id`, `attempt`, `nodes`, `edges`, `classes`.
Output is deterministic; the CLI writes UTF-8 JSON and is silent on success.

Exit codes: 0 = graph written (including detected schema errors);
1 = graph input/output failure; 2 = argparse usage error.
CONTRACT.md specifies no graph-specific exit code policy; these are conventional.

Reused: CONTRACT.md probe/graph shapes and the five-class vocabulary from
`proc-toolkit/_shared/schema.py`; its different result.json validator is not imported.
No other lane modules, external dependencies, model calls, or process actions.

Verification:
```text
python -B -m unittest discover -s proc-toolkit/re-got/got/graph/tests -p "test_*.py"
```
Synthetic tests cover all five classes, malformed/missing files, deduplication,
score retention, CLI arguments, output shapes, and exit codes.

BLOCKED: none
