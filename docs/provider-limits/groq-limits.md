# Groq API Limits & Performance Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://console.groq.com/docs/rate-limits
  - https://groq.com/pricing
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 성능 특성
- **하드웨어 아키텍처:** LPU (Language Processing Unit)
- **Time to First Token (TTFT):** < 150ms ~ 200ms (업계 최고 수준의 즉각 반응성)
- **처리량 (Throughput):** 300 ~ 800+ tokens/sec
- **주요 용도:** 실시간 음성/챗봇 응답, 스트리밍 인터랙션, 저지연 보조 라우팅

## 2. 한도 (Rate Limits)
| 모델 / 티어 | 분당 요청 수 (RPM) | 일일 요청 수 (RPD) | 분당 토큰 수 (TPM) |
|---|---|---|---|
| Pay-as-you-go (Tier 1+) | 1,000 ~ 3,000 RPM | 500,000 RPD | 100,000 ~ 500,000 TPM |
| On-Demand Free Tier | 30 RPM | 1,000 RPD | 6,000 ~ 30,000 TPM |

## 3. demo-1 연동 및 우선순위 규칙
- **환경변수:** `GROQ_API_KEY`, `LLM_FAST_BASE_URL`
- **우선순위 규정:** `AGENTS.md` SSOT에 따라 사용자의 메인 `/chat` 답변용 1순위는 ChatGPT OAuth / 2순위 유료 API이며, Groq는 유료 경로의 단독 기본 픽이 아님 (초저지연 패스트 레인 및 서브 루틴 보조용).
- **에러 핸들링:** 429 수신 시 지수 백오프 적용 및 fallback gateway(Gemini/Ollama) 전환.
