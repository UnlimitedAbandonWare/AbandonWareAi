# AbandonWareAi 아키텍처 및 검색 검증 보고서

2026년 12월 8일 KST · 로컬 후보 · **통합 판정 PARTIAL**  
대상은 공개 채팅의 Java 요청 경로, 검색 평가기와 서비스 에이전트다. 재현된 결함 수정은 로컬 후보로 수락한다. 운영 승격과 검색·모델 기본값 변경은 보류한다. 운영에 배포한 이력은 없다. [대표 저장소](https://github.com/UnlimitedAbandonWare/AbandonWareAi) · [공개 채팅](https://abandonwareai.kro.kr/chat)

## 1. 개발자가 먼저 확인할 결과

- 내부 그래프 체크포인트 오류는 검색 결과 건수만 보면 드러나지 않았다. 수정 전후 모두 40건을 반환했지만, 이전에는 5개 질의 모두 순차 실행으로 돌아갔다. 수정 후 같은 질의 5개 모두 그래프 실행을 끝냈다. 별도의 그래프 ON/OFF 비교에서는 판정된 관계 3건을 회수했고 권한·리비전 등 음성 대조군 4건은 비어 있었다.
- 검색량과 검색 품질은 함께 움직이지 않았다. 동적 깊이는 고정 BM25 후보에서 제시 문서를 1,007건에서 356건으로 줄였고, 같은 상위 10개 기준 정답 회수율도 72.62%에서 65.48%로 떨어졌다. 앵커 필터는 별도 비교에서 상위 10위 정답을 4개 더 놓쳤다. 두 결과 모두 기본 정책을 일괄 강화할 근거가 부족하다.
- 서비스 에이전트의 두 작업자와 병합 심판이 서버가 확인한 요청 소유자를 전달받는다. 두 브라우저 소유자와 로그인 사용자 각각을 다룬 테스트가 통과했다. 합성 답변 비교에서는 병합이 보완 근거를 추가했으나 모순을 해소하지 못했고 작업자 호출은 두 배였다.
- Java 17·Spring Boot 3.3.4·LangChain4j 1.0.1 구성에서 최종 대상 JUnit **277/278**, 오프라인 점수기 **37/37**, 격리 JAR의 로컬 HTTP 공급자 시나리오 **5/5**였다. Gradle의 유일한 실패는 변경 전과 같은 기존 단언이다. 서로 다른 브라우저 소유자 2명의 자기 이력과 답변 트레이스 복원은 각각 통과했다. 공개 웹에서는 기존 릴리스의 화면·자산 로딩을 확인했다. 실제 모델 답변, 인용과 이력 복원까지 동일 요청에서 잇는 검증은 남아 있다.

## 2. 소스 정본과 변경 경계

작업 브랜치는 `codex/owned-runtime-browser-restart`, 로컬 HEAD는 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`다. 지시서의 공개 SHA는 `516adecb5c1880ffadab299c5059823e3bc27992`다. 두 커밋의 Git 트리는 `63cb02236c7e2b50ecfdf638c8bb09a79a71e9ee`로 동일하지만 이력은 양쪽으로 갈라져 있다. 작업 시작 시 워킹트리에 추적 파일 차이 2,225건과 기존 인덱스 잠금이 있었다. 따라서 전후 비교는 개별 파일의 실제 작업 전 바이트와 후보 바이트를 사용했다. 지시서의 컨텍스트 SHA `ce6398b5d22e3bb41d74f1774af8eb632fdc4bdc` 및 과거 인계 자료는 출발점이다. [공개 기준 소스](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/516adecb5c1880ffadab299c5059823e3bc27992) · [변경 파일과 지문](source-receipts.json)

Gradle에서 실제 컴파일하는 `main/java`, `main/resources`, `src/test/java`를 사용했다. 기존 `ChatTraceBundleResponseBuilder`, `DeterministicLiteralAnswers`, `PromptBuilder.build(PromptContext)`와 증거 승격 경로를 유지했다. 과거 적응형 검증 자료 19개 중 현재 지문과 맞았던 건 12개였다. 재현이 필요한 부분은 현재 후보로 다시 실행했다.

프롬프트 조립 단계로 옮긴 다섯 설정은 `recentHistoryTurns`, `topicMemoryScoped`, `unresolvedEntityIdentity`, `unresolvedEntityName`, `generalBackgroundAllowed`다. 마지막 값의 근거 사용 허용 여부는 이전과 같은 위치에서 계산한다. 실제 변경 16개 소스·테스트 파일과 README의 전후 지문, 검증용 패치에는 다른 작업자의 컨트롤러 변경이 들어 있지 않다.

| 책임 경계 | 변경 전 증상과 후보에서의 처리 | 수락 근거 |
|---|---|---|
| `ChatWorkflow.continueChat` → `ChatPromptContextStep.assemble` | 기존 단계가 이미 전달받던 입력의 소유권을 확장했다. 계산을 마친 문맥·주제·근거 관련 값 5개를 기존 typed 입력을 통해 한 빌더에서 설정한다. 검색·첨부·배경지식 허용에 대한 정책 결정은 워크플로가 담당한다. | 관련 4개 클래스 23건, 단위 테스트 단언 13→21. Workflow 19,874→19,871행, 단계 94→101행, 선언 메서드 각각 558→558, 1→1. 두 파일 합계는 4행 늘었다. 전체 복잡도 감소는 미측정. |
| `ChatApiController` | 기존 스트림 변경 +8/−2가 있던 파일이다. 조회 소유권 검사와 트레이스 응답 변환은 기존 구성요소에 속한다. 취소·SSE 종료·저장 순서를 함께 옮길 독립 결함이 확인되지 않아 추출을 보류했다. | 컨트롤러 256개 직접 선언 메서드. 이력 테스트의 마지막 존재 커밋에서 원본을 별도 컴파일해 7/7. 스트림과 인용 릴리스 계약은 최종 Gradle에 포함. |
| `ChatWebRetrievalStep` | 충분한 기존 LITE prefetch를 재사용한 뒤에도 선택되지 않은 원문의 publisher hydration을 실행했다. 요청 지역 결과에 재사용 여부를 담고, 해당 조건에서만 추가 조회를 생략한다. | 이전 행렬에서 불필요한 상호작용으로 실패. 같은 입력의 회귀 테스트와 질의 변경 시 다시 조회하는 대조군 통과. |
| `SearchDecisionService` | 따옴표 속 최신 정보 문장을 번역하라는 한국어 지시를 웹 검색으로 분류했다. 문장 앞의 한국어 변환 지시와 조사를 인식한다. 명시 조회와 URL의 별도 규칙을 유지한다. | 같은 30문항에서 20→21개 일치. 변환 요청과 따옴표 안 문장 자체를 조회하는 대조군을 함께 검사. |
| `hard_negative_mine.py`, `hn_report.py` | 캐시 미스에 비정상 점수가 섞일 때 존재하지 않는 dense 후보를 집계할 수 있었다. 문서 단위 유한 점수만 채택하고 비교·보고에 같은 결합 계산을 사용한다. | 빈 캐시, 부분 캐시, lexical-only 후보를 포함해 37/37. 실제 공급자 임베딩을 새로 생성한 결과는 별도다. |
| `SafeRedactor` | 생성된 진단 요약 형식이 그래프 상태의 Java 직렬화를 막았다. 이미 마스킹된 요약의 제한된 형식만 직렬화하고 복원 후에도 표식과 재마스킹을 유지한다. | 새 회귀 원본 0/2→수정 후 2/2. 같은 그래프 5건에서 fallback 5→0, 결과 합계 40→40. |
| `MultiAgentController`, `MultiAgentRunService`, `PromptAgent` | 두 작업자와 심판의 채팅 DTO에서 소유자가 모두 비어 있었다. 인증 주체 또는 정상 브라우저의 서버 확인 소유자를 실행 인자로 전달하고 기존 검증된 DTO 바인딩을 사용한다. 요청 JSON 및 기존 내부 호출 호환 유지. | 변경 전 3개 DTO 모두 null. 최종 MVC·보안·서비스 14/14. 독립 MockMvc에서 동작하지 않던 중간 인자 처리도 바로잡았다. |
| 정준 라우팅 테스트와 추가 대조군 | 내부 그래프 질문에 대해 원본은 외부 웹 허용을 기대한다. 변경 전 서비스와 후보에서 동일한 45개 단언 중 그 한 개가 실패했다. §D18에 따라 원본 테스트를 작업 전 바이트 그대로 보존했다. | 별도 테스트에서 웹 금지와 그래프·내부 RAG 필수를 총 5개 단언으로 검사해 통과했다. 기존 단언과 현재 제품 계약의 충돌은 열려 있다. |

## 3. 같은 입력으로 비교한 실험

84문항 자료는 300개 문서, 1,202개 청크, 한국어 52문항과 영어 32문항으로 구성된다. 정규화 중복 질의는 없고, 질의당 관련 문서가 1개씩 판정돼 있다. 84개의 정답이 가리키는 고유 문서는 12개다. 나머지 문서의 관련성은 완전 판정하지 않았다. 같은 자료가 과거 튜닝에 쓰였으므로 일반화 성능을 보고할 독립 평가셋은 없다. BM25 상위 10개 MRR은 한국어 .60288, 영어 .46311이었다. Recall은 상위 결과의 정답 회수율, MRR은 첫 정답 순위의 역수 평균, nDCG는 관련성·순위를 함께 반영한다. [BEIR의 평가 구현](https://github.com/beir-cellar/beir/blob/main/beir/retrieval/evaluation.py)

| 실험 | 입력과 비교 | 동일 입력의 관측값 | 채택 판단 |
|---|---|---|---|
| AB-01 동적 경로 | 고정 HYBRID vs 공개 AUTO, 5개 경로별 6문항. 별도 84문항은 동일 BM25 풀의 고정 깊이 12 vs 실제 정책 깊이 | 30문항 경로 일치 6→21, 웹 허용 후보 24/30. 이전 AUTO는 20/30. 구성 웹 K 합계 360→186. 84문항 제시 건수 1,007→356, Recall@10 .72619→.65476, MRR@10 .54964→.53770. 해당 자료에서 GRAPH 선택 0건. | 번역 오분류 수정 수락. 깊이·비용 절감의 대가로 정답을 잃을 수 있다. 외부 검색 호출·생성 품질은 미측정. |
| AB-02 Dense vs 복합 | 같은 84문항의 보관된 전체 문서 순위, Python min–max hybrid의 dense 가중치 .7 | Recall@10 .952→.940, MRR .816→.801, nDCG .850→.835. MRR 차이 질의별 bootstrap 95% 구간 [−.069, .031]. | 해당 자료에서는 dense 기준 유지. 타임스탬프를 두 조건이 공유해 조건별 지연 비교 불가. 제품 Java 융합과 별도. |
| AB-03 Weighted RRF vs NovaNext | 동일 두 검색 순위의 상위 30개와 같은 84문항. 실제 Java 기본 조합 | Recall@10 .88095→.88095, MRR .70103→.70603, nDCG .74462→.74823. MRR 3승·3패·78동률, 사전 지정 21문항 묶음 차이 −.00066. | 조건부 조합 유지. 내장 DPP 및 다른 요소가 결합된 효과다. 개별 요소 기여율 보류. |
| AB-04 앵커 필터 | 같은 84문항 BM25 후보에 실제 `AnchorNarrower` 적용 | Recall@10 .72619→.67857, MRR .54964→.53393, nDCG .59281→.57015. 정답을 담은 후보 풀 70→64, 23문항은 결과가 10개 미만. | 전체 기본값 강화 기각. 출처 보존 조건을 확인할 수 있는 경우에 한정. |
| AB-05 Self-Ask | Java 실행기, 고정된 4쌍, 조회 사전 동일 | 판정 근거 3/6→5/6, 합성 조회 4→10. 기존 근거가 충분하면 확장 생략. | 상충·부족 시의 조건부 단계를 유지. |
| AB-06 Extreme-Z | Java 트리거와 고정된 4쌍 | 근거 3/6→4/6, 합성 조회 4→10. 모순이 커도 기존 근거량에 따라 다른 정책 선택. | 희소 근거에 한정. 전체 평균 개선 근거 부족. |
| AB-07 GraphRAG | 합성 원본 5개, 사전 고정 6문항. 같은 고정 검색 체인에서 그래프 OFF/ON, 실제 권한 판정 및 fixture 저장소 | 판정 관계 0/3→3/3. 단일 관계 1/1과 두 단계 원본 2/2. 미존재·구 리비전·다른 범위·삭제 4/4는 양쪽 모두 비어 있음. | 원본 권한을 통과한 관계 검색 수락. 실제 Neo4j 플래너·모델 답변은 별도 검증. |
| AB-08 DPP | 같은 BM25 상위 30개, 84문항 | Recall@10 .72619→.72619, MRR .54964→.54991, nDCG .59281→.59316. 평균 문자 trigram 거리 .84381→.84712. | 다양성 목적의 조건부 재랭킹 유지. |
| AB-09 CFVM·MoE | 고정 첫 경로 vs 조건부 첫 경로, 상황 7쌍 | 같은 7회 조회에서 적중 3/7→4/7. 오래된 그래프 신호에서는 정답 경로를 잃음. | 최신·유효한 신호가 있는 복구 경로에 한정. |
| AB-10 단일·다중 에이전트 | 실제 서비스 + 고정 응답 작업자. 중복·보완·모순 3종 × 12회 순서 교대, 양쪽 750ms | 단일 p50/p95 27/30ms, 다중 41/45ms. 합성 호출 36→72, 근거 36→60. 별도 350ms 제한에서 양쪽 중단 관측. | 중복 제거·보완 근거·취소 수락. 실제 토큰·비용·TTFT·모순 판정 우위 보류. |

AB-03·04·08은 실제 구현을 재컴파일해 두 번 실행했고 결과 JSON이 바이트 단위로 일치했다. 서로 다른 실험의 후보 풀과 기준선이 다르므로 표의 수치를 행 간 순위표로 사용할 수 없다. 다중 에이전트의 추가 비용과 검증 방식을 분리하는 데 참고한 자료는 실험 설계에만 사용했다. [다중 에이전트 연구 시스템의 평가와 비용](https://www.anthropic.com/engineering/multi-agent-research-system)

## 4. 제품 흐름과 유지 결정

1. 공개 요청은 기존 인증·세션 범위를 확인한 뒤 `SearchDecisionService`에서 외부 웹 허용과 내부 검색 종류를 결정한다. 사내 그래프 질문에는 웹 금지와 그래프 필수가 동시에 적용된다.
2. 검색 체인의 그래프 경로는 `KnowledgeGraphRetrievalHandler` → `KnowledgeGraphHandler` → `GeneralGraphSourceAuthority` 순서로 원본·세션·동의·리비전을 확인한다. 검색 → 승인된 원본 구절 → `PreparedContextPacket` → `PromptBuilder`까지 각각의 fixture를 검증했다. `graphRetrievedCount`는 후속 웹 확장의 순증분이므로 이 값 하나로 DB 조회를 판정할 수 없다.
3. 채팅은 확정된 문맥을 기존 빌더에 전달한다. 최종 인용과 추적은 기존 SSE·저장·표시 경로를 거친다. 근거 그래프 UI의 오프라인 테스트 6건이 통과했다. 요청별 선택 모델·실제 모델·인용·이력 복원을 묶어 증명하려면 일반 사용자의 같은 턴을 추적해야 한다.
4. 요청자의 소유권·리비전·비용 한계는 고정 계약으로 유지한다. 검색 융합·깊이·에이전트 전략은 이 계약 안에서 선택한다. 비교의 실험 코드는 제품의 기본 경로 밖에 있다. 권한 검증은 기존 서비스의 정상 허용·거절 계약으로 검사했다. [OWASP API Security의 권한·자원 관리 분류](https://owasp.org/API-Security/editions/2023/en/0x11-t10/)

코드를 따라갈 때는 공개 진입점에서 검색 결정, 원본 판정, 프롬프트 조립, 응답 발행 순서로 읽으면 된다. 입력별 정책과 검색 수행 여부는 다른 사건이다. 합성 테스트에서 소비한 시간과 모델 실제 TTFT도 별도 지표다. [공개 API](../../../main/java/com/example/lms/api/ChatApiController.java) · [라우팅 결정](../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java) · [원본 판정](../../../main/java/com/example/lms/service/rag/graph/GeneralGraphSourceAuthority.java) · [문맥 조립](../../../main/java/com/example/lms/service/ChatPromptContextStep.java) · [프롬프트 렌더링](../../../main/java/com/example/lms/prompt/StandardPromptBuilder.java) · [로스터 실행](../../../main/java/com/example/lms/agent/roster/MultiAgentRunService.java)

| 기술 | 최종 결정과 남은 근거 |
|---|---|
| HYPERNOVA·GRANDAS·NovaNext | 기존 구현 유지. AB-03은 Weighted RRF 대비 기본 NovaNext 조합만 측정했다. HYPERNOVA·GRANDAS 이름 전체와 TWPM·CVaR·RiskK·whitening의 단독 효과에는 추가 증거 필요. |
| 검색 융합·앵커 압축·DPP | RRF는 재현 가능한 기준선으로 유지. 앵커는 근거 손실을 확인할 수 있는 조건에서만, DPP는 다양성이 목적인 조건에서만 활용. |
| Self-Ask·Extreme-Z | 근거 부족·상충 시의 조건부 탐색 유지. 조회량 상승이 실제 응답을 개선하는지는 별도 측정. |
| CFVM·MoE | 요청 신호가 유효할 때 조건부 활용. 첫 경로 선택과 최종 답변 품질을 별도로 평가. |
| GraphRAG·SingleFlight·임베딩 | 체크포인트 결함 수정 수락. 원본 권한·정확한 리비전·embedding producer 지문·요청 범위 격리 원칙 유지. 외부 Neo4j·Pinecone의 같은 자료 교체/삭제와 병렬 재질의는 추가 증거 필요. |
| 모델 라우팅·서비스 에이전트 | 기존 모델·공급자 설정 유지. 사용자 소유자 전달 수락. 다중 실행의 merge 경로는 모순 해소 증거가 부족하다. |

## 5. 빌드·런타임 및 인계

최초 19개 Gradle 클래스 132건 중 LITE 중복 조회 1건이 실패했다. 이를 수정한 후 확장한 30개 클래스에서는 275건 중 기존 정준 라우팅 단언 1건이 실패했다. 중간 후보에서는 이 단언을 바꿔 277/277을 얻었으나 §D18에 따라 그 결과를 최종 수락에서 제외했다. 기존 파일을 SHA-256 `2087ad8f3bb67e028e5bb5ec153be184b393a4f979bbbadf643e91b278a077ef`로 복원하고 별도의 계약 테스트를 추가했다. **최종 31개 클래스는 277 통과, 기존 실패 1, 새 실패 0, 건너뜀 0, Gradle 종료 코드 1**이다. Gradle 8.7의 오프라인 `:compileJava`, `:checkLangchain4jVersionPurity`, `:bootJar`는 성공했다. 추가 검증인 그래프 JUnit 89건, 과거 트레이스 컨트롤러 7건, 로스터 14건 등은 Gradle 표본과 일부 겹쳐 합산하지 않는다.

후보 JAR SHA-256은 `0ad955ead637c9430803758e57ac57d6638479825d098a8a3ff2c67ffe5aadf7`이다. 현재 제품 소스 8개, 해당 클래스 엔트리 43개, 정적 자산을 패키지 및 격리 서버에 결부했다. 전용 프로세스와 H2를 썼으며 종료와 임시 디렉터리 정리를 확인했다. 로컬 HTTP 공급자로 정상·빈 결과·실패·응답 불분명·중단 5건에서 실제 HTTP/SSE 경계를 실행했다. 공개 Edge 검증은 기존 운영 빌드 `8d8b2c8f-dirty-20261207-111345`의 페이지에서 콘솔 오류 0, 자산 실패 0을 확인했다. 공개 채팅 전송 수는 0건이다.

별도 Chrome 검사에서는 독립된 일반 브라우저 소유자 두 명이 각자 정상적으로 채팅을 보내고 페이지를 다시 열었다. 양쪽 모두 자기 목록에 세션 1개, 자기 상세에 메시지 2개, 자기 표식과 합성 답변 및 저장된 답변 트레이스를 확인했다. 상대 표식은 양쪽에서 모두 없었다. 이 검사의 근거 수는 0이며 인용 복원, 로그인한 `ROLE_USER` 두 계정의 교차 검증은 미실행이다. 취소 fixture에서 클라이언트 연결 종료와 추가 시작 0건을 관측했다. 외부 공급자 서버가 실제 계산을 중지했는지는 미관측이다.

다른 개발자는 Java 17, Python 3.11 이상, Gradle 캐시 및 후보 소스를 준비한다. 후보의 소스·테스트 수정 16개를 실제 작업 전 바이트 기준의 통합 패치로 제공한다. 기본 자료는 해당 브랜치와 개별 지문으로 확인한다. 이미 후보가 적용된 체크아웃에서는 역방향 dry-run이 성공한다. 아카이브에는 하네스, 합성 자료, AB-02를 독립 재현할 수 있는 비식별 순위·라벨과 점수기가 있다. BM25/DPP처럼 텍스트 자체가 필요한 비교는 원본 84문항 자료와 보관 순위가 필요하다. 입력 해시는 `sol02/bm25-audit.json`과 `fusion/AB03.json`에서 확인한다. [소스 패치](candidate.patch) · [재현 묶음](replay.zip) · [결과와 실행 지문](verification.json) · [에이전트별 수락 기록](agents.json)

```powershell
# 프로젝트 루트. 기존 파일을 덮어쓰지 않는 새 체크아웃에서 최초 한 번 실행한다.
Expand-Archive docs/ops/astra-architecture-20261208/replay.zip -DestinationPath .
$run = 'var/astra-architecture-20261208'
$env:AWX_SPLIT_BUILD_OUTPUTS = '1'
$env:AWX_BUILD_HOST_ID = 'astra1208'
$env:AWX_BUILD_ROOT_DIR = Join-Path (Get-Location) "$run/build"
git apply --reverse --check docs/ops/astra-architecture-20261208/candidate.patch
.\gradlew.bat --offline --max-workers=2 --project-cache-dir "$run/project-cache" :compileJava :checkLangchain4jVersionPurity :bootJar
# 원본 d7 단언 1건으로 종료 코드 1. 최종 XML의 실패 이름과 수를 verification.json과 대조한다.
powershell -NoProfile -ExecutionPolicy Bypass -File "$run/verify-final.ps1"
python -B -m unittest discover -s scripts/rag_eval -p "test_*.py"
powershell -NoProfile -ExecutionPolicy Bypass -File "$run/post-route/replay_routes.ps1"
python -B "$run/sol02/route-depth/replay.py"
python -B "$run/ab02-replay/ir_metrics.py" --runs "$run/ab02-replay/rankings.jsonl" --golden "$run/ab02-replay/labels.jsonl" --baseline dense --candidate hybrid
python -B "$run/sol02/bm25_audit.py"
python -B "$run/fusion/ab03.py"
python -B "$run/fusion/ab04.py"
python -B "$run/fusion/ab08.py"
powershell -NoProfile -ExecutionPolicy Bypass -File "$run/conditional/replay.ps1"
python -B "$run/sol03/run_standalone.py" --ab07
powershell -NoProfile -ExecutionPolicy Bypass -File "$run/sol05/replay.ps1"
python -B "$run/slot-check/run.py"
python -B "$run/candidate_smoke.py" health
python -B "$run/candidate_smoke.py" fixture
```

각 하네스의 추가 전제와 실행 산출물은 번들 내 역할별 보고서에 있다. AB-02는 원본 질문 없이 순위 점추정·승패·bootstrap 구간을 재현한다. 그래프 역사 재생에는 명시된 Git blob의 로컬 가용성도 필요하다. 실제로 묶음을 다른 디렉터리에서 열어 AB-01 정책, AB-02·03·04·07·08, 조건부 탐색, 단일·다중 에이전트를 다시 실행했다.

## 6. 개발 에이전트의 분담과 수락

총괄 채팅의 실행 메타데이터는 `gpt-6.2-astra`, 담당 채팅 5개의 실행 메타데이터는 모두 `gpt-6.2-sol`이다. 개발 채팅에서 SOL을 사용할 수 있는 상태와 제품 서버가 사용자의 답변에 SOL을 호출할 수 있는 상태는 독립적이다. 실제 ID는 아래 장부에 보존한다. [모델과 실행 ID](agents.json)

| 담당 | 실제 수행·수락 범위 |
|---|---|
| Astra | 작업 전 지문 수집, 프롬프트 책임 이동, 점수기·LITE 및 한국어 경로 수정, 테스트·JAR·런타임 통합, 기존 정준 테스트 보존, 배포 보류 |
| SOL-01 · 구조와 융합 | Java AST로 코어 클래스 지표 확인. 같은 후보 풀에서 RRF/NovaNext, 앵커, DPP 비교. 워커가 인터럽트 후에도 종료 전 슬롯을 잡는지 별도 검사 |
| SOL-02 · 검색 평가 | 84문항 라벨·중복·언어별 판정, 동적 깊이 비교, Self-Ask·Extreme-Z·CFVM, 원본과 후보의 정준 테스트 반례 독립 재현 |
| SOL-03 · 그래프와 근거 | 체크포인트 RED→GREEN, 실제 고정 체인의 그래프 ON/OFF·리비전·원본 권한 검사. 외부 저장소와 실행 모델의 완전한 계보는 보류 |
| SOL-04 · 소유권과 안정성 | 로스터 소유자 전파 수정, 과거 트레이스 테스트 7/7, 독립 Chrome 소유자 2명의 자기 세션·메시지·트레이스 재조회 |
| SOL-05 · 독립 수락 | 소스·클래스·JAR 결부, 단일·다중 실행 재생, 실패한 단언의 성격과 최종 XML, 재현 묶음과 관리 실행 ID별 근거 대조 |

Devin에는 범위를 좁힌 읽기 전용 작업을 배정했다. 실행 단위는 D01–04 정본·Workflow·Controller·중복 융합, D05–08 평가셋·동적 경로·융합·조건부 탐색, D09–12 근거 계보·그래프·원본 권한·캐시, D13–16 공개 역할·실행 수명·모델·첨부와 메모리, D17–20 Gradle·반례·서비스 에이전트·인계다. 각 작업의 코드 조사는 독립 실험과 통합 검증에 사용했다. 개별 작업이 수행하지 않은 Gradle·모델 실행을 작업자 실적으로 올리지 않았다.

관리 큐는 20개 등록·20개 네이티브 시작·20개 종료·20개 결과 반환·20개 작업 범위 수락을 기록했다. 전부 `SWE-2.1 Max` 실행 증거와 Free 입장 영수증이 있다. 모델 변경 및 대체 실행은 0회다. 첫 시작 10:04:42부터 마지막 종료 10:37:17까지 경과 시간은 32분 35초였다. 이 값에는 겹쳐 실행한 시간이 포함된다.

SOL-05는 각 ID를 현재 소스·실행 결과와 독립 대조해 **19건 수락, D19 1건 조건부 수락**으로 판정했다. D19는 단일·다중 실행에 같은 입력·마감이 전달되고 병합·경쟁·취소가 어떻게 작동하는지 설명한다. 실모델 품질이나 개발 효율이 높아진다는 결론은 수락 범위 밖이다. 코드 반영을 기각한 제안은 앵커 전역 강화, 복합 검색의 무조건 우선화, 테스트 기대값 변경으로 모두 통과시키는 중간안이다.

재작업에는 독립 MVC에서 작동하지 않은 소유자 인자 바인딩, 정상 부팅 조회를 빠뜨린 브라우저 하네스의 fixture 총량 기대값, 기존 단언을 바꾼 중간 테스트 후보가 있었다. 최종 후보는 세 경우를 각각 수정·재검증했다. 제출 수와 서비스 에이전트의 품질을 연결하지 않았고, 단일 개발자만 투입한 대조군이 없어 개발 시간 절감률은 산출할 수 없다.

D14의 실제 슬롯 확인은 인터럽트를 본 작업자가 종료 전에 대기하도록 제어했다. 시간초과와 호출자 취소 모두 호출 결과를 반환한 뒤에도 가용 슬롯은 6→5였다. 작업자가 실제 종료한 후에만 6으로 복구됐고 다음 작업이 성공했다. 외부 모델이나 외부 연결은 사용하지 않았다.

## 7. 통합 수락과 남은 증거

| §23 기준 | 판정 | 확인 범위 |
|---|---|---|
| 1. 실제 소스 기준점 | PASS | 공개·로컬 Git 트리, 워킹트리 전후 파일 지문과 패치 |
| 2. 이전 유효 결과 보존 | PASS, 영향 범위 | 기존 경로·헬퍼 재사용, 증거가 없던 이력 테스트를 과거 blob에서만 실행 |
| 3. 핵심 클래스 책임 경계 | PASS | 다섯 입력 필드의 소유권을 기존 단계로 이동. 거대 컨트롤러 보류 근거와 AST 지표 |
| 4. RAG·GraphRAG 활성 경로와 근거 전달 | PARTIAL | 실제 Java 검색 및 원본·프롬프트·UI 단계별 검사. 같은 실모델 턴의 DB 조회→승인 근거→인용→새로고침 추적은 미실행 |
| 5. 아블레이션과 한계 구분 | PASS | AB-01~10의 짝비교, 손실·비용·미판정 범위 명시 |
| 6. 인증·권한·자료 격리 | PARTIAL | MVC 역할·CSRF·owner와 브라우저 소유자 2명의 자기 이력 통과. 로그인한 일반 사용자 2계정 및 원격 저장소의 교차 경계 미검증 |
| 7. 기존 모델·공급자 설정 | PASS | 패치에 공급자 설정·의존 변경 없음, LangChain4j 순도 검사 통과 |
| 8. 테스트 실행과 신규 회귀 | PASS, 실행한 표본 | 신규 실패 0. 원본 정준 단언 1건 실패가 기준·후보 양쪽에 존재하며 최종 종료 코드 1 |
| 9. 이전 작업자 수정 보존 | PASS, 선언한 경로 | 실제 preimage에서 패치 생성. 기존 컨트롤러 +8/−2와 README 기존 수정 보존, Git 인덱스 변경 0 |
| 10. SOL-05 독립 수락 판정 | PASS | 로컬 후보 수락, 전체 PARTIAL 및 운영 승격 보류. [독립 수락 장부](agents.json) |
| 11. 총괄 통합 결정 | PASS | 결함 수정은 로컬 수락. 전체 승격과 검색 정책 일괄 강화는 보류 |
| 12. 개발자 재검증 자료 | PASS | 소스 패치 정방향·역방향 dry-run, 익명 순위 재채점, 추출한 재현 묶음 실행 |

운영 수락을 위한 첫 확인은 승인된 SOL 6.2 제품 경로가 다시 가용해진 뒤, 소유된 격리 환경의 일반 계정으로 출처가 서로 다른 그래프 첨부 질문을 보내고 동일 요청·답변 ID에 귀속된 검색·프롬프트 근거·최종 인용·재열기를 대조하는 일이다. 현재 정책 영수증에서 이 모델은 `auth_or_quota_recorded`로 제외됐다. 가용한 다른 모델 대체나 유료 호출은 하지 않았다. 사용자별 원격 저장소 검사는 계정별로 만든 자료와 승인된 전용 DB가 있는 환경에서 수행해야 한다. 주관적인 90점 등급은 매기지 않았다.

독립 검수와 총괄의 최종 집계는 **12개 기준 중 10개 PASS, 2개 PARTIAL**이다. 부분 수락 두 건은 기준 4와 6이다.
