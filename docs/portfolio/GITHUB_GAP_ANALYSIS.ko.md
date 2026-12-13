# GitHub 공개 범위와 방문자 분석

## 커밋과 내용

| 대상 | 커밋 및 트리 | 관찰 |
| --- | --- | --- |
| 로컬 지정 브랜치 | `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` · 트리 `63cb02236c7e2b50ecfdf638c8bb09a79a71e9ee` | 분석 원본이다. |
| 공개 개발 브랜치 | `516adecb5c1880ffadab299c5059823e3bc27992` · 동일 트리 | `rev-list --left-right --count local...publicDev`는 **456 / 324**. 서로의 고유 이력 개수와 동일 트리를 함께 봐야 한다. [개발 커밋](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/516adecb5c1880ffadab299c5059823e3bc27992) |
| 공개 기본 브랜치 `main` | `1dc7f554accc275affe8a57f676e832f5fb0a7eb` · 트리 `c9d765743b3c25c10363a40a4f87a055182add65` | `main...local`의 고유 이력은 **349 / 456**. 트리 비교는 아래 네 경로다. [기본 브랜치 커밋](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/1dc7f554accc275affe8a57f676e832f5fb0a7eb) |

공개 `main`에서 로컬 고정 HEAD 방향으로 비교하면 `.github/workflows/build-error-miner.yml`과 `README.md`가 달라지고 `portfolio/README.md`, `portfolio/RECOVERY.md`가 빠진다. 두 공개 헤드는 원격 ref와 익명 GitHub REST로 재확인했다. 작업트리의 실제 차이는 다음 표와 같이 취급한다.

| 로컬 작업트리의 후보 | 공개 main 상태 | 인계 판단 |
| --- | --- | --- |
| `OpenAiResponsesChatModel.java` 선행 어댑터 | 공개 blob과 다름 | 공개 Java 빌드의 선행 소유 후보. 먼저 검증하고 따로 통합할 대상이다. |
| 그래프 전달 집계, 그래프 JS, 채팅 렌더·이력 및 테스트 | 공개 blob 또는 경로와 다름 | 기존 [인용 후보 검수](../ops/astra-interview-citations-20261208/REPORT.ko.md)에 파일 지문·선택 테스트가 있다. 실제 공개 후보는 공개 base용으로 다시 확인한다. |
| [ChatStreamTerminalLifecycleTest.java](../../src/test/java/com/example/lms/api/ChatStreamTerminalLifecycleTest.java) | 공개·로컬 고정 트리 및 현재 Git 인덱스에 없음 | 종료 페어 단일 발행, 저장 성공, 취소 이후 늦은 오류 등의 합성 사례가 있다. Java 실행은 미관찰이므로 독립 후보로 검증 후 공개한다. |
| [citation-demo.ko.md](citation-demo.ko.md), [walkthrough GIF](citation-history-walkthrough.gif) | 두 고정 트리에 없음 | 문서 3,588바이트·`78daf366f42b`, GIF 245,198바이트·`09fab8d1bb8d`. GIF 메타데이터는 1,170×828, 5프레임, 10.7초로 확인했다. 합성 응답의 인용 클릭·이력 복원 시연 후보로 표시한다. |
| 12월 인용 검수 문서·공개 기준 패치 | 고정 트리에 없음 | 내부 증거로 보존한다. 후보의 허용 경로·합성 자료를 발췌한다. |
| 대상 경로의 기타 추적 변경 | `main`, `src/test`, `docs/portfolio`에서 합산 858개 관측 | 변경·삭제를 포함한 해당 시점의 추적 경로 수다. 이번 감사의 대상은 이름을 확인한 후보와 소스 근거다. |

## 열람 시간별 접근성

| 독자 시간 | 공개 main이 이미 전달하는 것 | 놓치는 부분과 최소 보강 |
| --- | --- | --- |
| 30초 | 프로젝트 목적, 질문별 경로, 요청별 트레이스, 화면 인용 그래프와 백엔드 GraphRAG 구분. | 첫 화면에 **근거 선택 → 인용 클릭 → 같은 답변 다시 열기**를 보여주는 하나의 재생 자료와 대조 결과를 연결한다. [README 첫 화면](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/1dc7f554accc275affe8a57f676e832f5fb0a7eb/README.md#L3) |
| 3분 | RAG SVG, API→서비스→워크플로, 테스트 가능한 BFF 취소/SSE 사례. | BFF 사례 옆에 서버 근거 계보·압축 보존·복원 중 하나를 독립 백엔드 사례로 연결한다. 가중 RRF 링크는 구현과 활성 호출부가 같이 보이게 보강한다. [아키텍처](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/1dc7f554accc275affe8a57f676e832f5fb0a7eb/README.md#L49) · [포트폴리오](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/1dc7f554accc275affe8a57f676e832f5fb0a7eb/portfolio/README.md) |
| 10분+ | 소스 앵커·테스트 명령, ADR, 위키, 인터뷰용 문서 fixture, 11월 문제 해결 사례. | 새 방문자의 독립 clone·build·로컬 HTTP 검증, 최근 실행 결과와 후보 식별자, 시간을 갖고 읽을 계보·복구 사례가 필요하다. README의 역사 링크 16개 고유 대상 중 9개 blob이 `main`과 다르므로 현행 코드 링크를 따로 둔다. 역사 링크는 기준점이 명시돼 있다. [테스트 진입](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/1dc7f554accc275affe8a57f676e832f5fb0a7eb/README.md#L177) |

## 공개 콘텐츠 보유 및 부족

| 영역 | 이미 존재 | 개선 단위 |
| --- | --- | --- |
| README·구조도·RAG 흐름 | 한국어 외부 README, SVG, wiki chat-request-flow·graphrag-kg, architecture/feature-status | README에서 두 링크로 통합 안내한다. 승인·조건·실험 표면과 실패 지점을 요약하는 상세 흐름은 기존 기능 지도에 추가할 수 있다. |
| ADR·설계·장애 사례 | 기존 ADR 2개+템플릿, 11월 문제 해결, public-main 복구 문서, JSON/SQLite 선택 기록 | 현재 압축 검사·그래프 인용의 각 실패 표면을 고정 SHA와 검증 결과에 연결한다. 로컬 전용 과거 영수증을 대신할 합성 사례를 준비한다. |
| 데모·API·실행 | 공개 채팅 연결, API·실행 명령, RAG 인터뷰용 합성 문서·runbook | 계정 없이 수행하는 fixture 경로와 승인된 실제 모델 시연을 따로 구성한다. runbook 내부 포트·후보 상태 가정의 최소 공개판이 필요하다. |
| 테스트·CI·성능 | Gradle/Node 테스트, Gradle 8.7 wrapper 및 lockfile, 두 Actions, 도구용 벤치마크 | 공개 기준 제품 빌드와 선택 JUnit·Node를 CI에 연결한다. 성능 수치에는 실행 경로·반복 수·대상과 제외 범위를 붙인다. [공개 Actions](https://github.com/UnlimitedAbandonWare/AbandonWareAi/actions) |
| 재사용과 탐색성 | BFF 중계, 가중 RRF, 대기열·지문 검사, 독립 Python/JDK 검사 | 어댑터나 모듈을 떼기 전에 각각 입력·출력과 현재 의존성을 한 테스트로 공개한다. 별도 패키지 출판은 변환 비용과 실제 사용 사례를 확인한 뒤 판단한다. |

공개 Actions의 대표 성공은 **Shared project context**다. Build Error Miner는 Python Git 가드와 기존 로그 처리 범위다. 현재 두 정의는 Gradle 제품 빌드·브라우저 수락을 실행하지 않는다. [공개 기본 브랜치 실행](https://github.com/UnlimitedAbandonWare/AbandonWareAi/actions/runs/47991293680) · [개발 브랜치 실행](https://github.com/UnlimitedAbandonWare/AbandonWareAi/actions/runs/47746517036)

[다음 공개 순서](GITHUB_ROADMAP.ko.md) · [기술 분석 목차](GITHUB_CONTEXT.ko.md)
