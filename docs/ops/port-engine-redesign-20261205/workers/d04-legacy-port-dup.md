# D04 legacy port duplication comparison — 2026-12-05

Scope: read-only comparison of `scripts/port_reload/port_registry.json`, `scripts/agent_port_lease.py`, `scripts/safe_service_port_ctl.py`, `scripts/port_reload/PortWait.ps1`, `scripts/port_aware_reload.ps1`, and `scripts/multiagent_sandbox_allocator.py`. No service was stopped or restarted; no secret file or git write was touched.

Overlapping-fleet inputs consumed, not repeated: canonical managed-main ownership is the managed-release chain in `data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:9-13`; post-boot runtime ownership, duplicate entrypoints, and stale port-lease residue are in `data/agent-handoff/devin-sub/20261205-193641-read-only-devin-09-sol-03-map-po-e9971d/result.md:20-35` and `:41-46`.

## 1. Responsibility overlap matrix

| Concern | Current carrier(s) | Overlap / conflict found | Evidence |
|---|---|---|---|
| Declarative logical-service catalog | `port_registry.json` holds service ids, port maps, owner/restart metadata, health, path globs. | It is only a generated snapshot (`generated=2026-11-10`); its source contract file is absent in the live tree, and the allocator independently hard-codes overlapping reserved ports. | `scripts/port_reload/port_registry.json:1-19`; `scripts/multiagent_sandbox_allocator.py:36-62`; `Test-Path docs\agents-rules\PORT-AWARE-RELOAD-CONTRACT.md -> False, exit 0` |
| Registry parsing / validation | `PortRegistry.ps1` loads and validates schema, duplicate service ids, restartPolicy/verified states, and duplicate ports unless one service declares `CONFLICT`. | Validation is structural, not freshness: the 18790 duplicate is accepted because `g2-preview-18790` declares `CONFLICT`; no live listener check occurs. | `scripts/port_reload/PortRegistry.ps1:24-42`, `:65-152` |
| Dynamic owner/session port lease and process lifecycle | `agent_port_lease.py` acquires a lease, starts a command, health-checks it, traces, stops only same owner/session/pid+createTime, and releases. | It is a second port allocator beside the sandbox allocator. Default ranges are disjoint, but both support explicit/custom ports and neither reads the other's store. Its default protected set covers only 18180-18182, not dev/candidate/Caddy/Ollama ports. | `scripts/agent_port_lease.py:2-8`, `:39-41`, `:470-553`, `:782-916`, `:1309-1325`; `scripts/multiagent_sandbox_allocator.py:496-591` |
| Managed demo-1 service listener identity and stop authority | `safe_service_port_ctl.py` proves repo-owned Java listeners for 18180-18182, 18190-18192, 19950 using command/argfile/manifest, creation time and hashes; stop is serialized by `port-authority.lock`. | Listener enumeration, process identity, descendants and termination overlap technically with `agent_port_lease.py`, but the trust boundary differs: safe-service is managed-service identity/stop; agent-lease is owner-scoped ephemeral process lifecycle. | `scripts/safe_service_port_ctl.py:2-19`, `:31-43`, `:608-649`, `:824-938`; `scripts/agent_port_lease.py:321-372`, `:630-715` |
| Dynamic-port lease gate for destructive/foreign-sensitive actions | `safe_service_port_ctl.py` imports `lookup_port_owner`; `PortWait.ps1` reads the same lease files or CLI. | `PortWait.ps1` duplicates lease-state semantics in PowerShell instead of having one schema implementation; comments claim semantic parity, but drift risk remains. | `scripts/safe_service_port_ctl.py:656-673`; `scripts/port_reload/PortWait.ps1:60-131`; `scripts/agent_port_lease.py:374-385` |
| Wait/readiness/health primitives | `PortWait.ps1` supplies `Test-PortListening`, `Get-PortOwner`, `Wait-PortFree`, `Wait-PortListen`, `Test-HttpHealth`, `Wait-ServiceReady`. | MetaDisplayLane/G2Lane carry local fallback implementations of the same probes; LlmRagLane also has a fallback HTTP probe; `agent_port_lease.py` implements its own HTTP health loop. | `scripts/port_reload/PortWait.ps1:7-58`, `:133-209`, `:258-338`; `scripts/port_reload/lanes/MetaDisplayLane.ps1:31-80`; `scripts/port_reload/lanes/G2Lane.ps1:37-77`; `scripts/port_reload/lanes/LlmRagLane.ps1:35-66`; `scripts/agent_port_lease.py:717-745` |
| File-impact reload orchestration | `port_aware_reload.ps1` collects changed paths, loads registry context, classifies impact, checks foreign leases, enters its reload lock, compiles, invokes lanes, verifies, and writes results. | It overlaps lifecycle ownership rather than owning it: the Meta lane delegates to ForceRestart/Request-Reload or the bridge, while the concurrent audit classifies Port-Aware-Reload as a legacy/conflicting alternate restart entry. | `scripts/port_aware_reload.ps1:1-4`, `:30-50`, `:312-329`, `:374-432`, `:478-519`; `scripts/port_reload/lanes/MetaDisplayLane.ps1:267-309`; `data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:9-13` |
| Worker sandbox resources | `multiagent_sandbox_allocator.py` allocates worker-scoped ephemeral ports, unique Gradle build host ids, worktrees, and edit-path cross-checks. | It hard-codes core/shared ports and also imports every registry port into reserved-port truth; this makes two catalog layers. It does not inspect `var/agent-port-lease` leases, so cross-store reservation conflicts are possible when custom ranges overlap. | `scripts/multiagent_sandbox_allocator.py:2-11`, `:44-62`, `:154-208`, `:416-496`, `:625-667` |

## 2. Registry vs live listener diff

Measurement commands, all read-only:

```text
Get-NetTCPConnection -State Listen for ports 80,443,11434,11435,18180,18181,18182,18290,18310,18790 + Win32_Process name/created -> exit 0
python -B scripts\safe_service_port_ctl.py inspect --port 18180|18181|18182 --json -> exit 0 for each
loopback probes /health or / on 18790,18290,18310 -> exit 0
```

Raw listener summary (no command lines emitted):

```text
80    pid 13496 caddy.exe   created 2026-12-05 16:48:12 :::80
443   pid 13496 caddy.exe   created 2026-12-05 16:48:12 :::443
11434 pid 38464 ollama.exe  created 2026-12-05 17:45:33 127.0.0.1:11434
11435 pid 11076 ollama.exe  created 2026-12-05 16:48:07 127.0.0.1:11435
18180 pid 30908 java.exe    created 2026-12-05 16:52:03 :::18180
18181 pid 30908 java.exe    created 2026-12-05 16:52:03 127.0.0.1:18181
18182 pid 30908 java.exe    created 2026-12-05 16:52:03 127.0.0.1:18182
18290 pid 27124 node.exe    created 2026-12-05 18:03:39 127.0.0.1:18290
18310 pid 29168 python.exe  created 2026-12-05 16:48:50 127.0.0.1:18310
18790 pid 16444 node.exe    created 2026-12-05 16:48:08 127.0.0.1:18790
```

| Registry service / port | Registry claim | Live PID owner observed | Diff verdict |
|---|---|---|---|
| `caddy-https` 80/443 | VERIFIED; NEVER_RESTART; Caddy reverse proxy | one `caddy.exe` PID 13496 owns both listeners | MATCHES registry port expectation; do-not-restart policy still correct (`port_registry.json:46-55`) |
| `ollama-llm` 11434 | VERIFIED; external `ollama.exe`; NEVER_KILL_FOREIGN | `ollama.exe` PID 38464 | MATCHES (`port_registry.json:22-31`) |
| `ollama-embed` 11435 | UNKNOWN owner; evidence says not observed LISTEN | `ollama.exe` PID 11076 | STALE — now listening, but registry still says unknown/not observed (`port_registry.json:34-43`) |
| `meta-display-spring` 18180/18181 | VERIFIED main service | one `java.exe` PID 30908 owns both; safe-service inspect verdict `owned`, evidence `argfile:run\g2-runtime\runs\main-20261205-165202-f4a2dc\java.args` | PORTS MATCH, but ownerScript/restart evidence is stale because current ownership is managed runtime identity, not the legacy registry owner chain (`port_registry.json:7-19`) |
| `meta-display-spring` 18182 | registry evidence says 18182 NOT_LISTENING on 2026-11-10 | same `java.exe` PID 30908 listens; safe-service inspect verdict `owned` | STALE — now listening (`port_registry.json:7-19`) |
| `memhub` 18790 | VERIFIED memhub listener | `node.exe` PID 16444; loopback `/health` status 200 body prefix contains `"name":"memhub"` and `"pid":16444` | MATCHES (`port_registry.json:58-67`) |
| `g2-preview-18790` 18790 | CONFLICT because memhub owns the port | same memhub PID 16444 | CONFLICT STILL LIVE; no free G2 preview port (`port_registry.json:70-79`) |
| `g2-display-static` no port | STATIC_ONLY, served by meta-display-spring | no listener expected | N/A — no port diff (`port_registry.json:82-91`) |
| `rationale-hub` 18310 | UNKNOWN / OUT_OF_SCOPE | `python.exe` PID 29168; process classification matched `hub_server.py`; `/` status 200 title prefix `rationale-hub` | STALE — live service matches the registry port even though verification is still UNKNOWN (`port_registry.json:94-103`) |
| `node-dist-main` 18290 | UNKNOWN / OUT_OF_SCOPE; expected `/` 404 | `node.exe` PID 27124; process classification matched `dist/main.js`; `/` status 404 | STALE — live expected shape is present even though verification is still UNKNOWN (`port_registry.json:106-115`) |

Registry file freshness evidence: `scripts/port_reload/port_registry.json` LastWriteTime `2026-11-10 16:55:20 +09:00`, SHA-256 `FE577F0933603284190ECF1E163159074834E815B443217DF2599826453B3FCA`; `Test-PortRegistry` structural validation returned `ok=True`, 9 services, exit 0. Structural validity therefore does not imply live freshness.

## 3. Proposed single SSOT per concern (proposal only; no code change)

| Concern | Proposed single SSOT | Consequence for the compared files |
|---|---|---|
| Live listener existence | OS socket table (`Get-NetTCPConnection`/`netstat`) at measurement time | Registry must never be treated as live truth; it is a cache/catalog requiring refresh. |
| Managed demo-1 listener identity and stop/foreign refusal (18180-18182, 18190-18192, 19950) | `scripts/safe_service_port_ctl.py` | Keep listener/process proof here; `PortWait` and lane heuristics should remain non-destructive probes, not ownership authority. |
| Managed runtime state transitions/restart authority | `run/g2-runtime/manage.py` as composed by `scripts/rag_main_lifecycle.py` / bridge, outside this six-file set | `port_aware_reload.ps1` should not be a competing restart SSOT; at most it is a legacy adapter or file-impact classifier/orchestration input. This aligns with `scripts/rag_main_lifecycle.py:4-8` and the concurrent audit cited above. |
| Owner/session dynamic agent-server leases (short-lived test servers) | `scripts/agent_port_lease.py` | Lease schema, heartbeat, cleanup, owner-of, and leased-process stop should be read through this Python implementation; remove duplicate lease-semantics parsing from consumers rather than creating a second lease SSOT. |
| Worker sandbox ephemeral port/buildHost/worktree allocation | `scripts/multiagent_sandbox_allocator.py` | Keep worker sandbox allocation here, but it should consume one catalog/lease view rather than maintaining an independent hard-coded port list and ignoring agent-port leases. |
| Static service-port catalog and restart-policy metadata | Regenerated `scripts/port_reload/port_registry.json` | Keep this as the declarative catalog only after regeneration/freshness validation; hard-coded copies in allocator and owner-script/restart commands inside the file must be derived or marked advisory. |
| Wait/readiness primitives for PowerShell reload lanes | `scripts/port_reload/PortWait.ps1` | Lane-local fallback copies should be compatibility-only; new logic should use the shared primitives. |
| File-impact classification to reload candidates | `scripts/port_reload/ChangeClassifier.ps1` feeding a non-restart-owning orchestrator | `port_aware_reload.ps1` may orchestrate classification/locking/verification only until callers are moved to the canonical lifecycle owner; it should not own process identity or runtime restart policy. |

## 4. Main duplication risks for SOL-02 input

1. Two independent port allocators exist (`agent_port_lease.py` and `multiagent_sandbox_allocator.py`) with disjoint defaults but no cross-store admission control.
2. Protected/reserved port truth is split three ways: agent lease constants, allocator constants, and registry entries.
3. Registry rows mix durable service metadata with volatile evidence and restart commands; this is why a structurally valid file is simultaneously live-stale.
4. PowerShell probe fallbacks duplicate PortWait primitives, while safe-service and agent-lease necessarily duplicate low-level Windows process inspection for different trust boundaries.
5. `port_aware_reload.ps1` is not the current runtime owner; treating it as SSOT would conflict with the managed lifecycle chain identified by the overlapping audit.
