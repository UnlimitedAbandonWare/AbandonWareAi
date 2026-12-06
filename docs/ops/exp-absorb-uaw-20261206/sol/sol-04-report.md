# SOL 6.2 Session 4 · `/chat` 아키텍처 검토와 `UAW.txt` 재구성안

**실호출 0, 비밀 열람 0, 이 세션의 제품 소스 diff 0, Gradle 0, 이 세션의 종료 시 lease 0.** 검토 기준은 `codex/owned-runtime-browser-restart`의 `d325a1e2d00e`와 당시 로컬 작업 트리다.

**우선순위는 ① 재사용이 거절된 이전 턴 근거 차단 → ② 검색 종료 원인과 취소 전파 → ③ `STUDY` 관계 근거의 프롬프트 전달 → ④ 경험 기반 전략의 조건부 실험이다.** 앞의 세 후보는 소스에서 분기 불일치를 확인했다. 네 번째는 기존 선택기의 적용 경계를 확인한 뒤 효과를 측정할 설계 후보다. 문서에서는 기계가 읽는 두 태그를 유지하고, rulecheck의 숫자 줄 참조를 옮긴 뒤 역사 구간을 압축하는 순서가 안전하다.

## 1. `/chat` 실행 체인과 우선순위 패치 후보

### 현재 호출 체인

| 경계 | 작업 트리에서 확인한 호출 |
|---|---|
| 브라우저 → 서버 | `GET /chat`은 `PageController`에서 `chat-ui`를 반환한다. 브라우저는 `/api/chat/stream`으로 요청한다. SSE와 동기 처리 모두 `ChatService.continueChat`을 거쳐 `ChatWorkflow`에 위임한다. [PageController.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/web/PageController.java:362) · [chat.js](/C:/AbandonWare/demo-1/demo-1/src/main/resources/static/js/chat.js:9349) · [SSE 진입](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:2941) · [동기 위임](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:6768) · [ChatService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatService.java:60) |
| 의도 → 검색·RAG | `ChatWorkflow`가 현재 요청의 정책, AUTO 경로, 기존 근거를 평가한다. `ChatInitialEvidencePipeline`은 웹 또는 RAG 전용 회수 결과를 재랭킹한다. Hybrid 경로는 `HybridRetriever.retrieveAll`을 호출한다. 조회 체인은 `RetrieverChainConfig`가 선택하며 소스 기본은 `fixed`다. Dynamic 체인과 KG 실행에는 각각 설정·요청 게이트가 있다. 융합의 패키지 기본값은 `rrf`다. [ChatWorkflow 의도 판정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:1692) · [회수 진입](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3088) · [ChatInitialEvidencePipeline.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:52) · [RetrieverChainConfig.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/config/RetrieverChainConfig.java:62) · [application.properties](/C:/AbandonWare/demo-1/demo-1/src/main/resources/application.properties:370) |
| 후보 → 프롬프트 | 조건부 웹 관계 확장, 압축, 인용 승격 순으로 진행한다. 웹의 지지·반박 탐색과 색인 KG 회수는 각각 실행 조건과 출처 계보를 가진다. 승격된 근거로 검증 입력과 관계 그래프를 구성하고, `PromptBuilder.build(ctx)`에서 모델 입력을 조립한다. [관계 확장](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3482) · [압축](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3535) · [RagEvidenceAttributionService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:332) · [관계·검증 입력](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3964) · [프롬프트 조립](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:4081) |
| 생성 → 검증 → 공개 | 모델 호출 뒤 `FactVerifierService.verifyDetailed`의 판정과 검증기 가용성 등을 `ChatWorkflow`의 공개 결정에 전달한다. 공개 인용은 최종 근거에 귀속하며 그래프 전달 건수는 해당 인용 마커와 계보가 정확히 결합된 건으로 계산한다. 컨트롤러는 답변별 스냅샷을 저장하고 최종 SSE를 구성한다. [모델 호출](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:4593) · [FactVerifierService.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/FactVerifierService.java:592) · [공개 결정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:5886) · [그래프 전달 계보](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:7214) · [트레이스 저장](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:4447) · [완료 SSE](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:4525) |

`AnswerExecutionTrace`의 **8,192B 상한은 Base64url 인코딩 전 JSON 바이트**에 적용된다. `FACTS`와 행별 allowlist를 통과한 값만 투영하고, 크기 초과 시 선택 필드와 행을 줄인다. 후보 수, 인용 가능 근거 수, 최종 공개 인용 수를 각각 관측한다. 아래 패치 후보의 첫 검증은 기존 필드와 테스트가 캡처한 입력으로 충분하다. [allowlist](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:169) · [크기 조정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:429) · [인코딩·복원](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/dto/AnswerExecutionTrace.java:1008)

### ① 재사용 판정을 초기 근거 입력에도 적용

- **현재 동작.** 컨트롤러는 재사용 적격성을 확인한 뒤 이전 턴 supplier를 넘긴다. `ChatWorkflow`는 현재 실행의 스냅샷을 별도로 읽고, `reusePriorWebEvidence=false`여도 그 문서 목록을 `ChatInitialEvidencePipeline`에 넘긴다. 파이프라인은 목록을 초기값으로 두고 웹 검색이 실행되면 새 결과 뒤에 다시 합친다. 같은 세션에서 이전 문서가 현재 속성이나 정정된 대상을 뒷받침하지 못해도 재랭킹 후보에 들어갈 수 있다. 최종 오인용 여부는 별도 검증이 필요하다. [컨트롤러 선택](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/api/ChatApiController.java:4082) · [재사용 판정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:1700) · [파이프라인 인계](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3093) · [이전 근거 합류](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:43)
- **최소 변경.** `ChatWorkflow`의 초기 파이프라인 인계에서 최종 재사용 판정을 적용한다. 판정에 실패하면 회수·재랭킹에 이전 근거를 전달하지 않는다. 암묵적 속성 후속에서 정정된 대상이 계속 누락되는 경우, 별도 RED로 확인한 뒤 `hasReusablePriorWebEvidence`의 속성 검사에 이미 해석한 현재 대상을 함께 적용한다. 소유자·세션·범위·TTL 및 검색 금지 조건을 그대로 사용한다. [속성 적격성](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:13317) · [스냅샷 범위 검사](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/chat/ChatRunRegistry.java:702)
- **집중 JUnit.** 동일 세션에서 A의 이전 문서가 남아 있고 사용자가 B로 대상을 정정한 뒤 속성을 묻는 사례를 추가한다. 재사용 거절 후 재랭킹 입력에 A의 문서가 0건이고, 적격한 동일 대상 후속에서는 기존 문서를 재사용하는지 검사한다. `OFF`와 다른 소유자를 음성 대조군으로 둔다.

```powershell
.\gradlew.bat :test --tests "com.example.lms.service.ChatInitialEvidencePipelineTest" --tests "com.example.lms.service.ChatWorkflowPriorWebEvidenceTest" --tests "com.example.lms.api.ChatApiControllerMultiTurnPrefetchTest"
```

### ② 선택적 웹 복구에서 종료 영수증과 취소 전파

- **현재 동작.** `searchWeb`은 Analyze 호출 뒤 `hasTerminalProviderReceipt()`를 확인하고 `CancellationException`을 전파한다. 반면 빈 Hybrid 결과를 다루는 `applyFallback`은 Analyze→표준 검색을 별도로 구현한다. Analyze가 빈 결과와 함께 401·403·429 영수증을 남기면 표준 검색으로 내려갈 수 있고, 넓은 `catch (Exception)`은 취소도 잡는다. 이 분기 때문에 동일한 원인에 다음 행동이 달라진다. [공통 호출](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWebRetrievalStep.java:413) · [별도 폴백](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWebRetrievalStep.java:442) · [종료 영수증 판독](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/WebSearchRetriever.java:1052)
- **최소 변경.** `applyFallback` 진입 전 기존 종료 영수증을 확인하고, 내부는 `searchWeb`으로 수렴시킨다. 정상 빈 결과나 종료 영수증이 없는 복구 가능한 오류에는 기존 예산 안에서 표준 조회 한 번을 허용한다. 종료 영수증에는 추가 호출 0회, 취소에는 예외 전파를 요구한다. 검증기 미응답과 출처의 실제 반증은 기존 `FactVerifierService` 및 공개 분기의 별도 판단으로 유지한다. [검증기 미응답 공개 분기](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:11547)
- **집중 JUnit.** 빈 Hybrid에 종료 영수증이 이미 있는 경우, Analyze가 첫 종료 영수증을 남기는 경우, Analyze·표준 조회 각각에서 취소되는 경우를 추가한다. 정상 빈 결과 대조군에서는 기존 예산 안에서 표준 조회 1회를 확인한다.

```powershell
.\gradlew.bat :test --tests "com.example.lms.service.ChatWebRetrievalStepTest" --tests "com.example.lms.service.FinalVerifierRuntimeContractTest"
```

### ③ 비고위험 `STUDY` 관계 근거를 관계 프롬프트에 연결

- **현재 동작.** 웹 관계 확장은 비고위험 `STUDY`를 허용하고, `ChatRelationEvidenceStep`은 호스트·방향·예산을 제한해 지지와 반박 후보를 수집한다. 이후 `buildRelationReasoning`은 `domain.isLowRisk()`만 적용한다. `QueryDomain.isLowRisk()`에 `STUDY`가 빠져 있으므로, 웹 관계 후보를 확보한 기술 질문에서도 관계 그래프 구성이 이 지점에서 종료된다. 웹 문서가 일반 근거로 남는 동작과 관계 맥락이 프롬프트에 들어가는 동작은 각각 검증해야 한다. [웹 관계 확장 게이트](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3482) · [ChatRelationEvidenceStep.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:70) · [관계 그래프 구성 게이트](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:13217) · [QueryDomain.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/rag/model/QueryDomain.java:25)
- **최소 변경.** `ChatWorkflow` 안에서 웹 확장과 관계 프롬프트 조립에 같은 위험 적격성 조건을 적용한다. 단계별 범위·정확 출력·원문 전달·실행 바인딩 조건은 각 지점에서 적용한다. 관계 그래프에는 승격된 마커와 그 마커에 대응하는 구절을 전달하고, 최종 공개는 기존 주장 검증과 정확 마커 결합을 통과시킨다. [구절-마커 매핑](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:677) · [관계 프롬프트 소비](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/prompt/StandardPromptBuilder.java:334) · [동일 URL 계보 회귀](/C:/AbandonWare/demo-1/demo-1/src/test/java/com/example/lms/service/AdaptiveArchitectureUpgradeRegressionTest.java:220)
- **집중 JUnit.** 비고위험 `STUDY`의 지지·반박 구절을 넣어 관계 프롬프트에서 두 구절의 정확한 마커를 확인한다. 고위험·범위 차단·정확 출력 대조군에서는 관계 프롬프트가 생성되지 않아야 한다. 같은 URL에 일반 구절과 반박 구절이 있어도 일반 마커만 공개한 결과의 그래프 전달 건수는 0이어야 한다.

```powershell
.\gradlew.bat :test --tests "com.example.lms.service.ChatPreparedRelationReplayTest" --tests "com.example.lms.service.AdaptiveArchitectureUpgradeRegressionTest" --tests "com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStepTest"
```

### ④ 기존 경험 통계를 허용된 실행 순서에 한해 검증

- **현재 동작.** `StrategySelectorService`는 복잡도와 DB의 성공률·보상으로 전략을 선택한다. `RetrievalOrderService.decideOrder(query, metadata)`는 알려진 동적 경로에서 고정된 순서를 즉시 반환한다. 경험 선택은 별도 `decideOrder(query)`의 적응 분기에 있고, 조회 체인 자체도 기본값이 `fixed`다. 기본 모드와 현재 분기만으로는 `/chat`의 동적 AUTO가 경험을 이용해 실행 순서를 바꾼다는 주장을 뒷받침할 수 없다. [경험 점수](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/strategy/StrategySelectorService.java:48) · [동적 경로별 실행 순서](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/strategy/RetrievalOrderService.java:60) · [경험 선택 분기](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/strategy/RetrievalOrderService.java:285) · [체인 선택 설정](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/config/RetrieverChainConfig.java:62)
- **최소 변경.** 동적 체인이 실제 수락 대상인 격리 설정에서, 저위험 `HYBRID_AGENTIC_RAG`의 동등하게 허용된 순서만 기존 선택기의 비교 대상으로 삼는다. 최초에는 후보 순서만 기록한다. 비교에서 실제 실행 순서나 조기 종료가 달라지고 인용 품질·호출 수·지연을 충족할 때 기존 순서 소유자에서 활성화를 검토한다. 명시 출처·최신성으로 웹 우선이 필요한 요청, 사용자 모드, 허용 레인, 마감, 공급자 종료를 먼저 적용한다. 표본 부족, 저장소 장애, 효과 미관측에는 현재 순서를 사용한다. 이 후보의 1차 범위는 기존 통계 읽기다. 답변 저장을 학습 보상으로 전환하려면 정확한 턴·선택·실행·수락의 연결을 별도 검증해야 한다. [동적 체인 소비자](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java:760) · [병렬 실행과 조기 종료](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java:839) · [기존 성과 기록 소비자](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/MemoryReinforcementService.java:628)
- **집중 JUnit.** 고정 통계와 고정 선택 입력으로 적격 경로의 후보 순서가 달라지는지 확인한다. `OFF`, 고위험, 명시 원문, 공급자 종료 및 통계 실패에서 레인·호출 수가 늘지 않아야 한다. 관측 단계에서는 실제 실행 결과가 기준선과 동일해야 한다.

```powershell
.\gradlew.bat :test --tests "com.example.lms.service.DynamicRagEndToEndMatrixTest" --tests "com.example.lms.service.rag.handler.DynamicRetrievalChainSelectiveKgTest" --tests "com.example.lms.cfvm.CfvmFailureRecoveryHandlerTest"
```

네 후보의 수정 대상은 서버의 확인된 소유 분기로 잡았다. 사용자 지정 보호 대상인 `QueryRiskClassifier.java`, `DeviceSurfaceGatewayService.java`, `chat-ui.html`, `chat-device-hub.js`, `chat-workspace.css`, `subagent_router.py`, `agent_scope_lease.py`, `agy_*.py`는 후보 범위에서 제외했다.

## 2. `UAW.txt` 재구성 청사진

### 기계가 읽는 계약

| 소비자 | 보존할 계약 |
|---|---|
| **Active vs Legacy** | `UAW.txt`에서 열 1의 `[uaw:drift-review]`로 시작하는 절 안에 있는 `UAW_DRIFT\|` 행을 읽는다. 다음 열 1의 `[uaw:`가 절을 닫는다. `split("\|", 5)`로 6필드를 얻는다. 대상은 저장소 내부의 허용 경로이며 해시는 **작업 트리 파일의 원시 바이트 SHA-256**이다. Java `Class#member`는 선언을 찾아 위치를 반환하고, 다른 앵커는 심볼·텍스트를 찾는다. 위치 없음은 `MISSING`, 위치와 해시 일치는 `MATCH`, 위치 존재·해시 차이는 `MODIFIED_SINCE_UAW`다. 테스트의 `line == 3`은 합성 fixture에서 계산된 위치다. 실제 문서의 시작 줄은 이동할 수 있다. [파서](/C:/AbandonWare/demo-1/demo-1/src/scripts/gptpro_pack_active_legacy.py:307) · [fixture](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_gptpro_pack_active_legacy.py:158) |
| **Evidence Digest** | 열 1의 `[uaw:changes-and-open]` 헤더 다음 줄부터 다음 `[uaw:` 헤더 또는 EOF까지 읽고, 정제 후 `issues.uawOpen`에 싣는다. 일반 Markdown 제목은 종료 표지가 아니다. 현 문서에서 이 절의 비공백 본문 7행 추출을 확인했다. 미해결 과제와 검증 기준을 이 절에 두고, 다음 태그로 범위를 명확히 닫는다. [추출기](/C:/AbandonWare/demo-1/demo-1/src/scripts/gptpro_pack_digest.py:378) · [digest fixture](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_gptpro_pack_digest.py:114) |
| **Pack 생성·검증** | FM5는 ZIP 멤버 `UAW.txt`와 `docs/PRIMARY_SURFACE.md`를 요구한다. 루트를 지정한 parity 검증에서 두 파일은 작업 트리 바이트와 대조된다. pack 통합 fixture는 `UAW.txt`에 제목 한 줄을 넣고 ZIP 멤버를 검사한다. 따라서 문서 계약을 유지한 후보 파일로 pack을 다시 생성한 뒤 parity를 확인한다. [FM5](/C:/AbandonWare/demo-1/demo-1/src/scripts/gptpro_pack_verify.py:18) · [바이트 비교](/C:/AbandonWare/demo-1/demo-1/src/scripts/gptpro_pack_verify.py:169) · [pack 통합 fixture](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_gptpro_pack.py:664) · [parity fixture](/C:/AbandonWare/demo-1/demo-1/src/scripts/test_gptpro_pack_verify.py:264) |
| **Doc tier** | 기본 스캔 목록에 루트 `UAW.txt`가 없다. `--paths UAW.txt`로 문서 본문을 검사할 수 있다. T0 레지스트리의 앵커는 정규식으로 확인한다. 별도의 규칙 개정 원장에는 줄 위치와 내용 해시 재탐색이 있으며, 확인한 원장에 `UAW.txt` 핀은 없다. 따라서 `doc_tier_check` 성공과 `UAW_DRIFT` 검사 성공은 별도 증거다. [기본 범위](/C:/AbandonWare/demo-1/demo-1/src/scripts/doc_tier_check.py:20) · [T0 앵커](/C:/AbandonWare/demo-1/demo-1/src/scripts/doc_tier_check.py:114) · [개정 위치 재탐색](/C:/AbandonWare/demo-1/demo-1/src/scripts/doc_tier_check.py:761) · [추가 경로 옵션](/C:/AbandonWare/demo-1/demo-1/src/scripts/doc_tier_check.py:910) |
| **Rulecheck의 실제 줄 번호** | 카탈로그의 `UAW.txt` 참조 **18개**가 `343, 344, 349, 350, 354, 355, 370, 371, 407, 410, 703, 707, 717, 720`을 가리킨다. 현재 이 14개 위치는 모두 빈 줄이다. 검사는 파일 존재와 줄 범위만 보므로 현재 UAW 항목은 통과한다. 문서를 720줄 미만으로 줄이기 전에 규칙마다 실제 근거가 있는 `파일:행`으로 이관해야 한다. `codex_offload_advisor.py`의 줄 범위와 포트 레지스트리의 줄 표기도 함께 갱신할 탐색 참조다. [카탈로그](/C:/AbandonWare/demo-1/demo-1/src/scripts/rulecheck/rules_catalog.yaml:8) · [줄 검사](/C:/AbandonWare/demo-1/demo-1/src/scripts/rulecheck/catalog.py:125) · [오프로드 안내](/C:/AbandonWare/demo-1/demo-1/src/scripts/codex_offload_advisor.py:86) · [포트 레지스트리](/C:/AbandonWare/demo-1/demo-1/src/scripts/port_reload/port_registry.json:43) |

행 형식은 아래와 같다.

```text
UAW_DRIFT|category|repo-relative-path|symbol-or-text-anchor|reviewed-sha256|verification-focus
```

현재 54행·52경로를 실제 파서로 읽었다. 결과는 **`MATCH` 17, `MODIFIED_SINCE_UAW` 36, `MISSING` 1**이다. 누락 행은 `scripts/devin_orch_router.py`의 `FALLBACK_FLASH_PRELAUNCH`다. 대체 앵커를 정할 때는 현재 입장·쿨다운 분기가 같은 책임을 맡는지 확인한다. 변경된 36행은 해당 파일의 앵커·호출자·검증 초점을 다시 확인한 뒤 해시를 갱신한다. 같은 파일에 서로 다른 계약을 추적하는 행이 있으므로 경로만 기준으로 중복 제거하면 안 된다. [누락 행](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:170) · [중복 경로의 별도 앵커 예시](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:180)

### 8대 질문을 중심으로 한 활성 본문

각 메커니즘은 **① 왜 존재하는가 ② 언제 실행하는가 ③ 무엇과 상호작용하는가 ④ 어느 단계에서 경험을 쓰는가 ⑤ 언제 실행하지 않는가 ⑥ 언제 확장·축소하는가 ⑦ 어떻게 복구하는가 ⑧ 구현과 검증 상태는 무엇인가**의 순서로 기술한다. 상태는 `소스 연결`, `패키지 기본값`, `조건부 실행`, `집중 검사`, `동일 빌드 실제 관측`을 각각 기록한다.

| 메커니즘과 영역 | ① 목적 · ② 실행 | ③ 상호작용 · ④ 경험 사용 | ⑤ 제외 · ⑥ 확장·축소 | ⑦ 복구 · ⑧ 상태 |
|---|---|---|---|---|
| **요청·소유권·예산 — Fixed Core** | 요청을 소유 실행과 마감에 귀속한다. 입장부터 완료·재연결까지 적용한다. | 컨트롤러, `ChatRunRegistry`, 공급자·첨부 정책이 사용한다. 경험의 제어 범위 밖에 둔다. | 취소·삭제·권한·비용 조건으로 실행을 제한하고 선택 작업부터 줄인다. | 유효한 동일 실행에 재연결한다. 진입과 소유자 검사는 소스에서 확인했다. |
| **동적 경로·경험 — Fluid Adaptive** | 요청에 필요한 회수 깊이를 정한다. 적격 AUTO 요청에서 5계층 경로를 평가한다. | 의도·변동성·기존 근거·정책으로 경로를 정한다. 경험 통계는 허용된 실행 순서를 비교하는 단계에서만 고려한다. | 명시 모드와 범위를 우선하고, 근거 부족·잔여 예산으로 보강 여부를 정한다. | 기존 경로로 복귀한다. 5계층 라우팅은 연결돼 있고 경험에 의한 공개 AUTO 개선은 실험 후보다. |
| **검색·융합·재랭킹 — Fluid Adaptive** | 관련 문서를 찾아 순위를 정한다. 웹 또는 RAG가 허용될 때 실행한다. | `ChatWebRetrievalStep`, Hybrid, RRF, reranker를 연결한다. 이전 근거는 적격할 때만 회수 입력으로 쓴다. | 승인 supplier, 검색 금지, 충분한 커버리지, 중복, 마감에 따라 작업을 줄인다. | 유효 후보를 보존한다. 종료·취소·빈 결과별 처리는 ②의 집중 검증 대상이다. |
| **다중 턴 정정·압축 — Fixed Core + Fluid Adaptive** | 현재 대상·제약·반례·출처 위치를 보존한다. 후속 해석과 프롬프트 조립에서 실행한다. | 동일 소유 세션의 이력과 현재 턴을 대조한다. 경험은 이전 근거 재사용과 압축 선택에서 쓰인다. | 새 주제·최신성 재확인은 기존 근거 사용을 제한한다. 압축 예산은 조정하되 현재 턴과 출처 위치를 보존한다. | 압축에서 출처를 잃으면 범위가 확인된 입력으로 복귀한다. 재사용 인계는 ①의 집중 검증 대상이다. |
| **GraphRAG·관계 구절 — Fluid Adaptive + Fixed Core 출처 경계** | 연결·반례를 보강한다. 색인 KG와 웹 지지·반박 탐색의 실행 조건을 각각 명시한다. | 검색→정제→압축→승격→관계 프롬프트→공개 마커를 잇는다. 이전 관계 자료의 재사용은 소유권과 버전 검사를 거친다. | 범위·호스트·동의·위험·예산에 따라 생략하거나 제한한다. 추가 탐색은 근거 공백이 있는 경우에만 허용한다. | 유효 구절은 유지하고 부족한 관계를 표시한다. `STUDY`의 관계 맥락 전달은 ③의 집중 검증 대상이다. |
| **검증·공개·트레이스 — Fixed Core + Fluid Adaptive 검증 강도** | 주장과 근거를 연결하고 실제 실행을 답변별로 기록한다. 생성 후 공개 전에 적용한다. | `FactVerifierService`, 공개 정책, 인용 마커, 소유자별 저장을 연결한다. 이전 자료도 현재 주장 기준으로 평가한다. | 의료 등 고위험·명시 검증·첨부 범위 조건을 우선한다. 검증 강도와 부분 공개는 현재 요청에 맞춘다. | 기술 장애·근거 부족·반증을 구별한다. 부분 답변과 불확실성 표시는 기존 공개 조건을 따른다. |
| **AutoLearn·전략 비교·Desktop — Experimental Sandbox와 관리 실행** | 후보 전략과 변경의 효과를 측정한다. 비교 기준·실행 권한·작업 ID가 있을 때 실행한다. | Python staged 후보, Java 제품 적용, 관리 큐의 반환·인수를 각각 연결한다. 경험은 같은 입력을 비교한 결과에서 얻는다. | 소유권·가용량·출시 증거에 따라 실제 착수량을 정한다. 제품 자동 적용은 별도 수락을 요구한다. | 기존 실행 ID와 복귀점을 사용한다. 날짜별 영수증은 해당 시점과 빌드에 귀속한다. |

### 절 통합과 이관 순서

1. **활성 본문을 한 곳에 둔다.** `[uaw:principles]`에 세 영역의 권한을, `[uaw:status]`에 증거 층위를 둔다. `[uaw:current-source-map]`은 진입점과 책임만 담는 목차로 줄인다. `[uaw:strategy-selection]`에서 요청 조건 → 기존 근거 → 부족한 근거 → 복구·종료의 판단 순서를 한 번 정의하고, `[uaw:current-architecture-20261129]`와 `[uaw:dynamic-rag-20261201]`에 흩어진 설명은 위 메커니즘별 본문으로 통합한다. `[uaw:embedding-dimensions]`에는 모델·차원·정규화·fingerprint 호환 계약을 독립적으로 둔다. [현재 소스 지도](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:44) · [중복 아키텍처 절](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:91) · [임베딩 계약](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:122)
2. **날짜별 기록은 원래 증거에 연결한다.** 11월 검증, 12월의 검색·스트리밍·테서랙트·WP1~WP6 기록은 빌드·시험 범위·영수증을 유지한 역사 기록으로 둔다. 기존 19개 태그는 이관기에 짧은 표지와 링크로 보존한다. 예를 들어 과거 `ContextOrchestrator` 활성 설명에는 당시 조건을 달고, 활성 지도에는 직접 확인한 `ChatWorkflow → DynamicContextCompressor`를 적는다. 기존 11월 29일 보관본의 SHA-256은 문서 표기와 일치했다. 현 문서의 12월 기록에는 별도 보존 대상이 있다. [아카이브 인덱스](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:201) · [12월 스트리밍 기록](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:819) · [12월 6일 검증 기록](/C:/AbandonWare/demo-1/demo-1/src/UAW.txt:867)
3. **줄 번호 참조를 먼저 옮긴다.** 카탈로그 18개 항목마다 근거가 실제로 쓰인 활성 문서나 코드의 `파일:행`을 매핑한다. 오프로드 안내와 포트 레지스트리의 표시용 참조도 대조한다. 이관 근거를 확인한 뒤 현재 884행 문서의 역사 패딩을 제거한다. `[uaw:changes-and-open]`과 `[uaw:drift-review]`는 열 1에 각각 한 번 두고 다음 `[uaw:` 헤더로 범위를 닫는다.
4. **문서 변경의 수락 조건을 적용한다.** 네 pack 테스트가 추출 범위·drift 상태·FM5·바이트 parity를 검증하고, `doc_tier_check.py --paths UAW.txt`가 문서 계층을 검증한다. 별도로 rulecheck의 모든 UAW 행이 실제 근거 문장을 가리키는지 대조한다. 새 drift 결과는 이전 54행의 유지·대체 대응표와 비교한다. 기준선 결함은 문서 이동으로 새로 생긴 결함과 구분해 기록한다.

## 이번 검토의 검사 결과

- `doc_tier_check.py` 기본 실행과 `--paths UAW.txt` 실행은 각각 exit 0, `ERROR=0 WARN=0`이었다. 실제 `_drift` 파싱, `_uaw` 추출, 보관본 SHA-256 대조, UAW 카탈로그 18개 항목의 개별 필드 검사를 실행했다.
- 실제 전체 rulecheck 카탈로그 검사 1건은 **FAIL**이었다. UAW 외부 참조 5건이 원인이다. 공통 브리프의 `67 > 66` 한 건, `.agents/prompts/negative.md` 누락을 가리키는 세 건, `.agents/skills-intent-index.yaml`의 줄 번호 누락 한 건을 확인했다. 문서 이관 검증에서는 이 기준선을 함께 기록할 수 있다. [전체 카탈로그 테스트](/C:/AbandonWare/demo-1/demo-1/src/scripts/rulecheck/tests/test_catalog.py:39)
- 집중 JUnit, 임시 파일을 만드는 pack 테스트 모음, 브라우저·공급자·배포 검증은 **NOT_RUN**이다. 이번 요청의 수락 범위는 읽기 전용 설계와 실행 가능한 검사 명령이다. `LOOP_CHECKS`는 호출 체인 1개, 후보의 소스 근거 4개, pack 계약 1개, drift·digest·보관본 1개, doc tier 1개, UAW 카탈로그 항목 1개, 전체 카탈로그 기준선 1개를 집계한다.

LOOP_CHECKS: 9/10
