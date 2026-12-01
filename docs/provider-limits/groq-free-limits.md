# Groq Free Tier Limits & Spend Guard Boundary

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://console.groq.com/docs/rate-limits
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 무료 티어 제약사항
- **허용 쿼터:** 조직당 30 RPM, 1,000 RPD
- **일일 요청 보수 상한 (demo-1 설정):** `daily-request-limit: 500`
- **단종 및 변경 사항:**
  - `llama-3.1-8b-instant` / `llama-3.3-70b-versatile` 무료 제공 축소
  - 대체 모델: `openai/gpt-oss-20b`, `openai/gpt-oss-120b`

## 2. Spend Guard 연동
- demo-1의 `agent_api_spend_guard.ps1` 및 `GroqFreeTierGuard`에 의해 실시간 쿼터 소진율 모니터링
- 429 감지 시 즉시 안전 로컬 백업(Ollama 11434/11435) 또는 큐 격리로 전환
