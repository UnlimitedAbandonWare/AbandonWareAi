# AbandonWareAi GitHub 기술 분석

2026-12-08 KST · 로컬 `codex/owned-runtime-browser-restart`의 시작 HEAD `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` 고정 · Astra 통합 검토

## 공개할 핵심

**AbandonWareAi는 검색한 근거를 모델 입력과 최종 답변에 어떻게 사용했는지, 사용자가 답변을 다시 열었을 때 어디까지 확인할 수 있는지 보여주는 Java RAG 채팅 서비스다.** 이 설명은 검색 단계의 수보다 출처의 권한, 리비전, 인용 상태와 실패 경계를 설명한다. 가장 설득력 있는 세 가지 사례는 다음과 같다.

1. **답변별 출처 계보와 복원.** 같은 `[W1]`이라도 서로 다른 답변과 문서에 귀속된다. 공개 기준 소스에는 여전히 문서 식별과 그래프 전달 집계의 반례가 있다. 기존 로컬 후보와 새로 확인한 Node 대조로 개선 범위를 설명할 수 있다. [A06·A07](TECHNICAL_ASSETS.ko.md#a06) · [I04·I05](SOURCE_ISSUES.ko.md#i04)
2. **권한·리비전이 결합된 관계 검색과 압축.** 그래프의 시드와 간선을 원본 접근 범위와 연결하고 압축 전후의 근거 손실을 검사한다. 실모델 답변에서 두 관계와 인접 인용까지 남는지는 별도 수락 항목이다. [A03·A05](TECHNICAL_ASSETS.ko.md#a03) · [I06](SOURCE_ISSUES.ko.md#i06)
3. **기한이 소진된 경로의 비용과 실행을 제한.** G2의 생성 직전 예산 검사와 개발 에이전트 방법 선택의 전환 비용 불변성은 공개 커밋에서 짧은 테스트로 재현된다. 모델 계정 없이도 설계 의도를 확인할 수 있다. [A13·A14](TECHNICAL_ASSETS.ko.md#a13) · [실행 근거](EVIDENCE_INDEX.ko.md#새로-실행한-검사)

공개 첫 화면에는 한국어 README, RAG 구조도, BFF 사례, ADR 및 실행 지도가 이미 있다. 이번 공개 준비의 선행 과제는 **공개 기준의 Java 빌드, 복사 가능한 설치 명령, README에 안내한 압축 테스트의 컴파일**이다. 브랜치 전체를 교체하면 공개 README와 포트폴리오 진입점이 사라진다. [공개 차이](GITHUB_GAP_ANALYSIS.ko.md) · [P0](GITHUB_ROADMAP.ko.md#p0)

## 기준과 읽는 방법

| 기준 | 어떤 주장을 뒷받침하는가 |
| --- | --- |
| 로컬 고정 커밋 `7491f893…`과 공개 개발 커밋 `516adecb…` | 커밋 이력은 다르며 트리 `63cb02236…`은 일치한다. 동일 제품 파일에는 공개 개발 커밋의 링크를 사용한다. |
| 공개 기본 브랜치 `main`의 `1dc7f554…` | 일반 방문자의 첫 화면, 현재 공개 문서·워크플로와 테스트 입력의 기준이다. 로컬 고정 커밋과 제품 소스 트리 차이는 없다. |
| 선택된 로컬 작업트리 | 별도 어댑터, 인용 후보, 시연 파일 및 기존 영수증의 출처다. 후보 결과에는 대상 바이트·검사 종류를 붙인다. |
| 이전 실제 요청·봉인 JAR | 그때의 후보와 요청 단계만 설명한다. 소스 기본값, 공개 사이트의 현재 실행, 이번 오프라인 실행과 각각 구분한다. |

Java 17, Spring Boot 3.3.4, LangChain4j core·OpenAI 1.0.1이 기준이다. 기존 인프로세스 MiniLM 모듈은 `1.0.1-beta6`이다. 루트 Gradle이 제품 `main/java`, `main/resources`와 `src/test/java`의 활성 경로를 정한다. [고정 빌드 설정](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/1dc7f554accc275affe8a57f676e832f5fb0a7eb/build.gradle.kts#L903)

```mermaid
flowchart LR
    UI["Spring /chat"] --> API["ChatApiController"]
    API --> WF["ChatService → ChatWorkflow"]
    WF --> R["조건부 검색·융합·재정렬"]
    R --> KG["권한·시드 조건의 관계 탐색"]
    R --> P["압축·PromptBuilder"]
    KG --> P
    WF --> P
    P --> M["모델 선택·생성"]
    M --> V["검증·공개 근거"]
    V --> S["SSE + 응답별 저장"]
    S --> H["소유자 이력·브라우저 복원"]
```

`/api/rag/query`의 실행 DAG, 화면의 인용 연결 그래프, Neo4j 관계 탐색은 각각 호출·표시 조건이 다르다. 명시적 `subagent.v1` 흐름과 개발용 SOL·Devin 큐도 제품 `/chat`에서의 실행과 별개의 계약이다. [A03·A10·A11](TECHNICAL_ASSETS.ko.md#a03)

## 문서 지도

| 필요한 정보 | 문서 |
| --- | --- |
| 실제 구현·활성 조건·공개 범위 | [TECHNICAL_ASSETS.ko.md](TECHNICAL_ASSETS.ko.md) |
| 결함·원인·최소 개선과 검증 | [SOURCE_ISSUES.ko.md](SOURCE_ISSUES.ko.md) |
| 면접 질문과 긍정·부정·반례 판정 | [INTERVIEW_POINTS.ko.md](INTERVIEW_POINTS.ko.md) |
| 공개 트리·작업트리 비교와 방문자 경로 | [GITHUB_GAP_ANALYSIS.ko.md](GITHUB_GAP_ANALYSIS.ko.md) |
| 공개 순서·비용·수락 기준 | [GITHUB_ROADMAP.ko.md](GITHUB_ROADMAP.ko.md) |
| 소스·커밋·테스트·에이전트 실행 근거 | [EVIDENCE_INDEX.ko.md](EVIDENCE_INDEX.ko.md) |
| Codex Desktop의 다음 변경 단위 | [CODEX_HANDOFF.ko.md](CODEX_HANDOFF.ko.md) |

[기능 상태 지도](../architecture/feature-status.md), [11월 엔지니어링 사례](2026-11-18-engineering-evidence.md), [인용 후보 검수](../ops/astra-interview-citations-20261208/REPORT.ko.md), UAW를 찾아보기와 과거 주장 검증에 사용했다. `AbandonX_A.txt`는 확인한 체크아웃과 추적 경로에서 발견되지 않았다. UAW의 이름 참조를 해당 문서의 실물이나 최신 상태 근거로 사용하지 않았다. 여덟 문서는 내부 분석·인계용이다. 외부에는 [공개 범위](GITHUB_ROADMAP.ko.md#공개-범위)를 따르는 발췌를 준비한다.
