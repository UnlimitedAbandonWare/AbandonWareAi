# AbandonWareAi

**웹 검색·문서 근거·관계 탐색을 결합한 Java 기반 RAG 채팅 서비스**

AbandonWareAi는 질문 의도에 맞춰 필요한 근거를 검색하고, 본문 인용부터 요청별 실행 기록(Trace)까지 연결해 보여주는 RAG 채팅 애플리케이션입니다. 모든 질문을 동일한 파이프라인으로 처리하지 않고 직접 답변, 웹·문서 검색, 관계 기반 탐색 중 적절한 경로를 동적으로 선택하며, 사용자가 답변 출처와 내부 처리 과정을 직접 눈으로 확인할 수 있도록 설계했습니다.

기본 채팅 화면은 Spring Boot 서버의 `/chat`에서 제공하며, `frontend/` 디렉터리에 별도로 실행할 수 있는 Next.js BFF와 채팅 콘솔이 포함되어 있습니다.

[웹 채팅 데모](https://abandonwareai.kro.kr/chat) · [설치 및 실행](#설치-및-실행) · [주요 코드 위치](#주요-코드-위치) · [엔지니어링 포트폴리오](portfolio/README.md)

## 설계 배경

- **근거와 본문의 명확한 연결**: 검색 결과를 단순 참고용 문맥으로 넘기지 않고 인용 가능한 근거로 추려내어, 답변 본문의 인용 위치와 실제 출처를 매핑합니다.
- **질문별 동적 검색 라우팅**: 최신성 요구 여부, 외부 검색 필요성, 관계 탐색 여부에 따라 검색 경로와 작업 범위를 다르게 선택합니다.
- **요청 단위의 실행 추적**: 검색 단계, 채택된 모델, 폴백(대체 경로) 사유, 취소 및 저장 상태를 요청별 실행 기록으로 남겨 문제 원인을 빠르게 파악할 수 있습니다.

핵심 로직은 [검색 경로 정책][route], [채팅 워크플로][workflow], [답변별 실행 기록][trace]을 중심으로 구현되어 있습니다.

## 주요 기능

| 기능 | 설명 |
| --- | --- |
| 웹 채팅 | 질문 전송, SSE 스트리밍 응답·진행 상태 표시, 생성 중지, 이전 대화 조회 및 복원 |
| 동적 검색 라우팅 | 정책에 따라 `DIRECT_ANSWER`, `LITE_RAG`, `WEB_SEARCH_RAG`, `GRAPH_RAG`, `HYBRID_AGENTIC_RAG` 중 경로 선택 |
| 근거 검색 및 재정렬 | 웹 검색, 벡터·문서 검색, 관계 탐색 결과를 결합하고 순위 재정렬(Reranking) 수행 |
| 첨부 문서 질의 | 업로드된 파일의 소유권과 세션 범위를 검증한 뒤 답변 생성 문맥에 반영 |
| 출처 및 인용 탐색 | 본문에 직접 인용된 출처와 참고 자료를 구분하고, 인용 위치와 원본 출처를 연결해 표시 |
| 실행 지도 및 트레이스 | 실제 수행된 검색·처리 단계, 요청·실행 모델 정보, 폴백 경로와 사유를 답변 단위로 시각화 및 저장 |
| 조건부 GraphRAG | 설정, 남은 처리 예산, 원본 접근 권한이 충족될 때 초기 검색 결과를 기점으로 관계 근거 확장 |

> **참고**: 각 검색 경로는 라우팅 정책상의 선택지이며, 모든 질문에서 전체 검색기나 복수의 에이전트가 항상 실행되지는 않습니다. 또한 화면의 '출처 연결 그래프'는 인용 관계를 보여주는 UI 기능이며, 실제 백엔드 GraphRAG 실행 여부는 실행 기록(Trace)에서 별도로 구분됩니다. ([검색 정책][route] · [관계 탐색][graph] · [출처 표시 UI][evidence-ui])

음성 입력과 스마트 글래스 등 기기별 입출력 어댑터(Meta Ray-Ban Display, Even G2 등)도 코드에 포함되어 있으며, 실기기 연동 시에는 별도의 외부 서비스 및 기기 설정이 필요합니다.

## 화면 구성 및 사용 흐름

![채팅 초기 화면에 사용되는 RAG 구조 안내](main/resources/static/assets/chat/rag-orchestration.svg)

1. `/chat`에 접속해 새 대화를 열고 사용할 모델과 응답 옵션을 선택합니다.
2. 질문을 입력합니다. 문서 기반 질의가 필요하면 파일을 함께 첨부합니다.
3. 답변이 스트리밍되는 동안 실시간 처리 단계를 확인하거나, 필요할 때 요청을 중지할 수 있습니다.
4. 응답이 완료되면 인용 출처와 실행 지도를 펼쳐 실제로 거친 검색·처리 단계를 확인합니다.
5. 사이드바의 대화 기록에서 이전 답변과 연결된 출처를 다시 열어볼 수 있습니다.

질문 예시:

> 첨부한 두 문서에서 서로 다른 주장을 찾아 비교하고, 각 주장의 근거 구절을 인용해 주세요.

## 아키텍처 및 요청 처리

채팅 요청은 `ChatApiController` → `ChatService` → `ChatWorkflow` 순으로 전달됩니다. 워크플로에서 필요한 검색기를 호출해 후보 근거를 모으고 순위를 결합·재정렬한 뒤, 프롬프트를 구성해 모델을 호출합니다. 응답 생성 후에는 인용 및 공개 출처를 정리해 대화 내역·실행 기록과 함께 저장하며, 검색이 필요 없는 일반 대화는 검색 단계를 건너뜁니다. ([API 진입점][stream] · [서비스][service] · [워크플로][workflow])

| 설계 포인트 | 구현 방식 |
| --- | --- |
| 이기종 검색 점수 결합 | 서로 다른 검색기의 결과를 RRF(Reciprocal Rank Fusion) 계열로 묶고, 설정에 따라 가중 결합·재정렬을 수행합니다. |
| 탐색량과 응답 시간 제어 | 질문 의도, 외부 API 가용성, 타임아웃·요청 예산을 검색 범위와 모델 라우팅에 반영합니다. |
| 근거 데이터 접근 경계 | 첨부 파일과 그래프 근거 조회 시 소유자, 세션, 원본 식별자 및 리비전을 확인해 권한 경계를 유지합니다. |
| 요청 생명주기와 취소 | 생성, 저장, 최종 전달, 취소 상태를 분리하며, 요청 취소 시 해당 세션과 실행 토큰 일치 여부를 검증합니다. |
| 실행 기록 분리 | 요청 시점의 설정과 실제 실행된 결과를 구분해 남기고, 외부에 노출되는 트레이스에는 허용된 필드만 선별합니다. |

관련 코드: [순위 결합][fusion] · [모델 라우터][router] · [그래프 권한 검증][graph] · [취소 핸들러][cancel] · [공개 트레이스][trace]

## 기술 스택

| 영역 | 기술 | 용도 |
| --- | --- | --- |
| 백엔드 | Java 17, Spring Boot 3.3.4 | 채팅 API, 워크플로 처리, 보안, 데이터 접근 및 운영 엔드포인트 |
| LLM·RAG 연동 | LangChain4j Core/OpenAI 1.0.1 | 모델 호출, 검색 문맥 조립 및 프롬프트 구성 |
| 검색·순위 결합 | Lucene 9.10.0, Nori, Weighted RRF | 텍스트 색인·한국어 형태소 분석 및 검색 후보 순위 결합 |
| 데이터·캐시 | Spring Data JPA, H2, MySQL Connector/J, Caffeine·Redis | 프로필별 영속성 관리 및 로컬·분산 캐시 |
| 검색 확장 (선택) | Pinecone, Neo4j, ONNX Runtime | 외부 벡터·지식 그래프 검색 및 로컬 모델 기반 재정렬 |
| 기본 웹 UI | Spring 템플릿, Vanilla JS, CSS | `/chat` 화면의 스트리밍·인용 그래프·실행 지도 렌더링 |
| Next.js BFF (선택) | Next.js 16.2.10, React 19.2.7 | Spring API 중계용 BFF 및 독립 채팅 콘솔 |
| 빌드·테스트 | Gradle Wrapper 8.7, JUnit Platform, Node.js | 빌드 패키징, 백엔드 단위·계약 테스트 및 프런트엔드 스크립트 검증 |

참고 설정: [build.gradle.kts][build] · [gradle-wrapper.properties](gradle/wrapper/gradle-wrapper.properties) · [frontend/package.json][frontend-package]

로컬 임베딩용 MiniLM 의존성은 `1.0.1-beta6` 버전으로 선언되어 있으며, 외부 벡터 DB·그래프 DB·ONNX 재정렬 기능은 관련 설정과 리소스가 준비된 환경에서 활성화됩니다.

## 설치 및 실행

### 사전 준비

- **필수**: Git, JDK 17 (`JAVA_HOME` 환경 변수 설정)
- **Windows 런처 사용 시**: Python 3, Windows PowerShell
- **Next.js BFF 및 UI 테스트 실행 시**: Node.js, npm ([Next.js 공식 요구 사양](https://nextjs.org/docs/app/getting-started/installation) 참고)

### 클론 및 빌드

저장소 루트 디렉터리에서 아래 명령을 실행합니다.

```powershell
git clone [https://github.com/UnlimitedAbandonWare/AbandonWareAi.git](https://github.com/UnlimitedAbandonWare/AbandonWareAi.git)
cd AbandonWareAi
java -version
.\gradlew.bat --no-daemon --console=plain :compileJava :bootJar
```

Java 소스는 `main/java`, 리소스는 `main/resources` 아래에 있습니다. Gradle 프로젝트 구성은 루트의 `settings.gradle`을 기준으로 동작합니다. ([소스 경로 선언][source-sets] · [Gradle 설정](settings.gradle))

### 환경 변수 설정

`.env.example`에서 설정 키 목록을 확인할 수 있습니다. 단순히 `.env` 파일을 생성하는 것만으로는 모든 실행 경로에 자동 주입되지 않으므로, 실행하는 셸의 환경 변수나 런처 로컬 설정에 맞게 값을 등록해 주세요.

| 구분 | 주요 환경 변수 | 비고 |
| --- | --- | --- |
| 서버·프로필 | `SERVER_PORT`, `SPRING_PROFILES_ACTIVE` | 실행 포트 및 활성 프로필 지정 |
| 기본 LLM 연결 | `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_CHAT_MODEL`, `LLM_API_KEY` | 커스텀 모델 서버 또는 기본 라우팅 사용 시 |
| OpenAI API | `OPENAI_API_KEY` | OpenAI 직접 호출 경로 사용 시 |
| ChatGPT OAuth | `CHATGPT_OAUTH_ENABLED`, `CHATGPT_OAUTH_CREDENTIALS`, `CHATGPT_OAUTH_MODELS` | 로컬 OAuth 인증 정보 및 허용 모델 목록 |
| Naver 검색 | `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`, `NAVER_KEYS` | Naver OpenAPI 웹 검색 연동 시 |
| Brave 검색 | `BRAVE_API_KEY`, `BRAVE_API_KEY_FREE` | Brave Search API 연동 시 |
| Neo4j 연동 | `RETRIEVAL_KG_NEO4J_ENABLED`, `RETRIEVAL_KG_NEO4J_URI`, `RETRIEVAL_KG_NEO4J_USER`, `RETRIEVAL_KG_NEO4J_PASSWORD` | 지식 그래프 검색 활성화 시 |
| 데이터베이스 | `LMS_DB_URL` | `meta-display` 프로필의 기본 H2 경로 변경 시 |
| 음성 인식 | `DEEPGRAM_API_KEY`, `DEEPGRAM_API_KEY_SECONDARY` | Deepgram 기반 음성 입력 사용 시 |
| Next.js BFF | `RAG_BACKEND_URL` | Next.js 프런트엔드가 바라볼 Spring 백엔드 주소 |

상세 설정 파일: [application.yml](main/resources/application.yml) · [application-llm.yaml](main/resources/application-llm.yaml) · [application-meta-display.yml][meta-config] · [Brave API 키 가이드](docs/kb/BRAVE_SEARCH_API_ENV.md) (Pinecone, Redis 등 선택 모듈은 각 어댑터 및 프로필 설정 참고)

API 키, OAuth 인증 파일 등 민감한 정보는 Git에 커밋되지 않도록 주의하세요.

### 1) Spring Boot 단독 실행

```powershell
.\gradlew.bat --no-daemon :bootRun
```

별도 옵션을 주지 않으면 `local` 프로필과 `8080` 포트로 실행되며, `http://127.0.0.1:8080/chat`으로 접속할 수 있습니다.

### 2) Windows 런처 실행 (`meta-display` 프로필)

```powershell
.\Start-RAG.bat -CheckOnly
.\Start-RAG.bat
```

`Start-RAG.bat`는 런타임 환경과 빌드 산출물 상태를 점검한 뒤 `meta-display` 프로필로 애플리케이션을 띄우는 운영 스크립트입니다. 처음 실행할 때는 `-CheckOnly` 옵션으로 환경 상태를 먼저 점검해 보세요(서버 기동 전에는 미실행 상태로 표시되는 것이 정상입니다). 실행 상태 정보는 `var/rag-launcher/LATEST.json`에 기록되며, 종료할 때는 `.\Close-RAG.bat`를 사용합니다. ([런처 스크립트][launcher])

| 항목 | 설정값 (`meta-display` 기준) |
| --- | --- |
| 웹 채팅 | `http://127.0.0.1:18180/chat` |
| 관리 엔드포인트 (Actuator 등) | `127.0.0.1:18181` |
| Netty 포트 | `18182` |
| 기본 DB | 파일 기반 H2 (`./var/meta-display-db/lmsdb`) |

> **스트리밍 인증 참고**: 관리형 `/api/chat/stream` 엔드포인트에는 ChatGPT OAuth 인가를 요구하는 경계 로직이 포함되어 있습니다. 일반 API 키만 등록한 경우 화면은 열리더라도 스트리밍 생성이 제한될 수 있으므로 동기 API와 스트리밍 경로의 인증 조건을 각각 확인해야 합니다. ([스트림 인가 코드][oauth-boundary])

### 3) Next.js BFF 실행 (선택)

Spring 서버를 먼저 띄운 뒤 새 터미널에서 실행합니다. 아래는 `18180` 포트로 띄운 백엔드에 연결하는 예시입니다(기본값은 `http://127.0.0.1:8080`).

```powershell
cd frontend
$env:RAG_BACKEND_URL = "[http://127.0.0.1:18180](http://127.0.0.1:18180)"
npm install
npm run dev
```

실행 후 `http://127.0.0.1:3000/chat`으로 접속합니다. 프로덕션 빌드 및 테스트용으로 `npm run build`, `npm start`, `npm test` 스크립트도 구성되어 있습니다. ([package.json][frontend-package] · [BFF 구현][bff])

## 프로젝트 구조

| 경로 | 설명 |
| --- | --- |
| `main/java/com/example/lms/` | 채팅 API, 워크플로, 검색, 인용 처리, 모델 라우팅, 데이터 저장 |
| `main/java/ai/abandonware/nova/` | 검색 보조, 실행 예산 관리 및 오케스트레이션 지원 모듈 |
| `main/resources/templates/` | `/chat`을 포함한 서버 사이드 템플릿 |
| `main/resources/static/` | 프런트엔드 JS, CSS 및 다이어그램 에셋 |
| `main/resources/application*` | 기본 설정 및 프로필별 YAML 파일 |
| `frontend/` | Next.js BFF 및 별도 채팅 콘솔 |
| `src/test/java/` | 백엔드 단위 테스트 및 계약 테스트 |
| `scripts/` | Windows 실행·진단 스크립트 및 프런트엔드 검증 도구 |
| `configs/`, `docs/` | 라우팅 명세, 설정 레퍼런스 및 개발·운영 문서 |
| `portfolio/` | 아키텍처 의사결정 및 트러블슈팅 정리 문서 |
| `app/` | Gradle 구성상 포함된 빈 서브모듈 (실제 서비스 코드는 루트 `main/`에 위치) |

## 주요 코드 위치

핵심 흐름을 따라갈 때 참고할 수 있는 주요 클래스 위치입니다(커밋 `edfae60` 기준).

| 기능 | 진입점 |
| --- | --- |
| 채팅 스트리밍 API 진입 | [`ChatApiController.chatStream()`][stream] |
| 서비스 → 워크플로 위임 | [`ChatService.continueChat()`][service] → [`ChatWorkflow.continueChat()`][workflow] |
| 질문별 검색 경로 결정 | [`DynamicRagRoutePolicy`][route] |
| 검색 결과 순위 결합 (RRF) | [`WeightedReciprocalRankFuser.fuse()`][fusion] |
| 조건부 지식 그래프 확장 | [`KnowledgeGraphHandler.expandSeeded()`][graph] |
| 정책 기반 모델 라우팅 | [`PolicyBasedModelRouter.routeMain()`][router] |
| 스트리밍 요청 취소 처리 | [`ChatCancellationCommandHandler`][cancel] |
| 답변별 실행 트레이스 DTO | [`AnswerExecutionTrace`][trace] |
| Next.js BFF 프록시 처리 | [`frontend/src/lib/bff.js`][bff] |

## 테스트

저장소 루트에서 아래 명령으로 Java 테스트를 실행합니다. 일반 단위 테스트(`:test`)와 서브시스템 계약·보안·UI 검증 태스크가 분리되어 있으므로 전체 확인 시에는 함께 실행해 주세요. ([테스트 태스크 설정][test-tasks])

```powershell
.\gradlew.bat --no-daemon --console=plain :compileTestJava
.\gradlew.bat --no-daemon --console=plain :test
.\gradlew.bat --no-daemon --console=plain :crossSubsystemContractTest :gatewaySecurityTest :chatUiTest
```

테스트 결과 리포트는 `build/reports/tests/<태스크명>/index.html`에 생성됩니다.

채팅 UI의 스트림 계약 및 오케스트레이션 상태 검증 스크립트는 Node.js로 실행합니다.

```powershell
node scripts/chat_ui_orchestration_projection_tests.js
node scripts/chat_ui_orchestration_interaction_tests.js
node scripts/chat_ui_stream_contract_tests.js
```

## 참고 및 향후 과제

- 외부 검색(Naver, Brave), LLM, 벡터 DB, 그래프 DB 기능은 각 플랫폼 계정과 활성 프로필 설정이 준비되어야 동작합니다.
- ONNX 재정렬과 그래프 확장 기능은 별도의 모델·인덱스 준비 및 설정 활성화가 필요합니다(예: `rag.graph.seeded-hop.enabled`의 기본값은 `false`입니다. [관련 설정][graph-config]).
- **향후 개선 예정**:
  - 로컬 최소 실행 구성(Quickstart) 및 선택 모듈별 설정 예제 정리
  - 검색 → 근거 전달 → 인용 매핑 → 저장 복원 전 구간에 대한 회귀 테스트 보강
  - 비대해진 컨트롤러 및 워크플로 클래스의 점진적 책임 분리

## 개발 방식 및 기여 안내

이 저장소는 Codex, Devin 등 AI 코딩 에이전트와 협업하며 개발하고 있으며, 에이전트용 작업 지침과 검증 스크립트가 함께 포함되어 있습니다. AI가 제안한 코드라도 실제 소스 동작과 테스트 결과를 직접 대조해 반영하는 것을 원칙으로 합니다.

이슈나 PR을 등록할 때는 아래 내용을 함께 적어주시면 검토에 큰 도움이 됩니다.

- 해결하려는 문제와 재현 조건
- 주요 변경 파일과 영향 범위
- 실행한 테스트 결과 (미실행 항목이 있다면 사유 포함)
- 추가되거나 변경된 환경 변수·설정 조건

Java, Spring Boot, LangChain4j 버전이나 기존 환경 변수 키를 변경할 때는 하위 호환성을 먼저 확인해 주세요.

## 라이선스

이 프로젝트는 [MIT License](LICENSE)를 따릅니다.

[stream]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/api/ChatApiController.java#L2628
[service]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/service/ChatService.java#L59
[workflow]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/service/ChatWorkflow.java#L869
[route]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java#L9
[fusion]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java#L119
[graph]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java#L60
[router]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java#L274
[cancel]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/api/ChatCancellationCommandHandler.java#L27
[trace]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/dto/AnswerExecutionTrace.java#L20
[evidence-ui]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/resources/static/js/chat-evidence-graph.js#L226
[build]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/build.gradle.kts#L160
[source-sets]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/build.gradle.kts#L910
[test-tasks]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/build.gradle.kts#L1018
[frontend-package]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/frontend/package.json#L6
[bff]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/frontend/src/lib/bff.js#L60
[meta-config]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/resources/application-meta-display.yml#L3
[launcher]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/Start-RAG.bat#L94
[oauth-boundary]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/api/ChatApiController.java#L3193
[graph-config]: https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/edfae600b0283b85991ed942258f975c81ad35b9/main/java/com/example/lms/service/rag/kg/SeededGraphProperties.java#L10
