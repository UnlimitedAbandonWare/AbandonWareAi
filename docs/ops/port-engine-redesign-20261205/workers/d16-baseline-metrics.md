# D16 baseline metrics — current isolated ephemeral-port baseline

Status: DONE
Run: `measurement-20261205-204915` (2026-12-05 20:49:15–20:59:22 KST)
Scope: measurement only. No MAIN/18180 restart or contact command, no caddy restart, no product-source/frontend/Caddyfile/scripts edit, no git write, no secret read.

## Evidence roots

- Raw run log: `var/port-engine-poc/d16-baseline-metrics/run.log`
- Machine summary: `var/port-engine-poc/d16-baseline-metrics/measurement-20261205-204915/summary.json`
- Per-run raw directories: `var/port-engine-poc/d16-baseline-metrics/measurement-20261205-204915/iteration-01` through `iteration-05`
- Fixture benchmark: `var/port-engine-poc/d16-baseline-metrics/measurement-20261205-204915/bench-fixture/bench-spring-dev-cycle.json`

## Commands actually used

Build (same command in all five iterations, exit 0 each time; evidence `summary.json:10-15` and per-iteration `gradle-bootJar.log`):

```text
cmd.exe /c C:\AbandonWare\demo-1\demo-1\src\gradlew.bat -Pawx.splitBuildOutputs=true -Pawx.buildHostId=dispatch-20261205-203146_PASTE_DEVIN_codexsub-20261205-202833-devin-16-measure-the-current-bas-8f751a_2ab88080 --project-cache-dir C:\Users\nninn\grokbot-tools\devin-dispatch\g\45e77e-2ab88080\p bootJar --no-daemon --offline
```

Isolated boot smoke: `scripts/smoke_isolated_jar.py --debug-instance even-realities --debug-seconds 5 --jar-sha256 <built-jar-sha> --app-port <base>`; iteration 1 example and exact arguments at `summary.json:23-26`. Each run used four contiguous loopback ports in the 25240–25403 range, bind-probed before launch (`summary.json:27-36`). The smoke script itself verifies health, owned server/management listener PID, and the static asset hash at `scripts/smoke_isolated_jar.py:884-906`.

Freshness: `scripts/build_freshness_probe.py --port <owned-management-port> --build-dir build/<dispatch-host> --artifact-kind jar --check-live-info --json --warn-only`; exact iteration-1 command at `summary.json:56-67`. All 10 probes (5 cold + 5 restart) returned exit 0 and verdict `FRESH`.

Supplemental fixture benchmark: `bench_spring_dev_cycle.py` was imported and its `benchmark(); summarize()` path run once without calling its repo-writing `main()`; exit-equivalent 0 at `summary.json:968-973`. That script is a modeled fixture, not real full-service timing: its own method block says measured fixture wall time plus named modeled work increments at `scripts/bench_spring_dev_cycle.py:665-681`. Therefore it is context only and is not mixed into the real-JAR medians below.

## Median / p95 / worst, n=5

p95 is linear interpolation over five sorted samples. Machine evidence for this table is `summary.json:975-1071`.

| metric | median | p95 | worst | unit | evidence |
|---|---:|---:|---:|---|---|
| Gradle `bootJar` wall time | 25,564.175 | 72,979.293 | 83,432.314 | ms | `summary.json:976-983` |
| Cold start, launch to smoke `status=ready` | 37,798.952 | 40,982.463 | 41,731.511 | ms | `summary.json:984-991` |
| Build to served-FRESH | 65,385.037 | 113,482.250 | 123,199.682 | ms | `summary.json:992-999` |
| Restart stop estimate in smoke harness | 715.322 | 971.973 | 1,035.165 | ms | `summary.json:1000-1007` |
| Restart start, relaunch to smoke `status=ready` | 32,525.290 | 45,169.352 | 47,382.337 | ms | `summary.json:1008-1015` |
| Restart total estimate | 33,240.612 | 45,714.565 | 47,805.062 | ms | `summary.json:1016-1023` |
| Cold RSS at ready/probe sample | 862.797 | 883.175 | 887.922 | MB | `summary.json:1024-1031` |
| Cold cumulative CPU at sample | 145.469 | 154.084 | 155.125 | CPU seconds | `summary.json:1032-1039` |
| Cold average CPU, one-core equivalent | 375.419 | 415.089 | 418.539 | percent | `summary.json:1040-1047` |
| Restart RSS at ready/probe sample | 777.324 | 815.652 | 821.988 | MB | `summary.json:1048-1055` |
| Restart cumulative CPU at sample | 138.531 | 149.572 | 150.891 | CPU seconds | `summary.json:1056-1063` |
| Restart average CPU, one-core equivalent | 402.851 | 406.953 | 407.698 | percent | `summary.json:1064-1071` |

## Per-run raw values

| run | build ms | cold start ms | build→FRESH ms | restart start ms | restart total ms | cold RSS MB | restart RSS MB | ports |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 83,432.314 | 37,986.272 | 123,199.682 | 47,382.337 | 47,805.062 | 862.797 | 700.480 | 25240–25243 |
| 2 | 25,564.175 | 37,798.952 | 65,385.037 | 36,317.410 | 37,352.575 | 806.188 | 756.637 | 25280–25283 |
| 3 | 15,751.145 | 33,900.311 | 51,109.644 | 32,525.290 | 33,240.612 | 887.922 | 777.324 | 25320–25323 |
| 4 | 18,467.949 | 30,408.855 | 50,225.172 | 32,203.376 | 32,894.823 | 808.625 | 790.309 | 25360–25363 |
| 5 | 31,167.210 | 41,731.511 | 74,612.523 | 32,486.240 | 33,205.447 | 864.188 | 821.988 | 25400–25403 |

All five build commands exited 0; all ten smoke commands exited 0; all smoke runtime receipts reported `status=passed`, `ownedProcessExited=true`, `leasesReleased=true`, and `jarUnchanged=true` (`summary.json` iteration blocks; machine-verified count command exited 0).

## Operational definitions and caveats

- Cold start is the launch of `smoke_isolated_jar.py` to its first `status=ready` JSON line. That line is printed only after health UP, server/management listener ownership and static asset hash checks (`scripts/smoke_isolated_jar.py:884-907`).
- Build→served-FRESH is exact wall time from Gradle launch to completion of `build_freshness_probe.py` with verdict `FRESH` on the owned ephemeral management port. The probe compares source, artifact, JVM start and live `awx.build.id` at `scripts/build_freshness_probe.py:537-576`.
- Restart total is the smoke harness's estimated teardown after its scripted five-second hold plus immediate relaunch-to-ready. The teardown component is forced smoke-harness teardown, not production graceful shutdown; production has separate graceful-shutdown evidence cited below, so do not interpret this as a 20-second graceful-stop benchmark.
- RSS/CPU are sampled immediately after the freshness probe while the owned JVM is still alive. CPU seconds are cumulative process CPU; average percent is one-core-equivalent through sample time, so values above 100% mean multiple cores were used.
- First compile in run 1 included real Java compilation in the newly isolated dispatch project cache. Runs 2–5 are warm-cache rebuilds, but `awxBuildIdProperties` still regenerated build identity and `bootJar` ran in every iteration.
- Preflight caveat: the first attempted offline build (`measurement-20261205-204645`) failed before measurement because the dispatcher-local Gradle cache lacked locked dependencies (exit 1; raw log `measurement-20261205-204645/iteration-01/gradle-bootJar.log`). I additively copied the already-local `C:\Users\nninn\.gradle\caches\modules-2` cache into the dispatch-local Gradle cache, then repeated measurement from scratch. No failed preflight sample is included in the n=5 table.
- The first preflight also caused the Gradle wrapper distribution download before failing. The five measured builds were `--offline` after local cache priming.

## Overlapping fleet evidence consumed, not repeated

- `agy-5f92/d13` already classified the canonical managed-release chain and legacy/conflicting restart entries; see `data/agent-handoff/devin-sub/20261205-160046-read-only-audit-server-port-proc-232514/result.md:9-16`. This run did not repeat that audit.
- `agy-8e4160d3/d09` found structural duplicate recovery entrypoints converging on serialized canonical owners and no duplicate live owners; see `data/agent-handoff/devin-sub/20261205-193641-read-only-devin-09-sol-03-map-po-e9971d/result.md:30-35`. This run did not restart or test those owners.
- `agy-e310ed71/d18` already verified nine offline conflict/fence cases and 401/403/429 stop behavior; see `data/agent-handoff/devin-sub/20261205-191432-read-only-devin-18-verify-failur-0f678b/result.md:9-25`. This run did not repeat those cases.
- `agy-5f92/d14` exists only as SOL fallback input evidence, not confirmed fleet acceptance; the consuming report states that limitation at `data/agent-handoff/devin-sub/20261205-193641-read-only-devin-09-sol-03-map-po-e9971d/result.md:48-50`.
- `agy-e310ed71/d19`, `agy-8e4160d3/d06`, and `agy-8e4160d3/d26` had no completed resultDir at observation time, so their measurements are NOT_RUN inputs here.

## Acceptance

1. Raw run log under `var/port-engine-poc/d16-baseline-metrics/` — PASS: `run.log`, five iteration directories, smoke `application.log`/`runtime.json`/stdout logs, freshness JSON, Gradle logs, summary JSON.
2. Table median/p95/worst per metric with command and exit — PASS: table above; build command exit 0 ×5, smoke exit 0 ×10, probe exit 0 ×10, bench fixture exit-equivalent 0.
3. Unmeasurable metrics marked NOT_RUN with reason — PASS: no requested core metric is unmeasured. The only explicitly unmeasured/unsupported input is production graceful-stop time; it is not claimed by this harness because smoke teardown is forced, and production shutdown behavior remains a separate audit fact rather than a D16 measurement.
