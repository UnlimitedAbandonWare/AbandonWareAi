실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# D14 RAG/GraphRAG trace linker

Status: DONE for the isolated mapper prototype. Live scenario reproduction, Node/pytest execution, and Gradle test execution were intentionally NOT_RUN; the prototype emits bounded commands and its own offline tests pass.

## Inspected inputs

- [`SKILL.md`](../../../../.agents/skills/rag-evidence-tracer/SKILL.md#L12-L18) defines the symptom set used here: BUG-01..BUG-06 plus reload/trace-loss BUG-11/BUG-12.
- [`chat_trace_ndjson_analyzer.py`](../../../../scripts/chat_trace_ndjson_analyzer.py#L1-L14) is read-only/redacting and its CLI returns JSON or text at [`lines 510-525`](../../../../scripts/chat_trace_ndjson_analyzer.py#L510-L525).
- [`scoped_reload_router.py`](../../../../scripts/scoped_reload_router.py#L267-L295) already routes Java changes through `java_scoped_test_picker.py`; execution remains dependency-aware and guarded at [`lines 526-624`](../../../../scripts/scoped_reload_router.py#L526-L624).
- [`build_freshness_probe.py`](../../../../scripts/build_freshness_probe.py#L10-L20) defines freshness verdicts/exit codes; the runtime comparison is at [`lines 537-625`](../../../../scripts/build_freshness_probe.py#L537-L625).
- Exact command contracts were also checked in [`chat_session_debug_export.py`](../../../../scripts/chat_session_debug_export.py#L10-L28), [`dynamic_rag_benchmark.py`](../../../../scripts/dynamic_rag_benchmark.py#L195-L213), and [`virtual_chat_cli.py`](../../../../scripts/virtual_chat_cli.py#L455-L471). `reload-verify` is a browser RPC inside the runner at [`virtual_chat_cli.py:285-288`](../../../../scripts/virtual_chat_cli.py#L285-L288), not a standalone script.

## Prototype

Implementation: [`trace_linker.py`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py). It is planner-only and writes nothing outside the requested artifact directory.

- Symptom catalog: BUG-01..BUG-06, BUG-11, and BUG-12 carry scenario IDs, expected facts, breakpoints, aliases, and source references at [`trace_linker.py:35-246`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L35-L246). Alias resolution is deterministic and unknown input is not invented at [`lines 249-281`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L249-L281).
- Each resolved symptom emits five labeled inspections at [`lines 284-378`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L284-L378): build freshness guard, sanitized session trace card, saved Dynamic RAG measurement comparison, optional operational NDJSON phase analysis, and a live browser reproduction command. The live reproduction is explicitly marked `requiresLiveTarget=true` and `mutatesRuntime=true`; the linker never executes it.
- Changed paths are normalized and sensitive paths are blocked/redacted at [`lines 397-425`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L397-L425).
- Java/resource inputs are delegated to the existing picker instead of duplicating it; expansion parses only picker JSON and keeps every Gradle command selector-focused at [`lines 617-704`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L617-L704).
- Node/Python scanning is bounded and structural test-name matches outrank mere content references, preventing broad incidental selections at [`lines 469-582`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L469-L582). Node emits explicit `node --test <files>` at [`lines 599-614`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L599-L614); Python emits explicit `python -B -m pytest -q -p no:cacheprovider <files>` at [`lines 617-632`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L617-L632).
- A scoped-reload dry-run plan is included for valid changed paths at [`lines 832-895`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/trace_linker.py#L832-L895). It does not mutate ports.

## Verified example

The planner run exited 0 and wrote [`evidence.json`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json); the command/exit record is `data/agent-handoff/devin-sub/20261206-002858-devin-14-rag-graphrag-error-auto-bf4300/evidence-run.log`.

- BUG-06 resolved with facts `rag.dynamic.kgActivated`, `rag.dynamic.kgCalls`, `rag.dynamic.route`, and `retrieval.kg.enabled` at [`evidence.json:566-572`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L566-L572).
- BUG-06 trace commands include the freshness guard at [`evidence.json:591-620`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L591-L620), session card at [`lines 621-649`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L621-L649), Dynamic RAG comparison at [`lines 650-677`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L650-L677), NDJSON analysis at [`lines 678-706`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L678-L706), and marked live reproduction at [`lines 707-735`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L707-L735).
- `AnswerExecutionTrace.java` expanded through the real picker with picker exit 0 and 12 selected tests at [`evidence.json:84-90`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L84-L90). The emitted Gradle commands carry `--tests` selectors at [`lines 6-35`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L6-L35) and [`lines 57-70`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L57-L70); they were not executed.
- `chat-trace-ui.js` mapped to exactly two structural Node tests at [`evidence.json:161-172`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L161-L172). The three inspected Python scripts mapped to focused pytest files, including both build freshness tests at [`lines 277-321`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L277-L321).
- The example also emitted a dry-run scoped reload router command at [`evidence.json:527-558`](../../../../var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json#L527-L558).

## Test result

`python -B -m unittest discover -s var/synergy-amp-poc/d14-rag-graphrag-trace-linker -p test_*.py -v` exited 0: 11 tests ran and passed, recorded in `data/agent-handoff/devin-sub/20261206-002858-devin-14-rag-graphrag-error-auto-bf4300/green.log` lines 1-19. Coverage includes GraphRAG and reload symptom resolution, unknown-symptom refusal, picker-backed JUnit expansion, static JS content-reference mapping, frontend exact-stem mapping, exact/self pytest mapping, unmapped-path honesty, dry-run reload routing, outside-root rejection, and CLI JSON output.

## Boundary

This is an isolated prototype. It does not replace the scoped reload router, does not execute live scenarios, does not start or restart services, does not run Gradle/Node/pytest target checks, and does not infer a product bug from absence of evidence. A missing measurement or unmapped file remains explicit rather than being converted into a fabricated pass.
