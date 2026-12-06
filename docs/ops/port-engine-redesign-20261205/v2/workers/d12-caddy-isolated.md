# d12 Isolated Caddy Upstream Switch, SSE, WebSocket and Rollback

Status: PASS for the isolated loopback experiment. This is not a production-route verdict: HTTP/2, HTTP/3, TLS host matchers, product authentication, product `/chat`, and the live Caddy configuration were outside the brief and remain NOT_RUN.

## Boundary and runtime evidence

Command run from project root:

`python -B -X utf8 var\port-engine-poc\v2\d12-caddy-isolated\probe.py` -> exit 0; output `v2.11.4 6 cases, results in evidence.json`.

The probe and raw evidence are:

- Harness: `var/port-engine-poc/v2/d12-caddy-isolated/probe.py`.
- JSON evidence: `var/port-engine-poc/v2/d12-caddy-isolated/evidence.json`.
- Preserved per-case configs and Caddy logs: `var/port-engine-poc/v2/d12-caddy-isolated/run-20261205T151311Z-1148b92c/`.
- Example isolated config: `run-20261205T151311Z-1148b92c/trial-1-case-3/caddy.config.json:2-15` binds admin/proxy only on `127.0.0.1:50361/50360`; `:16-21` uses HTTP/1.1 with automatic HTTPS disabled; `:26-33` uses `@id` `d12-proxy` and `stream_close_delay: 1s`.

Isolation facts:

- The experiment used Caddy v2.11.4 and loopback HTTP/1.1 only (`evidence.json:4-7`).
- System Caddy PID 13496 had the same executable path, command line and creation date before and after (`evidence.json:8-23`).
- TCP 80/443 ownership stayed PID 13496 before and after (`evidence.json:24-40`).
- MAIN ports 18180-18182 stayed owned by java PID 30908 before and after (`evidence.json:41-63`).
- Example child isolation: child Caddy PID 4644 owned both ephemeral listeners 50360/50361 before and after PATCH (`evidence.json:413-438`). After the admin `/stop`, child exit code was 0 and both ephemeral listeners had no owners (`evidence.json:634-639`). The equivalent six per-case `postCleanupListeners` maps are empty at `evidence.json:221-226`, `:396-400`, `:636-639`, `:796-799`, `:976-979`, and `:1216-1219`.
- The system Caddy process was queried read-only for identity evidence only. No admin/API/request was sent to PID 13496, and no stop/restart was sent to MAIN 18180-18182.
- Independent post-run process/port check: only PID 13496 remains as `caddy.exe`; TCP 80/443 remain PID 13496 and 18180-18182 remain PID 30908 (`var/port-engine-poc/v2/d12-caddy-isolated/postcheck.txt:1-17`).

## Method

The harness implements synthetic backends A/B with ordinary HTTP, held HTTP, finite SSE, and RFC6455 WebSocket echo behavior (`probe.py:190-338`). The WebSocket client measures echo labels, close frames, close code and close time (`probe.py:372-424`). Listener ownership is checked from `netstat -ano -p tcp` before traffic is trusted (`probe.py:482-489`). Ephemeral listener/admin port reservations are loopback-only (`probe.py:604-605`); backend servers bind port 0 and expose their assigned ports.

Each case starts a fresh throwaway Caddy child with A as the upstream, establishes an in-flight held HTTP request, a finite 16-event SSE stream, and a WebSocket on A, then runs this sequence (`probe.py:604-800`):

1. `GET /id/d12-proxy/upstreams` and capture ETag.
2. `PATCH /id/d12-proxy/upstreams` to B with `If-Match` (`probe.py:676-679`).
3. Probe fresh HTTP, fresh SSE and fresh WebSocket identity.
4. Let the old HTTP/SSE/WebSocket finish or close; verify admin readback.
5. Repeat the original PATCH with the now-stale ETag and require HTTP 412.
6. PATCH to a dead loopback upstream using the current ETag, observe HTTP 502, read the fresh ETag, PATCH back to B, and measure the first recovered `200/B` (`probe.py:743-780`).

## HTTP, SSE and WebSocket measurements

Six successful cases ran: two trials each for `stream_close_delay` omitted, `250ms`, and `1s`. `grace_period` was fixed at `4s` only as the throwaway HTTP app's shutdown parameter; it was not used as an application drain claim.

| stream_close_delay | trials | PATCH ACK ms | first fresh `200/B` ms | old held HTTP | old SSE | old WebSocket close |
|---|---:|---:|---:|---|---|---|
| omitted | 2 | 1.99, 3.31 | 13.73, 13.85 | `200/A`, 801.09-801.18 ms | 16/16 A events, EOF; last 1505.61-1508.35 ms | close code 1001 at 1.48-3.02 ms |
| 250ms | 2 | 1.52, 1.55 | 13.76, 13.76 | `200/A`, 800.81-800.96 ms | 16/16 A events, EOF; last 1505.74-1507.48 ms | close code 1001 at 251.42-251.91 ms |
| 1s | 2 | 1.55, 1.76 | 14.13, 14.45 | `200/A`, 800.88-801.21 ms | 16/16 A events, EOF; last 1505.27-1508.32 ms | close code 1001 at 1000.83-1001.58 ms |

Across all six cases:

- PATCH ACK was 1.52-3.31 ms, median 1.655 ms.
- First fresh HTTP `200/B` was 13.73-14.45 ms, median 13.805 ms.
- Fresh HTTP probe failure arrays were empty in the final evidence run.
- Every fresh SSE began with `data: B:0`; every fresh WebSocket echo was `B|fresh` (`evidence.json:486-497`, `:586-590` for the 1s example; the same fields exist in each case).
- Every old WebSocket echo identity remained A; no echo migrated to B. In the 1s example, 17/17 echoes were A, 16 arrived after PATCH, the last echo was 995.39 ms after PATCH, and the close frame arrived at 1000.83 ms with close code 1001 (`evidence.json:487-497`, `:498-584`). Backend A independently recorded `close-1001` (`evidence.json:594-604`).

Interpretation limited to this isolated transport:

1. `stream_close_delay` delayed WebSocket close almost exactly by the configured value; it did not migrate the connection to B and did not make it permanent. The close was a WebSocket close frame with code 1001.
2. Ordinary finite SSE stayed on A through EOF because backend A stayed alive. The measured SSE completion was independent of the WebSocket close-delay values. This experiment does not show that SSE would survive if A process/socket were stopped.
3. Held ordinary HTTP stayed on A and completed when the synthetic backend released it at about 800 ms.
4. Fresh traffic reached B quickly after conditional PATCH, but PATCH ACK and actual user-visible traffic are different measurements; both are recorded above.

## If-Match, stale write and rollback measurements

Conditional write evidence:

- Example initial `GET` returned status 200, an ETag, and upstream A (`evidence.json:422-429`).
- Example successful PATCH returned 200, ACKed in 1.55 ms, and produced first fresh `200/B` in 14.45 ms (`evidence.json:439-443`).
- All six stale conditional PATCH attempts returned HTTP 412 (`evidence.json:176`, `:351`, `:591`, `:751`, `:931`, `:1171`). The throwaway Caddy log also records the stale request and exact 412 reason: `trial-1-case-3/caddy.log:20-21`.
- Post-switch readback remained B after the stale attempt (`evidence.json:591-593`).

Bad-upstream rollback evidence:

| metric across 6 cases | observed value |
|---|---:|
| bad-upstream PATCH status | 200 in 6/6 |
| bad-upstream PATCH ACK ms | median 1.775, range 1.20-26.07 |
| first observed HTTP 502 ms | median 2.995, range 2.24-27.41 |
| rollback PATCH status | 200 in 6/6 |
| rollback PATCH ACK ms | median 1.285, range 1.18-1.49 |
| first recovered fresh `200/B` ms | median 2.69, range 2.37-3.17 |
| recovery probe failures | 0 in 6/6 |

The two high bad-PATCH/first-502 values (16.27/17.39 ms and 26.07/27.41 ms) are reported rather than hidden. They did not appear in the rollback path: after reading the fresh ETag, every rollback PATCH ACK stayed under 1.5 ms and every first recovered `200/B` stayed under 3.2 ms.

Representative raw log sequence in `run-20261205T151311Z-1148b92c/trial-1-case-3/caddy.log`:

- successful conditional PATCH and config reload: lines 12-18;
- stale conditional write rejected with HTTP 412: lines 20-21;
- PATCH to dead upstream followed by connection-refused HTTP 502: lines 24-30;
- fresh-ETag rollback PATCH and reload: lines 31-38;
- isolated admin `/stop` and exit code 0: lines 39-43.

The `/sse` warning at `caddy.log:19` is a probe artifact: the fresh-SSE identity probe intentionally closes after reading `data: B:0`. The independently measured old SSE stream completed all 16 A events through EOF (`evidence.json:447-486`).

## Integration implications

1. Use one writer and a stable route `@id`. Read the scoped upstream value and ETag, PATCH the complete upstream array with `If-Match`, then verify both admin readback and a fresh proxied request.
2. Treat HTTP 412 as a conflict signal. Read current state; do not retry the same write blindly. Rollback is also a new conditional PATCH using a freshly read ETag.
3. Do not use `stream_close_delay` as a WebSocket migration or drain guarantee. In v2.11.4 it only delayed the close in this experiment. Product continuity needs explicit close/reconnect/resume semantics.
4. Do not use `stream_close_delay` as an SSE guarantee either. SSE continuity depends on the old backend remaining alive and the application completing or resuming events.
5. Before any production-shaped adoption, repeat with the real TLS/host/site matchers, HTTP/2 and HTTP/3 if enabled, representative keep-alive load, product SSE and product WebSocket clients. Those are explicitly NOT_RUN here.

## Acceptance

| Check | Outcome | Evidence |
|---|---|---|
| Throwaway Caddy experiment logs in `var/port-engine-poc/v2/d12-caddy-isolated/` + proof PID 13496 untouched | PASS | `evidence.json:4-40`, per-case configs/logs under `run-20261205T151311Z-1148b92c/`, empty cleanup listeners at `evidence.json:634-639` |
| HTTP, SSE, WebSocket, and stale If-Match (412) + bad-upstream rollback metrics | PASS | `evidence.json:439-497`, `:586-633`; stale 412 lines `evidence.json:176`, `:351`, `:591`, `:751`, `:931`, `:1171` |
| Report in `docs/ops/port-engine-redesign-20261205/v2/workers/d12-caddy-isolated.md` | PASS | this file |
