# 요청·응답 예제와 확인 순서

[wire-examples.json](schemas/wire-examples.json)은 우선순위가 높은 호출 25개의 요청, 정상 결과, 실패 예제를 담는다. 나머지 작업의 주요 필드와 공식 예제는 [제공자 카드](API_INDEX.md#작업별-목록)에서 찾는다. 예제는 합성 데이터이고 제공자 API에는 전송하지 않았다. `contract=project`는 현재 코드가 쓰는 필드의 일부이며 `contract=vendor`는 공식 레퍼런스 중심이다. 자격값·계정 ID는 로컬 resolver에 맡긴다.

| 작업 | 최소 요청 | 판독 |
|---|---|---|
| 검색 | Brave GET `q,count`와 `X-Subscription-Token`. Naver GET `query,display,start`와 해당 인증쌍. Exa POST `{"query":"Java 17 HttpClient","numResults":3}`와 `x-api-key`. Tavily는 [공식과 프로젝트 차이](providers/search.md#tavily-search) 확인. | 각각 `web.results`, `items`, `results`를 확인한다. JSON 200의 빈 배열과 HTTP 429를 구분한다. |
| 생성 | Chat Completions의 `model,messages`, OpenAI Responses의 `model,input`, Gemini native의 `contents[].parts`. | `choices[].message`, `output[]`, `candidates[]` 각각의 parser를 사용한다. 응답 종료 상태·사용량·근거도 분리한다. |
| 임베딩과 벡터 | 임베딩은 모델·입력. 벡터 query는 실제 차원과 index, namespace, `topK`. | 내부 fixture의 2차원 벡터는 shape 예시다. 실서비스와 동일한 fingerprint는 별도 검증한다. |
| 음성 | Soniox는 WebSocket 초기 JSON을 보낸 후 binary를 보낸다. Deepgram은 URL query와 Token 헤더로 연결하고 binary PCM 및 `KeepAlive`/`CloseStream` 제어를 보낸다. Gemini native는 원 오디오 parts를 사용한다. | final 여부, `error_type`/close code/HTTP quota와 빈 전사를 분리한다. |
| JEV | 현재 Java 형식의 `model,state,questions,providerOptions`. 승인된 질문 라벨만 사용. | `routeDecision` 샘플은 `answers.routeDecision.choice`로 decode한다. Typed SearchNeed는 `choice`와 확률·threshold를 확인하고 실패 때 baseline을 유지한다. |
| MCP | stdio legacy는 먼저 `initialize` 협상 후 `notifications/initialized`, `tools/list`. | 예제에 등록된 도구 하나와 일부 필드를 발췌했다. 실제 연결에서 전체 `inputSchema`를 읽고 `tools/call`. protocol `error`와 result의 `isError`를 구분한다. |

## 오류를 처리하는 패턴

- 기존 클라이언트에서 deadline과 취소를 우선 적용한다. `400`의 필드 오류는 입력 계약으로 확인한다. `401/403`은 해당 자격·권한을 확인하고 반복 호출하지 않는다. `402`는 결제·크레딧 증거를 본다. `429`는 이 조사에서 재호출하지 않으며 제한 범위와 reset을 기록한다.
- 외부 실패 시 해당 제공자 계약의 대체 eligibility를 확인한다. `5xx`·transport timeout과 200+empty는 독립 상태다. 비동기 조회에서는 상위 timeout이 연결을 취소해도 공급자 요청이 이미 발생했을 수 있으므로 청구 여부를 추정하지 않는다.
- `status, provider, operation, route, elapsedMs, count, reason`을 관측한다. raw API 키, request header, 계정 식별자, 큰 응답·개인 입력은 저장하지 않는다. APIKit fixture의 200은 mock 응답이다.
- `GET /api/integrations/check`는 제품 내부에서 Brave, MediaWiki, 벡터 저장소에 실제 요청할 수 있는 진단이다. 무비용 health probe에는 이미 확인한 `GET /chat`을 사용하고, 제공자 검증은 권한과 승인된 예산을 먼저 확인한다.

## 오프라인 확인

```powershell
python -B -m unittest discover -s scripts/apikit -t . -p 'test_*.py'
python -B -m unittest scripts.test_jev_java_contract_fixture scripts.test_awx_mcp_stdio_protocol.ProtocolTest scripts.apikit.test_apikit.FixtureClassification
python -B -m unittest discover -s scripts -p test_provider_api_change_watch.py
```

제품 런타임 검증은 위 테스트와 별개다. 승인된 검증에서 요청을 한 번 실행하고 예상 provider가 실제로 호출된 증거, 응답 shape, 오류 분류, 시각을 보존한다. 로그인/권한 오류나 사용량 불명으로 진행할 수 없으면 같은 경로를 반복 호출하지 않는다.
