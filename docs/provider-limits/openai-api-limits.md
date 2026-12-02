# OpenAI API & ChatGPT OAuth Limits Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://developers.openai.com/docs/rate-limits
  - https://platform.openai.com/docs/guides/rate-limits
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 성능 특성
- **모델 계열:** GPT-5.6 (Sol / Luna / Terra), GPT-6.1 Sol, text-embedding-3-small/large
- **TTFT / 처리량:** TTFT 300ms ~ 800ms, 처리량 50 ~ 120 tokens/sec
- **특화 강점:** 프론티어 인텔리전스, 복잡한 아키텍처/코드 추론(gpt-6.1-sol), 높은 정밀도

## 2. 한도 (Tier 3 ~ Tier 5 기준)
| 모델 / 엔드포인트 | 분당 요청 수 (RPM) | 일일 요청 수 (RPD) | 분당 토큰 수 (TPM) |
|---|---|---|---|
| GPT-5.6 / 6.1 Flagship | 1,000 ~ 10,000 RPM | 500,000+ RPD | 1,000,000 ~ 5,000,000 TPM |
| text-embedding-3-* | 5,000 ~ 10,000 RPM | 1,000,000+ RPD | 5,000,000 ~ 10,000,000 TPM |

## 3. demo-1 연동 및 우선순위 규칙
- **인증 1순위 (SSOT):** `chatgpt-oauth:*` (`gpt-6.1-sol`, `gpt-5.6-luna`, `gpt-5.6-terra`)
- **소스 품질 보증:** Codex SOL 6.1 ultra 전담 (Java 코어/아키텍처/검수)
- **보안 및 규정:** `.secrets` 또는 평문 키 직접 접근 금지, OAuth 토큰 갱신 프로토콜 준수.
