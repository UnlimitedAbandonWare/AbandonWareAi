# reportstate probe

Read-only report-state classification; Python 3.11 stdlib in fixture mode.

## Usage (from the repository root)
```text
python -B proc-toolkit/re-got/probes/reportstate/probe.py --fixture proc-toolkit/_shared/fixtures/zombie.json --overlay proc-toolkit/re-got/_contract/fixtures/zombie.overlay.json --out proc-toolkit/re-got/probes/reportstate/out --timeout-ms 800
python -B proc-toolkit/re-got/probes/reportstate/probe.py --live --out proc-toolkit/re-got/probes/reportstate/out
```
The CLI writes exactly the CONTRACT probe.json keys to <out>/probe.json.
Exit 0: handled, including detected crash/zombie/timeout/permission/schema.
Exit 1: probe internal failure or inability to write its output; no traceback.
Invalid arguments with a usable --out produce a handled schema result.

Each session gets redacted evidence: report_present, alive_within_bound, or an issue.
Missing/blank report: alive beyond bound_min (default 25) => timeout;
dead => crash, or zombie when its PID still holds a port.
Report HTTP codes 401/403/429 => permission; no retry or raw report output.
Malformed agent_sessions => schema. Fixture started timestamps require a timezone.
Overlay keys replace base keys; expected dictionaries merge. hang_ms never sleeps.

Live inputs: C:\Users\nninn\grokbot-tools\devin-dispatch\pool-state.json
and <repo>/var/grokbot-codex-runs/*/exit_code.txt, plus run-local meta/pid/report files.
meta.json supplies the observed pid/startedAt; exit 0 alone is never a report.
Existing psutil is optional in --live only; unavailable inspection is explicit.
Live collection has a bounded read-only daemon worker; it changes no processes.

Reused: _contract/CONTRACT.md, all five _contract overlay and _shared base fixtures.
_shared/schema.py was reviewed; its result.json schema differs, so no import is needed.
No dependency on other lanes. The named skill draft was absent; CONTRACT is SSOT.

Test: python -B -m unittest discover -s proc-toolkit/re-got/probes/reportstate/tests -p "test_*.py"
Verification: 36 tests PASS, exit 0; tests/verification.log contains the captured tail.
RED evidence: tests/red.log and tests/refinement-red.log. Actual live run: NOT_RUN.
Goal tracking unavailable: tool requires a persistent thread; no goal was changed.
BLOCKED: none
