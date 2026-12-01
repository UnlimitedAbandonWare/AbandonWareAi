# 기타 외부 서비스

기준일 2026-11-28 KST. 항목의 상태는 [API 색인](../API_INDEX.md), 비용은 [한도](../API_LIMITS.md), 요청 예제는 [레시피](../API_RECIPES.md)에서 확인한다. 기재된 기능은 소스·공식 계약이며 운영 실행 관측은 [조사 기록](../AUDIT.md)을 따른다.

## upstash-redis

`REST command HTTP` · chat · `wired` · 설정 `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`

Redis REST URL/Bearer, JSON array 명령을 사용하거나 공식 경로 형식으로 명령을 전달한다. 정상 `result`, 실패 `error` 및 HTTP. `UpstashRedisClient`는 cache/상태 계약이며 벡터 쿼리 계정 URL과 다른 설정을 쓴다.

[프로젝트 소스](../../../../main/java/com/example/lms/infra/upstash/UpstashRedisClient.java#L1) · [공식 참조](https://upstash.com/docs/redis/features/restapi) · 2026-11-28

## hoyoverse-public

`GET public site JSON` · chat · `verify_needed`

공식 사이트의 게시물 JSON을 읽는 scraper다. 사이트 운영자가 게시한 content라도 공개 개발자 API 지원 계약과는 별개다. 버전·SLA·요금·스키마 미확인. 콘텐츠 구조 변경 시 공인 웹 근거 경로를 검토한다.

[프로젝트 소스](../../../../main/java/com/example/lms/service/rag/extract/PageContentScraper.java#L118) · [공식 참조](https://genshin.hoyoverse.com) · 확인 대상

## n8n-webhook

`Project inbound/outbound webhook` · chat · `wired`

프로젝트 `N8nWebhookController`의 inbound mapping과 `N8nNotifier`의 outbound를 구분한다. 설정 및 프로젝트 인증·idempotency 정책을 확인한다. 공급자 Webhook 노드는 method, path, authentication, response mode가 workflow마다 달라 공통 vendor 응답 JSON을 가정하지 않는다.

[프로젝트 소스](../../../../main/java/com/example/lms/api/N8nWebhookController.java#L1) · [공식 참조](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook) · 2026-11-28

## telegram-bridge

`Local bridge invoking separate installed integration` · tools · `verify_needed`

저장소에는 별도 설치된 브리지 진입점 호출 evidence가 있다. Telegram 공식 Bot API는 HTTPS method, JSON `ok,result` 또는 `error_code,description,parameters`를 사용한다. 정확한 설치 브리지의 provider route는 미확인이다. 운영 chat_id 또는 bot 인증값을 수집하지 않는다.

[프로젝트 소스](../../../../scripts/grok_telegram_vibe.py#L41) · [공식 참조](https://core.telegram.org/bots/api) · 2026-11-28
