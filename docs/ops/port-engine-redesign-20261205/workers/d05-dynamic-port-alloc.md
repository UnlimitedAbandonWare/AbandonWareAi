# D05 dynamic port allocation

## Result

The Windows loopback harness forced the contender to attempt the same port in each trial.

| Allocation path | Trials | Service allocation collisions | Verified ephemeral registrations |
|---|---:|---:|---:|
| Probe then launch | 64 | 64 (100%) | — |
| Bind then report | 64 | 0 (0%) | 64 |

All 8 uncontended fixed-port controls bound successfully. All 136 leases were released and the harness removed its temporary lease store. A collision means the contender held or acquired the target port at the expense of the service. The percentages describe the forced interleaving in this experiment. Estimating the collision rate under normal traffic would require a separate workload measurement.

## Reproduce

From the project root, on Windows:

```powershell
python -B var/port-engine-poc/d05-dynamic-port-alloc/race_harness.py --trials 64
```

The [harness](../../../../var/port-engine-poc/d05-dynamic-port-alloc/race_harness.py) prints a JSON receipt on completion. The [recorded receipt](../../../../var/port-engine-poc/d05-dynamic-port-alloc/result.json) includes the exact lease implementation SHA-256. The harness uses IPv4 loopback child processes and a temporary lease store scoped to its own directory.

- Probe then launch calls the live `AgentPortLease.acquire` against an OS-selected candidate. After it returns, the contender binds the candidate and keeps its socket open across the child’s fixed-port bind attempt.
- Bind then report starts a child that binds port zero, listens, and reports `getsockname()[1]` and its PID. The contender attempts that port before registration while the child keeps listening. The live `register_bound` verifies the listener PID, and the harness reads back the stored port, PID, mode, and state. The harness launches Python’s base interpreter so the subprocess PID identifies the listener directly on Windows.

## Integration point

Add an opt-in bind-then-report branch at [`AgentPortLease.run`](../../../../scripts/agent_port_lease.py#L1531), at the existing acquire/start decision. The current path calls [`acquire`](../../../../scripts/agent_port_lease.py#L1541) before [`start`](../../../../scripts/agent_port_lease.py#L1554). [`port_bindable`](../../../../scripts/agent_port_lease.py#L231) closes its probe sockets before the child binds, leaving a window even while the lease record reserves the port.

The dynamic branch would launch the child on port zero, receive its bound port and listener PID through a launcher-owned startup channel, and call [`register_bound`](../../../../scripts/agent_port_lease.py#L1253). The registered port would feed the existing health and verification stages. A Spring launch would request `--server.port=0` and report its actual application port from the server initialization event. The measured run exercised Python TCP listeners, lease registration, and cleanup. Spring startup and the full managed health and verification cycle are outside the measured run.
