# Gemini API Limits, Pricing & Performance Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://ai.google.dev/pricing
  - https://ai.google.dev/gemini-api/docs/rate-limits
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 성능 특성
- **모델 세대:** Gemini 2.0 Flash, Gemini 2.5 Pro (2026-12 EOL 예정), Gemini 3.5 Flash-lite / 3.8 Flash
- **Time to First Token (TTFT):** ~200ms ~ 350ms
- **처리량 (Throughput):** 100 ~ 250 tokens/sec
- **컨텍스트 윈도우:** 1M ~ 2M tokens (대규모 문서 및 RAG 다이제스트에 최적)

## 2. 한도 및 요금 체계
| 모델 | 분당 요청 수 (RPM) | 일일 요청 수 (RPD) | 분당 토큰 수 (TPM) | 입력/출력 비용 (1M 토큰당) |
|---|---|---|---|---|
| Gemini 2.0 / 3.5 Flash | 1,000 ~ 2,000 RPM | 4,000,000 RPD | 4,000,000 TPM | $0.075 / $0.30 |
| Gemini 2.5 / 3.8 Pro | 360 RPM | 50,000 RPD | 2,000,000 TPM | $1.25 / $5.00 |

## 3. demo-1 연동 및 우선순위 규칙
- **환경변수:** `GEMINI_API_KEY` (또는 `gemini.api-key`)
- **우선순위 규정:** `AGENTS.md` SSOT에 따라 유료 API 중 3순위 (1순위 ChatGPT OAuth -> 2순위 유료 API/Cerebras/OpenAI -> 3순위 Gemini).
- **디프리케이션 대응:** 2026-12-01부로 `gemini-2.5-flash`는 `gemini-3.5-flash-lite`, `gemini-2.5-pro`는 `gemini-3.8-flash`로 자동 승계 권고.
