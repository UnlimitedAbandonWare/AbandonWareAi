# SOL 후속 모델 전환과 복구

2026-11-30 KST 작업 기록 · 판정 **부분 완료**

Codex 관리형 신규 세션과 제품 /chat 신규 대화에 후속 모델을 선택하는 정책을 추가했다. 이 정책은 제공자 카탈로그의 명시적 후속 관계, 해당 계정의 이용 가능 여부, 요청 모델과 실제 실행 모델이 일치하는 비교 영수증을 요구한다. 검증 실패 시 기존 모델을 계속 적용하고, 전환 후 모델 제거 또는 해당 전환에 귀속되는 장애에서는 이전 검증 모델을 복구한다. 관측된 카탈로그에는 후속 관계가 없어 실계정 전환은 없었다.

## 기존 경로와 Git 근거

로컬 HEAD 및 refs/heads/codex/owned-runtime-browser-restart는 각각 4ef209ec98dc9a780fca28ac7b7d40a0a8af9785였다. 이 SHA는 작업의 기준 커밋이다. 변경분은 작업본과 Windows에서 실제 사용하는 외부 디스패처에 있다.

| 근거 | 확인한 패턴과 이번 반영 |
| --- | --- |
| 0830b431, d3c2136c, 40ed8f58, 10318a94 | 기존 모델 교체가 디스패처와 에이전트 안내, 실행 엔진과 회귀 테스트, 모델 및 추론 강도 감사에 분산되어 있었다. 관리형 신규 기본값 계산을 공통 정책에 연결했다. |
| 00ab4399 | OAuth 카탈로그가 빠지거나 비어 있을 때 기동 경로에서 기존 동기화를 사용했다. 이번 패치는 기존 계정 카탈로그와 keepalive를 사용한다. |
| scripts/agy_model_latest.ps1 | 제한된 시간에 AGY 모델을 조회하고 동일 계열/등급에서 버전이 가장 큰 모델을 고른다. Codex 후속 정책은 공급자가 선언한 관계와 실제 실행 근거를 요구한다. |
| UAW.txt의 팀 운영 지시, Abandon_X.txt의 컴파일 장애 기록 | 작업 ID와 파일 소유권, 별도 검증, 기동과 컴파일 상태를 각각 확인했다. 기록의 과거 장애는 이번 회귀 판정의 증거에서 제외했다. |
| Java 활성 소스 | 제품 /chat의 OAuth 등록, 모델 카탈로그, 신규 세션 기본값과 세션 메타데이터가 적용점이다. Java 17 및 LangChain4j 1.0.1, 기존 프로퍼티명을 기준으로 빌드했다. |

공급자 참고 자료는 2026-11-30에 확인했다. [공식 모델 릴리스 노트](https://help.openai.com/en/articles/9624314-model-release-notes) · [ChatGPT Work 및 Codex 안내](https://help.openai.com/en/articles/20001275-chatgpt-work-and-codex) · [계정별 모델 목록과 추론](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference) · [Codex 모델 목록 구현](https://github.com/openai/codex/blob/main/codex-rs/app-server/src/models.rs)

## 동작과 운영 증거

1. 기존 OAuth keepalive와 관리형 신규 Codex 런처가 정책을 실행한다. 로컬 모델 캐시의 명시적 upgrade.model 관계를 찾는다. OAuth는 동기화된 계정별 카탈로그에서 후보를 다시 확인한다. Codex는 표준 ChatGPT 경로인지와 세션 실행 계정이 검증 시점과 결속되는지를 검사한다.
2. 역할별 운영 영수증은 var/model-successor-codex-evidence.json 및 var/model-successor-oauth-evidence.json이다. 최근 7일 이내 생성된 계정, 역할, 기준 모델, 후보, 실행 환경, 소스, 시험 묶음 근거를 요구한다. 제품은 OAuth 등록 및 호출 호환성 관련 컴파일 산출물의 해시도 검증한다. 운영 파일을 작성할 생산자는 검증된 실행 환경에 귀속되어야 한다. 로컬 테스트는 격리된 임시 경로에서 영수증을 합성한다.
3. 세 개 이상의 서로 다른 입력을 양쪽 모델에 같은 조건으로 실행한 영수증을 처리한다. 완료 상태와 서버가 반환한 정확한 모델, 추론·코딩·회귀·복구·협업 점수, 평균/P95, 토큰, 호출·크레딧, 오류와 도구 성공 횟수를 검사한다. 회귀 통과 100%, 후보 오류 0, 한 건 이상의 도구 성공, 유료 호출 0이 필요하다. 평균 또는 P95 지연이 20%를 넘겨 증가하거나 크레딧·호출 수가 늘어나면 승격을 거부한다.
4. 상태 파일 var/model-successor.json은 SQLite 쓰기 락 아래에서 원자적으로 교체한다. 역할별 세대와 과거 검증 결과를 보관한다. 동일 후보의 중복 승격을 피하고 실패 후보를 격리한다. 권한 있는 OAuth 검사기가 특정 세대의 호출 결과를 수집할 때 실제 응답 모델 불일치 또는 모델 제거를 복구 근거로 남긴다. 401·403·429는 중단 근거로 처리한다.
5. Codex 명시 모델과 제품에서 명시한 모델이 우선한다. 진행 중인 세션은 기존 모델을 이어간다. 제품의 새 대화는 서버가 확인한 후속 모델로 기본화하며, 같은 탭에서 연 새 대화도 상태를 갱신한다. 선택 모델과 세션 귀속을 보존하고 검증 자동 경로에서는 다른 모델로 조용히 넘어가는 폴백을 차단한다.

아래 명령은 추론을 실행하지 않고 상태를 확인한다. 운영 OAuth 호출은 기존 사용량 승인 경로를 따른다.

    python -B scripts/model_successor.py cycle
    python -B scripts/model_successor.py select-codex
    python -B scripts/test_model_successor.py

이번 운영 점검에서 Codex와 OAuth는 모두 no_declared_successor였다. 동기화된 OAuth 모델은 12개였으며 기준은 gpt-6.2-sol이었다. var/model-successor.json은 생성되지 않았다. 로컬 /chat을 열어 HTTP 200과 모델 선택 진입점을 확인했다. 관리형 디스패처 미리보기는 기본 gpt-6.2-sol, 명시 fixture-selected-model을 각각 반환했다.

## 검증 결과

| 실행 | 결과 |
| --- | --- |
| 후속 정책, 런처, keepalive, 제공자 변경 감시, 비교 도구 Python 테스트 | 51 PASS |
| 모델 선택 및 세션 동작 집중 Node 테스트 | 14 PASS |
| OAuth 모델 순서 Node 테스트 | 9 PASS |
| Java 17 chatUiTest의 OAuth, 카탈로그 복구, 기본값 우선순위 및 RAG 검색 예산 테스트 | 32 PASS |
| 모델 선택 Node 전체 테스트 | 38 PASS / 39. Naver·Brave 토글 마크업 확인 실패 1건. 패치 전 템플릿도 동일한 첫 검증식을 충족하지 않았다. |
| 추가 Java 보조 모델 라우팅 테스트 | 기존 provider_retired 조건에서 실패. 이번 변경 검증에 함께 기록했다. |
| Wiki 검사 | 변경 대상 위키 0개. 전체 lint는 scripts/doc_maintenance.py의 기존 해시 불일치 1건을 보고했다. |
| 합성 실행 | 3개 비교 쌍, 평균·P95 100 → 91ms, 양쪽 각각 입력 45/출력 24 토큰, 3회 호출, 도구 6/6, 오류·크레딧 0. 공급자 측정치 없이 테스트가 생성한 값이다. |
| 실모델 성능·사용량 비교와 실제 후속 모델 실행 | 미실행. 공식 후속 관계와 동일 조건 실계정 영수증이 관측되지 않았다. |
| 호환성 불일치 이후 Devin 병렬 소스 패치·검증·재시도 | 미실행. 불일치 거부와 기존 기본값 보존은 검증했다. |
| 변경 빌드의 배포 후 /chat 생성·RAG 트레이스 | 미실행. HTTP 200은 기존 로컬 실행본에서 관측했다. |

Gradle 재현 명령

    .\gradlew.bat chatUiTest --offline --tests '*SolOAuthPriorityFocusedTest' --tests '*ChatCatalogRecoveryFocusedTest' --tests '*ChatDefaultsPrecedenceTest' --tests '*TavilyRequestBudgetContractTest' --console=plain

## 역할 운영 기록

SOL 6.2 통합 역할과 독립 검증 역할을 분리했다. 독립 검증은 연속 롤백, 런타임 결속, 같은 탭의 신규 대화에서 기존 목록 캐시가 쓰이는 반례를 찾았다. 집중 회귀에 반영했다. 독립 최종 판정은 부분 완료였다.

Devin 관리형 작업은 모두 읽기 전용으로 등록했다. 네이티브 1건이 429 중단 상태였고 재시도하지 않았다. 큐의 기존 대체 경로가 SOL 1건과 MCP CLI 8건을 시작했다. 정확한 영수증 기준 정식 인수는 0/10이다. 대체 실행의 토큰·크레딧은 관측되지 않았다. 패치 통합은 SOL 통합 역할이 수행했다.

| 등록 ID | 관측 |
| --- | --- |
| 20261130-141431-successor-source-history-eca689 | Devin 네이티브 429, rate_limit_no_replay |
| 20261130-141443-successor-catalog-contract-9f8251 | SOL 큐 대체 실행 |
| 20261130-141448-successor-managed-launch-b18631 | MCP CLI 큐 대체 실행 |
| 20261130-141454-successor-oauth-seams-c911fa | MCP CLI 큐 대체 실행 |
| 20261130-141504-successor-benchmark-artifacts-5d556d | MCP CLI 큐 대체 실행 |
| 20261130-141739-successor-quality-gates-60ec26 | MCP CLI 큐 대체 실행 |
| 20261130-141743-successor-repair-ownership-1b547f | MCP CLI 큐 대체 실행 |
| 20261130-141747-successor-session-regression-4dc644 | MCP CLI 큐 대체 실행 |
| 20261130-141751-successor-provider-identity-00d759 | MCP CLI 큐 대체 실행 |
| 20261130-141755-successor-operational-map-77de16 | MCP CLI 큐 대체 실행 |

## 운영 적용 범위와 남은 조건

관리형 신규 Codex 세션 및 제품 /chat의 신규 OAuth 대화가 적용 범위다. Desktop을 직접 시작할 때 쓰는 글로벌 기본값과 용도가 고정된 관리형 작업은 기존 설정을 사용한다. Codex의 공급자 실제 모델·성능 비교 및 전환 후 장애 영수증을 자동 생산하는 실행 경로는 미연결 상태다. OAuth 검사기는 단일 전환 후 장애 영수증을 지원하며, 실제 기준·후속 모델의 비교 영수증 생산기는 연결되지 않았다. 호환성 불일치가 나면 현재 정책은 기존 모델을 유지한다. 자동으로 수리 작업을 발행하고 관리형 워커의 근거를 받아 검증 소스로 적용하는 연결은 남아 있다.

완료 점검은 8/12다. 기준 소스 및 이력, 공식 제공 및 계정 목록 확인, 합성 후보 탐지·전환, 합성 성능·사용량 비교, 기존 세션 및 수동 지정 우선순위, 동시성 및 중복 방지, 복구, 변경·해시 기록을 검증했다. 전체 제품 회귀 및 변경 빌드의 실동작, 실계정 비교·상태 자동 수집, 비호환 자동 수리, 워커 결과 인수는 미완료다.

## 변경 파일과 작업본 해시

| 경로 | 바이트 | SHA-256 앞 12자리 |
| --- | ---: | --- |
| scripts/model_successor.py | 18149 | 530a4a0106c0 |
| scripts/test_model_successor.py | 11707 | 5d3bfd41bc7f |
| scripts/agy_codex_sol.py | 28355 | 96d8be54e00f |
| scripts/chatgpt_oauth_keepalive.py | 16670 | 48844cf3c92d |
| scripts/check_codex_credit_models.py | 16361 | 8e4ae9248dae |
| main/java/com/example/lms/llm/ChatGptOAuthRegistration.java | 26535 | 625c819eba0f |
| main/java/com/example/lms/service/ChatModelCatalogService.java | 31431 | 2c67388e8e87 |
| main/java/com/example/lms/api/ChatApiController.java | 396513 | c5fb8230a9a6 |
| main/java/com/example/lms/api/ChatSessionMetaMerger.java | 12300 | 512a5f967939 |
| main/resources/static/js/chat-model-picker.js | 46661 | 7d0859671549 |
| main/resources/static/js/chat-settings-bridge.js | 32728 | a967e484ba8f |
| main/resources/templates/chat-ui.html | 43036 | 5186756f73a4 |
| scripts/chat_model_picker_behavior_tests.cjs | 52245 | b60d8a665b89 |
| src/chatUiTest/java/com/example/lms/api/ChatDefaultsPrecedenceTest.java | 8702 | e2c175247ee0 |
| src/chatUiTest/java/com/example/lms/llm/SolOAuthPriorityFocusedTest.java | 8380 | 069e0e465218 |
| C:/Users/nninn/grokbot-tools/codex-dispatch/codex_dispatch.ps1 | 54627 | 90f2d78470c6 |

설치된 Windows 디스패처의 SHA-256은 변경 전 c2ba19b2e903dc47e7d5b141dc43c0b00ed55584305e9c014d8776dee17db162, 변경 후 90f2d78470c604a0688ca5541115e71a2720998d7b706880ee57e49eaffd2d67이다. 디스패처 원본과 작업 파일의 편집 전 해시 및 백업은 var/model-successor-work 아래에 있다. Git 커밋이나 푸시는 수행하지 않았다.
