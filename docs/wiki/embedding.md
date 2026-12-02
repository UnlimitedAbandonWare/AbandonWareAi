---
{
  "sources": [
    {
      "path": "main/java/com/example/lms/config/EmbeddingFallbackConfig.java",
      "sha12": "e8bd3d477bef"
    },
    {
      "path": "main/java/com/example/lms/config/LangChainConfig.java",
      "sha12": "22f2eb0d43f1"
    },
    {
      "path": "main/java/com/example/lms/service/embedding/DecoratingEmbeddingModel.java",
      "sha12": "4df5c3c0ab2e"
    },
    {
      "path": "main/java/com/example/lms/service/embedding/EmbeddingCache.java",
      "sha12": "35d07f99bcf9"
    },
    {
      "path": "main/java/com/example/lms/vector/EmbeddingFingerprint.java",
      "sha12": "7836a02ef63e"
    },
    {
      "path": "main/resources/application-llm.yaml",
      "sha12": "c4f428fd168f"
    }
  ],
  "verified_at": "2026-10-11T14:11:43.671211+00:00",
  "owner_session": "repo-llm-wiki-doc-resume-20261011",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {
    "filedefault.embedding.dimensions": 1536,
    "filedefault.embedding.raw_dimensions": 2560
  },
  "previous_owner_session": "codex-graphrag-rerank-followup-02",
  "verification_scope": "Only changed LangChainConfig embedding selection and config-map ChatWorkflow settings/call boundaries were re-read; unrelated receipts remain historical. Product source change owner UNKNOWN; no runtime/provider/browser verification.",
  "source_change_owner": "UNKNOWN",
  "current_patch_validation": {
    "task": "display-settings-memory-20261012-d3f0ec55",
    "atUtc": "2026-10-12T00:29:21.825219+00:00",
    "paths": [
      "main/resources/application-llm.yaml"
    ],
    "runtime": "NOT_RUN",
    "previous_receipts": "historical beyond listed paths"
  }
}
---
# 임베딩 provider · 차원 · 캐시 · 폴백

1. 주력 bean 소유자는 LangChainConfig.embeddingModel이다(`main/java/com/example/lms/config/LangChainConfig.java:216`). embedding.provider와 legacy embeddings.provider를 EmbeddingFingerprint.resolveProvider로 결정하고 alias 충돌을 거부한다(`main/java/com/example/lms/config/LangChainConfig.java:219`, `main/java/com/example/lms/vector/EmbeddingFingerprint.java:74`).
2. 선택 switch는 openai/gateway/none/ollama를 지원한다. hf와 알 수 없는 provider는 주력 선택에서 거부한다(`main/java/com/example/lms/config/LangChainConfig.java:224`). OpenAI는 쓸 수 있는 키를 검사하고 선택된 model/dimensions로 만든다(`main/java/com/example/lms/config/LangChainConfig.java:225`, `main/java/com/example/lms/config/LangChainConfig.java:234`).
3. 선택된 delegate는 15분 TTL/fingerprint의 Decorator로 감싼다(`main/java/com/example/lms/config/LangChainConfig.java:278`). query와 segment는 같은 cache owner를 사용하고 batch는 중복 key를 예약한다(`main/java/com/example/lms/service/embedding/DecoratingEmbeddingModel.java:58`, `main/java/com/example/lms/service/embedding/DecoratingEmbeddingModel.java:90`).
4. cache key는 provider/model/dimensions/domain/document/text hash를 포함한다(`main/java/com/example/lms/service/embedding/EmbeddingCache.java:96`). cache는 bounded TTL/LRU와 same-key flight 공유를 적용한다(`main/java/com/example/lms/service/embedding/EmbeddingCache.java:146`). fallback 사용 시 entry를 무효화해 모델 간 오염을 막는다(`main/java/com/example/lms/service/embedding/DecoratingEmbeddingModel.java:358`).
5. application-llm.yaml의 작성 시점 선언은 raw 2560 → index/cache 1536, SLICE_TO_CONFIGURED_DIM이다(`main/resources/application-llm.yaml:249`). 이는 특정 모델 기본값의 계약이며 모든 embedding 모델의 Matryoshka 지원을 증명하지 않는다. fallback은 기본 OFF(`main/resources/application-llm.yaml:258`); 등록에는 enabled와 usable-key 조건이 필요하다(`main/java/com/example/lms/config/EmbeddingFallbackConfig.java:40`).
6. provider/model/dimensions/legacy policy의 vector fingerprint는 `main/java/com/example/lms/vector/EmbeddingFingerprint.java:35`에 있다.

질문 답: provider는 LangChainConfig.embeddingModel → EmbeddingFingerprint.resolveProvider에서 결정된다. API-first 정책 문서와 파일 기본값을 섞어 현재 process provider라고 주장하지 않는다.

테스트: EmbeddingProviderSelectionContractTest, EmbeddingRuntimeContractTest, EmbeddingCacheBoundedEvictionTest, EmbeddingReservationContractTest, EmbeddingVectorUnderflowContractTest. environment/profile의 실제 override, vector 차원·provider 호출 성공은 NOT_OBSERVED. 모델 ID는 영구 규칙으로 고정하지 않는다.

2026-10-11 외부 소스 변경의 지도 유지: provider/model/dimension 선언, resolveProvider와 switch, OpenAI builder 및 Decorator를 선택 구간으로 재확인했다. OpenAI와 Gateway는 기존 observed HTTP builder를 사용한다(`main/java/com/example/lms/config/LangChainConfig.java:232`, `main/java/com/example/lms/config/LangChainConfig.java:252`). 현재 이 두 builder 구간에는 명시적인 maxRetries(0) 호출이 없으므로 재시도 0을 보증하지 않는다. 이 문서 작업은 embedding source를 수정하지 않았고 현재 provider/API 호출 성공을 증명하지 않는다.

2026-10-11 문서 후속: gateway 분기는 기존 OpenAiEmbeddingModel builder에 별도 base URL·키·선택 model/dimensions를 전달한다(`main/java/com/example/lms/config/LangChainConfig.java:240`, `main/java/com/example/lms/config/LangChainConfig.java:251`). gateway 키가 비면 missing_ai_gateway_api_key, 모델에 /가 없으면 gateway_model_requires_vendor_prefix로 bean 생성 예외를 던진다(`main/java/com/example/lms/config/LangChainConfig.java:243`, `main/java/com/example/lms/config/LangChainConfig.java:247`). OpenAI 키 누락도 bean 생성 예외다(`main/java/com/example/lms/config/LangChainConfig.java:226`). 선언의 provider 기본은 여전히 ollama이며(`main/java/com/example/lms/config/LangChainConfig.java:117`), 새 gateway 분기의 존재를 실제 API-first 전환·API 호환성·shadow index 검증 성공으로 세지 않는다. 제품 소스 변경 작성자는 UNKNOWN, 이번 작업은 문서 근거만 갱신했다.

2026-10-12 YAML hash 갱신 범위는 Gemini chat route 기본 model ID 한 줄이다(`main/resources/application-llm.yaml:553`). 위에서 인용한 embedding provider/dimension/fallback 선언은 바꾸지 않았다. 실제 embedding 호출·현재 프로세스 provider는 이번 작업에서도 NOT_RUN이다.
