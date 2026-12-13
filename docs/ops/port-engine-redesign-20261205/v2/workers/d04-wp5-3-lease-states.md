# D04 / WP5-3 — seven-state lease classification characterization

Date: 2026-12-05 KST. Owner lane: `devin-sub/20261205-231802-devin-04-wp5-3-7-state-lease-cla-2849db`.

## Verdict

**PARTIAL — fixture complete, implementation gaps reproduced.** The executable fixture ran all seven states end to end and wrote a JSON receipt. The current `scripts/multiagent_sandbox_allocator.py` passes 5 of 7 top-level state checks, but it still:

1. allocates a port held only by an expired `reserved` lease, even though Wave-2 requires expired active records to remain blocked until owner/process/listener reconciliation; and
2. treats valid-JSON malformed records (`{}`, missing required keys, missing `port`) as if no lease existed and grants new allocations.

No product/script source was edited in this lane. MAIN `18180-18182` and system Caddy were not touched. No git write or secret read was performed.

## Artifacts

- Executable fixture: `var/port-engine-poc/v2/d04-wp5-3-lease-states/seven_state_fixture.py` (`run_acquire` CLI wrapper at lines 163-208; scenario definitions at lines 293-477).
- JSON receipt: `var/port-engine-poc/v2/d04-wp5-3-lease-states/results.json` (schema and source SHA-256 at lines 1-8; summary at lines 870-876).
- Captured run log: `var/port-engine-poc/v2/d04-wp5-3-lease-states/harness-run.log` lines 1-2.
- Generated fixture inputs/lease stores: `var/port-engine-poc/v2/d04-wp5-3-lease-states/runtime/`.

Run command:

```powershell
python -B var/port-engine-poc/v2/d04-wp5-3-lease-states/seven_state_fixture.py
```

Observed harness exit: **4** (`harness-run.log:2`). In this fixture exit 4 means the harness completed and detected product behavior divergence; exit 2 would mean harness error. The run printed `passed: 5, failed: 2, acceptancePropertyPass: false` (`harness-run.log:1`). Source under test SHA-256: `abc7d2fbf65aed959c915b1cf35dcfeeeb77a9e67feb09457f13e2156e62d58b` (`results.json:6-8`).

## Seven-state matrix

| # | State / fixture | Observed allocator behavior | Verdict |
|---|---|---|---|
| 1 | Valid active `reserved` lease, future TTL, port `50000` | Same-port acquire exit **7**, `lease-allocated`, no allocation (`results.json:61-66`). A different worker dynamically acquired port `49152` with exit **0** (`results.json:109-148`). | **PASS** |
| 2 | Cleanly `released` and `stopped` records, no live OS listener | Both same-port acquires exit **0** and allocate the released/stopped ports (`results.json:197-201`, `results.json:260-264`; scenario pass at `results.json:294`). | **PASS** |
| 3 | Expired `reserved` lease awaiting reap | Same-port acquire exit **0**, status `acquired`, allocated port `50000` (`results.json:339-346`); scenario marked fail (`results.json:374-377`). | **FAIL** |
| 4 | Expired `cleanup_pending` lease | Same-port acquire exit **7**, `lease-allocated`, no allocation (`results.json:421-426`); scenario pass at `results.json:443`. | **PASS** |
| 5 | Corrupt/malformed lease records | Invalid JSON fails closed with exit **3** `lease-store-unreadable` (`results.json:488-502`). `{}` dynamic acquire exits **0** and allocates `49152` (`results.json:535-541`, fail at `results.json:569`). `{"port":50000}` explicit acquire exits **0** (`results.json:604-609`, fail at `results.json:638`). Valid active record missing `port` also exits **0** (`results.json:671-676`, fail at `results.json:705`). | **FAIL** |
| 6 | Live external OS listener, no lease | Same-port acquire exit **7**, `port-system-busy`, no allocation (`results.json:750-755`); listener remained alive/connectable and was then stopped by the fixture (`results.json:773-779`). | **PASS** |
| 7 | Occupied port with ownership unproven; terminal `released` lease text present but no provenance | Same-port acquire exit **7**, `port-system-busy`, no allocation (`results.json:829-834`); listener remained alive/connectable and was then stopped (`results.json:852-858`). | **PASS** |

Top-level count: **5 passed / 2 failed** (`results.json:870-874`).

## Counterexample / over-blocking check

The availability half of the property passes: a valid active lease blocks only its own port while another worker still obtains a different dynamic allocation. Evidence: `validLeaseOwnPortBlockedAndOtherPortAllocates: true` and `validLeaseDoesNotOverblockDynamicAllocation: true` at `results.json:862-864`.

The malformed-record half fails: `emptyObjectFailClosedOrQuarantined`, `missingKeyWithPortFailClosedOrQuarantined`, and `missingPortKeyFailClosedOrQuarantined` are all `false`, so `acceptancePropertyPass` is `false` (`results.json:865-868`). This directly reproduces the Wave-1/Wave-2 concern that valid JSON with missing schema keys is silently ignored.

## Code-path explanation

The current implementation reads every `apl-*.json` and rejects syntactically invalid JSON, but after a successful parse it only checks that the value is a dict (`scripts/multiagent_sandbox_allocator.py:503-509`). It then reads `state` without validating required keys (`scripts/multiagent_sandbox_allocator.py:510`). Consequently `{}` reaches `state=None` and is dropped from the held set.

For active states, expiry is treated as sufficient to remove the record from the held set: `is_held = exp is None or exp > now` (`scripts/multiagent_sandbox_allocator.py:512-516`). That is why the expired `reserved` lease was reallocated before owner/process/listener reconciliation. In contrast, `cleanup_pending` is unconditionally held at `scripts/multiagent_sandbox_allocator.py:511`, matching the required preservation behavior.

Lease conflicts are emitted as `lease-allocated` at `scripts/multiagent_sandbox_allocator.py:557-558`, and live occupied ports are conservatively refused as `port-system-busy` at `scripts/multiagent_sandbox_allocator.py:561-564`. The latter explains the passing external-listener and unproven-ownership cases.

## Integration implications for the main source lane

1. Add schema validation before state interpretation in `_active_lease_ports`: require at least `leaseId`, `owner`, `session`, `service`, `state`, and `port`; compare `leaseId` with the filename; validate state and strict port type/range. Do not promote duplicate/ambiguous JSON or wrong types to normal leases.
2. Treat malformed valid-JSON records as `unknown/quarantined`. If no trustworthy port can be recovered (`{}` or missing `port`), block new issuance in the affected allocation domain while preserving existing execution and diagnostics. If a trustworthy port is present but identity keys are missing, at minimum block that port and report degradation; the stricter Wave-2 reading blocks the domain when provenance completeness is unproven.
3. Keep expired active leases out of the allocatable set until an explicit reconciliation/reap path proves owner death/process exit/listener absence. Expiry alone must not mean free.
4. Preserve the two good availability properties measured here: valid leases block only their own ports, and clean terminal records become candidates when no contradictory OS occupancy exists.
5. Preserve `cleanup_pending` across TTL expiry and never kill/adopt live external or unproven listeners.

Gradle/build verification: **NOT_RUN** — this lane changed no Java/build input and used a Python stdlib black-box fixture. Lens/MRBD visual gates: **NOT_RUN** — no MRBD UI files changed.
