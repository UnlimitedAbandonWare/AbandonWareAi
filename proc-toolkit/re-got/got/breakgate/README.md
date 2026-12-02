# Break-gate judge

Pure Python 3.11 stdlib judge; decides only, with no runner imports or execution.
All paths in this example are relative to the repository root:

```text
python -B proc-toolkit/re-got/got/breakgate/judge.py --graph graph.json --out verdict.json [--max-retry 1]
python -B -m unittest discover -s proc-toolkit/re-got/got/breakgate/tests -p "test_*.py"
```

Import `decide(graph: dict, max_retry=1) -> dict` from judge.py.
It does not mutate the graph or perform I/O; invalid decision inputs raise ValueError.
Priority: permission > crash > zombie > timeout > schema.
Schema retries below the limit, then abandons; timeout retries, then promotes.
Crash/zombie always promote; permission always abandons with human follow-up.
No classes yields PASS, score 1.0, primary_class null, next.executor none.
Other scores: global maximum suspect score times the primary class severity
(crash .9, zombie .8, permission .7, timeout .5, schema .3).
Both probe.suspects and suspect-node scores count; no suspects defaults to 0.0.
RETRY delegates no executor; PROMOTE selects codex-sol61; ABANDON selects human.
The caller controls retries; the judge never launches that follow-up.
Exit codes: PASS 0, internal/input/output error 1, RETRY 2, PROMOTE 3, ABANDON 4.
Unreadable/corrupt graphs write {"verdict":null,"error":"<reason code>"}.
If the output cannot be written, the error goes to stderr and exits 1.
Outputs omit input paths, exception details, and raw graph evidence.
Reused: the re-got CONTRACT.md policy, CLI shape, class vocabulary, and exit codes.
Shared schema.py validates a different result format; no sibling module is needed.
The named skill draft was absent; CONTRACT.md is the interface SSOT.
Verification logs are under verification/; tests create temporary files in this lane.
Goal tracking: NOT_RUN (tool requires a persistent thread unavailable in this run).
BLOCKED: none
