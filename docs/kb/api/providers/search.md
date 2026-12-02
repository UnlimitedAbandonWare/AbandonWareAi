# 검색 및 원문 추출

기준일 2026-11-28 KST. 항목의 상태는 [API 색인](../API_INDEX.md), 비용은 [한도](../API_LIMITS.md), 요청 예제는 [레시피](../API_RECIPES.md)에서 확인한다. 기재된 기능은 소스·공식 계약이며 운영 실행 관측은 [조사 기록](../AUDIT.md)을 따른다.

## exa-search

`POST /search` · tools · `wired` · 설정 `EXA_API_KEY`

개발 조사에서 `scripts/devin_search_plugin.py`가 공식 API에 `x-api-key`를 보내고, `results[].title/url/highlights/text/score`를 근거 카드로 줄인다. 필수 `query`. 선택 `type`, `numResults`, `category`, `includeDomains`, `startPublishedDate`, `contents.text/highlights`. 탐색 모드와 결과 수는 단가를 바꾼다. 정상 응답은 URL과 추출 텍스트. 인증 오류, 한도 및 빈 결과를 각각 분기한다. wrapper가 보내는 `highlights.numSentences`는 공식 이력에서 deprecated이고 신규 길이 제어는 `maxCharacters`다. `useAutoprompt`는 현재 내려받은 계약에 없다. 유효성은 실제 호출로 확인하지 않았다. [공식 변경 이력](https://exa.ai/docs/changelog) · [공식 OpenAPI](https://exa.ai/docs/exa-spec.yaml)

[프로젝트 소스](../../../../scripts/devin_search_plugin.py#L291) · [공식 참조](https://exa.ai/docs/reference/search) · 2026-11-28

## exa-java-adapter

`POST /search` · chat · `unconnected` · 설정 `EXA_API_KEY`, `gpt-search.exa.initial-allowance-mills`

Java `ExaWebSearchService.search`의 로컬 할당량 기본값은 0이고 최대 결과는 10개다. 의미 탐색 요청과 남은 예산·시간 조건이 맞을 때 `auto`, 그 밖의 접수 가능한 경우 `lite`를 요청한다. 서버 호출 테스트와 개발 조사 REST는 구별한다. 현재 제품 제공자 열거형과 호출 경로에는 이 Java 어댑터가 연결되어 있지 않다. 수치들은 코드의 입력·예산 가드다. [제공자 열거형](../../../../main/java/com/example/lms/gptsearch/web/ProviderId.java) · [공식 검색 모드](https://exa.ai/docs/reference/search)

[프로젝트 소스](../../../../main/java/com/example/lms/search/provider/ExaWebSearchService.java#L89) · 2026-11-28

## brave-web

`GET /res/v1/web/search` · chat · `wired` · 설정 `BRAVE_API_KEY_FREE`, `BRAVE_API_KEY`

Java는 `X-Subscription-Token`, `q`, `count`를 보낸다. 근거 권위 확인 경로에서 `extra_snippets`를 요청할 수 있다. 공식 선택값 `freshness`, `country`, `search_lang`, `offset`을 추가할 때 프로젝트 경로의 전달 여부를 확인한다. `web.results[].{url,title,description}`을 정규화한다. `query.more_results_available`은 페이지 진행 힌트다. 구현의 쿼터·동시성 제어와 예산이 계정 허용량보다 먼저 제한할 수 있다. 402/429는 관측된 상태로 분류하고 기존 대체 경로를 사용한다. [변경 이력](https://api-dashboard.search.brave.com/app/documentation/web-search/api-changelog)

[프로젝트 소스](../../../../main/java/com/example/lms/service/web/BraveSearchService.java#L899) · [공식 참조](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started) · 2026-11-28

## brave-context

`LLM Context (vendor capability)` · conditional · `unconnected`

별도 LLM Context 엔드포인트는 검색 결과와 구조가 다르다. `web.results` 파서로 보내면 근거가 사라질 수 있다. 현재 `BraveSearchService`는 Web Search를 호출한다. GET `/res/v1/llm/context`을 별도 기능으로 검토하거나 현재 Web Search의 스니펫을 사용한다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/web/BraveSearchService.java#L1262) · [공식 참조](https://api-dashboard.search.brave.com/documentation) · 2026-11-28

## naver-web

`GET /v1/search/webkr.json` · chat · `wired` · 설정 `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`, `NAVER_KEYS`

비로그인 방식. 헤더 `X-Naver-Client-Id`, `X-Naver-Client-Secret`. 필수 `query`, 선택 `display`와 `start`. 코드가 기본 첫 페이지를 조회한다. 정상은 `total/start/display/items[].{title,link,description}`. 오류는 HTTP와 `errorCode/errorMessage` 조합이다. Naver 웹문서와 블로그·뉴스는 각각 다른 경로다. 제품 출처 정책 및 타임아웃을 거친다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/NaverSearchService.java#L1361) · [공식 참조](https://developers.naver.com/docs/serviceapi/search/web/web.md) · 2026-11-28

## naver-apihub

`GET /search/v1/webkr` · chat · `wired` · 설정 `NAVER_APIHUB_CLIENT_ID`, `NAVER_APIHUB_CLIENT_SECRET`

Java가 분기하는 Naver Cloud API Hub 전용 기반 URL, 인증쌍 및 경로다. `X-NCP-APIGW-API-KEY-ID`, `X-NCP-APIGW-API-KEY` 헤더에 `query`, `display`, `start`, `format=json`을 사용한다. 두 Naver 경로의 키와 일일 할당량을 공유한다고 가정하지 않는다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/NaverSearchService.java#L1359) · [공식 참조](https://api.ncloud-docs.com/docs/naver-api-hub-search-webkr) · 2026-11-28

## tavily-search

`POST /search` · chat · `wired` · 설정 `TAVILY_API_KEY`

공식 요청은 `Authorization: Bearer`와 JSON `query`다. 선택 `max_results`, `search_depth`, `topic`, `include_domains/exclude_domains`, `include_answer`, `include_raw_content`. 정상 `results[].{title,url,content,score}`. 현 Java는 `api_key`를 JSON 본문에 보내는 레거시 형태이며 `query/max_results`만 전달한다. 공식 Bearer와의 실제 호환은 확인이 남았다. deadline 및 호출 예산은 HTTP 직전 점검한다. 400은 입력 계약, 401/403은 인증·권한, 429 및 크레딧 고갈은 별도 상태로 처리한다. [변경 이력](https://docs.tavily.com/changelog)

[프로젝트 소스](../../../../main/java/com/example/lms/service/rag/TavilyWebSearchRetriever.java#L106) · [공식 참조](https://docs.tavily.com/documentation/api-reference/endpoint/search) · 2026-11-28

## serpapi-google

`GET /search.json` · chat · `wired` · 설정 `SERPAPI_API_KEY`, `GPT_SEARCH_SERPAPI_API_KEY`

검색 결과 페이지를 JSON으로 받는다. GET `/search.json`의 `engine=google`, `q`, `api_key` 및 코드의 `num`을 확인한다. 선택 국가·언어·위치는 엔진별 계약을 확인한다. 정상 `organic_results[].{title,link,snippet}`, 오류 `error` 및 `search_metadata.status`. URI에 키가 포함되는 방식이므로 풀 URL과 예외 메시지 수집을 피한다. 원문 추출용 Tavily/Exa의 완전한 대체가 아니다.

[프로젝트 소스](../../../../main/java/com/example/lms/gptsearch/web/impl/SerpApiProvider.java#L239) · [공식 참조](https://serpapi.com/search-api) · 2026-11-28

## gemini-grounding

`POST /v1beta/models/{model}:generateContent` · chat · `wired` · 설정 `GEMINI_API_KEY`

Native `generateContent`의 선택 `tools:[{google_search:{}}]`를 켰을 때만 사용한다. `groundingMetadata.webSearchQueries/groundingChunks/groundingSupports`를 해석하고 검색 의도, 실제 관측과 연결 URL을 구분한다. 답변 생성형 경로이므로 목록만 필요한 저비용 검색이나 한국어 로컬 검색과 비용·형태가 다르다.

[프로젝트 소스](../../../../main/java/com/example/lms/learning/gemini/GeminiGateway.java#L158) · [공식 참조](https://ai.google.dev/gemini-api/docs/grounding) · 2026-11-28

## brave-retired-key-alias

`Historical alias` · chat · `retired` · 설정 `BRAVE_SUBSCRIPTION_TOKEN`

프로젝트의 이전 환경 변수 별칭이다. 공식 요청 헤더 `X-Subscription-Token`은 계속 사용한다. 활성 환경 변수는 [brave-web](#brave-web)에 있다.

[프로젝트 소스](../../../../docs/API_ROUTING_SPEC.md#L85)

## mediawiki

`GET /w/api.php` · chat · `wired`

GET `/w/api.php`에 Wikimedia Action API 검색·추출 쿼리를 보내는 별도 경로다. 공식 검색의 핵심 입력은 `action=query`, `list=search`, `srsearch`, `format=json`. 결과 `query.search`, 오류 `error.code/info`. 프로젝트 `search.wiki.*`를 사용하고 실제 연락처가 든 User-Agent를 지정한다. 위키 범위에 적합하며 일반 웹 최신 검색을 대신하지 않는다. [접근 정책](https://www.mediawiki.org/wiki/Wikimedia_APIs/Access_policy) · [호출 한도](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits)

[프로젝트 소스](../../../../main/java/com/example/lms/service/web/MediaWikiClient.java#L57) · [공식 참조](https://www.mediawiki.org/wiki/API:Search) · 2026-11-28

## bing-search-retired

`gpt-search.bing.enabled` 설정으로 보이는 이전 항목이다. 제품 `BingProvider.doSearch`는 빈 결과를 반환한다. Microsoft가 Bing Search APIs를 2025-08-11 종료했다. 기존 프로젝트의 대체 검토는 Brave/Naver다.

[프로젝트 shim](../../../../main/java/com/example/lms/gptsearch/web/impl/BingProvider.java#L30) · [Microsoft 지원 종료](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement)
