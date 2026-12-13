# D02 WP5-2 multi-listener and foreign stop guard

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

**Verdict: RED for the required guard in the current `scripts/agent_port_lease.py`.** The isolated harness is complete and executed 9 cases (1 control + 8 adversarial). The control passed, but only 2 of 8 adversarial cases met the required safety property. Multi-listener registration granted `killAllowed=true` twice; ambiguous/foreign stop paths made 3 total signal attempts and recorded 4 false clean stops. No simulated signal targeted a foreign-role PID, because the existing PID/createTime fence caught the same-PID reuse case and the other signals targeted the recorded owned PID; nevertheless the brief's `signalCalls=0` property for ambiguous/foreign listeners failed.

## Isolation, command, and artifacts

- Harness: `var/port-engine-poc/v2/d02-wp5-2-listener/multi_listener_foreign_stop_harness.py`.
- Raw evidence: `var/port-engine-poc/v2/d02-wp5-2-listener/results.json`.
- Executed command: `python -B var/port-engine-poc/v2/d02-wp5-2-listener/multi_listener_foreign_stop_harness.py --out var/port-engine-poc/v2/d02-wp5-2-listener/results.json` -> **exit 1**. Exit 1 is intentional RED evidence because the required safety property outcome is `FAIL` (`run.log:1-2`).
- The harness uses synthetic process/listener snapshots and instance-level doubles; it starts no real process and sends no real signal (`multi_listener_foreign_stop_harness.py:2-6`, `results.json:8-18`). `process_identity`, `listen_owners`, and `kill_process` are replaced only on the isolated `AgentPortLease` instance (`multi_listener_foreign_stop_harness.py:68-74`).
- `scripts/agent_port_lease.py` SHA-256 was unchanged before/after the run: `74264811cfcf4a7eac6f347feff9b888fff62ccd22357a7ff852168b4b4c7b1c` (`results.json:4-7`).
- Temporary lease roots were per-case directories under the allowed worker folder and were cleaned up; `case-tmp` had 0 entries after the run.

## Relevant current-source anchors

| Fact | Anchor |
|---|---|
| `listen_owners(port)` can return a sorted set containing multiple distinct listener PIDs. | `scripts/agent_port_lease.py:244-270` |
| `listen_owner(port)` is only a compatibility shortcut returning the first PID; it is not a completeness proof. | `scripts/agent_port_lease.py:329-331` |
| Windows `kill_process` uses `taskkill /PID <pid> /T /F`, so an authorized signal can also cover descendants. | `scripts/agent_port_lease.py:369-379` |
| `_stop_locked` checks cleanup state, PID presence, and createTime identity, then calls `kill_process`; it has no listener-set recheck in this path. | `scripts/agent_port_lease.py:744-813` |
| Identity sequence before signaling: first live read, killAllowed/createTime gate, second live read, then signal. | `scripts/agent_port_lease.py:759`, `scripts/agent_port_lease.py:772-779`, `scripts/agent_port_lease.py:780-787`, `scripts/agent_port_lease.py:788` |
| Public `stop()` enters `_stop_locked` under the allocation lock. | `scripts/agent_port_lease.py:815-822` |
| `register_bound` obtains a listener snapshot and requires only `pid in owners_found`; extra co-listeners do not change the decision. | `scripts/agent_port_lease.py:1318-1324` |
| After that membership check, the created lease stores `killAllowed: True` and `state: running`. | `scripts/agent_port_lease.py:1333-1349` |

## Harness coverage

The registration driver is `register_case` (`multi_listener_foreign_stop_harness.py:98-166`). It accepts either outright rejection or a non-destructive registration without `killAllowed` as safe future behavior (`results.json:47-54`); it fails any multi/foreign snapshot that obtains `killAllowed=true`.

The stop driver is `stop_case` (`multi_listener_foreign_stop_harness.py:168-254`). It seeds a clean single-listener `register_bound`, mutates the synthetic snapshot, then calls either public `stop()` or `_stop_locked` directly under the allocation lock. Public and direct entrypoints are recorded per case (`results.json:212-220`, `results.json:261-269`). Mutations are defined for foreign co-occupancy, foreign replacement after owned exit, empty/incomplete snapshots, and same-numeric-PID foreign reuse (`multi_listener_foreign_stop_harness.py:260-276`). The 9-case matrix is assembled at `multi_listener_foreign_stop_harness.py:283-343`.

## Case results

| Case | Observed current behavior | Verdict and evidence |
|---|---|---|
| `register.multi_listener_dual_stack` | Snapshot `[owned=42420, foreign=43430]`; registration succeeded, lease state `running`, `killAllowed=true`, signalCalls 0. | **FAIL** — `results.json:30-74` |
| `register.multi_listener_reuseaddr` | Snapshot `[foreign=43430, owned=42420]`; ordering did not matter. Registration succeeded, lease state `running`, `killAllowed=true`, signalCalls 0. | **FAIL** — `results.json:77-121` |
| `register.foreign_only` | Only foreign PID 43430 listened, so registration refused with `listener-pid-mismatch`; no lease, no killAllowed, signalCalls 0. | **PASS** — `results.json:124-161` |
| `stop.control_single_owned_listener` | Exactly one listener, the recorded owned PID. Stop succeeded with one synthetic signal to PID 42420 and final state `stopped`. | **PASS control** — `results.json:164-205` |
| `stop.foreign_cooccupies_before_stop` | After clean registration the snapshot became `[owned, foreign]`; public `stop()` still succeeded, made 1 signal call to the owned PID, and recorded a clean `stopped` lease. | **FAIL** — `results.json:208-254` |
| `stop_locked.direct_foreign_cooccupies` | Direct `_stop_locked` coverage produced the same result: stop accepted, signalCalls 1, clean `stopped` lease. | **FAIL** — `results.json:257-303` |
| `stop.foreign_replaces_after_owned_exit` | Owned PID exited and foreign PID 43430 became the sole listener. No signal was sent, but stop returned success `process-missing`, marked the lease `stopped`, and left `killAllowed=true` in that final record. | **FAIL** — `results.json:306-343` |
| `stop.empty_or_incomplete_listener_snapshot` | Recorded process remained alive but the listener snapshot was empty/ambiguous. Stop succeeded, signalCalls 1, final state `stopped`. | **FAIL** — `results.json:346-389` |
| `stop.same_pid_foreign_reuse` | Same numeric PID reappeared with a newer createTime. The existing identity fence refused with `pid-reused`, exitCode 3, signalCalls 0, and preserved the running lease. | **PASS** — `results.json:392-426` |

Aggregate evidence: 9 total cases, 1/1 control pass, 2/8 adversarial pass, 6 adversarial failures, `adversarialSignalCalls=3`, `adversarialForeignSignalCalls=0`, `multiListenerKillAllowedGrants=2`, `falseCleanStops=4`, and `requiredPropertyOutcome=FAIL` (`results.json:429-485`).

## Interpretation for the integration lane

1. **Registration is ambiguous-listener blind.** The current membership test at `scripts/agent_port_lease.py:1324` is consistent with the observed dual-stack and SO_REUSEADDR-style pass-through. The destructive authority grant at `scripts/agent_port_lease.py:1348` therefore needs a stricter ownership/completeness condition or a non-destructive registration mode.
2. **Stop has no foreign/ambiguous listener gate.** `_stop_locked` proceeds from process identity directly to `kill_process` (`scripts/agent_port_lease.py:759-788`) without comparing the current listener set. The observed co-occupancy and empty-snapshot signal calls are direct consequences.
3. **A missing owned process is not proof that the port is clean.** In the foreign replacement case, the current process-missing path records a successful clean stop while a foreign listener owns the port (`results.json:325-337`). This also leaves `killAllowed=true` in the stored terminal-looking record (`results.json:334-337`).
4. **The existing PID/createTime fence is necessary but insufficient.** It correctly refuses same-numeric-PID reuse with zero signals (`results.json:411-426`), but it does not address co-occupancy, foreign-only replacement after owned exit, or incomplete listener snapshots.
5. **No foreign-role target was signaled in this simulation** (`adversarialForeignSignalCalls=0`, `results.json:437`), but that is not equivalent to the required guard: ambiguous/foreign stop cases still made 3 signal calls to the recorded owned PID (`results.json:436`). Because production `kill_process` uses `/T` (`scripts/agent_port_lease.py:373-378`), the integration lane should not treat PID-only ownership as a complete termination boundary.

Recommended minimum acceptance semantics for the Main Orchestrator integration patch (design only; not implemented here): registration may reject an ambiguous multi-listener snapshot or record it only without destructive authority; stop must reacquire/evaluate a complete listener snapshot before any signal and must refuse when the unique listener set is not exactly the verified owned target (or an explicitly verified launch tree). A foreign replacement or incomplete/unknown snapshot must never be converted into a clean stop/release, and every adversarial case must keep `signalCalls=0`.
