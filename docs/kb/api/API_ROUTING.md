# API 선택과 대체

목표의 출력 형식과 데이터 전송 조건을 먼저 결정한다. [profiles.json](profiles.json)에서 scope와 상태를 확인하고 호출하기 전에 [한도](API_LIMITS.md)와 선택한 제공자 카드만 읽는다.

OpenAI 모델, OAuth, 데이터 공유 혜택, 구독 크레딧, Responses 웹 검색을 변경하는 Devin·SOL 작업은 [OpenAI API 및 웹 검색 명세](OPENAI_API_AND_WEB_SEARCH.md)의 데이터 경계와 검증 명령을 적용한다. 사용한 모델, 과금 근거 또는 공급자 분기 규칙이 바뀌면 같은 변경에서 명세의 확인 일자와 관측 범위를 갱신한다.

| 작업 | 우선 확인 | 대체와 선택 조건 |
|---|---|---|
| 동의한 사용자 위치 응답 | [LocationService](../../../main/java/com/example/lms/location/LocationService.java#L195) | 최근 좌표를 지도 링크와 함께 표시한다. 주소 변환이 비어 있을 때 좌표 응답으로 내려가며, 동의와 데이터 유효기간을 확인한다. |
| 공개 `/chat` 프리페치의 [Hybrid 검색](../../../main/java/com/example/lms/search/provider/HybridWebSearchProvider.java#L73) | [Brave](providers/search.md#brave-web), [Naver](providers/search.md#naver-web) | Hybrid 검색은 요청의 검색 조건과 공급자 상태·시간 예산을 따른다. 별도 RAG 경로에서는 자격·호출 예산 및 응답 증거에 따라 [Tavily](providers/search.md#tavily-search)로 원문 근거를 보강한다. SerpApi는 엔진 결과가 필요하고 승인된 경우만 선택한다. |
| 한국어 웹 문서, 지역 또는 시점 | [Naver 웹](providers/search.md#naver-web), [Brave](providers/search.md#brave-web) | Brave의 freshness·locale과 Naver 웹문서 응답 구조를 확인한다. |
| 개발 문서·코드 검색 | [Exa REST](providers/search.md#exa-search), [Exa MCP](providers/agents.md#exa-mcp) | OpenAI 공식 문서는 [Docs MCP](providers/agents.md#openai-docs-mcp). 공개 저장소 구조는 [DeepWiki](providers/agents.md#deepwiki-mcp)를 사용하고 해당 소스 파일을 직접 대조한다. |
| 신선도 및 권위가 필요한 검색 | Brave의 날짜·도메인 조건, Naver의 적절한 vertical, Exa의 date/domain 옵션 | 어떤 결과에 출처가 실제로 붙었는지 확인한다. 공급자 검색 기능을 프로젝트 어댑터가 전달하는지는 카드에서 확인한다. |
| 본문 추출·심층 탐색 | 개발 조사 [Exa](providers/search.md#exa-search), 제품 [Tavily](providers/search.md#tavily-search) | 제품에서는 기존 출처·HTTP 예산 및 본문 추출을 조합한다. [Gemini Grounding](providers/search.md#gemini-grounding)은 해당 진입점에서 생성형 복구가 허용될 때만 확인한다. 모델·도구 과금이 모두 적용될 수 있다. |
| 공개 /chat 일반 생성 | [ChatGPT OAuth](providers/models.md#chatgpt-oauth) | 일반 브라우저 동기·스트리밍 요청은 OAuth 실행 문맥을 설치한다. OAuth 오류와 사용량 제한은 해당 실패로 처리한다. 검색과 임베딩은 각각의 정책을 따른다. |
| 채팅 외 표면·명시적 모델 경로 | [제품 모델 카드](providers/models.md) | 해당 진입점의 권한·실행 문맥에서 API 모델과 대체가 허용되는지 확인한다. Groq API는 제품과 운영 도구에서 퇴역했다. xAI Grok CLI는 별도 실행 경로다. |
| 추론·툴·JSON·이미지 판독 | [OpenAI Responses](providers/models.md#openai-responses) 또는 [Gemini native](providers/models.md#gemini-generate) | 모델별 도구·스키마·멀티모달 채널을 따로 검증한다. 비전의 최종 로컬 대체는 설치된 모델, 크기 및 비용 정책에 따른다. |
| 임베딩·벡터 | [OpenAI/Vercel](providers/vector.md#openai-embedding) 및 현재 저장된 fingerprint | [Ollama](providers/vector.md#ollama-embedding)는 호환 정책을 충족할 때만 대체한다. Pinecone/Upstash 간 비교는 동일 차원·모델·metric·namespace·보유 데이터가 전제다. |
| 재순위·그래프 근거 | [Cohere](providers/vector.md#cohere-rerank), [ONNX](providers/vector.md#onnx-rerank), [Neo4j](providers/vector.md#neo4j-bolt) | 랭킹 점수는 공급자 간 직접 비교하지 않는다. 그래프·벡터 결과의 ID 및 근거를 보존한다. |
| 음성 및 이미지 생성 | [미디어 카드](providers/media.md) | 장시간 스트림은 Soniox/Deepgram 계약, 완료 발화는 예산이 확인된 Gemini 계약, 이미지 생성은 OpenAI Images 및 기존 작업 큐. 변환 길이와 오류 이벤트를 함께 확인한다. |
| 판단·오케스트레이션 | [JEV](providers/agents.md#jev-gateway-evaluate), [AWX MCP](providers/agents.md#mcp-awx-stdio), [managed fleet](providers/agents.md#agy-fleet-mcp) | JEV 실패 시 기존 deterministic 결과. MCP 먼저 transport와 도구 스키마를 발견하고 run 상태와 native 증거를 구분한다. |

제품 코드의 확인 출발점은 [SearchDecisionService](../../../main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java), [AdaptiveWebSearchHandler](../../../main/java/com/example/lms/integration/handlers/AdaptiveWebSearchHandler.java), [RetrieverChainConfig](../../../main/java/com/example/lms/config/RetrieverChainConfig.java), [PolicyBasedModelRouter](../../../main/java/com/example/lms/service/routing/PolicyBasedModelRouter.java), [LangChainConfig](../../../main/java/com/example/lms/config/LangChainConfig.java)다. [기존 라우팅 정책](../../API_ROUTING_SPEC.md)의 오류 계약을 재사용한다. 공개 채팅의 [동기](../../../main/java/com/example/lms/api/ChatApiController.java#L5530)·[스트리밍](../../../main/java/com/example/lms/api/ChatApiController.java#L2935) 진입점 및 [실행 가드](../../../main/java/com/example/lms/service/chat/ChatRunExecutionContext.java#L53)를 함께 확인한다.

명시한 검색 제공자 ID가 모두 미지원이면 적응형 검색은 호출 없이 다음 RAG 단계로 진행한다. 유효한 ID가 섞여 있으면 지정 순서를 유지한다. 선택이 비어 있거나 생략됐으면 적응형 경로의 언어별 기본값을 사용한다. 검색 후보와 폴백은 소스와 등록 정책에서 확인한 공식 API로 제한한다. 비공식 HTML 검색, 미검증 메타검색 기본 엔진, 퇴역 제공자의 재등록을 금지한다.

## 구조화 데이터 활용

- 검색 태그는 capability이고 벤치마크 순위가 아니다. `keyword`는 검색 문자열, `semantic`은 의미 탐색 모드·기능, `fresh`는 날짜·신선도 기능, `technical`은 기술 근거에 적합한 도구 표면, `extract`는 본문·하이라이트 이용 가능성을 뜻한다. `grounded-answer`는 생성과 검색 근거의 결합이다. 지원 범위와 실제 Java 전달 필드는 제공자 카드에서 확인한다.
- `latencyMsP95`, `qualityScore`, `parallelLimit`, `accountQuota`가 `null`이면 미측정 또는 계정 의존이다. 공식 단가·hard limit는 [한도](API_LIMITS.md)에 있고, 모델 문서의 성능과 현재 서비스의 관측값을 구분한다.
- 현재 성능 비교가 필요한 경우 동일 시간대·표면·공개 테스트 입력, 제공자별 요청 수 및 cache warm/cold를 기록한다. latency 분포, 품질 판정 기준, 출처 URL 적중률, 429/5xx/timeout 빈도, 취소 후 추가 호출, 비용을 함께 남긴다. 단일 성공은 병렬 처리와 품질 우위를 입증하지 않는다.
- 자동 추천은 사용 가능 상태, 버전, 입력을 전송할 권한, 요청 형식, 계정 예산, 요청·토큰 동시성 및 대체 가능성을 모두 확인한다. `fallbacks`는 검토 후보이며 실제 실행 순서는 Java/runtime 정책이 정한다.
- 프로필의 `routeTasks`는 작업별 후보 ID, 기대 출력 및 제한을 제공한다. `measurementPolicy`는 성능 기록에 필요한 필드와 후보를 선택하기 전에 확인할 조건을 명시한다.

## JEV 활용과 한계

현재 `WEB_NEED`는 자격 있는 `AUTO` 결정에서만 휴리스틱 검색 필요·깊이를 조언한다. `JevSearchNeedAdvisor`는 기존 providers, topK를 유지한다. `JevRetrievalGateHandler`와 메인 controller를 함께 확인한다. 기존 CLI용 orchestration의 JEV choice 질문과 작업별 capability 점수는 별도 설계다. 새 `profiles.json`을 읽어 제품 검색 제공자를 선택하는 경로는 구성되어 있지 않다. [제품 SearchNeed](../../../main/java/com/example/lms/gptsearch/decision/JevSearchNeedAdvisor.java#L18) · [오케스트레이션 JEV](../../ORCHESTRATION_DYNAMIC_JEV.md)

프로필을 근거로 하는 라우팅 실험에서는 현재 allowlist와 deterministic eligibility를 먼저 적용하고, 선택 가능한 옵션의 짧은 공개 특징만 Choice 질문에 준다. 판단과 검색 출처를 혼동하지 않으며 예산·권한·중복·실패 처리는 기존 resolver가 책임진다. 구현 전 동등 입력과 기존 결정 경로 비교가 필요하다.
