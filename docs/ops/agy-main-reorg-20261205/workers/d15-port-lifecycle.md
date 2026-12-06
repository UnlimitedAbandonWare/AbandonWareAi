# D15 port and process lifecycle audit

The live main JVM served management health on loopback **18181** with HTTP **200** and status **UP**. The same path on web port **18180** returned **404**. Exact native Windows creation FILETIME matched the managed records for both main and dev. The current promotion sequence drains the incumbent and then starts the replacement, so zero downtime remains on **HOLD** when continuity is required. Audit date 2026-12-05 KST, checkout HEAD `10c49d72fd2f97d4b49db69bac68a1a276ace27d`.

## Managed port contract

| Role | Web / management / Netty | Ownership and use |
| --- | --- | --- |
| Main | 18180 / 18181 / 18182 | Caddy routes public `/chat` to 18180 per the port registry. Actuator binds to loopback 18181. |
| Dev | 18190 / 18191 / 18192 | Managed loopback JVM with its own work directory and in-memory DB. Dev does not resolve main verification tickets. |
| Candidate | 19950 / 19951 / 19952 | One coordinator-owned verification slot, also with a separate work directory and in-memory DB. The runtime manager cleans up after the probe. |
| Caddy | 80 / 443 | Protected edge process. Keep it running throughout backend verification and rollout. |

[Runtime launch arguments](../../../../run/g2-runtime/manage.py#L750) · [Caddy registry](../../../../scripts/port_reload/port_registry.json#L45) · [Worker command guard](../../../../scripts/agent_work_guard.py#L799)

Workers submit scoped completion to central `verifyQueue`. For independent listeners they use the dynamic port lease, whose default range is 25000–25999, with same-owner cleanup. Reserve or isolate auxiliary ports too. The worker command guard lists both main and dev triplets and 19950. Its literal port list omits 19951 and 19952. Treat the full candidate triplet as coordinator-owned, as the eye and runtime manager do. [Port lease](../../../../scripts/agent_port_lease.py#L48) · [Eye watched ports](../../../../scripts/orch/eye/port_server_guard.py#L30)

For multi-hour parallel work, the coordinator groups explicit pending main tickets with matching completed-edit bindings and current postimages. Wait for overlapping writers to release, freeze the consumed source, then run one main cycle using the relevant focused tests. Keep authority through verification and resolve only the selected IDs under the same cycle ID. Late, unmatched and dev-lane tickets stay pending. The generic cycle can select advisory tickets without postimages, so use explicit completed-edit IDs to attribute publication. [Queue completion](../../../../scripts/central_exec_coordinator.py#L675) · [Autorefresh coverage](../../../../scripts/vibe_chat_autorefresh.py#L653) · [Cycle ticket checks](../../../../scripts/chat_patch_verify_cycle.py#L407) · [Resolution point](../../../../scripts/chat_patch_verify_cycle.py#L1196)

## Management health and restart observation

- For main, require `http://127.0.0.1:18181/actuator/health` to return HTTP 200 and JSON `status=UP`. Read `/actuator/info` on the same port and match the intended build to the release and public browser evidence. The central cycle uses 18181 for its health/info step. The managed transaction independently checks main health before accepting its public browser proof. Dev uses 18191 and candidate 19951. [Cycle health](../../../../scripts/chat_patch_verify_cycle.py#L972) · [Runtime readiness](../../../../run/g2-runtime/manage.py#L929) · [Managed transaction](../../../../run/g2-runtime/manage.py#L1381)
- `agent_obs_cli.py server-guard` supplies advisory admission. It defers on stale/degraded observation, peer authority or leases, peer claims or active connections on managed Spring ports. It refuses unauthorized roles, protected Caddy/TLS and foreign or unproven owners. Bind an affirmative result to fresh observations and actual coordinator authority before rollout. [Snapshot guard](../../../../scripts/orch/eye/snapshot_bus.py#L484) · [Restart admission](../../../../scripts/orch/eye/port_server_guard.py#L444) · [Authority check](../../../../run/g2-runtime/manage.py#L62)
- `verify-restart` has a separate defect. It defaults main and dev to `<web-port>/actuator/health`, while candidate can fall back to TCP reachability. The Python helper accepts `health_url` and regards HTTP 2xx/3xx as healthy, but the CLI does not forward a management URL. An injected listener fixture exercised the real loopback HTTP endpoints. The default failed and the explicit 18181 override passed. For release acceptance, use the strict 200/UP management check with matching build evidence. [CLI arguments](../../../../scripts/agent_obs_cli.py#L42) · [Eye post-restart probe](../../../../scripts/orch/eye/port_server_guard.py#L557)

## Windows process ownership

1. At each runtime transition, bind the listener to its managed record by PID and native 100 ns creation FILETIME. Main web and management must be owned by the same JVM. The Netty sibling may be free or owned by that same JVM. Reject mixed listener owners and hold on missing or access-denied identity. Recheck after any wait and before signaling. [Main runtime ownership](../../../../run/g2-runtime/manage.py#L1161)
2. The native eye identity probe uses `OpenProcess`, `WaitForSingleObject` and `GetProcessTimes`. A matching exact tick identifies the same instance. A different tick at the same PID identifies reuse. Access denied alone cannot prove exit. The eye's manifest join has a 1.5-second tolerance and a timestamp-less legacy RAG manifest allowance, so a `repoOwned` label alone is insufficient as stop authority. [Native identity](../../../../scripts/orch/eye/win32_identity.py#L56) · [Exact comparison](../../../../scripts/orch/eye/win32_identity.py#L141) · [Manifest ownership join](../../../../scripts/orch/eye/port_server_guard.py#L360)
3. Main uses the managed graceful path. The isolated cleanup path rechecks expected FILETIME exactly when native ticks are present and refuses a protected image. Old-process exit or proven PID reuse, new listener binding and release identity are separate facts. Wait for owned port drain before reuse. [Handle validation](../../../../run/g2-runtime/manage.py#L344) · [Graceful stop and drain](../../../../run/g2-runtime/manage.py#L566) · [Eye post-restart evidence](../../../../scripts/orch/eye/port_server_guard.py#L570)

## Candidate promotion and continuity gate

The current gates bind the build to the fenced source and checked JAR, verify the isolated candidate, confirm main ownership and graceful support, drain the incumbent, and verify the replacement's health and public build before committing the selection. Candidate proof failure leaves main serving. Failed activation after incumbent shutdown goes through the managed recovery transaction. [Cycle gates](../../../../scripts/chat_patch_verify_cycle.py#L898) · [Candidate cleanup](../../../../run/g2-runtime/manage.py#L941) · [Main transaction](../../../../run/g2-runtime/manage.py#L1360)

For a zero-downtime claim, require a production-capable replacement healthy alongside the serving incumbent, with proven state compatibility and an authorized, reversible upstream switch that retains the Caddy process. Observe public requests across the switch, verify the expected build after switching and confirm in-flight requests and streams drain before retiring the incumbent. Keep the old backend available for reversal until those checks pass. The isolated candidate's in-memory database and the current fixed-upstream stop/start sequence leave this gate unsatisfied.

## Verification from this audit

| Check | Result |
| --- | --- |
| Read-only loopback HTTP | Main web actuator health 404. Main management health 200/UP and info 200 with a build ID. Dev management health 200/UP. |
| Live ownership | `netstat -ano -p tcp` plus native identity matched both managed JVM records exactly. Main runtime and selected-release records matched. Caddy owned both 80 and 443. Candidate triplet had zero listeners. |
| Runtime manager preflight from audit shell | `Get-NetTCPConnection` returned access denied. The successful netstat and FILETIME checks establish ownership independently of that entry point. |
| Focused regression and probe checks | 14 tests and 13 subtests passed. Additional checks exercised the eye's default URL failure, explicit management URL success, exact tick reuse and access-denied classification, and the central cycle's management health/info URL selection. |
| Live rollout and public continuity sampling | NOT_RUN. The scope was a live-file and read-only runtime audit. |

The focused regression selection covered worker command denial, queue resolution, candidate lock, management failure, rollback, restart contention, and PID reuse.

```powershell
python -B -m pytest -p no:cacheprovider -q scripts/test_chat_patch_verify_cycle.py scripts/test_agent_eye_acceptance_12scenarios.py scripts/test_agent_work_guard_port_authority.py -k "worker_role_enqueues or candidate_runtime_lock or queue_resolution_only or dev_cycle_leaves or health_503 or public_verification_failure_restores or scenario_03_pid_reuse or scenario_07_server_restart or server_guard_defers or worker_blocks"
```
