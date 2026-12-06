# D09 Caddy upstream switching and SSE drain

**Verdict.** The isolated switching experiment and production risk review passed. The live upstream map remains unverified because Windows denied read access to the deployed Caddyfile. Production adoption remains on hold.

Base commit `10c49d72fd2f97d4b49db69bac68a1a276ace27d`. Experiment recorded on 2026-12-05 at 20:58 KST.

## Current routes and evidence

| Evidence | Routing or configuration finding |
| --- | --- |
| Live process and sockets, before and after the experiment | Caddy PID **13496**, started 2026-12-05 16:48:12 KST, owned TCP 80 and 443 on IPv4/IPv6. The initial snapshot also showed UDP 443 on IPv4/IPv6. No TCP admin listener was observed under that PID. |
| `scripts/domain_optional_https.ps1:42`, `:45` | Launcher defaults are `abandonwareai.kro.kr` and upstream `127.0.0.1:18180`. These values can be overridden. |
| `scripts/domain_optional_https.ps1:124`, `:137`, `:144`, `:834` | The default install derives the Caddyfile path from the runtime directory and domain. The launcher passes that file to `caddy run --config … --adapter caddyfile`. |
| `scripts/domain_optional_https.ps1:383`, `:384`, `:389`, `:409`, `:410`, `:414` | The manual-TLS and automatic-HTTPS generators both emit `admin off`, `persist_config off` and one site-wide `reverse_proxy` using the selected backend. This is a map of the generators. |
| Deployed Caddyfile and admin config | Windows returned access denied for the default deployment directory and Caddyfile under `%LOCALAPPDATA%\AbandonWareAI\optional-https\abandonwareai.kro.kr`. The process command-line query was also denied. Effective proxy targets and any route exceptions remain unknown. No admin API request was directed at the running instance. |

`evidence_needed`. Obtain a read-only, line-numbered excerpt from the managed instance's Caddyfile through its authorized owner. Include the exact instance/config binding and only the admin directive, site addresses, route matchers and upstream targets. Include narrow admin readback if an authorized admin endpoint exists.

## Isolated PATCH experiment

The local Caddy binary reported v2.11.4. The probe used nine fresh child instances with HTTP/1.1 on `127.0.0.1`, proxy port 55000, admin port 55001 and synthetic backends A/B on 55002/55003. It disabled automatic HTTPS and config persistence, isolated per-child config storage, and verified that each admin and proxy listener belonged to the child PID before sending a PATCH. Only those child processes were stopped. The four ports had no listeners after cleanup.

Each trial opened a held HTTP response and a finite 16-event SSE response on A before sending `PATCH /id/d09-proxy/upstreams` with `If-Match`. The old HTTP response was held until at least 800 ms after PATCH initiation. A separate client repeatedly opened fresh HTTP connections to find B. A fresh SSE request then confirmed B. The probe checked admin readback and submitted a stale conditional PATCH to verify it was rejected.

| `stream_close_delay` | `grace_period` | Trials | PATCH ACK from send, ms | First fresh HTTP 200/B from send, ms | Existing HTTP | Existing SSE | Fresh HTTP misses during switch |
| --- | --- | ---: | ---: | ---: | --- | --- | ---: |
| Omitted | 4 s | 3 | 1.71–2.50 | 14.05–15.06 | 3/3 completed on A | 3/3 received all 16 A events, then EOF | 0/6 |
| 300 ms | 4 s | 3 | 1.32–1.96 | 13.78–22.46 | 3/3 completed on A | 3/3 received all 16 A events, then EOF | 1/6 |
| 300 ms | 500 ms | 3 | 1.41–1.95 | 13.35–28.11 | 3/3 completed on A | 3/3 received all 16 A events, then EOF | 1/6 |

All nine mutations returned HTTP 200. All nine stale mutations returned 412 and readback still showed B. Every new SSE stream began with `B:0`. Each existing SSE stream received 15 A events after the first B response, with the last event arriving 1,506.55–1,516.29 ms after PATCH initiation. The existing HTTP responses completed in 800.91–801.66 ms, including all three 500 ms grace trials. The two misses were `RemoteDisconnected` on fresh HTTP connections. The sampling interval was approximately 10 ms plus request and scheduling time. These timings are observed first successful probes under light synthetic load.

For v2.11.4, the close-delay timer applies to connections registered by the upgrade path. HTTP SSE uses the ordinary response path with immediate flushing. The observed SSE continued past both configured durations in the short-grace trials. The tagged HTTP app uses a timeout context for shutdown and starts the old HTTP servers' shutdown asynchronously on reload. Use the configured grace as a Caddy shutdown parameter and measure application drain independently. [Caddy v2.11.4 stream implementation](https://github.com/caddyserver/caddy/blob/v2.11.4/modules/caddyhttp/reverseproxy/streaming.go) · [Caddy v2.11.4 HTTP app shutdown](https://github.com/caddyserver/caddy/blob/v2.11.4/modules/caddyhttp/app.go)

Reproduce from the project root with `python -B -X utf8 var/port-engine-poc/d09-caddy-dynamic-routing/probe.py`. The [probe](../../../../var/port-engine-poc/d09-caddy-dynamic-routing/probe.py) writes [evidence.json](../../../../var/port-engine-poc/d09-caddy-dynamic-routing/evidence.json).

## Proposed transition

1. The port engine resolves the logical service ID to a current backend generation and loopback address. Verify the lease owner, PID and process creation time, expected build and readiness before publishing B. Keep A available for existing requests and rollback.
2. Use one config writer and one durable desired-state record. With an approved admin endpoint, assign the proxy handler a stable JSON `@id`, read its upstream list and ETag, and replace the complete list in one PATCH with `If-Match`. Record the old/new route generations. Reconcile a conflict or an ambiguous response by reading current state and probing the route before deciding on another write. Verify both the admin map and a new request through the proxy before publishing B as live. If a rollback is needed and A is healthy, read the current ETag and apply a new conditional change back to A. [Caddy admin API](https://caddyserver.com/docs/api)
3. A managed full reload is an alternative when the controller owns the complete config. Render and validate the full candidate first, preserve the previous file, serialize reload with the same writer, and verify the same new-request postcondition. `caddy reload` submits via the admin API. The stock launcher configuration would need an approved admin migration for either option. Align the launch file, desired state and recovery path so reboot or an operator reload reinstates the committed generation. [Caddy reload](https://caddyserver.com/docs/command-line) · [Caddy admin API](https://caddyserver.com/docs/api)
4. Keep ordinary HTTP and SSE on A until the application reports no relevant active work or reaches a bounded application drain deadline. Derive that deadline from measured request and stream lifetimes plus the resource budget. On forced drain, clients need a defined reconnect path with backoff and jitter. For streams that require continuity, use application-supported event IDs and replay or resume across generations, then validate loss and duplicate handling. The finite synthetic SSE ran on A through EOF. A new stream started independently on B.
5. Leave `stream_close_delay` unset for an SSE-only route unless product tests establish another requirement. Where the same handler serves upgraded connections, set the delay on the handler before cutover and validate upgraded clients separately. Size `grace_period` for HTTP-server shutdown and check HTTP/1.1, HTTP/2 and HTTP/3 alongside the actual Spring shutdown policy before selecting a production value. [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) · [Caddy global options](https://caddyserver.com/docs/caddyfile/options)

## Risks before production adoption

| Risk | Release check |
| --- | --- |
| Config mapping is incomplete and the generator disables admin | Recover the live map and approved config owner. Restrict any new admin transport to authorized local callers. A loopback bind alone gives other local processes access to the endpoint. Verify privilege boundaries before enabling it. |
| Concurrent writers, stale port reuse or restart drift | Test one conditional writer, same-service generation fencing and startup reconciliation. Prove that an interrupted transaction or launcher restart restores the approved route and retains a usable rollback target. |
| A new connection can disconnect during reload | Set a switch error budget and measure repeated switches across production TLS protocols, keep-alive reuse and representative load. Use safe client retry semantics for idempotent operations. Verify POST idempotency before replaying any operation with side effects. |
| SSE reconnect may lose or duplicate events | Exercise `/chat` with the actual client and route path. Measure terminal delivery, resume from the last event ID where supported, duplicate handling, reconnect concurrency and any generation-local state. |
| Old generations can accumulate | Track active HTTP/SSE, open sockets, memory and backend counts. Keep A's lease until drain or expiry policy completes. Test back-to-back switches, application deadlines, rollback during drain and a disappearing A. |
| PATCH evidence covers a narrow transport and route | Repeat with the actual TLS/host/site matchers, HTTP/2 and HTTP/3, and mixed HTTP/SSE traffic. Full reload, process exit, upgraded connections and production traffic were outside the isolated run. |

## Acceptance

| Check | Outcome | Evidence |
| --- | --- | --- |
| Current upstream map with live file and line references | **FAIL** | Access denied. Live process/listener evidence and generator references are recorded above. |
| Isolated switch timing and in-flight HTTP/SSE with and without close delay | **PASS** | Nine runs with checked child ownership and config readback. Per-trial evidence includes the two transition misses. |
| Risk list for production adoption | **PASS** | Proposed route ownership, cutover, rollback, drain and release checks are recorded above. |
