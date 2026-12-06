# D10 isolated Spring Boot blue/green rehearsal

**PASS.** The loopback proxy served 298 requests during cutover, rollback, and reapplication with 0 failures. Rollback took 28.727 ms from the switch command to the first validated A response. The proxy continued to serve B after the held A request completed and A exited.

The run used the checkout at `10c49d72fd2f97d4b49db69bac68a1a276ace27d`. Two executable Spring Boot 3.3.4 JARs were compiled and packaged for the rehearsal with the local build's launcher and web dependencies. Each JAR hosted a Spring MVC quote API with a distinct compiled pricing rule. A task-owned Python reverse proxy routed HTTP requests between the two Spring processes on `127.0.0.1`. Production routing, Caddy behavior, product endpoints, authentication, databases, and streaming were outside this rehearsal.

## Switch sequence

All timestamps are from 2026-12-05 KST (UTC+09:00). The table records step completion. The JSON also records the route publication and each request's start and completion times.

| Step | Time (KST) | Observed result |
| --- | --- | --- |
| 1 | 21:12:40.401 | Started A on port 57391 (PID 50948). The direct request and proxy on port 57392 both returned A's quote for quantity 3. |
| 2 | 21:12:50.582 | Started B on port 57451 (PID 33228). A direct request returned B's compiled fingerprint and updated quote. |
| 3 | 21:12:50.589 | A acknowledged a held quote for quantity 5. The proxy recorded one active request to A. Eight concurrent clients sent quote requests through the proxy. |
| 4 | 21:12:51.544 | Published B at 21:12:51.080 while one A request was active. B returned its first validated quote in 30.466 ms. |
| 5 | 21:12:52.492 | Published the rollback to A at 21:12:51.544 and observed a validated A quote in 28.727 ms. Reapplied B at 21:12:51.984 and observed a validated B quote in 17.285 ms. |
| 6 | 21:12:52.493 | Released the original A request, which completed with HTTP 200, A's fingerprint, and a total of 625. The proxy recorded zero active requests to A. |
| 7 | 21:12:54.574 | A exited with code 0 and its loopback listener closed. The original proxy address returned HTTP 200 with B's fingerprint and a total of 345 for quantity 3. |

Both Spring processes exited with code 0 and all three listeners were confirmed closed during cleanup.

## Request and rollback measurements

The switch window begins with publication of the first route to B and ends after the second publication of B has served at least 96 validated requests. Counts use request start times. A failure is a transport or HTTP error, invalid quote content, or a valid quote from the wrong build when the request starts and completes within one route phase. A request crossing a phase boundary must still return a valid quote from a known build.

| Route phase | Correct responses among requests entirely in phase | First validated response after switch command |
| --- | ---: | ---: |
| Switch to B | 98/98 | 30.466 ms |
| Roll back to A | 96/96 | 28.727 ms |
| Reapply B | 96/96 | 17.285 ms |

Eight additional requests crossed a phase boundary and returned valid quotes, for **0/298 failures (0.00%)**. Request latency in the window was 5.898 ms median, 7.566 ms p95, and 509.517 ms maximum. Rollback was deliberate and began with A still running. The 28.727 ms includes the time until the first valid response seen by a concurrent client whose request started after publication. The route itself was published 0.002 ms after the rollback command.

## Build and API evidence

The runner computed the SHA-256 of the compiled `BOOT-INF/classes/d10/QuotePolicy.class` inside each JAR. Spring returned the SHA-256 of the same class resource from the running application. The application also computed the JSON quote total with that class. The proxy forwarded the Spring response body unchanged.

| Build | Packaged policy SHA-256 | HTTP 200 quote total for quantity 3 |
| --- | --- | ---: |
| A | `6fdea60901a2133cb8db71a256cf7ab34080c16645d3857ede9ea8cac5facff4` | 375 |
| B | `bb1de911e236ff7bb7bc980919c0bdd3398cddc51a94a935acaa6ce2303b3015` | 345 |

Both direct and proxied B responses matched B's packaged fingerprint and quote, including the response after A stopped. Full JAR digests and the request ledger are in [evidence.json](../../../../var/port-engine-poc/d10-blue-green-spring/evidence.json). The first run reached shutdown but its verifier rejected adjacent steps with equal timestamps from the coarse Windows monotonic clock. The full run was repeated with the higher-resolution performance counter. All results above come from the repeat run.

## Reproduce and verify

From the project root, with Python 3.11, Java 17 and `build/libs/src111_merge15.jar` available locally, run the probe. It creates temporary JARs below the worker directory and removes them after the run. The second command checks the saved seven-step evidence and recomputes the metrics from the request ledger.

```powershell
python -B -X utf8 var/port-engine-poc/d10-blue-green-spring/probe.py
python -B -X utf8 var/port-engine-poc/d10-blue-green-spring/probe.py --verify
```

- [Spring Boot fixture](../../../../var/port-engine-poc/d10-blue-green-spring/D10Application.java)
- [Rehearsal and evidence verifier](../../../../var/port-engine-poc/d10-blue-green-spring/probe.py)
