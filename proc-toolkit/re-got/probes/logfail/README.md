# logfail probe

Read-only recent-log failure analysis; Python 3.11 stdlib only.

Usage from the repository root:
```
python -B proc-toolkit/re-got/probes/logfail/probe.py --fixture proc-toolkit/_shared/fixtures/crash.json --overlay proc-toolkit/re-got/_contract/fixtures/crash.overlay.json --out proc-toolkit/re-got/probes/logfail/out
python -B proc-toolkit/re-got/probes/logfail/probe.py --live --out proc-toolkit/re-got/probes/logfail/out --timeout-ms 800
python -B -m unittest discover -s proc-toolkit/re-got/probes/logfail/tests -p "test_*.py"
```

Output: `<out>/probe.json`, exactly the CONTRACT probe keys.
Exit 0: handled, including detected failures and malformed fixture/CLI input.
Exit 1: internal probe failure or inability to write the output.
`--fixture` and `--live` are exclusive; `--overlay` requires `--fixture`.
`hang_ms > timeout-ms` emits timeout immediately, with no sleeping.

Overlay keys replace base keys; `expected` dictionaries merge.
Analyze `logs` strings plus base/merged `raw_errors` strings or `{text,pid,port}`.
Non-string log entries and malformed raw-error records produce schema findings.
OOM/nonzero exit/exception => crash; timed out/deadline => timeout;
401/403/429/access denied => permission; bind conflict/not running => zombie;
parse/JSON/schema errors => schema. Successful exit 0 is healthy.
Primary class order: permission > crash > zombie > timeout > schema.
Evidence contains the top 10 pattern counts; up to 20 suspects include PID/port.
No raw log text, credentials, headers, or private paths appear in output.

Live reads the newest recursive `logs/**/*.log` and newest
`var/grokbot-codex-runs/*/stderr.txt`: up to 64 KiB and 200 lines per file.
Traversal caps at 2048 entries per tree; cap hits are recorded in evidence.
Fixture files cap at 512 KiB. Protected paths and reparse paths are refused.
The deadline is checked during traversal, reads, and analysis; no process changes.

Reused: CONTRACT merge/output rules and shared read-only fixtures in tests.
Optional `errnorm.normalize(text)` is called when available; local rules cover
missing/unsupported/broken normalizers and reject unknown-text false alarms.
Shared schema.py validates a different result format, so it is not imported.
The named skill draft was absent; CONTRACT.md supplies the interface SSOT.
BLOCKED: goal tracking only (get_goal requires a persistent thread).
