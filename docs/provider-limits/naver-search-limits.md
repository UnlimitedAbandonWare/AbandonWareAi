# Naver Search API Limits & Performance Spec

```yaml
schema: awx.provider-limits-freshness.v1
sourceUrls:
  - https://developers.naver.com/docs/serviceapi/search/search.md
capturedAt: 2026-11-16
reviewedAt: 2026-11-16
expiresAt: 2027-02-16
reviewAfterDays: 90
```

## 1. 개요 및 한도
- **서비스:** 네이버 오픈API 검색 (블로그, 뉴스, 카페, 백과사전 등)
- **일일 호출 한도:** 계정 애플리케이션당 25,000건/일 (무료)
- **초당 처리 한도:** 10 RPS

## 2. demo-1 연동
- **환경변수:** `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`
- **주요 용도:** 국내 로컬 뉴스, 한국어 특정 키워드 및 한국어 지식 검색 백업.
