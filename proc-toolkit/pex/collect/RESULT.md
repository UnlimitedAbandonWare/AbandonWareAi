BREADCRUMB: pex collect devin 20261109

# RESULT — lane collect (pex)

Verdict: DONE. All acceptance items verified on DESKTOP-M5NOV6K (Windows, Python
3.11.15, psutil 7.2.2) — evidence: commands+exit codes below, logs/snapshots under
`data/agent-handoff/pex-collect/`.

## Design note (read first)
Per-proc `as_dict`/getters cost ~50-150ms each on this ~950-proc host (measured:
`pid+name` 21ms, full ATTRS 117-139ms per proc), so a literal
`process_iter(attrs=FULL)` pass can never meet the <10s live requirement. collect()
therefore keeps psutil first — `process_iter()` drives enumeration + fake-module
injection + exception classes (collector.py:302) — then hydrates missing fields
from ONE bulk `Get-CimInstance Win32_Process` query (~1s, collector.py:261) or
per-proc `as_dict` fallback (collector.py:350), enriches kept procs with psutil
getters + cpu two-sample under a soft time margin (collector.py:400), and reads
conns via `psutil.net_connections` with `netstat -ano` fallback
(collector.py:489,517). `meta.collector`="psutil" because psutil drives the
pipeline; pure-CIM path only when psutil import fails (collector.py:591-592).

## Acceptance evidence
1. `validate(snap_a)==[]`, `validate(malformed)`->schema errors, no traceback —
   test_collector.py:89-108 (snap_a/b + s1..s5 + malformed + non-dict);
   `validate` at collector.py:663. PASS via unittest below.
2. FAKE psutil injected via `mock.patch.object(collector,"psutil",fake)` ->
   schema-valid snapshot incl. uid/key/cmd_hash — test_collector.py:117-142;
   uid/key/hash built in `_proc_record` collector.py:183-211; cmd_hash =
   sha1('\x00'.join(redacted))[:12] collector.py:137-143 (verified against all
   fixture hashes). Secret `--api-key=sekrit-value` masked to `***` and absent
   from the snapshot JSON.
3. dev scope keeps descendants of DEV_NAMES and drops unrelated (and keeps
   ancestors, matching fixtures: System/explorer present in snap_a/b) —
   `_dev_filter` collector.py:558-579; test_collector.py:144-166 asserts pid 400
   (svchost) dropped, 310 grandchild + 100 ancestor kept.
4. AccessDenied on one proc -> exactly ONE aggregated `errors[]` permission entry
   (deduped by pid across info/as_dict stages, collector.py:596-599), proc kept
   with nulls, `validate()==[]` — test_collector.py:168-181.
5. Live run on this PC: `python -B collect/collector.py --scope dev --out
   data/agent-handoff/pex-collect/live_dev.json` -> `665 procs, 203 conns,
   0 errors, 2953ms`, exit 0 (<10s), `collector.validate()==[]` (also `--scope
   all`: 955 procs, 462 conns, 0 errors, 4140ms, exit 0).
6. `python -B -m unittest discover -s collect/tests -t .` from `pex\` -> exit 0:
   `Ran 15 tests in 1.885s ... OK` (green.log).
7. `python -B collect/collector.py --help` -> exit 0 (help.txt).
8. README.md 29 lines <= 40; RESULT.json written next to this file.

## Behavior details
- Per-proc try/except: AccessDenied keeps proc + one permission entry;
  NoSuchProcess skipped (collector.py:326-343); mid-iteration generator errors
  handled (collector.py:314-325).
- `timeout_ms` = hard budget; overrun -> partial snapshot + `errors[]` timeout
  entry; CLI exit 3. Optional enrichment uses soft margins so it degrades to
  nulls instead of erroring (collector.py:407-408,448-464).
- Timeout -> exit 3, schema findings -> 2, internal -> 1 (collector.py:805-841).
- `load` tolerates broken JSON -> stub dict that `validate` flags
  (collector.py:636-652); UTF-8 BOM/UTF-16/cp949 handled.
- Redaction: `redact/redact.py` imported by file path when present
  (collector.py:111-125), else local masker (collector.py:74-108) covering
  --token/--api-key/--password/-p<pw>/secret key=val, Bearer, sk-/ghp_/xox/AKIA,
  >=32-char blobs, URL user:pass@.
- No secrets/env values read or printed; no git writes; no process kill/suspend.
