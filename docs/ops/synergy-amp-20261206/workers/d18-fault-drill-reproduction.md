# D18 isolated fault-injection and recovery drills

All four drills passed in run `cc06688b0c14432ea9017b0cec513309` on 2026-12-06 at 00:56:37–00:56:41 KST. The checkout HEAD matched the requested base `7d2937464549e25d288ab669dc69fcac3265c53d`. Each drill ran in its own subprocess and returned exit code 0. The previous dispatch was deferred at `cpu_wait` before obtaining a Devin run ID.

| Drill | Elapsed | Exit | Observed result |
| --- | ---: | ---: | --- |
| Provider denial fence | 495.894 ms | 0 | Synthetic 401, 403, and 429 receipts each produced `STOP_NO_RETRY`, with one supervisor poll and zero replacement calls per code. The offline planner also fenced each denial when context pollution was present. |
| Lease recovery | 1,797.378 ms | 0 | The lease CLI quarantined one expired lease after confirming its owner process had exited. The quarantine receipt and moved lease matched the original lease fingerprint. A foreign lease with an active heartbeat was skipped as `live-lease` and stayed byte-for-byte intact. The follow-up scan freed only the reclaimed target. |
| Loopback outage and recovery | 463.888 ms | 0 | The TCP probe observed the listening socket, the outage, recovery on the same ephemeral port, and closure during cleanup. The fixture started one replacement listener after detecting the outage. The interval between outage and recovery observations was 1.050 ms. |
| Polluted worker handoff | 344.196 ms | 0 | Step bloat and an identical-error loop selected `FRESH_SPEC`. The planner reduced an 8,103-byte synthetic input to a 453-byte UTF-8 handoff, preserving the replacement ID, base, scope, evidence, next check, and acceptance. The unrelated transcript was excluded, and the healthy control returned `KEEP`. |

## Reproduce

From the repository root, run:

```powershell
python -I -B var/synergy-amp-poc/d18-fault-drill-reproduction/run_drills.py
```

The runner writes [drill_results.json](../../../../var/synergy-amp-poc/d18-fault-drill-reproduction/drill_results.json) with the run ID, timestamps, subprocess exits, and observations. A rerun replaces that receipt with a new run. Each denial watcher returns exit 1 for the injected failure. The drill exits 0 only after it verifies the fence. The lease scan, native recovery command, and follow-up scan each returned exit 0.

The drills exercise the repository's [supervisor](../../../../scripts/agy_devin_supervisor.py#L611), [lease CLI](../../../../scripts/lease_conflict_autoflow.py#L1023), [native lease recovery](../../../../__patch_drop__/source_edit_lease_contract.ps1#L476), [TCP probe](../../../../scripts/core_service_sentinel.py#L238), and [context planner](../../../../scripts/devin_context_reset_plan.py#L506). The fixture controls listener restart, provider denials enter as local JSON receipts, and the replacement context is generated offline. These timings apply to the local fixtures.
