---
{
  "sources": [
    {
      "path": "Start-RAG.bat",
      "sha12": "a390cb3c20f8"
    },
    {
      "path": "Verify-RAG.bat",
      "sha12": "85ee87481fb3"
    },
    {
      "path": "docs/agents-rules/DEMO1-AGENT-PORT-LEASE.md",
      "sha12": "7e00969296f3"
    },
    {
      "path": "docs/agents-rules/DEMO1-CADDY-AUTO-TLS.md",
      "sha12": "c04b993deda9"
    },
    {
      "path": "scripts/agent_port_lease.py",
      "sha12": "2ac630776d10"
    },
    {
      "path": "scripts/debug_rag_stack.ps1",
      "sha12": "5b3765b006bd"
    },
    {
      "path": "scripts/domain_optional_https.ps1",
      "sha12": "8988b7a6f918"
    },
    {
      "path": "scripts/start_rag_stack.ps1",
      "sha12": "a8e2a626b87d"
    },
    {
      "path": "Start-Meta-Display.bat",
      "sha12": "7fbb343a3e95"
    },
    {
      "path": "scripts/chat_ui_vibe_listener.ps1",
      "sha12": "f05709642db9"
    },
    {
      "path": "scripts/stop_rag_stack.ps1",
      "sha12": "68d6c12ff5fe"
    }
  ],
  "verified_at": "2026-10-31T12:28:37.580909+00:00",
  "owner_session": "sol-restart-opt10-astra-apply-r1-1b078074",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {}
}
---
# 실행 · 재시작 · 확인 · Caddy

1. Start-RAG.bat는 기본 NoGpu와 MetaDisplay/ForceRestart/DevWatch/Preload를 기존 launcher에 전달한다(`Start-RAG.bat:27`). NoGpu 소비자는 Preload와 새 DevWatch 시작을 건너뛴다. agent mode에서는 browser opening을 억제하고 일반 실행에는 OpenBrowser가 붙는다.
2. start_rag_stack.ps1은 owner process/port를 검사하고 role/owner가 다른 runtime을 채택하거나 종료하지 않도록 한다(`scripts/start_rag_stack.ps1:63`, `scripts/start_rag_stack.ps1:194`, `scripts/start_rag_stack.ps1:281`). Meta Display 고정 포트는 server18180/management18181/netty18182다(`scripts/start_rag_stack.ps1:207`, `scripts/start_rag_stack.ps1:360`).
3. launcher ready는 web/Ollama check를 요구하며 readiness 이후 DevWatch를 시작한다(`scripts/start_rag_stack.ps1:448`, `scripts/start_rag_stack.ps1:1040`). runtime port/provenance는 `scripts/start_rag_stack.ps1:994`에 출력된다. ready나 HTTP200 자체를 완료된 답변 성공으로 바꾸지 않는다. Local\AWX-RAG-* mutex는 진입 시 Clear-StaleRagLauncher로 좀비 래퍼를 수거한 뒤 획득하고(`scripts/start_rag_stack.ps1:912`), Write-RagRunResult 직후 조기 해제한다(`scripts/start_rag_stack.ps1:1027`).
4. Verify-RAG.bat는 debug_rag_stack.ps1 -Role dev -Action verify -WithCompile을 호출하고 certificate status를 확인한다(`Verify-RAG.bat:28`, `Verify-RAG.bat:30`). 검증 항목은 compileJava/processResources, owner/port/HTTP/log/freshness이며 source와 served asset hash를 비교한다(`scripts/debug_rag_stack.ps1:223`, `scripts/debug_rag_stack.ps1:1279`).
5. 동적 agent port lifecycle은 acquire → start → health → trace → verify → stop → release이며 Meta Display 고정 포트를 통제하지 않는다(`scripts/agent_port_lease.py:4`, `scripts/agent_port_lease.py:39`, `docs/agents-rules/DEMO1-AGENT-PORT-LEASE.md:4`).
6. Caddy optional HTTPS는 트리 밖 ACME config/loopback backend를 사용하며 admin/persistent config를 비활성화한다(`scripts/domain_optional_https.ps1:3`, `scripts/domain_optional_https.ps1:394`). 수동 exception과 certificate 진단 경계는 `scripts/domain_optional_https.ps1:45`, `docs/agents-rules/DEMO1-CADDY-AUTO-TLS.md:4`다.

질문 답: 재시작은 Start-RAG.bat의 기존 owned ForceRestart/DevWatch 경로를 사용하고 Verify-RAG.bat로 현재 source/served 상태를 검증한다. 이번 문서/도구 작업은 JVM을 재시작하지 않았다.

테스트 후보: start_rag_stack_tests.ps1, debug_rag_stack_tests.ps1, test_agent_port_lease_run_cleanup.py. 이번 작업의 compileJava/Verify-RAG/Caddy 갱신/설치/device proof는 NOT_RUN.

run의 verify 예외는 cleanup_pending을 기록하고 원래 예외를 다시 던진다(`scripts/agent_port_lease.py:1104`). verify 실패 후 재시도는 close 정리가 확인된 경우에만 진행한다(`scripts/agent_port_lease.py:1122`). cleanup_pending 상태는 일반 stop과 release에서 거부하므로 자동 강제 종료·해제로 바뀌지 않는다(`scripts/agent_port_lease.py:497`, `scripts/agent_port_lease.py:468`).

2026-10-11 후속 확인: 이 갱신은 위에서 인용한 변경 소스의 의미·줄 위치를 다시 확인했다. 다른 sources의 byte hash는 유지했으며 런타임 성공이나 코드 writer의 현재 소유권을 새로 증명하지 않는다.
# Default noGPU BAT launch (2026-10-21)

`Start-RAG.bat` and `Start-Meta-Display.bat` now default to the existing
`-NoGpu` path without starting or preloading Ollama. An explicit `-NoGpu`
argument is forwarded once, so existing callers can keep it. Other arguments,
quoted values and child exit codes retain their existing forwarding behavior.
The underlying PowerShell normal-mode implementation and provider definitions
are unchanged. These commands respect the caller's execution policy; they do
not change policy or add execution-policy overrides.

The noGPU child disables local-LLM startup with explicit Spring arguments and
inherits CPU ASR plus hidden CUDA devices. The launchers restore their process
environment after spawning the child; user/machine settings and provider
definitions are unchanged. An existing JVM is refused in this mode because its
GPU settings cannot be established by reusing it. Existing shared Ollama
processes are left alone. DevWatch is not started for this mode because its
reload path does not propagate the noGPU contract; use an explicit coordinated
restart to apply subsequent source edits.

NoGPU admission also refuses an already running project DevWatch before stopping
or spawning Spring. The final spawn recheck repeats this guard. Watcher evidence
that cannot be read or whose identity cannot be established fails closed; it is
not interpreted as "no watcher". This check never terminates a watcher. The
shared watcher reader remains the existing stop path's reader in normal mode.
The reader lives in the common lifecycle library. A watcher command lacking the
project's absolute root (including relative `-File` commands) is unproven and
refused in noGPU mode. Direct listener entry and its final spawn boundary use
the same strict check before verification/cleanup and before launch.

The stop path revalidates creation time, command hash and process name before
closing or forcing a process. Orphan cleanup requires the project root and
the exact runtime run-id; a port owner alone is not a stop target. Fallback
stops verified manifest identities individually and preserves unrelated child
processes. DevWatch stop targets must be actual absolute `-File` invocations
for the selected dev surface. DryRun never invokes stale-launcher cleanup
when the root mutex is busy. Focused mocked regressions are in
`scripts/stop_rag_stack_tests.ps1`; they do not stop live runtime processes.

Source: `scripts/start_rag_stack.ps1` (`Invoke-RagServices`, `Start-RagSpring`,
`Invoke-RagLauncher`), `scripts/chat_ui_vibe_listener.ps1` (`Start-ChatUiListener`).
Regression: `python -B scripts/test_no_gpu_launcher_contract.py`; mocked
PowerShell service checks: `scripts/no_gpu_launcher_tests.ps1`. A source-contract
PASS does not establish a running server: compile, policy-permitted BAT launch,
freshness verification and HTTP/browser checks remain separate acceptance steps.

Default BAT propagation is covered by `scripts/test_bat_default_no_gpu.py`.
It executes copies of the actual BAT producer in Windows CMD while replacing
only the PowerShell executable with a record-only mock. The default dev
headless/interactive and wear calls, repeated calls, explicit-switch forwarding,
quoted arguments and nonzero exit propagation are checked without invoking a
project PowerShell body. Start-RAG's existing Preload/DevWatch arguments remain
subject to the unchanged NoGpu skip gates. An existing project watcher still
refuses NoGpu admission before runtime stop; this patch does not update or stop
an already running watcher. The legacy watcher restart at
`scripts/dev_reload_watch.ps1:175-183` is not an approved NoGpu path.


Windows BAT producer copies must preserve the original source bytes, including
line endings. The earlier text-mode fixture normalized LF to CRLF and missed a
Start-RAG for-block parsing failure. Both start BATs now use CRLF without other
text changes; the recorder fixture preserves and checks the original newline
counts before invoking CMD. A default NoGpu source flag alone is not runtime
proof, and existing running launchers/watchers are unchanged.


## 2026-10-23 scoped launcher source-reader verification

This dated addendum verifies only the current Start-RAG source identity and the checks below. Earlier sections remain historical evidence; other launcher/runtime sources are not recertified here.

- Start-RAG.bat:10 contained invalid UTF-8 bytes inside one REM comment. Replacing only that comment with ASCII restored the unchanged source-reader oracle. All other 38 lines, all executable bytes, 39 CRLFs, and the two existing process-scope ExecutionPolicy Bypass arguments are unchanged. Current SHA256: dade25c615bc5ffa7d63d5d008cd3bc88dda2f91dea38a5e3792d43e288eae5f.
- scripts/test_bat_default_no_gpu.py: same oracle SHA256 5ad6cd8610868438c38dd926c32103f7ea3fb0919f0b2663bd2be7b85899fec4; RED 12 tests/errors9 (UTF-8 decoding), GREEN 12 PASS. This is a native CMD producer test with a recorder replacing PowerShell, not actual server start/stop.
- WindowsPowerShell 5.1 AST parsing of eight selected launcher/helper scripts: 8 PASS. The separate plain -File scripts/no_gpu_launcher_tests.ps1 attempt failed before script body with UnauthorizedAccess; its functional tests are NOT_RUN. No alternate engine or policy override retry was used.
- Start-RAG routes to dev; Start-Meta-Display and Close-Meta-Display route to wear. scripts/stop_rag_stack.ps1:228 keeps the other role; scripts/stop_rag_stack.ps1:302 evaluates only the requested scope. A successful wear stop does not prove a dev server stopped. Actual launcher start/stop and ordinary BAT double-click behavior are NOT_RUN in this source-only lane.
- wiki_refresh (hash mode) now reads Start-RAG successfully with exit0 and files_written0. wiki_lint still reports remaining freshness issues; no INPUT read errors remain. Global wiki freshness is not certified.

Evidence: data/agent-handoff/codex-autonomy/launcher-source-diag-r3-20261023-6d0a97c2/REPORT.md, BAT-RED.json, BAT-GREEN.json, PRESERVATION.json, PS-PARSE.json, PS-MOCK.json. Source checkpoint: checkpoint-01. Runtime operations remain with the single runtime owner.

## 2026-10-23 Debug NoGpu argument contract

The common argument array at scripts/debug_rag_stack.ps1:484 now includes one unconditional -NoGpu. The existing start path at scripts/debug_rag_stack.ps1:524 forwards that array to the official launcher, and restart at scripts/debug_rag_stack.ps1:597 reuses start. Other1411 lines, engine/policy handling, role/browser/timeout branches and child-launch body are byte-identical. Source SHA256: 5b3765b006bd21658243af6659af71ae1518c3cdd0f0dbc2c3e7d2ea069af8a7.

The frozen native AST source contract was RED6PASS/1FAIL (missing NoGpu only), then GREEN7PASS. Existing BAT recorder regression12PASS. Parser.ParseFile only reads the product scripts; no application function or child/runtime/GPU is invoked. Actual Debug start/restart and policy-blocked functional PS1 tests remain NOT_RUN. This dated note does not certify full wiki freshness or a live launch. Evidence: data/agent-handoff/codex-autonomy/debug-nogpu-contract-r3-20261023-84f2a601/REPORT.md.

## 2026-10-23 integrated BAT browser, pause and failure-log contracts

The default browser argument at Start-RAG.bat:5 is suppressed when the caller already supplies OpenBrowser, true or false (Start-RAG.bat:10). The explicit headless/agent branch at Start-RAG.bat:30 is preserved; the human branch forwards the resulting browser default at Start-RAG.bat:33. Plain CMD /c is no longer classified as unattended by itself. Ordinary shell-association execution retains pause; existing explicit agent/CI/no-pause markers retain nonblocking behavior. Current Start-RAG SHA256: 5342e2df0c125f600c3e47030d4499947f45e5b70ffe22f584853a6f770eb264.

Failure post logging now precedes pause at Start-RAG.bat:40 and Start-Meta-Display.bat:19. Close-Meta-Display has the same order change. Both Debug BAT wrappers drop only /c-based inference and correct the corresponding comment. Their role/JSON/policy/exit behavior is preserved. Dev versus wear remains separate; no stop scope or API connection was widened.

The unchanged four-case browser oracle is3PASS1FAIL ->4PASS; the unchanged failure-visibility oracle is85PASS6FAIL ->91PASS. Additional12 browser/path/explicit/headless tests and existing12 NoGpu tests pass; the independent90-case/702-check matrix also passes. File-association checks open only hidden private mocked BAT copies, not the production launcher or an actual browser. Synthetic PS5.1 language switch binding passes; native -File transport, production double-click, browser rendering, server and GPU operation remain NOT_RUN by this source lane. Evidence: data/agent-handoff/codex-autonomy/bat-openbrowser-fix-r3-20261023-7af9c231/SOURCE-READY.json and REPORT.md. Earlier dated sections remain historical; global wiki freshness and benchmark figures are not certified by this note.

## 2026-10-23 explicit OpenBrowser Boolean syntax boundary

Start-RAG now rejects literal -OpenBrowser:$true and -OpenBrowser:$false with visible reason=unsupported-browser-boolean, usage guidance and saved exit2 before the product executor. This is the supported explicit-error alternative, not Boolean normalization or native File compatibility support. Bare -OpenBrowser, default human behavior and existing headless/CI operation remain supported. The two native executor command lines, argv forwarding, policy/engine settings and common log/pause/exit tail are byte-identical. Current SHA256: a390cb3c20f82d8939a43f8d225fa5d4a81cf60e80eb10ebee9b107da5266993.

Microsoft documents that WindowsPowerShell5.1 File cannot pass an explicit Boolean to a switch: https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_powershell_exe?view=powershell-5.1 . Earlier raw-literal recorder counts and language-binder checks did not prove that native transport. The stronger semantic oracle requires error2, usage text and no executor for these unsupported literals (RED12tests/failures4 ->GREEN12PASS); the earlier raw-characterization bytes are retained. Original4, visibility91, existing12, independent702 and usage-error log32 checks pass. Exact pins and limits: data/agent-handoff/codex-autonomy/bat-browser-boolean-guard-r3-20261023-5c9e10ab/REPORT.md and SOURCE-READY.json. No production script/server/browser or denied File probe was executed.


## 2026-10-31 bounded restart launcher source installation

This verification date and owner update cover only scripts/start_rag_stack.ps1 and scripts/chat_ui_vibe_listener.ps1. Earlier sections remain historical; other source hashes and prior runtime claims are not recertified. Prior metadata: verified_at 2026-10-21T06:51:45.743911+00:00, owner launcher-no-gpu-watchguard-20261021-71cb04.

The forced restart path prepares isolated build outputs before stopping the owned runtime (`scripts/start_rag_stack.ps1:528`). Only exact .NET integral zero admits the verifier result (`scripts/start_rag_stack.ps1:551`); false, string zero, floating zero and character zero cannot become success through coercion. Input fingerprints and the owned runtime generation are checked before the stop boundary (`scripts/start_rag_stack.ps1:484`). This describes the installed code path; no real Gradle or runtime stop was executed for this installation.

The listener preserves strict typed-exit admission before cleanup (`scripts/chat_ui_vibe_listener.ps1:335`), records verification/cleanup/provenance phase evidence and preserves exit3 on invalid verification (`scripts/chat_ui_vibe_listener.ps1:345`). Existing explicit-skip behavior, NoGpu admission, wear separation and fresh-runtime guards were not widened by this source installation.

Installed hashes: start a8e2a626b87d0f3b5d0477dc974d58137dbc9d7f379cc52252808d3028039c48; listener f05709642db9c6e68d450a20459448809753e9da2eff1c12781abe0dded549bf. Independent code review accepted this bounded pair; independent reviewer execution remained NOT_RUN because its own checkpoint was held.

The same native PS5.1 oracle first reproduced5 coercion failures (47PASS/5FAIL), then passed52/52 on the candidate and52/52 again against installed scripts. Installed run f390c481-3f2c-4e1b-805d-7f5fc1b89c17 binds source hashes and oracle SHA cbb5f244f1d0f2da020310969c417a3ef01c5531a5a998be3776bd9fec979055. The actual preparation/fingerprint/generation functions and listener outer try/Write-Json AST execute; external Gradle, runtime identity lookup, stop/start, HTTP and JSON persistence dependencies are synthetic stubs. These52 oracle cases are distinct from the automatic runner's parsed test count0.

Evidence: [installed run receipt](../../scratch/sol-restart-opt10-20261031/astra-apply-r1/verification-installed-01/run.json). Product source installation count is2; publisher and watcher are excluded. Live18180, browser, real Gradle, API, GPU and glasses checks remain NOT_RUN. This note does not claim all10 optimization ideas are complete or that global wiki freshness passes.
