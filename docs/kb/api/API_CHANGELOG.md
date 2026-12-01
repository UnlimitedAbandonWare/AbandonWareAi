# API 변경 및 갱신

## 2026-11-28 KST

| 대상 | 확인한 변경 또는 차이 | 프로젝트에서 확인할 위치 |
|---|---|---|
| Vercel JEV | 신규 연동의 `/v1/decisions`. 레거시 `/v1/evaluate`는 deprecated이며 기존 연동에 대한 종료 날짜는 참조 페이지에서 확인되지 않았다. `state`→`input`, keyed questions/answers→배열. Jev 1.14의 명시적 모델 ID와 이미지/장문은 별도 capability. [Vercel Decision](https://vercel.com/docs/ai-gateway/modalities/decision#v1evaluate-deprecated) · [Jev 1.14](https://vercel.com/changelog/typesafe-ais-jev-1-14-is-now-available-on-ai-gateway) | [JevGatewayClient](../../../main/java/com/example/lms/assist/JevGatewayClient.java#L71) |
| Tavily | 공식 최근 레퍼런스는 Bearer를 안내한다. 제품 Java의 `api_key` body 방식과 실제 wire 호환 판정 필요. [레퍼런스](https://docs.tavily.com/documentation/api-reference/endpoint/search) · [변경 이력](https://docs.tavily.com/changelog) | [TavilyWebSearchRetriever](../../../main/java/com/example/lms/service/rag/TavilyWebSearchRetriever.java#L102) |
| Exa | `highlights.numSentences`는 deprecated. 하이라이트 길이 제어는 `maxCharacters`. Wrapper의 `useAutoprompt`는 내려받은 OpenAPI에 없다. 2026-10-19 변경 이력은 `lite`·`auto`·`deep`을 권장하며, 응답 `warnings`·`notices`를 안내한다. `lite`는 캐시 콘텐츠를 사용한다. [공식 변경 이력](https://exa.ai/docs/changelog) · [공식 OpenAPI](https://exa.ai/docs/exa-spec.yaml) | [Exa wrapper](../../../scripts/devin_search_plugin.py#L291) |
| Qdrant | v1.18.x `points/search`에 사용 중단 예고가 표시된다. 현재 기본 문서 v1.20.x의 `points/query`는 요청과 응답 envelope가 다르다. [Search](https://api.qdrant.tech/v-1-18-x/api-reference/search/points) · [Query](https://api.qdrant.tech/api-reference/search/query-points) | [QdrantClient](../../../main/java/com/abandonware/ai/vector/qdrant/QdrantClient.java#L34) |
| Pinecone | 최신 문서 기본 버전 2026-07, 프로젝트 REST 헤더 2025-10. [고정 버전 참조](https://docs.pinecone.io/reference/api/2025-10/data-plane/query) | [Pinecone adapter](../../../main/java/com/example/lms/service/vector/PineconeVectorStoreAdapter.java#L198) |
| Google CSE | 신규 고객 등록 종료. 기존 고객은 2027-01-01까지 대체 수단 전환. [Google](https://developers.google.com/custom-search/v1/overview) | 제품 스텁 및 기본 후보 제거. Gemini Search Grounding은 별도 경로. |
| OpenAI / Gemini | 모델 선택 전 현재 API 스냅샷·모델 retirement 및 만료 날짜를 확인한다. 공개 OpenAI 문서에는 2026-11-30 Evals read-only 일정이 있다. 별도 API 모델 폐지로 해석하지 않는다. [OpenAI 종료 일정](https://developers.openai.com/api/docs/deprecations) · [Gemini 종료 일정](https://ai.google.dev/gemini-api/docs/deprecations) | [모델 카탈로그](../../../main/resources/configs/cloud-models.manifest.yaml) |
| MCP | 버전별로 framing·협상·routing headers가 다르다. 새 2026-07-28 stateless 세대 지원은 현재 저장소와 별도로 확인한다. [MCP 사양](https://modelcontextprotocol.io/specification/2026-07-28) · [Java SDK releases](https://github.com/modelcontextprotocol/java-sdk/releases) | [GLM 소스셋](../../../build.gradle.kts#L1085) |
| Devin | 현재 공개 문서는 플랜별 가격을 명시하고 개인 실행의 현재 자격은 CLI/selector에서 보도록 안내한다. 로컬 policy의 무료 종료일은 계정 카탈로그 결과와 함께 본다. [AI Models](https://docs.devin.ai/desktop/models) | [fleet manifest](../../../var/api-knowledge-20261128/fleet-manifest.json) |

기존 watcher의 첫 baseline에서 정규화된 변경 그룹 21개를 관측했다. 2026-12-01에는 Gemini 2.5 Pro 호출이 3.8 Flash로, 2.5 Flash 호출이 3.5 Flash-Lite로 자동 재지정되고 각각 새 단가가 적용된다고 Google이 명시한다. OpenAI의 `gpt-5` 제품군 중 기본·mini·nano·pro 항목은 2026-12-11 종료 일정과 각 대체 후보를 확인한다. 코드의 모델 별칭을 변경하기 전에 현재 활성 사용 여부를 구분한다. [Google 공식 일정](https://ai.google.dev/gemini-api/docs/deprecations) · [OpenAI 공식 일정](https://developers.openai.com/api/docs/deprecations)

## 같은 날 후속 소스 정리

- 더 이상 사용하는 위치 공급자가 없는 경로에서는 동의와 좌표 응답을 이어간다. 프로젝트의 종료된 외부 호출과 해당 예제는 활성 색인에서 제외했다.
- Exa의 개발 조사 REST와 미연결 Java 어댑터를 별도 항목으로 기록했다. 제품 호출은 기존 retriever의 등록과 예산 정책을 따른다. [Exa 공식 검색](https://exa.ai/docs/reference/search)
- 공개 `/chat`의 생성은 OAuth 실행 가드에 맞춰 문서를 정정했다. 기존 JEV 레거시 평가와 제품 MCP 협상을 유지하며, 각각의 공식 신규 계약은 마이그레이션 참조로 남긴다. [Vercel Decision](https://vercel.com/docs/ai-gateway/modalities/decision) · [MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28)

## 선택 갱신 절차

1. 작업에 해당하는 profile, provider 카드, 직접 필요한 가격/버전 표만 읽는다. 작업이 계약·요금·허용량을 바꾸거나 값이 오래됐으면 해당 공식 페이지를 다시 확인한다. 상태가 `official_reference_linked`, `verify_needed` 또는 deprecated이면 해당 항목부터 재검증한다.
2. 기존 공개 변경 감지기는 OpenAI/Gemini의 가격, rate limit, deprecation만 정규화해 로컬 SQLite에서 차이를 계산한다. 프로젝트 운영 API 키나 제품 요청을 사용하지 않는다.

   ```powershell
   python -B scripts/verify_provider_limits_freshness.py official-changes --state var/api-knowledge-20261128/official-changes.sqlite3 --summary
   python -B scripts/verify_provider_limits_freshness.py official-changes --state var/api-knowledge-20261128/official-changes.sqlite3 --list-alerts
   python -B scripts/provider_limits_janitor.py check --json
   ```

3. 그 밖의 제공자는 해당 `official`과 pricing/changelog 링크만 조회한다. 원본에 ETag/Last-Modified가 있으면 조건부 조회를 사용한다. 공식 스키마 receipt의 SHA-256이 바뀌면 영향을 받는 path·operation·필드만 비교한다. Markdown을 가져오면 변경 섹션, 효과 날짜, 계정/지역 범위 및 코드 앵커를 기록한다.
4. 제공자 카드, profile, 이력의 영향을 받은 항목만 갱신한다. HTTP 304는 문서 변화 없음이다. 404·redirect는 이동 또는 지원 상태를 판정할 근거를 별도로 확인한다. 401/403/429는 그 확인에서 중단하고 원인을 기록한다. 실제 사용 입증에는 가림 처리된 provider/operation/상태의 날짜 있는 관측이 필요하다.
5. 스키마 파일의 link/hash 및 예제 검사를 실행한다. 소스와 공식 계약이 충돌하면 기존 구현과 공식 기대를 모두 기록하고 테스트 환경에서 재현한다.

새 예약 작업을 설치하지 않았다. 기존 도구의 수동 실행 결과만 보고하며 broad crawl 대신 해당 섹션을 가져온다.
