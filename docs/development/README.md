# Developer setup

## Compile without provider credentials

Install JDK 17 and point `JAVA_HOME` at its installation directory. A fresh build requires network access to the Gradle distribution and dependency repositories configured in `settings.gradle`. Run the wrapper from the checked-out repository root.

```powershell
java -version
.\gradlew.bat --no-daemon --console=plain :compileJava :compileTestJava
.\gradlew.bat --no-daemon --console=plain :test --tests '*.ChatApiControllerEvidenceIntegrityTest' --tests '*.StandardPromptBuilderEvidenceTest' :bootJar
```

The Windows wrapper uses `JAVA_HOME` for the launcher. The Gradle definition includes `:app` and compiles the Java service from the root source set. Optional legacy modules are selected through `includeLegacyModules`. Keep the wrapper JAR, its properties, both settings files and the `:app` build definition with the service when preparing a distribution.

`:compileTestJava` checks the entire root test source set. The two named tests exercise the server’s evidence attribution and the evidence admitted to the prompt. Inspect the executed test count in Gradle’s test report. The optional `:crossSubsystemContractTest` task can finish with `NO-SOURCE` when its declared inputs are absent. To run the entire root suite, use `.\gradlew.bat --no-daemon :test`. The December 8 review executed selected suites and recorded their counts separately.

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
