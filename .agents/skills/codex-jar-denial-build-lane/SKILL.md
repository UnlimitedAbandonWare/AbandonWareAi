---
name: codex-jar-denial-build-lane
description: Use when a codex-autonomy/astra lane hits javac ZipFS toRealPath AccessDeniedException on ~/.gradle cache jars - route compile through per-run Gradle split outputs instead of hand-rolled javac, ACL fixes, or jar copies.
---
# Codex jar AccessDenied -> per-run Gradle build lane

Evidence: `data/agent-handoff/devin-jar-denial-diag-1415-261031/REPORT.md` (2026-10-31, read-only diag).

## Symptom (사실)
- JDK17 `javac` dies in `JavacFileManager.close -> ZipFileSystem.close -> removeFileSystem -> WindowsPath.toRealPath`
  with `java.nio.file.AccessDeniedException` while re-opening jars under
  `C:\Users\nninn\.gradle\caches\modules-2\files-2.1\...` (seen: reactor-core-3.6.10.jar, h2-2.2.224.jar,
  jackson-annotations-2.19.0, spring-beans-6.1.13).
- Context: codex-autonomy astra lanes running hand-rolled `javac -cp C:\Users\nninn\.gradle\...`;
  the same context was also denied on a Win32_Process owner query.
- `run_registry_tests.py` maps the javac `AccessDeniedException` output to `code=2` RED.
- Refuted 10/31: no lock (jar opens under every FileShare mode and read-write), deny ACE count 0,
  and the same jars compile GREEN from a normal shell. 추정 cause = the sandbox token's
  file-access policy denies the `toRealPath` re-open, not ACLs or a concurrent-compile lock.

## Confirm (read-only, in order)
1. Match error text: `AccessDeniedException` + `toRealPath`/`ZipFS` + a `~/.gradle\caches` jar path.
2. `[IO.File]::Open` the named jar (share ReadWrite+Delete, then read-write) — success means no lock.
3. `Get-Acl` on the jar + two parents — expect deny count 0.
4. Repro `javac -encoding UTF-8 -cp <same jars> -d <lane-tmp> T.java` from YOUR shell — GREEN = context-specific denial, not a broken jar.

## Allowed fix: per-run Gradle outputs
- Replace hand-rolled javac with the wrapper plus run-scoped outputs:
  `.\gradlew.bat -Pawx.splitBuildOutputs=true -Pawx.buildHostId=<runid> --project-cache-dir <run-cache> :app:compileJava`
  (or the brief's focused test task).
- Outputs land in `build\<runid>` / `app\build\<runid>` — never `build\desktop-meta-display-wear`.
- Devin dispatch headers already carry the exact args; reuse them verbatim.
- PS5.1에서 `-Pkey=value` 인수는 반드시 따옴표로 감쌀 것 — bat/cmd가 `=`에서 인수를 분리해
  `-Pawx.splitBuildOutputs=true` 같은 플래그가 무력해진다. 예: `.\gradlew.bat "-Pawx.splitBuildOutputs=true" "-Pawx.buildHostId=<runid>"`.
- Live wear lane is a separate Gradle home (`.gradle-awx-rag-launcher`) + own build dir — leave it alone.
- If the sandbox token ALSO denies Gradle's reads of `~/.gradle`: report BLOCKED with file:line
  evidence and the failing command; do not work around it (jar staging inside the lane dir needs
  a parent-policy change first).

## Forbidden
- No `icacls`/takeown/ACL edits, no elevation, no AV/Defender changes.
- No copying/substituting cache jars, no alternate compiler, no retry loop on the denial.
- No compiling into live wear outputs; no git writes; no weakening the RED classifier.
