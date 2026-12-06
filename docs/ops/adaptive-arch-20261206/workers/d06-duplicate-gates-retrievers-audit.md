실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# D06 중복 Gate/Retriever/Context 압축 정적 감사

## 결론(3줄 이내)
1. 라이브 정본은 `service.guard.CitationGate`, `service.rag.HybridRetriever`, `DynamicContextCompressor` 3개이므로 KEEP이다.
2. `com.example.lms.guard.CitationGate`는 활성 호출이 있지만 설정 우회·중복이 확인되어 CONSOLIDATE, 내부 strict-local retriever는 blindly consolidation 금지하고 DECOUPLE이 맞다.
3. deprecated gate 2개, Nova gate, `ContextOrchestrator`는 Java 소스 기준 호출 0건 또는 소비자 0건이므로 RETIRE_CANDIDATE다.

## 범위와 계수 기준

- 범위: `main/java`, `src/test/java` 정적 소스 스캔. `rule-breaker/**`, 비밀 파일, Gradle, 서버 재시작, 유료 API는 제외.
- 활성 런타임 기준: boot main은 `com.example.lms.LmsApplication`(`build.gradle.kts:1087`), scan은 `com.example.lms`와 `com.nova.protocol`(`main/java/com/example/lms/LmsApplication.java:20`). `AgentApplication`은 대안 entrypoint일 뿐 active boot main이 아니다(`main/java/com/abandonware/ai/agent/AgentApplication.java:19-30`).
- `mainBehavioralCallSites`는 import/주석/bean 생성/주입/Aspect pointcut/type-only 참조를 제외한 실제 메서드 호출 또는 메서드 참조 라인 수다. 0건은 Java 소스 범위의 정적 증거이며 reflection/SpEL/바이트코드 증명은 아니다.
- machine-readable 원본: `var/adaptive-arch-20261206/workers/d06-duplicate-gates-retrievers-audit/summary.json`.

## KEEP / CONSOLIDATE / RETIRE_CANDIDATE 정확 표

| 분류 | 메커니즘 | caller 수(정의 포함) | bean wiring 증거 | 판정 근거 |
|---|---|---:|---|---|
| KEEP | `com.example.lms.service.guard.CitationGate` | main behavioral 1, consumer file 2(주입-only 1); test constructor 19/12 files | `GuardConfig`가 `citationGate` bean 생성(`main/java/com/example/lms/config/GuardConfig.java:19-21`) | `RagEvidenceAttributionService`가 주입(`:119`, `:270-276`) 후 `citationGate.ok`를 호출(`:513`); active `@Component`(`:49-50`) |
| CONSOLIDATE | `com.example.lms.guard.CitationGate` | main behavioral 2, consumer file 1; test 0 | `@Component("legacyCitationGate")` 선언(`main/java/com/example/lms/guard/CitationGate.java:13`)만 있고 bean-name 소비자 0 | `DiverseSamplingOrchestrator`가 Spring bean이 아니라 `new CitationGate()`를 직접 생성(`main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java:104`)하고 `:368`, `:1279`에서 호출 |
| RETIRE_CANDIDATE | `com.abandonware.ai.agent.integrations.guard.CitationGate` | main 0, test 0 | bean 없음 | 이미 canonical 안내와 함께 deprecated-for-removal(`main/java/com/abandonware/ai/agent/integrations/guard/CitationGate.java:5-8`), 참조 0 |
| RETIRE_CANDIDATE | `com.abandonware.ai.gates.CitationGate` | main 0, test 0 | bean 없음 | deprecated-for-removal(`main/java/com/abandonware/ai/gates/CitationGate.java:7-10`), active scan 밖, 참조 0 |
| RETIRE_CANDIDATE | `com.nova.protocol.guard.CitationGate` | main behavioral 0, consumer 0, test 0 | `novaProtocolCitationGate` bean은 생성됨(`main/java/com/nova/protocol/config/NovaProtocolConfig.java:47-50`) | bean은 active scan 안에서 만들어지지만 주입 consumer와 이 타입의 `enforce` 호출이 없음. 구현은 `:11-14`, 기본 min은 `NovaProperties.java:15` |
| KEEP | `com.example.lms.service.rag.HybridRetriever` | main direct/method-ref 9 = active 2 + conditional 4 + non-bean/legacy 3; active indirect dispatch 2; consumer file 11 total = typed/qualified 9 + dispatch-only 2(주입-only 3); test ctor 3/mock 6/static-reflective 3/5 files | `@Component("vectorRetriever")`(`main/java/com/example/lms/service/rag/HybridRetriever.java:57-59`) | active `ChatWorkflow` 주입 `:607`, 메서드 참조 `:3097`, dynamic escalation 호출 `:9930`; 웹/RAG-only 실행점 `ChatWebRetrievalStep.java:223`, `ChatRagOnlyRetrievalStep.java:43` |
| DECOUPLE | `com.abandonware.ai.agent.integrations.HybridRetriever` | active behavioral 1 + alternate/inactive 1; consumer file 2; test 0 | active manual bean `agentToolHybridRetriever`(`main/java/com/example/lms/config/AgentToolOpsConfig.java:220-224`); 패키지 component는 active scan 밖 | active 사용은 counter-evidence strict-local(`CounterEvidenceRetrieveTool.java:326-330`)뿐. strict-local은 RRF/Tavily/remote embedding bypass를 명시(`HybridRetriever.java:101-124`)하므로 canonical과 무조건 통합 금지 |
| RETIRE_CANDIDATE | `com.example.lms.service.rag.ContextOrchestrator` | external `orchestrate` 0, direct constructor 0, injection-only file 4, test 0 | active `@Component`(`main/java/com/example/lms/service/rag/ContextOrchestrator.java:40-42`)지만 소비 호출 없음 | 4개 참조는 conditional/non-bean legacy/patch 클래스의 필드 주입뿐이며 호출이 없다. targeted scan exit 0: `contextOrchestrator.orchestrate=0`, `new ContextOrchestrator=0` |
| KEEP | `ai.abandonware.nova.orch.compress.DynamicContextCompressor` | main invocation 6 = active 4 + dormant 2; test ctor 16, method invocation 22/6 files | auto-config bean(`main/java/ai/abandonware/nova/autoconfig/NovaOrchestrationAutoConfiguration.java:183-193`), imports 등록 `main/resources/META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports:3` | active caller는 `RagCompressionAspect` 2회(`:125`,`:152`)와 `ChatWorkflow` 2회(`:3537`,`:3568`); dormant caller는 `ContextOrchestrator` 2회(`:105`,`:232`) |

## 6-way 분류 롤업

- KEEP: `com.example.lms.service.guard.CitationGate`, `com.example.lms.service.rag.HybridRetriever`, `ai.abandonware.nova.orch.compress.DynamicContextCompressor`
- CONSOLIDATE: `com.example.lms.guard.CitationGate`
- DECOUPLE: `com.abandonware.ai.agent.integrations.HybridRetriever`
- RETIRE_CANDIDATE: `com.abandonware.ai.agent.integrations.guard.CitationGate`, `com.abandonware.ai.gates.CitationGate`, `com.nova.protocol.guard.CitationGate`, `com.example.lms.service.rag.ContextOrchestrator`
- REFINE: 없음(별도 후속 권고만 기록)
- REPLACE: 없음

## 설계 비교

### CitationGate 5종

1. canonical `service.guard.CitationGate`는 soft decision(`PASS/WARN/DEGRADE`)과 ALCE qualitative API를 포함한다(`main/java/com/example/lms/service/guard/CitationGate.java:43-58`, `:287-404`). 실제 운영 호출은 evidence promotion의 `ok` 한 곳이지만, 그 지점이 `CITATION_GATE_BLOCKED` 판정에 연결된다(`RagEvidenceAttributionService.java:513`, `:529-530`).
2. canonical 주의점: 주석은 “missing/insufficient sources에서 block하지 않는다”고 말하지만(`CitationGate.java:19-23`), 비어 있지 않은 under-threshold는 `DEGRADE`가 되고 boolean adapter에서는 허용이 아니다(`:55`, `:74-78`). KEEP 판정이지만 계약 문구/동작 정합성은 후속 REFINE 과제다.
3. legacy `lms.guard.CitationGate`는 direct `new` 때문에 `@Value` 설정이 적용되지 않고 기본 `minCount=0`, `requireOfficial=false`다(`main/java/com/example/lms/guard/CitationGate.java:16-20`). ensemble에서는 사실상 presence 점수에 가까운 중복 게이트이므로 canonical 또는 ensemble 전용 정책으로 통합해야 한다.
4. Nova gate는 bean만 생성되고 consumer가 없다. deprecated gate 2종은 이미 canonical을 가리키는 removal 주석이 있고 참조가 없다.

### HybridRetriever 2종

1. canonical `service.rag.HybridRetriever`는 `retrieve(Query)`와 `retrieveAll`을 가진 채팅 정본이다(`HybridRetriever.java:532`, `:1404-1406`, `:1652-1724`). `ChatWorkflow -> ChatInitialEvidencePipeline -> ChatWebRetrievalStep/ChatRagOnlyRetrievalStep` 경로(`ChatInitialEvidencePipeline.java:52-65`)와 dynamic hybrid escalation이 확인됐다.
2. wiring noise는 존재한다. `ChatApiController`는 active controller지만 final field 선언 외 사용이 없고(`ChatApiController.java:107-110`, `:2236`), `UnifiedRagOrchestrator`는 optional injection을 두고도 legacy hybrid fallback을 하지 않겠다고 명시한다(`UnifiedRagOrchestrator.java:227-233`, `:2623-2630`). `AgentPipelineHealthController`는 bean-presence health lane만 본다(`:73-75`, `:250`).
3. conditional/legacy caller는 `AutonomousExplorationService` 1회, `ChatOrchestrator` 2회, `ChatOrchestratorPatch` 1회, stereotype 없는 legacy/patch copy 3회다. 이들은 canonical retriever를 대체 구현으로 만들지 않는다.
4. integrations `HybridRetriever`는 같은 이름이지만 active 사용이 strict-local counter-evidence뿐이다. `retrieveStrictLocal`이 정책상 remote/RRF/second-pass를 회피한다고 명시하므로(`com/abandonware/ai/agent/integrations/HybridRetriever.java:101-124`), 이름과 경계를 `StrictLocalEvidenceRetriever`류로 분리하는 DECOUPLE이 안전하다.

### ContextOrchestrator vs DynamicContextCompressor

1. `DynamicContextCompressor`는 post-retrieval 압축(`RagCompressionAspect`)과 pre-prompt composition(`ChatWorkflow`)의 단일 엔진이다. 이중 압축 위험은 `_nova.compressed` guard(`RagCompressionAspect.java:89`, `:193`)와 ChatWorkflow lineage fallback(`ChatWorkflow.java:3543-3559`)으로 통제된다.
2. `ContextOrchestrator`는 merge/dedupe/cap/PromptBuilder 조립과 compressor 호출을 포함하지만(`ContextOrchestrator.java:101-276`), 외부 `orchestrate` 호출이 0건이라 그 compressor 호출 2회도 dormant다.
3. 현재 프롬프트 조립 소유권은 `ChatWorkflow`와 `ChatPromptContextStep` 쪽에 있다. 후자는 `PromptContextComposition` 메타데이터를 `PromptContext`로 전달한다(`ChatPromptContextStep.java:29-31`, `:91-92`). 따라서 `ContextOrchestrator`를 제3 owner로 되살리지 말고 retire 후보로 다루는 것이 맞다.

## 실행 권고(구현 아님)

1. `com.example.lms.guard.CitationGate` 호출부를 canonical gate 또는 명시적 ensemble policy로 이전한 후 legacy bean/type을 제거 검토한다.
2. strict-local retriever는 이름/bean 계약부터 분리해 canonical hybrid와의 혼동을 없앤다. 기능 자체는 counter-evidence의 정책 경계이므로 삭제 대상이 아니다.
3. dead gate 3종과 `ContextOrchestrator`는 삭제 전 reflection/SpEL/외부 스크립트 lookup preflight를 한 번 더 수행한다. 이번 감사는 Java source scope다.
4. canonical gate/retriever를 KEEP하되, `ChatApiController` 및 `UnifiedRagOrchestrator`의 사용 없는 주입과 canonical gate의 soft-pass 주석/동작 불일치는 후속 정제 과제로 분리한다.

## NOT_RUN / 제한

- Gradle compile/test: 브리프의 analysis/evidence mode에서 금지되어 NOT_RUN.
- server restart, `/chat` live 검증, 유료 API 호출: 금지되어 NOT_RUN.
- bytecode, reflection, SpEL, 외부 스크립트 기반 동적 lookup: 이번 범위 밖 NOT_RUN.
- `evaluateQualitative` production invocation scan: 0건이나 이는 정적 Java 소스 스캔 한정이다.

## 검증 증거

- route resolve: `python -B scripts/demo1_vibe_skill_router.py resolve "Group B-2 trace live callers duplicate gates retrievers audit"` -> exit 0, `intent:null`.
- semantic Java reference scan(커스텀 Python stdin, 대상 7類 + Context/Compressor, `main/java`+`src/test/java`) -> exit 0.
- targeted scan(커스텀 Python stdin): `contextOrchestrator.orchestrate=0`, `new ContextOrchestrator=0`, compressor invocation main=6/test=22 -> exit 0.
- 세부 machine-readable callers/counts/anchors: `var/adaptive-arch-20261206/workers/d06-duplicate-gates-retrievers-audit/summary.json`.
