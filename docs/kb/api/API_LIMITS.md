# API 한도와 비용

공개 정책 확인일 2026-11-28 KST. 가격은 USD. 프로젝트의 실제 잔여 한도는 이번 조사에서 읽지 않았다. 계정·지역·플랜·모델·시점별 실제 quota는 승인된 콘솔에서 확인한다. 기존 [제공자별 한도 색인](../../provider-limits/README.md)을 재사용한다.

> **[2026-12-16 POST-CUTOFF CLARIFICATION]** 아래 Devin row의 2026-12-08 Pacific / 2026-12-09 17:00 KST cutoff는 historical trial cutoff이며 현재 유료 상태의 증거가 아닙니다. Current official terms list Standard SWE-2.1 as Free in Devin Desktop and CLI on Pro, Max, and Teams with no announced end; Ultrafast, Cloud, paid or cross-model fallback remain excluded unless separately approved. Confirm the executing plan at launch.

| 작업 또는 공급자 | 확인된 공개 정책과 적용 조건 |
|---|---|
| Exa REST | 공개 Starter는 매월 첫날 무료 잔액 $10로 갱신하며 첫 팀의 온보딩 완료 보너스는 별도 $10이다. Developer는 선결제다. 검색 Lite·Instant $4/1k, Auto·Fast $7/1k, 10개 초과 결과 $1/1k 결과. Growth의 공개 한도는 50 QPS다. 옵션, Deep 및 계정 잔액은 별도 확인. [Exa](https://exa.ai/pricing) |
| Tavily | Researcher 월 1,000 credits. PAYG $0.008/credit. 기본 검색 1 credit, advanced 2 credits. 추가 endpoint별 소비량 별도. [Tavily](https://docs.tavily.com/documentation/api-credits) |
| Naver Open API · Naver Cloud API Hub | 각 공식 문서에 웹문서 검색 한도 일 25,000회 명시. 애플리케이션 자격과 합산 방식은 계정 정책 확인. [Naver Open API](https://developers.naver.com/products/intro/plan/plan.md) · [Naver Cloud](https://api.ncloud-docs.com/docs/naver-api-hub-search-webkr) |
| Brave | Search $5/1,000 requests, 월 $5 크레딧, 공개 용량 50 requests/sec. 월 크레딧 설정과 실제 계정 일·월 한도는 별도 확인. [Search 가격](https://api-dashboard.search.brave.com/app/plans?tab=normal) · [한도](https://api-dashboard.search.brave.com/documentation/guides/rate-limiting) · [기존 한도 노트](../../provider-limits/brave-search-limits.md) |
| SerpApi | Free 월 250 searches, 시간당 50. paid tier 및 throughput은 플랜별. 캐시·검색 엔진의 계산 조건을 함께 확인한다. [SerpApi](https://serpapi.com/pricing) |
| Wikimedia | 식별 User-Agent 및 액세스 정책을 적용한다. User-Agent만으로 식별되는 해당 요청군 200 RPM, 미식별 10 RPM. 오버헤드·복수 IP·정책 예외를 공식 문서에서 확인. [Wikimedia](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits) |
| OpenAI | API 입력·cached input·출력·tool·모달리티 단가 분리. ChatGPT OAuth나 구독과 API 크레딧 독립. 계정 usage tier의 RPM/TPM 등을 재확인한다. [가격](https://developers.openai.com/api/docs/pricing) · [한도](https://developers.openai.com/api/docs/guides/rate-limits) |
| Gemini native · Search Grounding | Free/paid·모델이 다르다. Gemini 3 이상에서 해당 요금 표는 공유 월 5,000 무료 search requests 후 $14/1k를 표시한다. 모델 추론 요금은 별도이며 한 요청에서 여러 검색 쿼리가 과금될 수 있다. Developer API의 일일 한도와 프로젝트 quota를 확인한다. [가격](https://ai.google.dev/gemini-api/docs/pricing) · [한도](https://ai.google.dev/gemini-api/docs/rate-limits) |
| Cerebras · Mistral · OpenRouter · OpenCode · Anthropic · Z.ai | 공개 모형별 가격·티어를 확인한다. 무료 모델 표시가 무료 자격 또는 호출 허용량을 보장하지 않는다. [Cerebras](https://inference-docs.cerebras.ai/support/rate-limits) · [Mistral](https://mistral.ai/pricing) · [OpenRouter](https://openrouter.ai/pricing) · [OpenCode](https://opencode.ai/docs/console/models/) · [Anthropic](https://platform.claude.com/docs/en/about-claude/pricing) · [Z.ai](https://docs.z.ai/guides/overview/pricing) |
| Vercel Gateway / JEV | Gateway 공개 Free $5/월은 해당 팀 자격 및 첫 구매 전 조건 확인. TypeSafe 직계약은 $0.042/1M input, output 무료, 80 req/s·100k tok/s 초기 한도, 무료 trial 미제공. 제품은 Vercel 경로를 사용하므로 직접 계약의 단가·한도를 적용하지 않는다. [Gateway](https://vercel.com/docs/ai-gateway/pricing) · [TypeSafe](https://help.typesafe.ai/articles/5187202169-how-much-does-jev-cost) |
| Cohere / HF | Cohere trial/production 키·endpoint의 리밋이 다르다. HF 공급자와 계정 조건에 따라 월 크레딧·가격 변동. [Cohere](https://docs.cohere.com/docs/rate-limits) · [Hugging Face](https://huggingface.co/docs/inference-providers/pricing) |
| Pinecone / Upstash / Qdrant / Neo4j | 벡터·그래프 저장소마다 plan, 저장량, read/write units, 복제, egress가 다르다. 로컬 실행·무료 cloud의 한도 및 제품의 실제 backend는 별개다. [Pinecone](https://www.pinecone.io/pricing/) · [Upstash](https://upstash.com/pricing/vector) · [Qdrant](https://qdrant.tech/pricing/) · [Neo4j](https://neo4j.com/pricing/) |
| Soniox / Deepgram | 모델·스트림·기간·동시접속에 따라 다르다. 별도 usage/balance 조회에도 권한이 필요하다. [Soniox 가격](https://soniox.com/pricing) · [Soniox WS 한도](https://docs.soniox.com/stt/rt/limits-and-quotas) · [Deepgram](https://deepgram.com/pricing) |
| Devin Desktop · Codex · Antigravity | [HISTORICAL trial cutoff] Devin은 셀프서비스 Desktop·CLI의 SWE-2.1 무료 기간을 2026-12-08까지(Pacific time)로 명시했고 로컬 관리형 도구는 2026-12-09 17:00 KST를 종료로 적용했다. [2026-12-16 current terms] Standard SWE-2.1은 Pro, Max, Teams의 Devin Desktop/CLI에서 Free로 안내되며 announced end가 없다. Ultrafast와 Cloud는 제외된다. 각 도구의 실효 자격은 launch 시점 계정에서 확인한다. [Devin](https://docs.devin.ai/desktop/models) · [Codex CLI](https://learn.chatgpt.com/docs/codex/cli) · [Antigravity](https://antigravity.google/docs/overview) |
| 로컬 Ollama · ONNX · 로컬 MCP | vendor 추론 요청 단가 해당 없음. 호스트의 VRAM·CPU·GPU 큐·라이선스·도구의 외부 호출 과금에 따름. |
| n8n · Telegram · HW · 사이트 scrape | 호스팅·workflow 실행·계정 요금이 분리되어 있다. site scraper에는 공식 API quota 계약을 부여하지 않는다. [n8n](https://n8n.io/pricing/) · [Telegram](https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this) |

리밋 원인은 프로젝트 호출 예산, 공급자 분당 요청, 토큰/초, 일일 quota, 월 크레딧, 동시 세션으로 나눠 기록한다. 공급자 서버의 HTTP/WS 오류와 현재 계정에서 키 자체가 없는 상태는 따로 남긴다.
