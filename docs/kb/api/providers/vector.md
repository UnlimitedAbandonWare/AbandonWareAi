# 임베딩, 벡터 및 그래프

기준일 2026-11-28 KST. 항목의 상태는 [API 색인](../API_INDEX.md), 비용은 [한도](../API_LIMITS.md), 요청 예제는 [레시피](../API_RECIPES.md)에서 확인한다. 기재된 기능은 소스·공식 계약이며 운영 실행 관측은 [조사 기록](../AUDIT.md)을 따른다.

## vercel-embedding

`POST /v1/embeddings` · chat · `wired` · 설정 `AI_GATEWAY_API_KEY`

OpenAI 호환 `model,input` 및 `data[].embedding`. 코드의 Vercel Gateway embedding lane이 해당 형식을 사용한다. cohere 모델을 게이트웨이에서 호출하는 형태는 직접 Cohere embed/rerank의 JSON과 다를 수 있다. 모델 ID, 역할별 input 유형과 출력 차원을 공통으로 검증한다.

[프로젝트 소스](../../../../main/java/com/example/lms/config/LangChainConfig.java#L273) · [공식 참조](https://vercel.com/docs/ai-gateway/sdks-and-apis) · 2026-11-28

## openai-embedding

`POST /v1/embeddings` · chat · `wired` · 설정 `OPENAI_API_KEY`

Bearer, `model,input`, 모델별 선택 `dimensions,encoding_format`. 정상 `data[].{index,embedding},usage`. Java `LangChainConfig.embeddingModel` 및 `ApiLaneEmbeddingModel`이 사용한다. 입력 문서/질문 fingerprint를 맞춘다. 400 dimension·입력 제한과 429를 다르게 처리하며 교차 모델 벡터 대체를 금지한다.

[프로젝트 소스](../../../../main/java/com/example/lms/config/LangChainConfig.java#L243) · [공식 참조](https://developers.openai.com/api/reference/resources/embeddings/methods/create) · 2026-11-28

API 우선 임베딩 래퍼는 모델을 한 번 호출하고 그 호출에서 전달된 401·403·429에 따라 폴백한다. 현재 빌더는 LangChain4j 1.0.1의 기본 재시도 2회를 적용하며 SDK가 429를 재시도 가능한 예외로 매핑한다. 실제 HTTP 요청 수를 검증할 때는 래퍼 호출과 SDK 요청을 각각 센다. [프로젝트 빌더](../../../../main/java/com/example/lms/config/LangChainConfig.java#L343) · [SDK 임베딩 구현](https://github.com/langchain4j/langchain4j/blob/1.0.1/langchain4j-open-ai/src/main/java/dev/langchain4j/model/openai/OpenAiEmbeddingModel.java#L53) · [SDK 오류 매핑](https://github.com/langchain4j/langchain4j/blob/1.0.1/langchain4j-core/src/main/java/dev/langchain4j/internal/ExceptionMapper.java#L48)

## ollama-embedding

`POST /api/embed` · chat · `wired` · 설정 `EMBED_BASE_URL`, `OLLAMA_HOST`

Native JSON `model,input` → `embeddings[][]`. 입력은 텍스트 한 개 또는 배열. 선택 `truncate,dimensions,options`는 모델과 서버 지원을 확인한다. 일부 호환 레거시 `/api/embeddings`의 `prompt/embedding`과 계약이 다르다. 제품은 설정된 경우 기존 API-first 정책의 fallback을 사용한다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/embedding/OllamaEmbeddingModel.java#L1) · [공식 참조](https://docs.ollama.com/api/embed) · 2026-11-28

## hf-embedding

`POST feature extraction (legacy adapter URL)` · conditional · `verify_needed`

어댑터 코드는 `embeddings.hf.api-url/api-key/model`을 읽으며 기본 호스트는 레거시 Inference API다. 현재 공식 Feature Extraction 및 공급자별 endpoint의 호환은 미검증이다. `inputs` 응답의 텐서 차원과 pooling을 확인하는 별도 fixture가 필요하다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/embedding/HfInferenceEmbeddingModel.java#L30) · [공식 참조](https://huggingface.co/docs/inference-providers/tasks/feature-extraction) · 2026-11-28

## cohere-rerank

`POST /v2/rerank` · chat · `wired` · 설정 `COHERE_API_KEY`, `AI_GATEWAY_API_KEY`

JSON `model,query,documents` 및 선택 `top_n,max_tokens_per_doc` → `results[].{index,relevance_score}`. Bearer. `rerank.api.enabled` 기본 false 및 코드 기본 1200 ms. 제공자 실패는 기존 재순위 후보로 처리하고 정렬 점수를 제공자 사이에서 그대로 비교하지 않는다. [한도](https://docs.cohere.com/docs/rate-limits)

[프로젝트 소스](../../../../main/java/com/example/lms/service/rag/BiEncoderReranker.java#L61) · [공식 참조](https://docs.cohere.com/v2/reference/rerank) · 2026-11-28

## onnx-rerank

`in-process` · chat · `wired`

프로세스 내 재순위 모델이다. HTTP, 인증, API 무료 크레딧 해당 없음. 실행 허용 플래그, 모델 로드, semaphore와 계획 수준 guard를 확인한다. Cohere와 품질·속도를 비교한 프로젝트 측정값은 없다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/rag/HybridRetriever.java#L62)

## pinecone-vector

`POST /query, POST /vectors/upsert` · chat · `wired` · 설정 `PINECONE_API_KEY`

제어면의 index 이름으로 data-plane host를 확정한 뒤 `Api-Key` 및 프로젝트의 `X-Pinecone-API-Version: 2025-10`으로 접근한다. POST `/query`에 `vector,topK,namespace,filter`, 응답 `matches`. POST `/vectors/upsert`에 `vectors[].{id,values,metadata}`, 응답 `upsertedCount`. 코드가 cosine/dense/차원과 host를 검사한다. 429, 차원 오류, 부분 쓰기를 독립 처리한다. [코드 버전과 일치하는 레퍼런스](https://docs.pinecone.io/reference/api/2025-10/data-plane/query)

[프로젝트 소스](../../../../main/java/com/example/lms/service/vector/PineconeVectorStoreAdapter.java#L48) · [공식 참조](https://docs.pinecone.io/reference/api/2025-10/data-plane/query) · 2026-11-28

기본 설정은 `retrieval.vector.enabled=true`다. `local` 프로필의 `VECTOR_STORE` 미설정 기본값은 `pinecone`이고 `verification` 프로필은 `memory`를 지정한다. `LangChainConfig`의 `memory` 기본값은 `vector.store`가 미설정된 경우에 적용된다. 현재 운영 백엔드는 적용 프로필과 런타임 설정으로 확인한다. [기본 설정](../../../../main/resources/application.yml#L111) · [local](../../../../main/resources/application-local.yml#L148) · [verification](../../../../main/resources/application-verification.properties#L116) · [Java 기본값](../../../../main/java/com/example/lms/config/LangChainConfig.java#L457)

## upstash-vector

`POST /query, POST /upsert` · chat · `wired` · 설정 `UPSTASH_VECTOR_URL`, `UPSTASH_VECTOR_TOKEN`, `UPSTASH_VECTOR_API_KEY`

Index REST URL과 Bearer. `/query`에 `vector,topK,includeMetadata` 등. 정상 `result[].{id,score,metadata}`. Upsert는 id/vector/metadata, 응답의 성공 상태 확인. 읽기와 쓰기 권한 및 namespace가 구분된다. Fallback은 데이터 가용성과 동일 fingerprint를 모두 요구한다. [요금](https://upstash.com/pricing/vector)

[프로젝트 소스](../../../../main/java/com/example/lms/service/vector/UpstashVectorStoreAdapter.java#L306) · [공식 참조](https://upstash.com/docs/vector/api/endpoints/query) · 2026-11-28

## qdrant-vector

`POST /collections/{collection}/points/search` · conditional · `unconnected`

제품 기본 Spring 스캔 밖의 별도 `com.abandonware.ai` 계열이다. 기존 `/points/search`는 v1.18.x 공식 레퍼런스에서 deprecated. 신규 API `POST /collections/{collection}/points/query`는 `query,limit`와 `result.points` 구조라서 기계적 교체가 불가능하다. 관리형 auth `api-key`. 가까운 data plane이더라도 제품 사용 여부 별도 증거가 필요하다. [Query](https://api.qdrant.tech/api-reference/search/query-points)

[프로젝트 소스](../../../../main/java/com/abandonware/ai/vector/qdrant/QdrantClient.java#L34) · [공식 참조](https://api.qdrant.tech/v-1-18-x/api-reference/search/points) · 2026-11-28

## neo4j-bolt

`Neo4j Java Bolt driver, Cypher transactions` · chat · `wired` · 설정 `RETRIEVAL_KG_NEO4J_ENABLED`, `RETRIEVAL_KG_NEO4J_URI`, `RETRIEVAL_KG_NEO4J_USER`, `RETRIEVAL_KG_NEO4J_PASSWORD`. 기존 fallback 이름 `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`.

Java driver 5.23.0을 쓰는 Bolt GraphRAG 경로. `Neo4jKnowledgeGraphClient`가 기본 자격과 timeout을 설정하고 Cypher query·params로 그래프 후보를 읽는다. 프로젝트 기본 비활성, `neo4j-local` opt-in 프로필 별도. 세션을 스레드 간 공유하지 않고 관리 트랜잭션의 transient 재실행과 쓰기 idempotency를 확인한다. HTTP OpenAPI 해당 없음. [가격](https://neo4j.com/pricing/) · [Java transactions](https://neo4j.com/docs/java-manual/current/transactions/)

[프로젝트 소스](../../../../main/java/com/example/lms/service/rag/kg/Neo4jKnowledgeGraphClient.java#L528) · [공식 참조](https://neo4j.com/docs/java-manual/current/connect/) · 2026-11-28
