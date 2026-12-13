# AbandonWareAi 인용 무결성 및 기술 면접 검수

2026-12-08 KST · 개발 브랜치 `codex/owned-runtime-browser-restart` · 내부 평가 **71 → 74/100**. 채택한 로컬 변경은 9개 파일이다. 서버의 그래프 전달 수와 브라우저의 인용 표시를 수정했다. 개발 후보의 선택 테스트와 패치 재생을 수락했다. 공개 main 독립 빌드와 실모델 답변의 정확한 두 홉 인용은 별도 수락 항목으로 남는다. [파일별 지문](source-receipts.json) · [검사 기록](verification.json) · [역할별 실행 기록](agents.json)

## 기준과 평가

지정 커밋 `516adecb5c1880ffadab299c5059823e3bc27992`와 현지 HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`는 이력이 갈라져 있고 트리 `63cb02236c7e2b50ecfdf638c8bb09a79a71e9ee`는 같다. 실제 수정 전에는 unstaged 경로 2,274개를 관측했다. 시작·종료 점검에서 스테이징된 경로는 0개였다. 작업 전 원본은 각 파일의 실제 바이트로 따로 보관했다. 보호된 기존 index.lock과 타 작업자 패치가 있었다. 제품·테스트·문서 파일별 쓰기 소유권을 확보한 후 변경했다.

공개 main 확인점 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`와 개발 HEAD의 트리 차이는 README, portfolio 문서 2개와 GitHub 워크플로 1개였다. 공개 첫 화면은 한국어 프로젝트 소개·포트폴리오·아키텍처 그림을 제공한다. 개발 커밋의 소개에는 예전 Zero Break 설명이 남아 있었다. 이 작업을 시작할 때의 작업트리에는 이미 개선된 영문 README가 있었다. 로컬 패치는 그 원문에 편집분을 더하고, 공개 패치는 공개 한국어 README에 인용 확인 절만 더한다. [공개 확인점](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/1dc7f554accc275affe8a57f676e832f5fb0a7eb)

평가 기준은 수정 전에 동결했다. 같은 영역에서 사전에 식별한 감점 사유가 해결되고 변경한 표면의 새 근거가 있을 때 1점을 돌려준다. 그래프 실행 횟수나 다른 계층의 통과 건수로 미검증 영역을 보상하지 않는다. SOL-04가 다른 노드의 점수를 받기 전에 기준선을 정했고 최종 파일·JAR·검사 영수증으로 재판정했다. [수정 전 평가 원본](../../../var/astra-interview-citations-20261208/rubric-before.json)

| 평가 영역 | 배점 | 전 | 후 | 감점 사유, 결정 및 잔여 근거 |
|---|---:|---:|---:|---|
| 아키텍처와 책임 분리 | 15 | 12 | 12 | 검색과 프롬프트의 단계는 추적 가능하다. ChatWorkflow와 별도 ContextOrchestrator의 압축 활성·복귀 책임이 일부 겹치며, 후자의 운영 호출은 확인되지 않았다. 호출부별 경계가 다른 상태에서 통합하지 않았다. |
| 핵심 기능 정확성 | 15 | 11 | 12 | 같은 마커의 교체된 출처가 그래프 전달로 집계되고 다른 문서 링크도 인용으로 표시되던 반례를 수정했다. 실제 두 홉 최종 문장의 인용 귀속은 남는다. |
| RAG·GraphRAG 연결 | 15 | 12 | 12 | 실제 두 홉·압축·모델 초안까지 이어진 요청을 확인했다. 최종 검증 이후 중간 엔터티와 주장 인접 인용이 소실됐다. |
| 코드 품질·유지보수 | 15 | 8 | 8 | 공개 집계와 인용 식별 로직을 기존 소유자에 국한했다. 큰 ChatApiController와 ChatWorkflow의 변경 영향, 여러 표시 경로 간 계약 유지 부담이 남는다. |
| 오류 처리·보안·격리 | 10 | 8 | 8 | 모호한 마커가 정상 형제 근거까지 지우지 않음을 확인했다. 기존 소유 범위·공급자 오류 처리를 유지했다. 최종 후보의 운영 다중 사용자·원격 저장소 종합 검사는 미실행이다. |
| 테스트·재현성 | 10 | 7 | 8 | 동일 반례의 수정 전후, 독립 JAR 검사, 공개 원본·적용본·선행 어댑터의 세 조건을 재현했다. 전체 Gradle 스위트와 공개 main 단독 빌드에는 통과 근거가 없다. |
| 성능·자원·요청 수명 | 10 | 6 | 6 | 스트리밍 중 기존 DOM 노드 재사용과 종료 시 자원 회수를 확인했다. 부하, p95, 동시 취소·실공급자 성능의 전후 차이는 측정하지 않았다. |
| README·검증 접근성 | 10 | 7 | 8 | 실제 Weighted RRF 호출부를 바로잡고 테스트와 시연 링크를 연결했다. 공개 버전에서 신규 사용자가 그대로 빌드하는 데 선행 수정이 필요하다. |
| 합계 | 100 | **71** | **74** | 점수와 별도로 실모델 최종 인용 및 공개 빌드 차단을 유지한다. |

## 요청에서 화면까지

활성 Gradle 소스는 `main/java`, `main/resources`, `src/test/java`다. Java 17, Spring Boot 3.3.4, LangChain4j Core/OpenAI 1.0.1을 확인했다. MiniLM 모듈에는 별도 beta6 버전이 있다. 기존 의존성·프로퍼티·라우팅을 유지했다. 제품 표면은 `/chat`이다. UAW와 지도는 실제 소스와 호출부를 찾는 데 사용했다. [빌드 설정](../../../build.gradle.kts) · [개발 README](../../../README.md) · [기능·호출·검사표](../../architecture/feature-status.md)

1. 채팅 API와 ChatService가 요청을 ChatWorkflow로 전달한다. 정책·예산이 Self-Ask 및 검색 확장을 결정한다. 하이브리드 경로에서는 가중 모드와 fuser 가용 조건이 맞을 때 WeightedReciprocalRankFuser를 호출한다. UnifiedRagOrchestrator에는 후보 창과 자체 fuseRrf 호출이 있다. [ChatService](../../../main/java/com/example/lms/service/ChatService.java) · [하이브리드 호출](../../../main/java/com/example/lms/service/rag/HybridRetriever.java) · [통합 오케스트레이터](../../../main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java)
2. 그래프 핸들러가 허용된 시드·소유 범위·원본 리비전을 확인한다. 조건부 축소와 압축은 예산에 맞춰 모델 입력을 줄인다. 실제 경로는 ChatWorkflow의 프롬프트 조합과 근거 복구에서 확인한다. 별도 ContextOrchestrator의 AnchorNarrower가 정의돼 있다는 사실만으로 그 요청에서 실행됐다고 보지 않는다. [그래프 핸들러](../../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java) · [워크플로](../../../main/java/com/example/lms/service/ChatWorkflow.java) · [별도 컨텍스트 경로](../../../main/java/com/example/lms/service/rag/ContextOrchestrator.java)
3. 프롬프트 빌더가 허용한 근거에 표식을 부여한다. 제공자 응답은 검증·교정을 거친다. 컨트롤러는 최종 전달 건수를 만들고 브라우저는 같은 답변의 근거 행과 본문 표식으로 인용 상태를 그린다. 그래프 조회, 모델에 전달, 생성, 검증 후 승인, 본문에서 인용은 각각 판정한다. [프롬프트](../../../main/java/com/example/lms/prompt/StandardPromptBuilder.java) · [검증기](../../../main/java/com/example/lms/service/FactVerifierService.java) · [서버 전달 집계](../../../main/java/com/example/lms/api/ChatApiController.java) · [화면](../../../main/resources/static/js/chat-evidence-graph.js)

## 채택한 파일과 반례

| 변경 파일 | 수정 이유와 영향 범위 |
|---|---|
| [ChatApiController.java](../../../main/java/com/example/lms/api/ChatApiController.java) | 7272·7452행. 승격 표식별 출처와 최종 출처를 대조한다. 교체 또는 충돌한 행만 그래프 전달 수에서 제외한다. 기존 타입형·직렬화 형식과 출처를 제공하지 않던 입력의 경로를 유지했다. |
| [ChatApiControllerEvidenceIntegrityTest.java](../../../src/test/java/com/example/lms/api/ChatApiControllerEvidenceIntegrityTest.java) | 28행. 정상 두 행은 2, 한 행 교체는 1과 LINEAGE_MISMATCH, 동일 표식에 충돌한 출처는 0을 요구한다. |
| [chat-evidence-graph.js](../../../main/resources/static/js/chat-evidence-graph.js) | 29·175행. 일반 문서 안 섹션은 같은 문서로 인식한다. 별도 문서를 고르는 해시 라우트 및 평문 폴백의 링크 문법·코드·이스케이프·출처 부록은 인용으로 집계하지 않는다. |
| [chat.js](../../../main/resources/static/js/chat.js) | 4992행 인근. 현재 답변에 고유한 표식과 문서가 모두 맞을 때 배지에 반영한다. Markdown 렌더러를 쓸 수 없는 경우도 그래프와 같은 판단을 내린다. |
| [chat-evidence-graph-ux.test.cjs](../../../src/test/js/chat-evidence-graph-ux.test.cjs) | 일반 섹션, 해시 라우트, 평문 및 관련 양성 대조군을 검사한다. |
| [chat-evidence-status-regression.test.cjs](../../../src/test/js/chat-evidence-status-regression.test.cjs) | 중복 표식·다른 문서의 링크·본문과 출처 부록을 구별하는 배지 회귀를 검사한다. |
| [chat-answer-renderer-stream-perf.test.cjs](../../../src/test/js/chat-answer-renderer-stream-perf.test.cjs) | DOM 테스트 대역에 표준 isEqualNode 비교를 구현했다. 두 번째 스트림에서 제목 노드의 동일 인스턴스가 유지되는 단언을 추가했다. |
| [README.md](../../../README.md) | 프로젝트 소개·그림·포트폴리오와 실제 제품의 가중 RRF 구현 및 인용 검사를 연결했다. |
| [feature-status.md](../../architecture/feature-status.md) | 검색부터 화면까지 소유자·조건·검사, 이전 후보의 Gradle 실패, 실제 모델 근거의 한계를 명시했다. |

서버 RED는 같은 표식의 출처가 교체됐는데도 전달 1건을 반환했다. 같은 검사 코드를 수정 후 재실행해 기대값 0을 확인했다. 프런트 최초 RED는 14개 중 2개가 실패했다. 추가 검수에서 평문·들여쓰기·DOMPurify 부재 반례를 확인하고 최종 브라우저에서 양성·음성 대조를 함께 검증했다. [서버 RED](../../../var/astra-interview-citations-20261208/trace-original-red.xml) · [같은 검사 GREEN](../../../var/astra-interview-citations-20261208/trace-final-green.xml) · [프런트 RED](../../../var/astra-interview-citations-20261208/red.tap)

## 반대 의견과 결정

| 독립 역할 | 검토와 Astra 판정 |
|---|---|
| SOL-01 설계 | 정상 섹션 링크·형제 근거·기존 이력 복원을 보존하고, 집계는 출처 지문과 대조하자는 안을 채택했다. |
| SOL-02 구조 비판 | 브라우저 평문 경로에서 배지와 그래프가 서로 다르게 판단하는 반례를 채택했다. 해시 라우트를 허용하자는 대안은 서버의 공개 근거 URL 검증과 대조해 기각했다. |
| SOL-03 반례 | D JAR의 검증 문맥을 격리해 5개 입력을 대조했다. 시작·종착점만으로는 두 홉을 검증할 수 없다. 정확한 두 리비전을 각각 승격했을 때만 두 방향의 원문이 모두 들어왔다. 엔터티 이름이 있다는 사실은 두 홉의 증명이 아니다. |
| SOL-04 면접관 | 블라인드 기준 71점. 최종 후보에서 9개 postimage, JAR 안 클래스·자산, XML과 Chrome 결과 및 공개 빌드 3조건을 직접 대조하고 74점을 유지했다. |
| SOL-05 중립 | 서버 집계·UI 인용의 범위 수락. 기존 실모델 근거로 현재 브라우저 검사를 대체하지 않았다. Devin의 압축 중복과 한국어 README 보존 의견을 소스에서 교차 확인했다. |

가중 RRF, 앵커 축소, 동적 압축, 관계 그래프 시각화, 추적 펼치기와 모델 검증을 유지했다. 그래프 경로를 검증기에서 강제하거나 교정 후 떨어진 마커를 붙이는 안은 원본 근거 없이 주장을 승인할 수 있어 채택하지 않았다. 별도 영문 README를 새로 만드는 대안보다, 현재 유지되는 각 기준 README에서 실행 가능한 검사로 연결하는 좁은 편집을 선택했다. 세 방향의 읽기 전용 소스 사전 검사와 저장소의 기존 단일 Devin 디스패처를 사용했다. 설치된 demo1-devin-source-orchestrator, demo1-vibe-selfask-judge-auto 및 소스 사전 검사 경로를 재사용했다. demo1-triad-deliberation은 개인 규칙에서 발견했고, demo1-codex-selfask-triad 및 demo1-parallel-devin-no-collision은 확인한 스킬 경로에 설치돼 있지 않았다.

## 실제 모델에서 확인된 경계

이전 D 후보 `d930998002a7`의 요청 #118에서는 실제 Neo4j가 두 방향 관계와 두 원본 리비전을 돌려줬고, 압축 뒤 14개 근거 중 5개에 같은 경로가 남았다. 실제 OAuth 모델 입력과 모델 초안에 두 홉·종착점의 자재·주장에 인접한 [V3]가 있었다. 검증 입력까지 그 의미가 유지됐다. **검증 출력에서 중간 엔터티와 해당 주장에 붙은 [V3]가 사라졌다.** 최종 SSE와 이력의 본문은 서로 같았고 구조화된 물리 간선 증인도 같았다. 그러나 그 증인은 최종 주장의 인접 인용을 증명하지 못했다. 엄격한 기존 조건은 4/7이다. 원본 초안의 전체 지문 인수도 통과하지 않았다. #113의 그래프 없는 일반 문서 대조는 별도 성공 사례다. [실제 요청 결합 영수증](../../../var/astra-final-20261208/runtime/graph-candidate-joined-118.json) · [검증 전후](../../../var/astra-final-20261208/runtime/graph-candidate-verifier-118.json) · [실행자 보고서](../../../var/astra-final-20261208/runtime/REPORT.ko.md)

D에 대한 독립 합성 실험에서 경로 설명 문자열은 검증용 원문에서 제외되고, 중간 엔터티가 있어도 잘못된 리비전의 두 번째 방향 문장은 들어가지 않았다. #118의 교정 사유를 이 실험으로 단정할 수 없다. 최종 수락에는 동일 요청의 승격된 두 원문과 방향, 모델 초안, 검증 입력·출력, 같은 물리 간선의 주장 인접 인용, 소유자 이력을 함께 대조해야 한다. 이 작업에서 먼저 빌드한 후보 JAR는 `6782104ad94f`이다. D 요청을 이 JAR의 실모델 실행으로 합산하지 않았다. [합성 5조건](../../../var/astra-interview-citations-20261208/verifier-offline/receipt.json)

## 재현과 공개 인계

개발 후보는 Windows의 격리 Gradle 산출물에서 빌드했다. 실행 결과는 Java 선택 8개 스위트 66/66, 지정 Node 5개 파일 39/39, JAR가 실제로 제공한 Chrome 화면 12개 조건 × 최초 표시·복원 24/24다. Chrome의 답변·이력 입력은 합성이고 모델 호출은 0건이다. 공유 18180의 두 JS 자산은 후보와 지문이 달랐다. 검증용 프로세스는 종료됐고 포트 임대는 회수됐다. [후보 JAR](../../../var/astra-interview-citations-20261208/candidate.json) · [Chrome 케이스별 결과](../../../var/astra-interview-citations-20261208/browser.json) · [종료 영수증](../../../var/astra-interview-citations-20261208/candidate-runtime/runtime.json)

```powershell
node --test src/test/js/chat-answer-renderer-stream-perf.test.cjs src/test/js/chat-evidence-graph-ux.test.cjs src/test/js/chat-evidence-status-regression.test.cjs src/test/js/chat-citation-session-restore.test.cjs src/test/js/chat-trace-ui-citation-semantics.test.cjs
.\gradlew.bat --offline --max-workers=2 :test --tests '*.ChatApiControllerEvidenceIntegrityTest' --tests '*.CodexExecutionEngineIntegrationTest' --tests '*.ChatWorkflowCitationLaneReleaseTest' --tests '*.StandardPromptBuilderEvidenceTest' --tests '*.AuthorizedGraphChunkProvenanceTest' --tests '*.RagEvidenceAttributionLineageTest' --tests '*.RrfScoreBreakdownTest' --tests '*.ChatRagOnlyRetrievalStepTest' :checkLangchain4jVersionPurity :bootJar
```

- **현재 개발 작업트리**에는 이미 수정이 적용돼 있다. [working-tree.patch](working-tree.patch)는 이 작업 직전의 아홉 원본에서 다시 적용할 때 사용한다. 32,785바이트, SHA-256 앞 12자리 `7abf8419090e`.
- **지정 공개 main**용 [public-main.patch](public-main.patch)는 한국어 README·portfolio·도식을 보존하는 26,430바이트 패치다. SHA-256 앞 12자리 `a8798902e38d`. 두 패치는 같은 작업의 다른 기준본으로, 하나를 선택한다. 소유 파일 9개를 각 기준에서 적용·역적용해 원 바이트 복원을 확인했다. 공개 버전 JS 검사도 18/18이다.
- **공개 Java 빌드**는 세 조건을 같은 격리 환경에서 검사했다. 공개 원본과 공개 패치 단독 모두 ChatGptOAuthRegistration.java 352행에서 같은 생성자 타입 오류로 멈췄다. 개발 트리에 먼저 존재한 OpenAiResponsesChatModel.java 지문 `b85479623184` 하나를 격리 사본에 더하면 Java 테스트 23/23과 라이브러리 버전 검사가 통과했다. 이 어댑터는 다른 소유자의 변경으로 패치에 포함하지 않았다. 23건은 선별된 테스트이며 완전한 신규 설치·기동 검사는 남아 있다. [호출부](../../../main/java/com/example/lms/llm/ChatGptOAuthRegistration.java) · [선행 어댑터](../../../main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java) · [세 조건](verification.json)
- **사용자 공개 전 점검**은 대상 브랜치와 파일 지문을 확인하고 해당 패치 하나에 `git -c core.autocrlf=false apply --check <패치경로>`를 실행하는 것부터 시작한다. 공개 main에는 어댑터 소유자가 승인한 선행 변경을 별도로 통합하고 깨끗한 전체 후보로 다시 빌드해야 한다. 실제 모델의 두 홉 최종 인용은 한 요청의 검증·복원까지 증명된 후 README·시연에 반영한다. 브랜치 전체 diff, 로컬 var, 다른 작업자 패치 및 실행용 데이터는 공개 묶음에 더하지 않는다.

이 체크아웃에서 공개 기준을 재현하는 명령은 `python -B var/astra-interview-citations-20261208/public_build.py --baseline`(원본), 인자 없는 같은 명령(공개 패치 단독), `--existing-adapter`(선행 어댑터 포함)이다. 세 모드 모두 임시 디렉터리와 원본 Gradle 설정을 사용한다. 봉인된 통합 JAR의 748개 검사는 `python -B var/astra-interview-citations-20261208/exact_combined.py`로 재현한다. 이 재현에는 로컬에 보존한 JAR와 E 캠페인의 컴파일된 테스트 클래스·Gradle 캐시가 필요하다. 원격 저장소에서 바로 실행할 수 있는 검사는 README와 위의 Node·Gradle 명령에 있다.

## 검증기 후보 E와 작업트리 통합 검사

다른 소유자가 검증 문맥 구성에 추가한 E 변경은 이 패치의 9개 파일과 겹치지 않았다. E 소스 빌드에서는 45개 클래스의 748개 테스트가 통과했지만, 같은 테스트를 봉인 E JAR `c6934759a291`의 클래스에 직접 연결하면 747/748이었다. 실패한 검사는 이번 작업의 그래프 전달 건수 회귀 하나로, 기대 1에 실제 2였다. E #120은 공급자 단계 전에 종료됐다. E #121은 실제 공급자 전송 1건에 HTTP 200을 기록했지만 브라우저 재열기가 30초에 만료됐고, 최종 답변·검증 문맥·이력의 결합을 확보하지 못했다. 해당 실험의 강화된 조건은 0/8이다. D #118의 4/7과 분모가 다르다. [E 테스트](../../../var/astra-final-20261208/verifier-e/astra1208e2/test-receipt.json) · [E #121](../../../var/astra-final-20261208/runtime/graph-candidate-joined-121.json)

E의 소스가 개발 작업트리에 반영된 뒤 **통합 JAR `b2d92947a88f`**를 별도 경로에 다시 빌드했다. JAR 내부 ChatWorkflow는 봉인된 E와 바이트가 같고, ChatApiController와 두 JS 자산은 이 작업에서 검증한 첫 후보와 같다. 통합본에서 선택 Java 66/66, 실제 Chrome 최초 표시·복원 24/24, 추가 Self-Ask·동적 경로 선택 3개 스위트 21/21을 확인했다. 앞선 66개 및 Chrome 24개는 같은 검사의 재실행이므로 사례 수에 중복 합산하지 않았다. 통합 JAR의 실모델 송신은 0건이다. [통합 지문과 검사별 결과](verification.json) · [Chrome 재실행](../../../var/astra-interview-citations-20261208/combined-browser.json)

```powershell
.\gradlew.bat --offline --max-workers=1 :test --tests '*.ConditionalGuardAndSelfAskTest' --tests '*.SelfAskEvidenceConflictTest' --tests '*.ChatWorkflowDynamicRagRoutingTest'
```

봉인 JAR에 직접 연결하는 동일한 45개 클래스와 테스트 바이트로 통합본을 다시 실행했다. **748/748 통과**했고 오류·실패·건너뜀은 0건이다. 워크플로는 통합 JAR에서 로드됐다. 공개 main과 D 또는 E 단독에 이 결과를 귀속할 수 없다. [E 봉인 JAR의 실패](../../../var/astra-final-20261208/verifier-e/release/exact-all-45-receipt.json) · [통합 JAR의 재실행](../../../var/astra-interview-citations-20261208/combined-exact/exact-all-45-receipt.json)

통합 JAR에서는 원본에 대한 다섯 대조와 봉인된 경로 메모에 대한 세 대조를 별도로 실행해 8/8을 확인했다. 승인되지 않은 경로와 오래된 리비전은 제외됐다. 유효한 보조 메모는 엔터티 이름을 제공할 수 있지만 두 방향을 뒷받침하는 원문은 각각 승격된 경우에만 검증 문맥에 들어왔다. 이 검사는 실제 모델이 최종 주장을 근거와 결부했는지 판정하지 않는다. [통합 후보 오프라인 대조](../../../var/astra-interview-citations-20261208/verifier-combined/receipt.json)

E #122에서는 실제 모델 호출과 브라우저 재열기를 마쳤다. 최종 SSE 본문과 소유자 이력은 같았고 상태는 APPROVE였다. 그러나 그래프 조회 때부터 기대 경로는 0개였고, 압축은 16개에서 5개로 줄었으며 실제 초안 입력에는 두 방향 간선이 함께 없었다. 최종·복원 본문에서 목표 자재가 빠졌고 일치하는 물리 간선 증인은 각각 0개였다. 강화된 조건은 **1/8**이다. #118에서는 검증 후 주장이 사라졌고 #122에서는 그보다 앞선 검색에서 목표 경로가 없었다. 두 요청을 합쳐 하나의 성공으로 볼 수 없다. [E #122 요청·검증·이력](../../../var/astra-final-20261208/runtime/graph-candidate-joined-122.json)

E #122에서 요청 전에 저장소를 직접 조회하면 후보 경로 1개가 있었다. 같은 실제 요청에서는 시드 5개 중 시작 문서와 리비전이 같은 시드가 0개였고, 조회 결과 두 묶음에 각각 12개가 있었지만 기대 경로는 0개였다. 재랭킹 입력·출력에도 목표 경로가 없었으므로 이 요청에서 손실을 압축 탓으로 돌릴 수 없다. 입력이 다른 D #208에서는 같은 리비전의 시드가 한 개 있어도 기대 경로가 없었다. 재개 시 제품 요청에서 두 홉 각각의 방향·원본·리비전·청크를 저장소의 기준값과 대조한 뒤, 같은 요청을 최종 문장까지 추적한다. [D/E 캠페인의 범위와 남은 검증](../astra-final-20261208/REPORT.ko.md)

후속 E 로컬 #209는 같은 리비전의 시드 1개를 찾았지만 압축 결과의 기대 경로는 0개였다. 해당 요청의 실제 공급자 송신은 0건이었다. 따라서 시작 시드 하나만 우선하도록 제품을 바꾸거나 실모델 요청을 반복할 근거도 부족하다. [E 로컬 압축 대조 #209](../../../var/astra-final-20261208/normal-e/graph-diagnostic-joined-209.json)

## 시연 자료

공개 SVG는 검색·근거·응답 구조를 설명하므로 유지한다. 두 Git 기준에 추적된 GIF는 없었다. 이후 로컬 포트폴리오 폴더에서 애니메이션 5개를 찾아 압축 사본의 5개와 바이트 지문이 모두 일치함을 확인했다. 다음 판단은 실제 프레임 구도와 움직임을 확인한 결과다. 프로젝트 연결 이력서 PDF 세 사본은 내용 지문이 같았고, 프로젝트 관련 두 페이지에는 정적 이미지 한 개와 서비스·GitHub 링크가 있었다. 이 GIF가 들어간 별도 기술경력 개발서나 PDF에서 해당 GIF를 직접 지목한 연결은 확인하지 못했다. 원본은 편집하지 않았다. [기존 구조도](../../../main/resources/static/assets/chat/rag-orchestration.svg)

| GIF SHA-256 앞 12자리 | 프레임 · 길이 | 관찰과 후속 결정 |
|---|---|---|
| `07e2db7b52e4` | 97 · 7.76초 | 검색 아이콘과 강조 경로가 바뀌는 도식. **유지**해 검색·RAG 소개에 쓰고 실제 제품 실행은 별도 화면으로 보여준다. |
| `09b6020d523a` | 100 · 8초 | 다수 차트와 지표를 훑는 화면. **보완**해 무엇을 측정했는지 설명하고, 제품 성능을 설명할 때는 해당 측정의 실행 기록을 함께 둔다. |
| `7fb7649cacee` | 100 · 8초 | 중앙 노드를 둘러싼 시각 효과와 RAG 표시. **개념 설명용 유지**, 뒤에 같은 요청의 모델 입력·출처를 여는 실제 장면을 연결한다. |
| `2b1a67c6f40f` | 192 · 8초 | 400×225에서 노드와 연결이 강조된다. **실행 시연 교체 후보**. 실제 답변 표식을 선택해 대응하는 근거 행이 열리는 화면으로 재촬영한다. |
| `a06d005d08b2` | 100 · 8초 | 차트·비율 숫자·화면 전환이 중심이다. **성과 시연 교체 후보**. 숫자의 측정 조건과 원본 실행을 확인할 때까지 품질 향상의 증거로 사용하지 않는다. |

재촬영 순서는 같은 문서 섹션의 인용 선택, 다른 문서 링크와 중복 표식의 미인용 상태, 같은 답변 재열기다. 실제 GraphRAG 성과를 담는 장면은 최종 두 홉 주장에 인접한 인용을 눌렀을 때 원본 리비전과 물리 간선이 맞는 요청을 확보한 후 촬영한다.

## 최종 인계 상태

| 항목 | 판정 | 근거 또는 재개 조건 |
|---|---|---|
| 1 기준·소유권·원본 | 검증 완료 | 두 커밋 트리, 작업트리 지문, 원본 백업 및 세 개 쓰기 임대 종료를 확인했다. |
| 2 SOL 5개 역할 | 검증 완료 | 지정 모델을 확인하고 5개의 서로 다른 판정을 회수했다. |
| 3 Devin 20개 논리 역할 | 검증 완료 | 이전 실제 실행 25개를 필요한 역할에 연결했다. 이번 보강 D05·D06·D16·D20은 모두 네이티브 SWE-2.1 Max로 종료·수락됐고 SOL-05가 범위별로 재판정했다. D06은 CPU 입장 대기 뒤 같은 ID로 실행됐다. |
| 4 전후 평가·기술 판단 | 검증 완료 | 블라인드 채점 기준 고정, 근거 있는 3점 회복, 미검증 점수 0점 가산. |
| 5 서버 출처·전달 수 | 검증 완료 | 동일 실패 검사와 정상 형제·충돌 대조, 봉인 JAR 전수 대조. |
| 6 화면 및 이력의 인용 | 검증 완료 | 합성 입력 12조건 × 최초·복원, 실제 Chrome에서 두 표시 방식 일치. |
| 7 개발 후보 실행 재현 | 검증 완료 | 통합 JAR의 선택 45개 클래스 748/748, 별도 조건 검사와 자원 회수. |
| 8 README·기술 문서 | 검증 완료 | 상대 경로와 고정 커밋 링크, 별도 융합 구현과 활성 조건 확인. |
| 9 사용자용 패치 | 검증 완료 | 두 기준의 9개 파일에 적용 및 역적용, 바이트 대조. |
| 10 독립 회귀 검수 | 검증 완료 | SOL-04·05의 실제 산출물 확인, D20의 제한된 정적 검수, Astra의 패키지 재현. |
| 11 공개 준비 인계 | 검증 완료 | 대상별 패치, 파일·범위·선행 변경, 확인 순서 제공. |
| 12 실모델 최종 두 홉 인용 | 수락 보류 | 같은 요청에서 검증 이후 두 방향 문장·인접 표식·물리 간선·소유자 이력이 모두 일치해야 한다. |
| 13 공개 main 패치 단독 Java 빌드 | 실패 | 기준 원본에서도 같은 생성자 오류. 선행 어댑터 포함 격리 23/23, 공개 전체 후보 빌드는 보류. |
| 14 GIF별 판정과 이력서 연계 | 부분 검증 | 실제 GIF 5개의 유지·보완·교체안을 냈고 압축 사본도 모두 일치했다. 별도 기술경력 개발서와 다섯 GIF의 직접 연결은 미확인이다. |

모델·프로퍼티·공급자·기존 검증기와 추적 도구는 기존 구현 유지로 판정했다. GitHub 반영과 운영 배포는 미실행이다. 로컬 인용 패치를 수락하고 프로젝트 전체 인수는 조건부로 남긴다. 집계는 위 14개 항목을 기준으로 하며, 부분 검증·실패·보류를 통과에 포함하지 않는다. 독립 항목 14개 중 11개를 통과했다.
