# OpenRouter Desktop Routing & Multi-Provider Limits

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://openrouter.ai/docs/limits
  - https://openrouter.ai/models
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 특성
- **모델 집계:** 300+ LLM 통합 (OpenAI, Anthropic, Cerebras, DeepSeek, Meta Llama, Mistral 등)
- **한도 체계:** 계정 크레딧 기반 동적 한도, 프로바이더별 자동 최저가/최저지연 라우팅
- **지연시간/처리량:** 모델 프로바이더(Cerebras 1800 TPS, Groq 500 TPS 등)에 직접 연결

## 2. demo-1 연동
- **환경변수:** `OPENROUTER_API_KEY`
- **사용 규칙:** 단일 인터페이스로 수십 개의 오픈소스 및 프론티어 모델을 폴백 테스트할 때 활용.
