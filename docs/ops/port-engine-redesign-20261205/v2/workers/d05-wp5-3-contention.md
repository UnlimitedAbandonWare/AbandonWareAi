# D05 WP5-3 cross-allocator contention

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## Verdict

**PASS (scoped stress experiment only).** The current `AgentPortLease` and `MultiAgentSandboxAllocator` implementations survived a 24-process Windows contention run with **zero deadlocks and zero duplicate/collision port grants**. This is evidence for the isolated allocator-store experiment, not approval of a product-source patch and not a MAIN/Caddy lifecycle test.

## Static lock-order anchors

- `MultiAgentSandboxAllocator.acquire` enters `self.store.mutex()` and then `self._lease_alloc_lock()` in one nested context at `scripts/multiagent_sandbox_allocator.py:617`; `_lease_alloc_lock` documents that it is acquired **after** `store.mutex()` at `scripts/multiagent_sandbox_allocator.py:449-450`.
- `AgentPortLease.acquire` takes only the lease allocation lock at `scripts/agent_port_lease.py:581` and reads the sibling sandbox allocation state inside that lease lock at `scripts/agent_port_lease.py:592`.
- The harness did not edit those files. It wrapped child-local object instances only to record acquisition order (`var/port-engine-poc/v2/d05-wp5-3-contention/contention_harness.py:97-143`).

## Harness and run

Command run from `C:\AbandonWare\demo-1\demo-1\src`:

```powershell
python -B var\port-engine-poc\v2\d05-wp5-3-contention\contention_harness.py --children 24
```

Exit code: **0**.

Final run directory: `var/port-engine-poc/v2/d05-wp5-3-contention/run-20261205-234927-44036/`.

Harness properties:

- 24 real Python child processes were spawned with explicit process creation flags (`contention_harness.py:745-774`). All 24 exited with return code 0 and no timeout (`run-20261205-234927-44036/summary.json:19-20`, `:194-199`).
- Each child first bound a real TCP listener with port 0, so Windows assigned a real ephemeral port (`contention_harness.py:244-246`). The parent verified 24 unique ephemeral ports by connect probe, loopback bind probe, and wildcard bind probe (`summary.json:505-510`; raw rows in `ephemeral-socket-verification.json:1-201`).
- The allocation matrix issued 12 attempts for each of lease-explicit, lease-auto, sandbox-explicit, and sandbox-auto. Two low ports were deliberately cross-contended; separate high ports gave each explicit allocator positive grants (`contention_harness.py:330-368`).
- Every successful primary grant was immediately bound as a real wildcard TCP listener and held until the controlled release gate (`contention_harness.py:282-297`). A duplicate grant would therefore also become an OS bind failure.
- The cleanup-pending fixture is explicit and isolated: the harness acquired port 26000, then rewrote only that fixture lease to expired `cleanup_pending` in the run-local store (`contention_harness.py:382-385`; fixture receipt `run-20261205-234927-44036/config.json:24-28`).
- One probe per child round-robined cleanup-pending and preview-port checks across both allocators (`contention_harness.py:262-277`).

## Measured results

| Metric | Result | Evidence |
|---|---:|---|
| Child processes requested / result files / zero exits | 24 / 24 / 24 | `summary.json:19-20`, `:194-199` |
| Total operations / primary allocation operations / probes | 72 / 48 / 24 | `summary.json:219-224` |
| lease-auto grants | 12/12 | `summary.json:227-232` |
| sandbox-auto grants | 12/12 | `summary.json:233-238` |
| lease-explicit grants | 6/12 (6 expected contention denials) | `summary.json:239-244` |
| sandbox-explicit grants | 6/12 (6 expected contention denials) | `summary.json:245-250` |
| Unique primary granted ports | 36 | `summary.json:470` |
| Duplicate grant groups | none | `summary.json:471` |
| Collision count | **0** | `summary.json:472-480` |
| Median / p95 / worst primary allocation latency | **176.114 / 6239.965 / 7032.160 ms** | `summary.json:481-488` |
| Median / p95 / worst all-operation latency | 71.217 / 5849.319 / 7032.160 ms | `summary.json:489-495` |
| Observed sandbox lock sequences / order violations | 30 / 0 | `summary.json:497-500` |
| Observed lease lock sequences / order violations | 36 / 0 | `summary.json:500-501` |
| Lock-busy failures | 0 | `summary.json:502-503` |
| Deadlocks (child timeout or missing exit receipt) | 0 | `summary.json:11-17`, harness definition `contention_harness.py:830-850` |
| Post-grant OS bind failures | 0 | `summary.json:477` |
| Ephemeral sockets live/unique/connect/busy verified | 24/24/24/24 | `summary.json:505-510` |
| Cleanup releases | 18 lease + 18 sandbox | `summary.json:964-965` |

The complete ordered operation receipt is `run-20261205-234927-44036/contention-log.jsonl` (72 lines). Useful spot checks:

- `contention-log.jsonl:4` — sandbox explicit request for cross-contended 26001 was denied as `lease-allocated` after observed `["M","L"]` acquisition.
- `contention-log.jsonl:10` — sandbox explicit request for unique 26044 succeeded, then bound the real OS port.
- `contention-log.jsonl:38` — lease cleanup-pending probe on 26000 was denied with skipped cause `lease-held`.
- `contention-log.jsonl:45` — sandbox cleanup-pending probe on 26000 was denied as `lease-allocated` after observed `["M","L"]` acquisition.
- `contention-log.jsonl:39` — sandbox preview probe on 25080 was denied as `reserved-port`.
- `contention-log.jsonl:41` — lease preview probe on 25081 was denied as `protected-port`.

## Collision accounting

The harness counted as collisions: duplicate primary grants, any cleanup-pending probe grant, any preview probe grant, overlap with a live ephemeral socket, any post-grant OS bind failure, and any primary grant of a cleanup/preview port (`contention_harness.py:477-518`). Every component was zero (`summary.json:472-480`).

## Interpretation and limits

- The multi-second tail latency is real lock-queueing latency under the shared lease lock, not a hidden deadlock: every child exited, no lock-busy failure occurred in the final run, and all lock sequences completed in the expected order.
- This validates cooperative allocation-state serialization for the isolated store. It does **not** prove that a non-cooperative external process cannot bind a port after either allocator's probe; that probe-to-bind race remains outside this WP5-3 contention experiment.
- The cleanup-pending row is a deliberately seeded store fixture, not a reconstructed interrupted verify. It is sufficient for the acceptance question here because both allocators had to treat that state as held.
- MAIN 18180-18182 and system Caddy 80/443 were not touched. The test pool was 26000-26063 (`summary.json:201-205`); preview ports 25080-25083 were only collision probes (`summary.json:207-212`).
- Product source diff: none. Gradle/full test suite: **NOT_RUN** (outside this worker brief). Live server verification: **NOT_RUN** (not applicable to this isolated allocator experiment).
