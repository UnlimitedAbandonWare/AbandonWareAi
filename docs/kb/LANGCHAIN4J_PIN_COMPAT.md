# LANGCHAIN4J_PIN_COMPAT: LangChain4j 1.0.1 고정 의존성 호환성 가이드 (SSOT)

> **문서 목적:** demo-1 프로젝트의 모든 LangChain4j 의존성은 `1.0.1`로 엄격히 고정(Pin)되어 있습니다. 임의의 버전 업그레이드나 최신(0.35/1.1+) API 호출로 인한 컴파일 오류를 원천 방지합니다.
> **최신 확인:** 2026-11-17 KST (2026-10-13 dependency-compat pin 계승)

---

## 1. 버전 고정 원칙

- **Spring Boot 버전:** 기존 프로젝트 고정 버전 유지 (업그레이드 금지).
- **LangChain4j 라이브러리:** 모든 `dev.langchain4j:*` 의존성은 **정확히 `1.0.1`**.
- **의존성 업그레이드 금지:** 별도의 `dependency-compat` 명시적 지시서 없이 `build.gradle`의 버전을 변경하는 것은 엄격히 금지됩니다.

---

## 2. LangChain4j 1.0.1 주요 API 패턴

### 2.1 EmbeddingModel
```java
// LangChain4j 1.0.1 표준 빌더 패턴
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;

// 모델 호출 시
Response<Embedding> response = embeddingModel.embed(textSegment);
float[] vector = response.content().vector();
```

### 2.2 ChatLanguageModel
```java
import dev.langchain4j.model.chat.ChatLanguageModel;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;

Response<AiMessage> response = chatLanguageModel.generate(messages);
String reply = response.content().text();
```

### 2.3 프롬프트 생성 규칙
- RAG 프롬프트 조립 시 임의의 String format 결합을 지양하고 프로젝트 정본 `PromptBuilder.build(PromptContext)`를 사용합니다.
- 임베딩 차원수(Dimension):
  - OpenAI `text-embedding-3-small`: **1536**
  - Gemini / Local Ollama: **768**
  - 차원 혼합 사용 금지 (`dimension_lock` 검증 필수).
