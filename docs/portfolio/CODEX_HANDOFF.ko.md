# Codex Desktop 후속 작업 인계

이 인계는 분석 결과와 후속 후보의 수락 조건을 제공한다. 다음 작업을 시작할 때 [공개·로컬 기준](GITHUB_GAP_ANALYSIS.ko.md#커밋과-내용)의 SHA와 각 대상 파일의 현재 내용, 담당 소유권, 임대를 대조한다. 더 최신 릴리스가 있으면 먼저 영향 경로에 한해 새로 비교한다.

## 작업 순서

| 단계 | 담당 경계 | 수락 조건 |
| --- | --- | --- |
| 1 | **공개 Java 선행.** `OpenAiResponsesChatModel.java`의 소유 후보, 공개 호출부와 생성자 계약. [I01](SOURCE_ISSUES.ko.md#i01) | 이번 공개 RED와 어댑터 단독의 compile/purity GREEN을 기준으로 후보 `:bootJar`와 영향 테스트를 확인한다. 기존 호출자의 호환 생성자, 정확 모델/역할 정책과 기한 처리까지 대조한다. |
| 2 | **공개 진입과 독립 검사.** `main` 한국어 README의 두 명령과 현재 압축 테스트. 독립 파일별로 진행할 수 있다. [I02–I03](SOURCE_ISSUES.ko.md#i02) | 명령 인자·해석 origin을 확인하고 압축 검사가 실제 실행되는지 검증한다. 11월 문서는 검증된 범위에 맞게 사례 링크를 갱신한다. |
| 3 | **출처 계보 후보.** 서버 공개 전달 수, 기존 그래프 JS·채팅 렌더/복원, 관련 테스트. [I04–I05](SOURCE_ISSUES.ko.md#i04) | 공개 기준의 기존 패치와 현재 후보의 파일별 preimage를 대조한다. 어댑터 선행 후보의 검증이 끝나면 선택 Java·Node, 후보 JAR가 제공한 실제 브라우저 최초/복원, 합성 소유 세션을 검사한다. |
| 4 | **두 홉 최종 인용.** 먼저 실제로 처음 실패한 단계만 조사. [I06](SOURCE_ISSUES.ko.md#i06) | 같은 후보와 같은 요청에 두 방향·원본 리비전·청크·권한, 조회 결과, 모델 입력·초안, 검증 출력, 인접 인용과 소유자 이력을 묶는다. 조건이 안 맞으면 재현된 첫 경계와 다음 검사를 남긴다. |
| 5 | **공개 자료 편집.** 기존 README, `portfolio/README.md`, 기존 사례와 검증 링크 위주. [로드맵](GITHUB_ROADMAP.ko.md) | 30초·3분·10분 경로에서 각 주장이 고정 소스·합성 증거·선택 테스트에 연결된다. 새 외부 개발자 기준의 오프라인 검사와 선택 CI 정의를 별도로 수락한다. |

## 후보 인수 시 주의할 경계

- 공개 Java 생성자 수정과 브라우저 인용 정합성은 실패 원인과 소유자가 다르다. [이전 검수](../ops/astra-interview-citations-20261208/REPORT.ko.md)의 `working-tree.patch`와 `public-main.patch`는 기준이 다른 같은 변경이다. 기준에 맞는 후보 하나를 골라 독립 작업 공간에서 검사한다.
- 실제 그래프 문제는 목표 경로가 조회에 없는 경우와 검증 뒤 근거를 잃는 경우를 분리한다. 공개 집계 개선만으로 그래프의 답변 영향은 입증되지 않는다.
- 이력 모델의 설정 폴백과 실제 실행 관측은 별도 호환 계약이다. 라우팅을 재작성하기 전에 typed observation과 저장·표시를 추적한다.
- 포함할 데이터를 파일과 명시적 테스트 단위로 결정한다. 공개 문서의 Git/HTTP 링크는 커밋과 경로를 재확인하고, 로컬 전용 기록은 정제한 합성 자료로 바꾼다.

## 이번 감사의 수락

| 요구 | 확인 방법과 기대 | 결과 |
| --- | --- | --- |
| 고정 소스와 공개 비교 | 3개 SHA 및 두 공개 헤드 재관측, 동일 트리와 네 경로 차이를 Git으로 대조 | 확인 |
| 기술 자산과 문제 | 모든 항목에 고정 소스 또는 해당 후보 및 확인 범위를 연결 | 확인 |
| 기술 면접과 반례 | 다섯 독자 관점과 긍정·부정·반례·중립 판단에 소스 근거 연결 | 확인 |
| 공개 판단과 우선순위 | 30초·3분·10분 경로 및 P0–P4 순서, 비용, 공개 범위의 근거 연결 | 확인 |
| 공개 재현 근거 | 공개 JDK·Python·Node 집중 검사를 돌려 PASS와 RED를 각 표면에 명시 | 확인. Java 제품 컴파일과 공개 독립 압축 검사는 실제 RED다. |
| 8개 상호 연결 산출물 | [목차](GITHUB_CONTEXT.ko.md)와 각 문서의 내부 링크·공개 앵커 확인 | 확인 |
| 역할별 조건부 실행 | SOL 결과 다섯 개와 Devin 원래 실행 ID에 등록·시작·반환·수락의 경계를 기록 | [에이전트 근거](EVIDENCE_INDEX.ko.md#에이전트-실행) |
| 제품 변경 및 배포 권한 보존 | 이번 편집 경로는 `docs/portfolio/`의 여덟 파일. 제품 검사는 고정 바이트의 임시 위치에서 실행. | 확인 |

다음 단계가 실제 변경 과제로 시작되면 후보별로 기존 소스 쓰기·검증 게이트를 적용한다. 현재 보고서는 분석과 인계까지만 승인된 범위다.

## 2026-12-08 · 최신 로컬 소스 개선과 후속 검증

로컬 HEAD는 `7491f893ca8c`, 공개 개발은 `516adecb5c18`, 공개 main은 `1dc7f554accc`다. 로컬 HEAD와 공개 개발은 이력이 다르고 트리 `63cb02236c7e`가 같다. 공개 main과 로컬 HEAD의 트리 차이는 README, 빌드 로그 채굴 워크플로, 포트폴리오 문서 두 개다. 기존 로컬 어댑터와 답변별 인용 후보, 복원 GIF를 보존했다. [기존 기준과 대상](GITHUB_GAP_ANALYSIS.ko.md#커밋과-내용)

| 변경 | 수정 전후와 검증 |
| --- | --- |
| Java Responses 어댑터 | 깨끗한 공개 기준은 OAuth 호출부에서 생성자 불일치로 실패했다. 기존 로컬 어댑터 한 파일을 격리본에 넣은 뒤 `:compileJava :bootJar :checkLangchain4jVersionPurity`가 통과했다. 호환 생성자와 LangChain4j 1.0.1을 유지했다. [공개 GREEN](../../var/astra-local-engineering-20261208/public-green.log) |
| 공개 기준 `LangChainConfig.java` 선택적 주입 | 어댑터 단독 JAR가 `openai.api.key`에서, 그 주입만 고친 JAR가 `pinecone.api.key`에서 기동을 멈췄다. 실제 모델·벡터 어댑터의 빈 값 가드를 유지한 다섯 주입 기본값 후보가 빌드를 통과했다. 키 없이 기동하면 별도 `vectorRetriever` 빈의 `pinecone.index.name`에서 멈춘다. [공개 기동 결과](../../var/astra-local-engineering-20261208/public-java-final-readiness/runtime.json) |
| `ChatWorkflow.java`와 `test_prompt_composition_transaction.py` | 현재 블록을 컴파일하지 못하던 독립 테스트를 복구했다. 개수만 같은 무관한 웹 원본으로 바뀌는 경우를 재현했다. 기존 locator와의 교집합을 확인하며 정상적인 3→2 축소, 그래프·반증 손실, 실패 시 원본 복원을 함께 검사했다. **16/16**. |
| `ChatApiController.java`와 `ChatGraphDeliveryJoinTest.java` | 공개 그래프 전달 집계의 동일 마커를 정확한 URL 또는 첨부 원본 ID·리비전·locator에 묶었다. 승격 출처가 없거나 리비전이 다르면 제외하며 정상 형제 항목은 유지한다. 두 반례가 RED에서 GREEN으로 바뀌었다. |
| `frontend/src/lib/bff.js`와 `bff.test.mjs` | `Last-Event-ID`와 `afterSeq`를 Spring까지 전달한다. 둘이 다를 때 Spring의 검증을 그대로 사용한다. BFF **23/23**. |
| `frontend/src/app/chat/page.js`와 `next-chat-terminal.test.mjs` | EOF와 잘못된 종료 내용을 중단으로 처리한다. 정상 final은 승인된 본문과 출처를 적용하고 늦은 이벤트를 폐기하며 reader를 해제한다. Stop은 실행 식별자를 보내고 서버의 긍정 응답으로 취소를 확정한다. 이력은 현재 요청과 응답 세션 ID가 일치할 때 적용하며, 반복 마커는 각 답변의 출처에 묶는다. 페이지 종료·이력 **6/6**. [합성 Chrome 및 BFF](../../var/astra-local-engineering-20261208/next-history-browser.json) |
| `frontend/src/app/chat/lab/lab.css` | 기존 실험 화면이 가져오는 파일이 없어 공개 Next 빌드가 실패했다. 기존 테마 변수를 쓰는 스타일시트를 추가했다. 깨끗한 공개 기준에 적용한 `npm run build` 통과, 소유한 Next 프로세스에서 `/chat`과 `/chat/lab` HTTP 200 확인. [빌드](../../var/astra-local-engineering-20261208/next-public-final.log) · [기동](../../var/astra-local-engineering-20261208/next-public-start.json) |
| 한국어 README | 공개 기준 격리본에서 복제 URL과 BFF origin을 실행 가능한 값으로 편집하고 30초·3분·10분 진입점을 추가했다. 기존 포트폴리오 진입점을 유지했다. [README 후보](../../var/astra-local-engineering-20261208/publish/03-public-korean-readme.patch) |

로컬 후보 JAR SHA-256은 `943f1efb855df4808150245889fcf8ef259ef5789380ca1ea97fa8207ee2dd99`이다. 선택 Java 10개 스위트 **67/67**에는 지정 종료 테스트 `ChatStreamTerminalLifecycleTest` **6/6**이 포함된다. 클래스 41개와 정적 자산 2개를 결합한 격리 JAR의 readiness를 확인했다. 같은 Spring JAR가 제공한 Chrome에서 합성 인용 최초 표시·복원 **24/24**, Spring 인용·복원 Node **30/30**, Next 전체 **57/57**, G2 예산 **7/7**, 에이전트 방법 비용 **4/4**다. 이전 D06 `20261208-222831-portfolio-d06-stream-terminal-li-1f43dc`는 당시 미수락으로 남기고 이번 D10에 지정 테스트의 결과를 연결했다. [Gradle](../../var/astra-local-engineering-20261208/final-gradle.log) · [Spring 기동](../../var/astra-local-engineering-20261208/health-astra-69c8cd0009de/runtime.json) · [합성 Chrome](../../var/astra-local-engineering-20261208/browser.json)

### 실제 SOL 6.2 통합 수락

격리 요청 **323**, 요청 지문 `8146c4098b2f`와 위 JAR를 묶었다. 일반 운영자 로그인과 정확한 소유 세션으로 `gpt-6.2-sol`을 관측했다. 한 사용자 요청에 공급자 HTTP 200 호출 7회가 있었고 비용은 미관측이다. 독립 수락은 **3/7 · 미수락**이다. [수락 영수증](../../var/astra-local-engineering-20261208/live/official/acceptance-323.json)

- **조회**에서 각 12행을 반환했다. 활성 엔티티 8개에 목표 끝점 3개가 포함됐고, 요청한 두 방향의 간선은 같은 원본 리비전으로 각각 반환됐다. 두 간선을 합친 경로는 두 번의 조회에서 각각 0행이었다. 순회와 원본·리비전 그룹화 중 어느 쪽이 합쳐진 경로를 탈락시켰는지는 구분되지 않았다.
- **압축**에서 두 간선은 자격 검사, 중복 제거, 동적 게이트를 지났다. 두 번째 간선은 기본 후보 12→8 선택에서, 첫 번째 간선은 최종 분산 선택 8→5에서 탈락했다. 실제 모델 초안과 최종 인용에 두 증거를 연결하지 못했다. [건수로 재현한 단계 결합](../../var/astra-local-engineering-20261208/live/official/stages-323.json)
- **검증과 이력**에서 승인 판정은 없었다. 소유자 이력 재열기 HTTP 200과 본문 동일성은 확인됐다. 출처 행과 정확한 그래프 증거의 동일성은 실패했다. 과거 요청 D는 초안에 두 홉과 인접 인용이 있었고 검증 출력 뒤 사라졌다. 과거 E는 요청 대상 경로가 조회 단계부터 없었다. 세 요청의 최초 손실 경계가 다르다.

긍정 검토는 기존 locator를 유지하는 후보와 URL·첨부 계보 결합을 지지했다. 부정 검토는 간선 다양성을 강제하는 점수 변경이 같은 간선을 가진 독립 문서 둘을 보존하지 못하는 사례를 현재 JAR에서도 재현했다. 반례 검토는 정상 locator 축소, 마커 재사용, 다른 리비전, 정상 final 뒤 열려 있는 연결을 각각 재현했다. 중립 판단은 재현된 경계의 패치를 채택하고 GraphRAG 점수 변경을 보류했다. 12→8→5 합성 재현에서 정확한 두 방향과 독립 문서 둘을 보호하고, 반대 방향·단절·변경된 리비전을 대조해야 한다. [현재 JAR의 독립 원문 대조](../../var/astra-local-engineering-20261208/compression-replay/current-held-out-anchor-shadow.json) · [기존 압축 재현](../ops/astra-integration-f4-20261208/REPORT.ko.md)

### 기술 자산 18개

| 자산 | 이번 근거와 상태 |
| --- | --- |
| A01 Self-Ask | 기본 비활성, 요청 예산이 있는 플랜 오버라이드 경로를 확인했다. 기본 경로 활성화는 보류했다. |
| A02 지지·반증 | 압축에서 반증 레인 손실 시 원본 보존을 대조했다. 활성 검색 서비스의 품질 증거는 기존 범위를 유지한다. |
| A03 GraphRAG 범위·리비전 | 원본 ID·리비전·locator 결합을 보강했다. 실제 두 홉 최종 인용은 미수락이다. |
| A04 검색 융합·재랭킹 | 실제 조회와 압축 양쪽의 손실 경계를 분리했다. 가중 RRF 의미의 변경은 보류했다. |
| A05 근거 보존 압축 | 원본 locator 교체를 검출하고 16/16로 확인했다. 물리 간선의 선별 보존은 남는다. |
| A06 답변별 출처 계보 | 승격된 출처만 전달로 집계한다. 반복 마커와 문서 교체의 Node 검사 통과. |
| A07 답변 포인터 복원 | 중복 마커 복원 테스트 통과. 본문과 포인터의 분할 실패는 남는다. |
| A08 SSE 재접속·종료 | 정확한 재생 위치 전달, 서버 종료 6/6과 Next 최종 상태 계약을 검증했다. |
| A09 공급자 정책·예산 | 정확한 SOL 모델과 HTTP 상태를 수집했다. 과거 모델 표기의 설정 폴백과 비용 귀속은 미해결이다. |
| A10 제품 에이전트 표면 | 실제 호출 경계 확인. 별도 표면에 대한 새 요청 증거는 없다. |
| A11 개발 플릿 | 등록, 네이티브 시작, 반환, 관리 수락을 ID마다 기록했다. |
| A12 Next BFF | 커서, 정확한 취소 확인, 중단·승인 본문 구분과 세션별 이력 로드를 보강했다. |
| A13 G2 기한 | 기존 예산 테스트 7/7. 상태 조회 뒤 최소 예산의 적용 계약은 남는다. |
| A14 방법 전환 비용 | 방법 비용 테스트 4/4. 새 비용 절감치는 미측정이다. |
| A15 작업 보드 벤치마크 | 기존 한정된 합성 수치와 조건을 유지했다. 이번 성능 비교는 없다. |
| A16 Shadow 실행 DAG | 기본 off인 별도 실험 경로를 확인했다. |
| A17 삼자 근거 판정 | 별도 디버그 호출 경계를 확인했다. |
| A18 재시작 영수증 | 내구성 저장의 경계는 확인했다. 파일 크기 증가에 따른 비용은 미측정이다. |

추가로 확인한 구현은 **물리 간선의 정방향·순서·원본 리비전·청크를 답변 주장 후보에 결합하는 signed witness**다. 자체 합성 주입/교체 등에 대한 사례 **13/13**을 확인했다. 기존 A03/A06의 하위 설계로 연결하며 실제 최종 승인에는 323의 미수락을 적용한다. [기존 자산 상세](TECHNICAL_ASSETS.ko.md) · [실행 인덱스](EVIDENCE_INDEX.ko.md)

### 기존 문제 16개

| ID | 상태 | 근거 또는 남은 조건 |
| --- | --- | --- |
| I01 | 공개 후보 확인 | 어댑터 단독의 공개 JAR 빌드, 로컬 정확 OAuth 호출을 각각 확인. |
| I02 | 공개 후보 확인 | 복제 URL 토큰과 BFF origin 해석을 확인. |
| I03 | 해결 | 실제 압축 블록을 사용하는 독립 검사 16/16. |
| I04 | 해결 | 승격 원본과 정확한 URL·첨부 리비전 결합 검사 통과. |
| I05 | 부분 | 기존 수정 보존, Spring 브라우저 계보·복원 관련 Node 30/30. 이번 실제 그래프 요청의 정확 인용은 미수락. |
| I06 | 미해결 | 실제 323에서 완성 경로/두 간선/검증 이후 이력을 한 요청에 연결하지 못했다. |
| I07 | 미해결 | 이력의 설정 폴백과 실제 관측 모델의 구분이 남는다. |
| I08 | 부분 | 전역 off와 요청 예산 분기를 확인했다. 분해 기본 활성화 변경은 근거 부족이다. |
| I09 | 미해결 | 가중 RRF의 검색원/갈래 정의와 순열 검증이 필요하다. |
| I10 | 부분 | 정상 포인터 복원, Next 이력 표시, 정확 종료를 검증했다. 서버 저장의 부분 실패가 남는다. |
| I11 | 부분 | SSE 커서와 종료/취소를 보강했다. 그래프 실행 슬롯 반환과 공급자 TTFT는 남는다. |
| I12 | 부분 | 활성 `ChatWorkflow` 근거를 단위 검증했다. 레거시의 삭제 근거는 없다. |
| I13 | 부분 | 깨끗한 Java/Next 빌드, 로컬 HTTP 확인. 공급자 설정 없이 공개 Java 시작은 별도 벡터 검색기의 필수 속성에 막힌다. 외부 CI와 POSIX 실행은 미검증. |
| I14 | 부분 | G2 예산 7/7. 상태 조회 후 최소값 경계는 미정이다. |
| I15 | 공개 후보 확인 | 파일 단위 허용 목록과 추가 행의 자격 증명 패턴 건수 0 확인. |
| I16 | 미해결 | 영수증 크기별 쓰기 추이, 다중 프로세스 동작을 측정하지 못했다. |

### 독립 평가와 공개 순서

SOL-05는 같은 배점에서 수정 전 **74/100**, 최종 **81/100**으로 평가했다. 아키텍처 12→12/15, 검색 11→12/15, GraphRAG 10→12/15, 오케스트레이션 8→9/10, 유지보수 7→7/10, 재현성 10→12/15, 장애·무결성 8→9/10, 접근성 8→8/10이다. GraphRAG 가점은 전달 계보와 답변별 이력의 개선에 해당한다. 실제 323은 미수락이다.

SOL-01은 생성자와 소스셋, SOL-02는 조회·압축·검증 단계, SOL-03은 지정 종료와 BFF 재생 위치, SOL-04는 Next 종료 반례, SOL-05는 독립 RED/GREEN 및 최종 채점을 담당했다. 초기 관리 큐는 일부 요청을 대체 경로로 보내고 결과를 회수하지 못했다. 원 실행 ID를 보존하고 네이티브 전용 복구 ID를 연결했다. 모델 확인, 반환, 수락 및 보류 사유는 [Devin 정확 ID별 영수증](../../var/astra-local-engineering-20261208/devin-exact-receipts.json)에 기록했다.

공개 후보의 적용 순서는 **01 Java 어댑터 → 02 Next → 03 한국어 README**다. 공급자 없이 시작하는 **01b**는 빌드·소스 검토를 통과했고 별도 벡터 빈의 기동 검증이 남는다. **04 Java 근거 변경**은 기존 로컬 작업트리의 정확한 변경 전 파일 기준이다. 기존 인용 공개 후보와 대조한 뒤 서버·브라우저를 함께 검증한다. 기존 [인용 후보와 복원 시연](../ops/astra-interview-citations-20261208/REPORT.ko.md)은 보존했다. 공개 패치는 허용된 소스·테스트·README 파일로 구성했다. 이번 수정과 검증은 로컬에 남겼다. [SHA-256 및 대상 명세](../../var/astra-local-engineering-20261208/publish/manifest.json)

## 2026-12-09 · 공개 Java 기동과 GraphRAG 후속 수락

공개 Java 후보는 공급자 자격 증명 없이 격리 기동했다. 실제 SOL 6.2 요청은 323의 **3/7**에서 324의 **4/7**로 바뀌었다. 324는 승인 본문을 소유자 이력에서 복원했으며, 두 주장의 인라인 인용과 독립 자료의 전달은 미수락이다. SOL-05의 동일 기준 평가는 **81→83/100**이다.

### 소스와 검증

| 정의 | 변경과 관측 |
| --- | --- |
| [`Neo4jKnowledgeGraphClient.lookupSeededSources` 및 Cypher](../../main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java) | 제한된 원본·전문 조회에서 명시된 두 활성 노드의 이름을 결합한다. 같은 탐색 범위에서 두 끝점을 순서대로 연결하는 물리 경로가 유일할 때 해당 후보의 대안을 평가한다. 원본 리비전·청크, 기존 순위·한도 및 후속 원본 권한 검사를 유지했다. [격리 RED](../../var/astra-local-engineering-20261209/run-6jmk4xpm/receipt.json) · [GREEN 5개 대조](../../var/astra-local-engineering-20261209/run-3roch76o/receipt.json) |
| [`DynamicContextCompressor.composeForPrompt`](../../main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java) · [`SeededGraphWitness`](../../main/java/com/example/lms/service/rag/handler/SeededGraphWitness.java) · [`ChatWorkflow`](../../main/java/com/example/lms/service/ChatWorkflow.java) | 현재 소유자·세션·동의 범위의 서명된 증거를 기준 선택과 최종 선택에 전달한다. 하나의 완성 경로 또는 기준 선택에 이미 있는 유일한 공통 간선의 독립 원문을 기존 행 수·문자 한도 안에서 유지한다. 범위가 없거나, 후보가 모호하거나, 교체가 반증이나 한도를 훼손하면 해당 선택을 유지한다. 12→8→5 대조에서 렌더링 원문은 기존 1/2, 후보 2/2, 범위 없는 후보 1/2였다. [동일 입력 대조](../../var/astra-local-engineering-20261209/compression-paired.json) |
| [`HybridRetriever`](../../main/java/com/example/lms/service/rag/HybridRetriever.java) · [`DynamicRetrievalHandlerChain`](../../main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java) · [`ChatWorkflow`](../../main/java/com/example/lms/service/ChatWorkflow.java) | 기본 활성 세 빈의 `pinecone.index.name` 주입을 선택적으로 해석한다. 명시 값, Pinecone 선택 조건과 어댑터의 호출 전 검사는 유지한다. 원래 실패를 지나 두 번째 기동에서 `GPTService`의 필수 URL 오류가 처음 관측됐다. [두 번째 기동 영수증](../../var/astra-local-engineering-20261209/public-boot/runtime.json) |
| [`GPTService.chatCompletion`](../../main/java/com/example/lms/service/GPTService.java) · [`PromptService.getSystemPrompt`](../../main/java/com/example/lms/service/PromptService.java) | URL과 시스템 프롬프트가 비어 있어도 등록된다. 직접 완료 호출은 기존 키 검사와 URL 검사를 통과해야 한다. 시스템 프롬프트는 DB에 저장한 값과 명시 설정의 우선순위를 유지한다. 공개 기준 소스에서 Java 17 컴파일·JAR·LangChain4j 1.0.1 검사를 통과했다. `local,verification`에서 JAR `bae47ec6b3d1`의 상태 HTTP 200·UP, 정적 자산 2개, 모델 픽스처 요청 0 및 프로세스 정리를 확인했다. [빌드](../../var/astra-local-engineering-20261209/public-java-config-build.log) · [소스 결합 기동 영수증](../../var/astra-local-engineering-20261209/public-clean/health-astra-cc17333e9db3/runtime.json) |

긍정 검토는 323에 존재했던 순방향 물리 경로와 독립 원문 소실을 각각 재현했다. 부정 검토는 시드의 순위를 방향으로 해석하거나 모든 그래프 점수를 높이면 역방향·다중 경로 또는 독립 원문 교체를 허용할 수 있음을 확인했다. 반례는 같은 간선의 다른 원문, 범위 미부여, 역방향, 이중 경로 및 다른 범위였다. 중립 검토는 명시 끝점과 범위가 확인된 지원만 기존 한도 안에 남기는 변경을 채택했다. [조회 검토](../../var/astra-local-engineering-20261209/graph-three-way.json) · [압축 검토](../../var/astra-local-engineering-20261209/compression-three-way.json)

### 실제 요청별 최초 손실

| 요청 | 검증된 최초 경계 |
| --- | --- |
| D 118 | 실제 초안과 검증 입력의 인접 인용이 검증 출력에서 소실됐다. [D 영수증](../ops/astra-interview-citations-20261208/REPORT.ko.md) |
| E 122 | 조회에서 필요한 두 간선을 확보하지 못했다. [E 영수증](../ops/astra-closeout-20261208/REPORT.ko.md) |
| 323 | 저장 그래프의 정확한 물리 경로는 타깃 청크 확장에 2행으로 도달했다. 이전 쿼리는 소스별 선택 뒤 0행이었다. 같은 저장본과 8개 시드를 사용한 두 점수 대조에서 후보는 순방향 끝점으로 대안 2행, 미지정·역방향으로 0행을 반환했다. 당시 실제 압축에서는 두 번째 간선이 12→8, 첫 번째가 8→5에서 사라졌다. 보존된 시드 점수를 재구성한 조회 검증이다. [이전 조회](../../var/astra-local-engineering-20261209/archive-323.log) · [후보 조회](../../var/astra-local-engineering-20261209/archive-323-candidate.log) · [당시 압축](../../var/astra-local-engineering-20261208/live/official/stages-323.json) |
| 324 | 첫 간선이 두 조회의 대표 결과와 서명된 압축 입력에서 0건이었다. 두 번째는 서명된 입력 2건 중 1건이 남았다. 복구 자료 원문은 압축 전 1건, 후 0건이었다. 당시 관측기는 조회 대안 경로와 끝점 결합 순서를 기록하지 않았다. [요청 측정](../../var/astra-local-engineering-20261209/live/official/graph-candidate-runtime-324.json) |

324의 종료 저장본은 사전 관계 48개에 18개가 더해진 상태였다. 종료본에서는 대표 경로가 탐색 67개 중 상위 64개 밖이었고 두 개 이상의 순방향 물리 경로가 있었다. 작업용 복사본에서 고유한 사전 관계 튜플 48개에만 제한하고 종료본 속성과 청크 연결을 사용하자, 탐색 31개 안에 기대 경로가 들어왔다. 기존 후보와 한도 우회 후보 모두 순방향에만 동일한 대안 4개를 반환했다. 실제 요청에서 한도가 원인이었다는 근거가 확보되지 않아 추가 한도 변경은 적용하지 않았다. [종료본](../../var/astra-local-engineering-20261209/archive-324-cap-diagnostic.log) · [사전 관계 대조](../../var/astra-local-engineering-20261209/archive-324-preturn-v1.log) · [한도 후보 대조](../../var/astra-local-engineering-20261209/archive-324-preturn-cap.log)

요청 324의 요청 지문은 `7a7d80f3ffed`, 소스가 결합된 JAR는 `bd3e608aa98e`다. 일반 로그인과 소유 세션으로 실제 `gpt-6.2-sol`을 사용했다. 한 사용자 요청에서 5개 전송이 HTTP 200으로 종료됐다. 승인 본문을 동일하게 복원했으나, 공급자 초안에 두 방향·자료가 함께 전달되지 않았다. 실제 비용은 미관측이다. 보강된 수락기는 채택된 압축 순서의 독립 원문 두 개와 검증기가 실제 소비한 문서 인용을 요구한다. 기존 관측기에 그 결합 자료가 없어 해당 게이트는 닫혀 있고 324는 **4/7**이다. [엄격 수락 영수증](../../var/astra-local-engineering-20261209/live/official/strict-acceptance-324.json) · [직접 관측 조건과 대조](../../var/astra-local-engineering-20261209/live/official/strict-acceptance.py)

325 오프라인 대조는 동일 JAR의 새 합성 원본을 적재해 조회 대안 1개, 두 간선의 원본 권한을 확인한 대안 1개, 검색 결과에 서명된 완성 경로 1개를 확인했다. 외부 공급자 및 로컬 모델 픽스처 호출은 0건이다. 이 검사는 요청 전 물리 간선 목록만 확인하던 계측을 보완한다. 324의 실제 수락 점수는 4/7로 유지한다. [325 사전 대조](../../var/astra-local-engineering-20261209/offline/official/graph-offline-admission-runtime-325.json)

327은 같은 합성 질문을 일반 로그인으로 루프백 `/chat`에 제출했다. 활성 검색에서 문서 시드 5개가 들어왔고, 재랭킹과 압축 입력에 완성 경로가 없었다. 압축 12→5에서 정확한 첫 간선은 1→0, 둘째 간선은 2→0, 독립 복구 자료는 1→0이었다. 로컬 프롬프트 바인더의 자료에도 두 간선이 함께 없었다. 브라우저 HTTP 200과 요청 일치는 확인했고 모델 응답과 이력의 증거 복원 수락은 부여하지 않았다. 326의 오프라인 실행기는 OAuth 차단으로 종료됐고, 그 분기를 제거한 327은 외부 제공자 호출 0건과 소유 프로세스 정리를 확인했다. [327 서버 단계](../../var/astra-local-engineering-20261209/offline-chat-retry/official/graph-offline-admission-runtime-327.json) · [327 브라우저](../../var/astra-local-engineering-20261209/offline-chat-retry/official/graph-offline-admission-browser-327.json)

328은 같은 JAR과 질문으로 문서 시드 0개가 관측된 별도 루프백 요청이다. 두 홉 조회의 대표 결과에서 정확한 경로 1건을 찾아 서명된 상태로 투영했다. 압축에서 정확한 첫 간선은 3→1, 둘째는 1→1, 독립 복구 자료는 1→1이었고 로컬 프롬프트에 두 간선이 남았다. 327과 328은 같은 합성 문서를 새로 적재한 별도 세션이다. 문서 시드 수의 차이는 관측됐으며 그것만으로 324나 327의 원인을 확정할 수 없다. 328의 공급자 호출은 0건이다. [328 조회→프롬프트](../../var/astra-local-engineering-20261209/offline-graph-stages/official/graph-offline-admission-runtime-328.json)

### 후속 평가와 공개 후보

신규 확인은 선택 Java **21/21**, 세 Spring·BFF Node 스위트 **46/46**, 실제 Neo4j 쿼리 대조 **5개**, 독립 원문 보존 대조, 공개 Java 기동이다. 앞 절의 67/67, 16/16, 30/30, 57/57, 24/24, 6/6, 7/7 및 4/4는 기존 영수증에 귀속된다. 이전 D06 미수락과 이번 D10의 지정 종료 6/6은 각자의 실행 ID로 구분했다. [새 Java 로그](../../var/astra-local-engineering-20261209/local-java-tests-v2.log) · [Devin 역할별 실행과 수락](../../var/astra-local-engineering-20261209/devin-exact-receipts.json)

Devin은 20개 역할의 원 ID와 복구 ID를 다시 대조했다. 직전 기록은 지정 모델 시작 9개, 반환 및 관리 수락 각각 8개였다. D05 복구의 `SWE-2.1 Max` 반환과 관리 수락까지 회수해 현재 확인한 시작·반환·관리 수락은 각각 12개다. D12는 원래 전달 상태가 불명확하고, 일곱 역할의 최근 복구가 `runlock_scope_unconfirmed`에서 멈췄다. 대체 경로는 네이티브 집계에서 제외했다. [실행별 영수증](../../var/astra-local-engineering-20261209/devin-exact-receipts.json)

SOL-01은 동일 입력의 압축 반례, SOL-02는 방향과 조회 경계, SOL-03은 공개 빈의 기동 의존성, SOL-04는 Spring·BFF·Chromium 경계, SOL-05는 독립 수락과 채점을 검토했다. SOL-05 점수는 아키텍처 12/15, 검색 12→13/15, GraphRAG 12/15, 오케스트레이션 9/10, 유지보수 7/10, 재현성 12→13/15, 장애·무결성 9/10, 접근성 8/10이다.

D05의 코드 검토는 같은 원본·리비전·locator를 공유하는 다른 청크의 융합 충돌 가능성을 찾았다. 대안 경로의 투영은 승인된 타깃과 locator를 보존한다. 동일 locator를 공유하는 두 청크에 대한 재현 검사가 남아 있어 융합 계약은 이번 후보에서 변경하지 않았다. [겹침 처리와 융합 키](../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java#L194) · [D05 검토](../../data/agent-handoff/devin-sub/20261209-003817-d05-native-recovery-graph-attrib-36cab1/result.md)

기술 자산 18개 중 [A03 관계 탐색](TECHNICAL_ASSETS.ko.md#a03)은 동일 저장본의 정방향 대조를, [A05 근거 압축](TECHNICAL_ASSETS.ko.md#a05)은 범위 부여·미부여 원문 대조를 추가했다. [A06 답변별 계보](TECHNICAL_ASSETS.ko.md#a06)는 승인 본문의 같은 소유자 복원을 확인했고 관계의 인라인 귀속은 열려 있다. 기존 16개 이슈 중 I13의 공개 Windows 격리 기동은 해결했고, I06은 실제 4/7로 부분 수락이며, I03과 I15에는 관련 회귀·파일 지문을 덧붙였다. 그 외 상태는 앞 절의 기준을 따른다.

공개 기준 `1dc7f554accc275affe8a57f676e832f5fb0a7eb`에서 **01 어댑터 → 01b·01c 선택적 주입 → 02 Next → 03 한국어 README** 순으로 후보를 묶었다. 기존 복원 GIF, 포트폴리오 진입점, 30초·3분·10분 읽기 경로를 보존했다. 로컬 기준 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`의 **05 그래프·압축 검토 후보**는 실제 경로·인용 수락이 열린 상태여서 로컬 후보로 유지한다. 공개 후보의 소스별 SHA-256과 적용 검사 결과를 기록했다. 운영 승격과 원격 GitHub 반영은 수행하지 않았다. [후보 매니페스트](../../var/astra-local-engineering-20261209/publish/manifest.json)

기존 11개 조건 중 이번에 닫힌 항목은 자격 증명 없는 공개 Java 기동이다. 실제 GraphRAG 7/7과 Devin 관리 수락 20/20은 열려 있어 집계는 9/11이다. GraphRAG의 다음 실제 제출은 동일 요청에서 승인된 두 간선의 원본, 채택된 압축 결과의 독립 locator, 모델 전송과 검증기에 소비된 인용을 묶어서 관측할 수 있을 때 진행한다. Devin은 D12의 기존 전달과 일곱 복구 실행의 범위 판정이 확인될 때 기존 ID에서 재개한다.
