# Developer setup

## Compile without provider credentials

Install JDK 17 and point `JAVA_HOME` at its installation directory. A fresh build requires network access to the Gradle distribution and dependency repositories configured in `settings.gradle`. Run the wrapper from the checked-out repository root.

```powershell
java -version
.\gradlew.bat --no-daemon --console=plain :compileJava :compileTestJava
.\gradlew.bat --no-daemon --console=plain :test --tests '*.ChatApiControllerEvidenceIntegrityTest' --tests '*.StandardPromptBuilderEvidenceTest' :bootJar
```

The Windows wrapper uses `JAVA_HOME` for the launcher. The Gradle definition includes `:app` and compiles the Java service from the root source set. Optional legacy modules are selected through `includeLegacyModules`. Keep the wrapper JAR, its properties, `settings.gradle`, the sentinel `settings.gradle.kts`, and the `:app` build definition with the service when preparing a distribution. `settings.gradle` is authoritative for Gradle settings; `settings.gradle.kts` is a hook sentinel that is not evaluated, so do not edit it expecting build effects.

`:compileTestJava` checks the entire root test source set. The two named tests exercise the server’s evidence attribution and the evidence admitted to the prompt. Inspect the executed test count in Gradle’s test report. The optional `:crossSubsystemContractTest` task can finish with `NO-SOURCE` when its declared inputs are absent. To run the entire root suite, use `.\gradlew.bat --no-daemon :test`. The December 8 review executed selected suites and recorded their counts separately.

## Build logs and chat evidence

| Entry point | Input | Result and failure handling | Focused tests |
| --- | --- | --- | --- |
| [Build Error Miner](../../.github/workflows/build-error-miner.yml) → [CI checks](../../tools/build_error_miner_ci.py) | A temporary synthetic log, then optional checkout files under `build-logs/` selected by `collect_inputs` | The self-test requires one masked `JavacCannotFindSymbol`. No matches skip real analysis and upload. Missing tools, lost inputs, incomplete reports, inconsistent counts or detected secrets fail the job. | `tools/test_build_error_miner_ci.py`, `tools/test_build_error_secret_mask.py`, `scripts/test_git_guard_fast.py`, `scripts/test_git_publish_review.py` |
| [Miner CLI](../../tools/build_error_miner.py) · `scan --in DIR --out analysis/report` | Explicit files, directories or ZIPs | Writes JSON, CSV, NDJSON and Markdown. Zero examples allow empty NDJSON. A missing path returns 2 before writing. | `scripts/test_build_error_miner.py` also covers the separate scripts classifier |
| `ChatApiController` → `ChatService` → [ChatWorkflow](../../main/java/com/example/lms/service/ChatWorkflow.java) | Prompt or retrieved web and vector documents, request flags and local documents | `extractUrlOrFallback`, `safeTitle` and `safeSnippet` supply the three-argument `EvidenceDoc` constructor. Its ID also supplies the URL. Keep selection, limits and fallback numbering at each caller. | `ChatWorkflowFinalVerificationReleaseGateTest`, `EvidenceAwareGuardCitationContractTest` |
| `continueChatInRequestContext` → `composeForPrompt` | Query, web and vector documents, graph scope | Retain original evidence if corroborating locators, graph or refutation evidence disappear, or compression throws. | `ChatInitialEvidencePipelineTest`, `ChatPromptContextStepTest` |
| `ChatWorkflow` → `appendFinalEvidenceOnce` | Release decision and promoted evidence | Apply the release decision before appending references. Check write eligibility separately before saving memory. | `ChatWorkflowCitationLaneReleaseTest`, `ChatWorkflowContributingLanesAndStreamingTest`, `ChatLlmGenerationStepTest` |

Run the Python tests individually with `python -B` from the repository root. The separate [shared context workflow](../../.github/workflows/shared-context.yml) publishes project context. Its success gives no product test result.

## Run a configured service

`.\gradlew.bat :bootRun` invokes the Spring app. Review the default local profile in `main/resources/application.yml` and configure a writable data directory, the intended profile and any service ports for your machine. `Start-RAG.bat` is the Windows operator entry used for the coordinated local stack. Inspect its profile and port choices before use. `Close-RAG.bat` stops that stack.

`.env.example` lists configuration names. Set values through the shell or the application's supported local launcher or credential store. Keep private profiles and browser-authentication material on the workstation. Choose only the integrations you intend to exercise.

| Path | External dependency for a live request |
| --- | --- |
| Java compilation and the named unit tests | Gradle and dependency downloads on a cold cache |
| Web evidence | Configured search provider plus its network and account access |
| Hosted model calls | Provider API credentials or an authorized OAuth session for the selected route |
| Local model and ONNX paths | Local model server or model assets for the selected path |
| Pinecone, Redis and optional graph backends | Each enabled backend's endpoint and access policy |

Use a fresh JAR, a Spring startup record and direct HTTP responses from the candidate process to verify packaging and startup. Check `/chat` and its JavaScript as well as health. The checked-in `verification` profile binds to loopback, uses a temporary H2 database and routes configured test providers to a fixture server. It requires the ownership marker and paired ports used by `scripts/smoke_isolated_jar.py`. A model response or provider fallback also requires request-bound evidence from the corresponding case.
