---
{
  "owner_session": "spring-reliability-parent-20261114",
  "verified_at": "2026-11-21T12:53:13+09:00",
  "sources": [
    {"path": "build.gradle.kts", "sha12": "da6cfdf249f6"}
  ],
  "facts": {}
}
---

# Spring dependency locks and graph checks

The root and app projects enable strict dependency locking. The existing `check` tasks invoke `checkSpringDependencyLocks`; root `check` also requires app's dependency check. The task compares every resolvable configuration with its lock state, rejects unresolved dependencies and stale configuration entries, and validates selected Spring Boot and LangChain4j versions. The integration starts at build.gradle.kts:134. Its implementation is in `gradle/spring-reliability.gradle.kts`.

Run the focused check without compiling the application:

```powershell
.\gradlew.bat checkSpringDependencyLocks :app:checkSpringDependencyLocks --offline
```

Each project writes `reports/dependencies/spring-graph.json` under its configured build directory. The report includes selected module coordinates, dependency edges, and unresolved selectors. A failed task is not a valid graph acceptance even when it wrote a report.

The structural audit reads its Java file list from the retained compiler input manifest written by `checkSourceSetHygiene`.

On the November 21 checkout, the offline root check reached the `soakProbe` source set and found three unlocked empty configurations. The generated root lockfile now records `soakProbeAnnotationProcessor`, `soakProbeCompileClasspath`, and `soakProbeRuntimeClasspath`. The existing SpotBugs annotation version is also locked on `testCompileClasspath`, where the relocated probe sources use it. Both strict project lock checks passed on the checkout. Full build and runtime outcomes are tracked separately.

For an intentional dependency change, run those same two tasks with `--write-locks`, review both lockfile and graph changes, then rerun the ordinary check without that flag. Keep generated lockfiles; do not hand-edit their normal contents. New resolvable source-set configurations also need lock state.

Spring Boot remains pinned to 3.3.4. The existing LangChain4j 1.0.1 policy retains its embedding-module 1.0.1 suffix exception. This check preserves the resolved baseline; it is not evidence that every library follows the Boot BOM without overrides.

Version locking does not verify artifact checksums, all buildscript/plugin dependencies, or application bean wiring. The task's graph verification alone does not fetch every JAR. Compilation, actual mandatory-bean tests, and source/build/running-server identity need their own evidence. Optional providers must retain their existing fail-soft behavior when unavailable.

The dated implementation report, preserved graphs, positive and negative controls, external-artifact checks, and current source/runtime blockers are in var/spring-reliability-20261114/RESULT.ko.md. The four synthetic Spring tests in that evidence directory demonstrate framework behavior and do not establish production configuration correctness.

The existing wiki validator accepts the root build file but does not accept the `gradle/` directory or lockfile suffix as hash-tracked sources. This page therefore automatically tracks the integration file only. The dated canonical verification receipt records SHA-256 for all four build/lock files; do not infer that wiki lint revalidated all four.
