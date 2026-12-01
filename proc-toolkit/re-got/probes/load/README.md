# Load probe
Read-only CPU/RAM pressure and top 10 processes by CPU and RAM.

Usage from the repository root:
```powershell
python -B proc-toolkit/re-got/probes/load/probe.py --fixture proc-toolkit/_shared/fixtures/timeout.json --overlay proc-toolkit/re-got/_contract/fixtures/timeout.overlay.json --out proc-toolkit/re-got/probes/load/out
python -B proc-toolkit/re-got/probes/load/probe.py --live --out proc-toolkit/re-got/probes/load/out --timeout-ms 800
python -B proc-toolkit/re-got/probes/load/probe.py --live --out proc-toolkit/re-got/probes/load/out --watch 10 --every 2
python -B -m unittest discover -s proc-toolkit/re-got/probes/load/tests -p "test_*.py"
```

Exit codes: 0 = handled, including detected pressure/schema/permission/timeout;
1 = internal probe or output failure. Invalid arguments are handled as schema.
`--watch N` accepts 1..120; `--every S` must be finite and positive (default 1).
Watch replaces `load.jsonl`, writes N contract-envelope samples, and updates
`probe.json` with the latest sample. Every sample has its own timeout budget.
Sampling starts are at least S seconds apart; collection time may exceed S.

`probe.json` follows CONTRACT.md exactly, including only its six top-level keys.
Evidence strings contain `cpu_pct=`, `ram_free_gb=`, `top_cpu=`, and `top_ram=`;
the last two values are JSON lists with pid/name/ppid/cpu_pct/ram_gb.
CPU >=90% or available RAM <5 GiB yields a timeout pressure suspect scored 0.5.
Process CPU can exceed 100% on multicore hosts; machine CPU cannot.
Process memory uses RSS/GiB; available memory is psutil.virtual_memory().available.
Fixture processes come from load.processes or the merged base processes list.
Missing process metrics are null and sort after known metrics, never invented.
Malformed load/identity/metrics produce schema. Fixture hang_ms never sleeps.

Reused: shared base fixtures, contract overlays, and CONTRACT.md merge semantics.
Shared schema.py targets the older result.json shape, so it is not imported.
Fixture/tests require stdlib only; psutil is imported exclusively for --live.
Live mode uses a 0.5-second CPU interval; insufficient time yields timeout.
Access-denied processes are counted as permission; exited processes are skipped.
Deadline-limited live samples retain metrics and mark rankings partial;
unread process names/parents stay null. Only top candidates need detail lookups.
No command lines, credentials, process mutations, network calls, or installs.
The draft re-backtrack-got-sol61 skill was absent; CONTRACT.md is authoritative.
Goal lifecycle: NOT_RUN (goal tools require a persistent thread here).
BLOCKED: none
