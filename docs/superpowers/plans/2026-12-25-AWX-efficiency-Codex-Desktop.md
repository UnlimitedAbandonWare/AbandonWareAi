# AbandonWareAi 검색 효율과 한글 품질 개선 · Codex Desktop 실행 지시서

2026-12-25 KST · 분석 기준 `12d8afe92197` · SOL 6.2 5역과 Devin 20역

**첫 변경은 검색어의 대소문자 비교로 한정한다.** 현재 작업본의 Java 17 검사에서 `GENSHIN 폴드7 루머`가 시스템 언어에 따라 전혀 다른 제품 검색어로 바뀐다. 이 결함을 고치는 동안 가격 비교의 중복 분석과 캐시 설정 위반은 다른 담당자가 읽기 전용으로 검증한다. 파일별로 한 사람이 한 원인씩 바꾸고 각 변경의 효과를 따로 판정한다.

이 문서는 소스 분석과 변경 전 측정까지 마친 인계본이다. 아래 편집 지시는 **Desktop에서 구현을 맡은 실행 단계**에 적용한다. 제품 패치, 새 회귀 테스트의 반영, 변경 후 측정, 최종 독립 수락은 아직 진행하지 않았다. 실서비스 호출 빈도와 실제 이용자의 지연은 미측정이다. 빈도 자료가 생기면 같은 빌드의 비식별 집계로 우선순위를 다시 정한다.

## 1. 현재 작업본을 먼저 고정한다

| 대조 대상 | 이번 확인 결과 | 실행 시 조치 |
|---|---|---|
| 작업 루트 | `C:\AbandonWare\demo-1\demo-1\src` · `codex/owned-runtime-browser-restart` · HEAD `12d8afe921978fece810898d13854e5a5adabd57` | HEAD, 인덱스, 작업 파일의 차이를 대상별로 다시 확인한다. |
| 첨부와 GitHub 표본 | 초안 SHA-256 앞 12자 `0cc6a4baadd6`. 첨부의 [작업 커밋](https://github.com/UnlimitedAbandonWare/AbandonWareAi/commit/b3d2b7922f466fecbb278686a3d021449b8eb1dc)과 [main 표본](https://github.com/UnlimitedAbandonWare/AbandonWareAi/commit/1dc7f554accc275affe8a57f676e832f5fb0a7eb)은 로컬 Git 객체로 확인했다. | 작업 커밋과 로컬 HEAD가 다르다. 아래 P, Q, B 및 `QueryIntentSignals.java`의 Git 내용은 해당 작업 커밋·HEAD·인덱스·작업본이 일치했다. 원격 최신 상태는 재조회하지 않았다. |
| 다른 작업 | HEAD 대비 `ChatApiController.java` +4줄, `ChatWorkflow.java` +232/−78줄, `chat.js` +3줄. `src/test/java/com/example/lms/service/rag/SelfAskSearchBudgetTest.java`는 HEAD에 있고 작업본에서 삭제된 상태다. | 이 파일들의 기존 변경과 삭제를 그대로 보존한다. 누락된 테스트를 복원하거나 실행 성공으로 집계하지 않는다. 예산 관련 대조군은 §5에 따로 둔다. |
| 빌드 | `build.gradle.kts` 17, 118, 208–209, 910–929행. Java 17, Spring Boot 3.3.4, LangChain4j 1.0.1. | `main/java`, `main/resources`, `src/test/java`를 기준으로 한다. 의존성, 프로퍼티명·값, 보안과 검색 예산은 유지한다. |

**파일 약칭과 수정 전 SHA-256** · 위치는 이 작업본의 줄 번호다. 이동한 경우 함수와 테스트 이름으로 찾는다.

| 약칭 | 경로 | SHA-256 |
|---|---|---|
| P | [HybridWebSearchProvider.java](../../../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java) | `c65d014b70aa868aa61af6ec09978869d3b820f38fbeb821a1d6318bd77d0e64` |
| Q | [HybridSearchQueryPolicy.java](../../../main/java/com/example/lms/search/provider/HybridSearchQueryPolicy.java) | `841aa1d80ab591849f7d32075fcaa10aa281e9526915450dab5efdc406bb9160` |
| B | [HybridWebSearchProviderBoundedFallbackTest.java](../../../src/test/java/com/example/lms/search/provider/HybridWebSearchProviderBoundedFallbackTest.java) | `1bbc6f843eb116828c96da03e7d7efb5a0ea85b047ee1a3b96415bd31904c321` |

1. 이 프로젝트의 최신 `LIVE_STATE`, 가까운 `AGENTS.md`, [공통 규칙](../../agents-rules/coding-rules/COMMON.md)과 Java 규칙, [배정 규칙](../../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md)을 확인한다. 기존 실행은 작업 ID, 입력, 소유자, 결과 지문이 일치할 때만 이어받는다.
2. 제품 소스 편집 직전에 경로별 작성권과 예약, 백업, 잠금, 링크 경계, SHA-256을 확인한다. `demo1-source-edit-three-way-preflight`의 POSITIVE_QUERY, NEGATIVE_QUERY, NEUTRAL_QUERY가 안정적으로 APPLY를 지지할 때만 편집한다. 변경된 입력은 해당 항목만 다시 검증한다. 타인의 수정이나 예약과 겹치면 해당 파일만 보류한다.
3. 로컬 패치와 격리 검증까지 수행한다. 커밋·푸시·배포·서버 재시작, 설정 변경, 신규 비용, 인증 우회, 비밀 파일 접근은 제외한다. 401·403·429는 해당 공급자에서 즉시 중단하고 재전송하지 않는다. 원문 요청·세션·인증 자료를 로그에 남기지 않는다.

## 2. 요청 경로를 구분한다

- **공개 채팅의 자동 검색**은 [chat.js](../../../main/resources/static/js/chat.js) 9589–9596행의 `/api/chat/stream`에서 [ChatApiController](../../../main/java/com/example/lms/api/ChatApiController.java) 3018, 3873, 7805–7827행으로 간다. `searchPrefetch`는 중단 기록을 먼저 검사한다. 공개 검색이면 `web.publicLight`를 설정하고 `searchWithTrace` 후 정리한다. P 4642–4666, 428–435, 488행에서 조건이 맞으면 `searchPublicLight`로 들어간다. 543행의 추가 근거 판정은 보강 결과가 있는 등 조건을 충족할 때만 실행된다.
- **답변과 표시**는 컨트롤러 4191행 → [ChatService](../../../main/java/com/example/lms/service/ChatService.java) 71–73행 → [ChatWorkflow](../../../main/java/com/example/lms/service/ChatWorkflow.java) 4180행의 `promptBuilder.build(ctx)`를 확인한다. 벡터 우선 분기 3324, 10269–10279행은 발췌 근거와 SelfAsk 확장 필요성을 함께 검사한다. 근거가 충분하거나 남은 예산이 400ms 미만이면 추가 검색을 건너뛴다. 최종 화면은 `chat.js` 8000, 4442행의 `renderAssistantFinalAnswer`를 확인한다. 근거가 사라졌다면 같은 요청에서 처음 차이가 생긴 단계만 수정한다.
- **레거시 검색**은 P 432–468행에서 앞선 경량·제한 검색 반환을 지나야 `maybeBackupOnce`에 도달한다. 이 경로의 대기를 공개 경량 검색 전체에 적용하지 않는다. 위 흐름은 소스 추적 결과이며 이번 동적 검사는 공급자 함수와 모의 응답 범위다.

## 3. 재현된 현상과 최소 변경 순서

### ① 시스템 언어에 따라 검색 의도가 바뀐다 · Q 50–90행, P 3762–3766행

Java 17.0.13의 격리 JVM에서 원본 `convertToEnglishSearchTerm`과 `braveQueryForLeg`를 호출했다. 이 조건에서 두 함수의 반환은 모두 같았다.

| 합성 입력 | ko-KR, en-US | tr-TR |
|---|---|---|
| `IPHONE PRICE` | 원문 뒤에 `official specs release date price review` 추가 | 원문 그대로 |
| `GENSHIN 폴드7 루머` | 게임 질의이므로 원문 그대로 | `Galaxy Z Fold 7 leak rumors renders` |
| `iphone price` | 사양 문구 추가 | 사양 문구 추가 |
| `원신 폴드7 루머` | 원문 그대로 | 원문 그대로 |

**편집 지시** · 별도 테스트 JVM에서 위 두 실패를 먼저 고정한다. Q 53행에서 비교용 문자열을 만들 때만 `toLowerCase(Locale.ROOT)`를 사용한다. 원문, 공백 처리, 게임 우선순위, 제품·루머 분기와 `tryQueryAlias` 거절 시 원문 복귀를 유지한다. 앱의 기본 로케일은 바꾸지 않는다. 공백, null, 소문자, 한국어 게임, 일반 사양, 루머, 검색 연산자와 별칭 거부를 대조한다. 세 로케일에서 정책과 실제 호출부의 의도가 같아야 한다. 제품별 예외를 추가하지 않는다.

### ② 같은 가격 비교를 다시 분석한다 · P 1166–1266, 1467–1473, 2367–2459행

B 108–129행의 두 제품 비교를 현재 클래스에서 실행했다. JDK 디버거의 메서드 진입점으로 횟수를 셌다. `QueryIntentSignals.analyze`는 직접 호출자가 `publicPriceOperands`인 경우만 집계했다.

| 구간 | `lightSearch` | `matchingPublicEvidence` | `publicPriceOperands` | 그 안의 `analyze` |
|---|---:|---:|---:|---:|
| 모의 공급자를 거친 `provider.search` 한 번 | 2 | 2 | 3 | 3 |
| 테스트의 두 제품 충분성 확인 한 번 | 0 | 1 | 2 | 2 |
| 테스트의 한 제품만 있는 반례 확인 한 번 | 0 | 1 | 2 | 2 |

P 1182행에서 한 번 구한 뒤 결과가 있는 두 공급자에서 1229 → 1469 → 2448행으로 다시 계산했다. 표 아래 두 행은 테스트의 사후 검증이다. 요청 처리 중의 분석 횟수에 더하지 않는다. 모의 검색 두 건은 서로 다른 근거를 채운다.

**편집 지시** · 먼저 P 2367–2374행의 좁은 범위에서 같은 입력의 중복을 제거하고, 같은 방법이 유효할 때만 1182행의 값을 1229행 이후까지 전달한다. 빈 목록도 계산이 끝난 값으로 취급한다. 같은 원문·가격 단서·분석 대상이 보장되는 경우만 지역 변수나 기존 함수의 인자로 전달한다. 일반 질의에 선계산을 추가하지 않는다. 요청 간 캐시, 공유 상태, 새 서비스는 만들지 않는다.

- P 2385–2393행은 가격 단서를 확인한 뒤 `site:`를 제거하고, 2440–2449행은 먼저 제거한다. 연산자가 있거나 동등성을 입증하지 못하면 기존 계산을 유지한다. 사이트 호스트 제한, 빈 결과, 추천 분기, 부정·제외, 띄어쓰기, 세대 번호 경계를 보호한다.
- P 1475–1501행의 대체 질의와 컨트롤러 1144–1146행의 원문·재작성 검증을 분리한다. A/B를 A/C로 바꿨을 때 B만 있는 근거로 C가 충족되면 실패다. P 2415–2430행의 최신성·공식성 거절과 서로 다른 출처 수 검사를 보존한다.
- **목표**는 이 합성 요청에서 분석 3→1, 독립 충분성 판정마다 2→1이다. 공급자 시도는 같은 순서로 2회, 각 제품 출처와 종료 시점은 동일해야 한다. B 125행의 집합 비교만으로는 순서와 중복을 검출하지 못한다. 기존 단언에 반환 목록의 순서, 길이, URL, 잘못된 세대와 무관 제품 배제 검사를 추가한다. 호출 감소나 시간 이득이 재현되지 않거나 정확성이 달라지면 채택하지 않는다.

### ③ 한쪽 캐시를 꺼도 그 결과가 채택된다 · P 5550–5566, 5628–5675, 5749–5825행

초안 밖에서 추가로 확인한 후보이다. `maybeRemergeOnceCacheOnly`는 두 설정이 모두 꺼졌을 때만 일찍 반환한다. 반복문은 두 캐시를 매번 조회한다. P 2994, 3048행의 도우미도 개별 설정을 검사하지 않는다. 두 서비스를 Mockito로 대체하고 `topK=3`, 시간 초과 신호 1건, 최초 지연 80ms, 총 대기 상한 350ms, 최대 3회로 메서드를 직접 호출했다. 실제 공급자 요청은 없었다.

| Brave / Naver 허용 | 준비한 캐시 | 조회 횟수 B / N | 반환 | 기록된 대기 | 관측한 경과시간 중앙값 |
|---|---|---|---|---:|---:|
| 꺼짐 / 켜짐 | Brave만 적중 | 1 / 1 | 꺼진 Brave 결과 | 80ms | 95.329ms |
| 켜짐 / 꺼짐 | Naver만 적중 | 1 / 1 | 꺼진 Naver 결과 | 80ms | 94.380ms |
| 켜짐 / 켜짐 | 둘 다 비어 있음 | 3 / 3 | 없음 | 350ms | 380.481ms |
| 꺼짐 / 꺼짐 | Brave만 적중 | 0 / 0 | 없음 | 대기 루프 미진입 | 미집계 |
| 켜짐 / 켜짐 | Naver만 적중, 시간 초과 신호 없음 | 0 / 0 | 없음 | 대기 루프 미진입 | 미집계 |

위 세 중앙값은 각 3회 관찰한 탐색값이다. 기록된 대기는 `sleep`에 요청한 시간의 합이다. 경과시간에는 조회와 병합 비용이 들어간다. 두 수치의 차이만으로 예산 위반을 판정하지 않는다.

1. 캐시별 허용 규약을 확인하고 네 가지 조합을 모의 테스트로 고정한다. 개별 설정이 재병합에도 적용되는 계약이면 P 5773–5778행에서 각 조회만 조건부로 실행한다. 비활성 쪽은 호출 0건, 반환 0건이어야 한다. 양쪽 중 하나가 꺼졌다고 전체를 끝내면 활성 캐시까지 잃으므로 거절한다. 공용 도우미나 설정 기본값을 일괄 변경하지 않는다.
2. Brave 변환은 실제로 필요한 첫 조회부터 같은 반복 안에서만 재사용한다. 비어 있거나 취소된 요청에서는 계산하지 않는다. 캐시 **내용**은 늦게 채워질 수 있어 매번 새로 읽는다. 먼저 대기 시간을 줄이거나 즉시 조회를 추가하지 않는다. 첫 적중·늦은 적중·계속 비어 있음·대기 중 인터럽트·남은 예산 부족을 각각 비교한다.
3. 꺼진 캐시가 유일한 적중이었다면 수정 뒤 대기가 늘거나 P 5584행 이후의 백업 검색으로 넘어갈 수 있다. `maybeBackupOnce`까지 확장해 실제 대기, 논리 질의 수, 모의 공급자별 시도, 중단 이유를 확인한다. 계약 수정과 성능 이득을 별도 판정한다. 필요 없는 추가 호출이 생기면 대기 최적화는 보류한다.

### ④ 존칭과 한글 주석을 분리한다

- **조건부 동작 변경** · Q 34–48행에서 짧은 치환이 먼저 실행된다. 원본 Java 17의 `extractKeywords`는 `의사선생님 알려줘` → `의사선생`, `의사 선생님 알려줘` → `의사 선생`, `선생님 알려줘` → `선생`, `교수님 알려줘` → `교수`였다. 합성 근거 `의사 소개 및 진료 정보`와 예시 URL 1개로 충분성을 검사하면 두 의사 존칭은 false, `의사`는 true였다. 의미가 항상 같다는 증거는 없다. 긴 표현 우선 처리와 띄어쓰기 정책을 별도로 검토한다. 인명, 직함, 제목, 동일 단어가 들어간 다른 주제에서 오탐이 늘면 보류한다. P 1926–1952, 4755–4784행의 재시도는 `soakEnabled`와 결과 수에 따라 달라진다. 근거 채택과 재시도를 따로 확인한다.
- **주석만 변경** · P와 Q는 모두 엄격한 UTF-8 해석 성공, U+FFFD 0개, LF 형식이다. `Legacy Korean comment was mojibake` 임시 문구는 P 22줄, Q 2줄이다. 깨진 문자가 전부 이 숫자에 포함된 것은 아니다. Q 63·72·79행은 게임 질의 원문 유지와 사양·루머 분기만 남긴다. P 4699–4752행은 깨진 구분선과 반복 설명을 줄이고 “하위 검색이 생략한 요약만 채우고, 더 긴 하위 측정값은 유지한다” 정도로 정리한다. 나머지는 의미를 확인한 구간만 손댄다. 이미 읽을 수 있는 `ChatWorkflow` 193–194행 설명은 건너뛴다.
- **호환성 확인** · `?MODEL?`은 컨트롤러 150행의 저장 접두어이고 1653행의 판별과 4555·7127행의 저장에 사용된다. 물음표·유니코드 이스케이프·정규식·의도된 손상 예시를 일괄 치환하지 않는다. 주석 전후 Java 토큰·문자열·개행과 동일 옵션으로 컴파일한 메서드 명령을 비교한다. 줄 번호 변화는 별도로 기록한다. 실행 문자열이 손상됐을 때만 Git 저장 바이트 → 작업본 → 빌드 리소스 → 응답 → 화면의 첫 차이를 추적한다.

## 4. SOL 6.2와 Devin 배정표

Desktop이 최종 채택을 결정한다. 아래는 구현 단계 역할 슬롯이다. 25개가 이미 실행됐다는 뜻으로 사용하지 않는다. SOL은 `gpt-6.2-sol`, Devin은 관리 큐에서 실행 시점의 계정과 정확한 표준 Free 자격이 확인된 `swe-2-1-max` / `max`만 쓴다. 유료·Cloud·Ultrafast·임의 모델 대체는 금지한다. 동시 착수는 실제 CPU·메모리·공급자 상태와 잠금에 맞춘다.

| 담당 | 판단과 책임 | 개별 담당과 반환물 |
|---|---|---|
| SOL-1 | 우선순위와 정답 기준을 정한다. | D01 스트림 진입과 최종 표시 위치 · D02 공급자 분기와 요청 횟수 · D03 근거 전달과 프롬프트 경계 · D04 저장 접두어와 화면 이력 |
| SOL-2 | 기존 실행 ID·미회수 결과·대기열을 대조하고 중복 배정을 차단한다. | D05 의도 분석 계수 · D06 캐시 조회와 외부 호출 분리 · D07 재작성·별칭·중단 검사 · D08 실제 경과와 요청된 대기 분리 |
| SOL-3 | 편집권, 통합 순서와 공용 빌드를 관리한다. | D09 P의 유일한 작성자 · D10 Q와 전용 정책 테스트 작성 · D11 호출부 영향 확인, 별도 근거가 있어야 편집 · D12 리소스와 화면 확인, 손상 미재현 시 읽기 전용 |
| SOL-4 | 같은 조건의 전후 측정과 도구 결과를 검토한다. | D13 UTF-8·개행 검사 · D14 필요한 주석 원문 확인 · D15 연산자·출처·호출 계약 확인 · D16 중복·예외·취소 반례 |
| SOL-5 | 편집 없이 최종 지문에 대해 반례와 수락 여부를 독립 판정한다. | D17 정상 대조군 · D18 경계 입력과 오탐 · D19 오류·중단·예산 · D20 성능 분포와 해당 시 최종 화면 검증 |

- 최초에는 조사와 재현만 병렬로 맡긴다. 편집은 SOL-3이 해당 파일과 테스트의 작성자를 지정한 뒤 시작한다. B는 D09만 편집한다. D10은 충돌이 없는 기존 전용 테스트를 우선하고 없을 때만 좁은 테스트 파일을 추가한다. P의 ②와 ③ 및 주석 변경은 순차로 분리한다. 각 편집자의 허용 경로는 최대 3개로 제한한다.
- 한 관리 큐에서 작업별로 계획·실제 시작·결과 회수·독립 채택 수와 원래 ID를 구분한다. 대기 중인 ID를 다시 제출하지 않는다. 읽기 결과와 작성 권한을 혼동하지 않는다. 검증자에게 수정권을 주지 않는다. 역할이 겹치면 대기시킨다.
- 분석 중 읽기 전용 검토 `20261225-190903-codex-d13996`에서 A/B → A/C 반례와 B 108, 125–128행을 확인했다. 별도 정적 검토에서는 한쪽 캐시만 차단할 때의 백업 호출 위험을 확인했다. 두 검토 모두 변경 후 SOL-5의 수락과 별개다.

## 5. 변경 전 기준과 재실행 방법

**변경 전 통과** · Gradle 8.7, Java 17.0.13, 오프라인, 별도 빌드 출력, 최대 작업자 3개. 리소스 처리 두 작업은 제외했다. 1차 5건과 2차 8건에서 실패·오류·건너뜀은 모두 0건이었다. 기존 테스트가 통과해도 ①이나 ③의 새 반례는 따로 실패를 고정해야 한다.

| 실행 | JUnit 결과 XML의 SHA-256 앞 12자 | 검증 범위 |
|---|---|---|
| probe · 5건 | B `035ea4c8f172` | 두 제품 가격, 호스트, 한국어, 쿼터 후 중복 방지, 충분한 결과에서 중단 |
| guard · 8건 | B `a926daa9755c` · 컨트롤러 `ffee36d9ad0b` · 동적 비용 `c11a542d3eab` | 사이트 제한, 마스킹, 인터럽트, 답변 예산, SelfAsk·재작성·출처·중복 |

다음 PowerShell은 두 묶음의 13개 메서드를 하나의 새 출력 경로에서 재검사한다. 첫 실패 확인 시에는 해당 검사만 선택하고 통합 단계에서 13건과 새 회귀 검사를 확인한다. 결과 XML의 테스트명·건수·실패·건너뜀을 대조한다. 새 XML은 시간 정보 때문에 해시가 달라질 수 있다.

```powershell
$bounded = 'com.example.lms.search.provider.HybridWebSearchProviderBoundedFallbackTest'
$api = 'com.example.lms.api.ChatApiControllerDynamicRoutingTest'
$cost = 'com.example.lms.search.provider.HybridWebSearchProviderDynamicCostTest'
$cases = @(
  "$bounded.publicLightRetainsSeparatePriceSourcesForBothComparisonOperands"
  "$bounded.publicCoverageRequiresBothTheSubjectAndTheRequestedHost"
  "$bounded.publicLightMatchesKoreanTopicInflectionsAndIgnoresRequestWording"
  "$bounded.publicKoreanQuotaFailureSwitchesToBraveWithoutReplayingNaver"
  "$bounded.publicLightStopsAfterRelevantLinkedEvidenceFromThePreferredProvider"
  "$bounded.boundedTraceRedactsQueryAndReportsReturnedResults"
  "$bounded.boundedBraveFirstInterruptedWaitDoesNotStartTheAlternate"
  "$bounded.answerReserveThatConsumesTheBudgetSkipsLiveSearch"
  "$bounded.publicLightDoesNotStripAnExplicitSiteOrExclusionInSubjectRecovery"
  "$api.explicitSelfAskAdmitsUncoveredDistinctResearchWithinTheSharedBudget"
  "$api.stableConceptRefinementRequiresTheRegisteredBaseAndHonorsProviderStops"
  "$api.officialPriceComparisonSelectsBothPublisherDomainsWithoutReplacingExplicitSiteScope"
  "$cost.canonicalAndSemanticCopiesCannotSatisfyLargerCitationFloor"
)
$out = 'build/awx-efficiency-' + [guid]::NewGuid().ToString('N').Substring(0,12)
$opts = @('--offline','--no-daemon','--console=plain','--max-workers=3',
  '--project-cache-dir', "$out/project-cache", '-Pawx.splitBuildOutputs=true',
  "-Pawx.buildRootDir=$out", '-Pawx.buildHostId=check', ':test')
foreach ($case in $cases) { $opts += @('--tests', $case) }
$opts += @('-x', ':processResources', '-x', ':processTestResources')
& .\gradlew.bat @opts
if ($LASTEXITCODE -ne 0) { throw 'Focused regression failed' }
$reports = Get-ChildItem -LiteralPath "$out/check/root/test-results/test" -Filter 'TEST-*.xml'
$names = foreach ($report in $reports) {
  $suite = ([xml][IO.File]::ReadAllText($report.FullName)).testsuite
  if ([int]$suite.failures + [int]$suite.errors + [int]$suite.skipped -ne 0) { throw $report.Name }
  foreach ($caseResult in $suite.testcase) {
    $caseResult.classname + '.' + ($caseResult.name -replace '\(\)$','')
  }
}
if (@($names).Count -ne $cases.Count -or (Compare-Object $cases @($names))) {
  throw 'JUnit method set mismatch'
}
```

**측정 절차**

1. 로컬 근거 폴더는 `build/awx-brief-1225-0cc6a4ba/`이다. `probe`와 `guard` 아래 `root/test-results/test/`에 XML이 있다. 분석용 `Probe.java` 지문은 `b8f5d6173058`, `CacheProbe.java`는 `a33bb3b48493`이다. 이들은 격리 분석 도구로만 쓴다. 이전 빌드의 클래스 경로를 변경 후 결과에 쓰지 않는다. 폴더가 정리되면 B의 고정 입력과 §3 조건으로 다시 구성한다.
2. **계수와 시간은 별도로 측정한다.** B 108–129행의 질의와 두 정답 스니펫을 fold6, fold7 순으로 두고 `topK=3`으로 `hasSufficientPublicCoverage`만 측정했다. 입력을 질의, 숫자 3, 첫째 스니펫, 둘째 스니펫 순으로 LF로 연결한 UTF-8 SHA-256은 `573113828fbeec9cd48af7377cceb0c96e38bd2811557a9428e87c0d0bcdd689`이다. `ko-KR` JVM에서 메서드 핸들을 준비하고 100회씩 10묶음을 예열한 뒤 100회씩 21묶음을 측정했다. `System.nanoTime()` 차를 100으로 나눈 값의 중앙값은 **573,150ns/회**였다. 예열 포함 3,100회 모두 true였다. 이 값은 단일 JVM에서 얻은 참고값이다.
3. 변경 전후에 같은 JDK, JVM 옵션, CPU 조건, 질의·응답 지문, 모의 지연과 캐시 상태를 맞춘다. 독립 JVM에서 전후 순서를 바꿔 최소 세 쌍을 기록한다. 각 쌍의 원시 표본, 중앙값, 편차, 결과 지문, 호출 수를 남긴다. 계수용 중단점은 시간 측정에서 제거한다. ③은 같은 네 가지 설정과 지연 적중 대조군을 별도로 반복한다. 통상 변동보다 작은 차이는 개선 미확인으로 남긴다.
4. **수락 표에는** 원인별 수정 파일과 SHA-256, 기존 실패, 변경 전과 후의 정확성·횟수·시간, 테스트 명령과 종료 코드, 검토자와 판정을 기록한다. 내부 함수, 캐시 조회, 공급자 메서드, 실제 네트워크 요청, 브라우저 경과를 분리한다. 외부 비용 절감이나 홈페이지 체감 개선은 직접 관측한 경우에만 적는다.

## 6. 최종 수락

- [ ] ①의 두 오류를 변경 전 재현하고 변경 뒤 세 로케일에서 차이가 사라졌다. 별칭 거부, 원문 보존, 게임·제품·루머 대조군을 확인했다.
- [ ] ②의 호출 감소와 동일한 근거·순서·예산, ③의 캐시별 규약과 백업 영향, ④의 정상·오탐 대조군을 각각 판정했다. 변경을 생략한 후보에는 근거와 재개 조건을 붙였다.
- [ ] 변경한 주석에서 실행 토큰과 문자열을 보존했다. [종료 검사](../../agents-rules/RULECHECK-RULE-BLOCK.md), 관련 테스트, 변경 경로의 비밀 패턴 개수 검사, 해당 위키 갱신과 검사를 완료했다. 관련 없는 작업 파일과 스테이징을 건드리지 않았다.
- [ ] SOL-3이 최종 지문을 고정하고 SOL-5가 같은 지문으로 반례와 테스트 결과를 독립 대조했다. 입력이 바뀐 항목만 다시 검증했다.
- [ ] 브라우저에 보이는 동작을 바꿨다면 동일 빌드임이 확인된 기존 `http://127.0.0.1:18180/chat`에서 동일 입력의 SSE, 근거, 최종 문구, 답변별 트레이스와 이력을 검증했다. 다른 빌드가 실행 중이면 재시작하지 않고 해당 확인만 보류한다. 리소스·실서버·실제 공급자·화면이 검증되지 않은 경우 각각 NOT_RUN으로 남긴다.

최종 보고는 실제로 달라진 사용자 결과부터 시작한다. 검증된 개선, 효과가 불확실해 유지한 코드, 남은 검사와 재개 조건을 짧게 구분한다. 이 문서의 목표 수치와 역할 배정 수를 완료 수치에 넣지 않는다.
