# API 호환성

- [Gradle](../../../build.gradle.kts#L117)은 Java 17이다. LangChain4j core/OpenAI는 `1.0.1`이며 기존 all-MiniLM 모듈은 `1.0.1-beta6`다. 해석과 허용 목록은 [기존 호환 메모](../LANGCHAIN4J_PIN_COMPAT.md)를 따른다. [공식 릴리스](https://github.com/langchain4j/langchain4j/releases/tag/1.0.1)
- 실행 주체는 [LmsApplication](../../../main/java/com/example/lms/LmsApplication.java#L20)과 실제 registration을 따라 확인한다. Gradle에 컴파일되는 다른 package와 별도 도구 소스셋이 운영 Spring bean이 된다고 가정하지 않는다.
- [DynamicChatModelFactory](../../../main/java/com/example/lms/llm/DynamicChatModelFactory.java) 및 [OpenAiResponsesChatModel](../../../main/java/ai/abandonware/nova/orch/llm/OpenAiResponsesChatModel.java)를 우선 연결한다. `ChatModel`, `EmbeddingModel`, `EmbeddingStore` 인터페이스와 provider 특화 transport를 유지한다. Chat Completions, Responses, Gemini native, Ollama NDJSON의 응답 파서는 각각 다르다.
- 응답의 nullable 구조, byte cap, timeout, HTTP·JSON·WS·SSE 오류, 취소와 예산을 분리한다. 총 deadline보다 짧은 provider timeout과 기존 budget context를 함께 적용한다. Java `HttpClient`에는 connection/request timeout이 별도로 있다. Spring WebClient의 scheduler·timeout은 기존 경계에서 고려한다.
- `OPENAI_API_KEY`와 OAuth, Gemini Bearer compatibility와 native key header, Naver 두 인증쌍, Pinecone Api-Key, Deepgram Token, MCP OAuth를 혼용하지 않는다. 기존 Spring property 이름과 store/resolver를 유지한다.
- Embedding fingerprint에는 차원, 모델, 전처리와 거리 정책이 포함된다. 다른 데이터만 있는 store로 자동 fallback하거나 query만 다른 모델로 바꾸면 검색 유효성이 깨진다. 기존 namespace, 차원 가드, upsert 멱등성과 부분 결과 처리를 먼저 확인한다.
- 로컬 MCP는 권한·전송·버전 계약에 따라 다르다. AWX stdio 2024-11-05, OAuth Streamable HTTP의 해당 협상, GLM Java SDK 2.0.0 세대를 분리한다. SDK 2.2.0의 2026-07-28 stateless 모드로 프로젝트가 전환됐다는 증거는 없다. [MCP Java SDK 릴리스](https://github.com/modelcontextprotocol/java-sdk/releases)
- 공개 예제의 새 SDK API는 해당 릴리스의 Java 17 호환성과 의존성 계약을 확인한 뒤 적용한다. 벤더의 TypeScript SDK 예제는 wire 동작을 이해하는 참조로 읽는다. [공식 원본과 내부 스키마](schemas/README.md)
