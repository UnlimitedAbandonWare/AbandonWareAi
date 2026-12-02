# Brave Search API 환경 변수

설정할 이름은 기본 키 `BRAVE_API_KEY`와 선택 키 `BRAVE_API_KEY_FREE`다. Java가 두 키를 사용하면 로컬 조건을 만족하는 동안 `FREE` 키를 우선 선택한다. `FREE`는 앱에서 키의 용도를 구분하는 이름이다. 이 이름으로 Brave 계정의 플랜, 과금 방식, 잔여 크레딧을 확인할 수는 없다.

## 키 이름과 역할

| 이름 | 역할과 인식 범위 |
| --- | --- |
| `BRAVE_API_KEY` | 기본 키. 현재 Spring YAML의 `gpt-search.brave.api-key`가 이 환경변수를 참조한다. CLI는 별도 기본 키 검사에 사용한다. |
| `BRAVE_API_KEY_FREE` | 선택 키. HEAD의 Java 구현에서 로컬 우선 사용 키이며, CLI에서는 기본 키보다 먼저 개별 검사한다. |
| `gpt-search.brave.api-key` | Java 기본 키 속성. HEAD의 자격 증명 해석기는 `BRAVE_API_KEY` 속성이 존재할 때 그것을 선택하고, 존재하지 않을 때만 이 속성을 본다. |
| `gpt-search.brave.api-key-free`, `GPT_SEARCH_BRAVE_API_KEY_FREE` | HEAD의 Java 해석기가 `BRAVE_API_KEY_FREE`와 함께 받는 선택 키 별칭. 서로 다른 유효 값이 들어오면 충돌로 해석을 비활성화한다. 동일 값은 첫 후보를 사용한다. |
| `GPT_SEARCH_BRAVE_API_KEY`, `search.brave.api-key`, `brave.api.key` | HEAD의 별칭 후처리기가 해석된 기본 키를 복제하는 이름. `GPT_SEARCH_BRAVE_API_KEY`는 Java 클라이언트의 `@Value` 마지막 대체값에도 등장한다. 자격 증명 해석기의 독립 기본 입력은 `BRAVE_API_KEY`와 `gpt-search.brave.api-key`다. |
| `BRAVE_SUBSCRIPTION_TOKEN`, `GPT_SEARCH_BRAVE_SUBSCRIPTION_TOKEN`, `gpt-search.brave.subscription-token` | 폐기된 설정 이름. HEAD의 진단 코드에 존재 여부를 확인하는 항목이 남아 있다. Java 키 선택 및 CLI 키 검사에는 사용하지 않는다. |

두 키는 기본 설정에서 같은 Web Search 엔드포인트(`https://api.search.brave.com/res/v1/web/search`)를 사용한다. 선택한 키는 HTTP 헤더 `X-Subscription-Token`에 넣는다. [Brave Web Search 문서](https://api-dashboard.search.brave.com/app/documentation/web-search), [Brave 인증 가이드](https://api-dashboard.search.brave.com/documentation/guides/authentication)

## CLI와 Java의 키 선택

- **CLI** — API Kit의 Brave 점검은 `BRAVE_API_KEY_FREE`, `BRAVE_API_KEY` 순으로 두 이름을 각각 확인한다. 각 이름의 조회 순서는 프로세스 → 사용자 → 시스템 환경변수 → 도구의 로컬 시크릿 저장소다. 값이 있는 키마다 `count=1`인 실제 검색 요청을 한 번 보낸다. 첫 번째가 성공해도 두 번째를 점검하고, 값이 없는 항목은 누락으로 기록한다. `--paid` 없이도 요청을 보내므로, 점검에 적용되는 크레딧 차감과 과금은 해당 키가 속한 Brave 플랜의 조건을 따른다. [Brave 점검](../../scripts/apikit/providers/brave.py), [CLI 공통 키 해석](../../scripts/apikit/common.py)
- **Java 키 해석** — HEAD의 기본 키 해석에서 `BRAVE_API_KEY`가 존재하지만 값이 비어 있거나 누락 표식이면 그 입력은 미설정으로 처리된다. 선택 키는 `BRAVE_API_KEY_FREE` → `gpt-search.brave.api-key-free` → `GPT_SEARCH_BRAVE_API_KEY_FREE` 순으로 유효한 후보를 모아 충돌을 확인한다. 별칭 후처리기가 실행되면 해석 결과를 우선순위가 높은 Spring 속성 소스에 넣는다. 두 클라이언트의 `@Value` 기본 키 표기는 `gpt-search.brave.api-key` → `BRAVE_API_KEY` → `GPT_SEARCH_BRAVE_API_KEY` 순서다. 자격 증명 해석기가 연결된 경로에서는 위 표의 해석기 규칙을 적용한다.
- **Java 요청 선택** — HEAD의 공유 쿼터 가드가 연결된 경로는 선택 키가 유효하고, 로컬 월간 한도가 남아 있고, 해당 키가 쿨다운 중이 아닐 때 선택 키를 사용한다. 그 외에는 기본 키를 선택한다. 전송 가능한 키나 쿼터 예약이 없으면 요청을 생략한다. 두 키의 값이 다를 때만 독립 경로로 취급한다. 공유 가드 없이 해석기를 사용하는 어댑터는 유효한 선택 키를 우선하고, 없으면 기본 키를 해석한다.
- **로컬 제한** — 현재 YAML 두 곳의 `gpt-search.brave.qps-limit` 기본값은 `1.0`이며, `gpt-search.brave.monthly-quota`는 `GPT_SEARCH_BRAVE_MONTHLY_QUOTA`가 설정되지 않으면 `950`이다. 이 값은 앱의 제한과 키 선택에 쓰인다. Brave가 계정에 부여한 처리량이나 크레딧은 Brave 대시보드에서 별도로 확인한다. [application.yml](../../main/resources/application.yml), [application-llm.yaml](../../main/resources/application-llm.yaml)

Java 설명은 커밋 `1e4369c99f2a`의 HEAD에서 확인했다. `ProviderCredentialResolver.java` 62–73, 95–106, 185–205행, `NovaPropertyAliasEnvironmentPostProcessor.java` 245–258, 278–282행, `BraveSearchService.java` 131–134, 181–196, 323–340, 2109–2134행, `BraveSearchProvider.java` 43–46, 133–164, 231–261행이 근거다. 폐기된 이름의 진단 항목은 같은 HEAD의 `ProbeConfig.java` 643–659행에서 확인했다. 이전 한도 문서 `docs/provider-limits/brave-search-limits.md`도 같은 HEAD의 참고 자료다. 이 파일들은 현재 작업 트리에서 빠져 있으므로 링크는 현재 존재하는 YAML과 CLI 파일에 연결했다.

## Brave 공개 과금과 계정 확인

- **공개 과금** — 2026-11-13 기준, Brave는 각 플랜에 월 `$5` 무료 크레딧을 제공한다. 별도 무료 플랜은 없다. 공개 Search 요금은 요청 1,000회당 `$5`다. 선불 플랜은 월 무료 크레딧을 다 쓰면 충전한 잔액을 차감한다. 충전 잔액도 소진되면 서비스가 일시 중지될 수 있으며 자동 충전 설정에 따라 추가 결제가 발생할 수 있다. 기존 후불 플랜의 초과 사용량은 종량제로 청구된다. [Brave 가격표](https://api-dashboard.search.brave.com/documentation/pricing), [Brave FAQ](https://api-dashboard.search.brave.com/documentation/resources/help-feedback)
- **이 계정** — 실제 플랜과 키가 속한 구독, 잔여 크레딧, 자동 충전 및 지출 한도, 적용되는 요청 한도, 키 유효성은 확인하지 않았다. 계정 소유자는 Brave 대시보드의 API Keys와 Billing/Usage 화면에서 키의 소속 플랜과 사용량·잔액을 확인할 수 있다. 같은 플랜에 여러 키를 발급할 수 있으므로 키가 둘이라는 사실만으로 월 크레딧이 두 배가 되지는 않는다. [Brave FAQ](https://api-dashboard.search.brave.com/documentation/resources/help-feedback)
