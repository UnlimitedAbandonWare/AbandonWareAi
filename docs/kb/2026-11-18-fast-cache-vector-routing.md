# 2026-11-18 Fast Cache · 벡터 스토어 라우팅 — 임베딩 API-first 순서, TTL/축출 정책, 제로 리절트 복구 가이드 (P1)

> **문서 ID**: `KB-20261118-FAST-CACHE-VECTOR-ROUTING`  
> **우선순위**: **P1**  
> **수신 대상**: `grokbot`, `devin`, `codex`, `agy`  
> **기준 일시**: 2026-11-18 KST  
> **실증 출처**: `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md` (SSOT) · `main/resources/application-llm.yaml` · `main/java/com/example/lms/g2/fast/*` · `build/resources/main/configs/api-routing.yaml` (live 소스본 부재)  
> **기계 판독본**: `data/agent-handoff/cache-routing-matrix.json`

---

## 1. 개요

본 문서는 demo-1의 (a) 임베딩 제공자 우선순위, (b) Fast Cache 만료/축출 정책, (c) 벡터 스토어 검색 속도 극대화, (d) 제로 리절트(0건) 복구 라우팅을 한 장의 정책으로 묶는다. 런타임 값 변경은 본 문서의 몫이 아니며, 실제 전환은 Codex E1/E2 세션이 수행한다.

---

## 2. 임베딩 제공자 우선순위 (API-first → Ollama fallback)

SSOT `docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md`의 순서 `[api-primary, api-secondary, ollama-local]`를 따른다. 실측 런타임 반영 상태(`application-llm.yaml`):

| 순위 | 제공자 | 구현/설정 | 활성 조건 |
|---|---|---|---|
| 1 | api-primary | `embedding.api-lane` — OpenAI `text-embedding-3-small`, `EMBED_API_LANE_ENABLED`(기본 **true**) | `api-lane.dimensions == embedding.dimensions` 일치 시에만 |
| 2 | api-secondary | `embedding.fallback` — `EMBED_FALLBACK_ENABLED`(기본 **false**, legacy openai 레인) | 동일 차원(1536)을 내는 API 모델; 구체 모델은 E2 bakeoff 확정 대상 |
| 3 | ollama-local | `embedding.provider=${EMBED_PROVIDER:ollama}`, 모델 `qwen3-embedding:4b` (`127.0.0.1:11435/api/embed`) | **마지막 폴백** — 분류된 API 실패 시에만 |

**API 실패 분류 → 행동** (chat_fallback failure_policy와 동일 클래스 체계):

- `401/403` → AUTH_MISSING, 동일 경로 재시도 0, 다음 제공자
- `429` → RATE_LIMIT_COOLDOWN, retry_after 백오프(최대 5s), 동일 경로 최대 1회, 다음 제공자
- `5xx/timeout/health-down` → 재시도 0, 다음 제공자
- `차원 불일치` → EMBEDDING_DIM_MISMATCH, 경로 차단 + `[AWX][embed-provider] fallback_blocked_dim_mismatch`
- 폴백 발생 시 `[AWX][embed-provider] fallback ...` 로그 **정확히 1줄**. 401/403/429 재시도 금지. 요금은 판단 기준이 아니라 기록 대상.

**롤백 토글**: `EMBED_API_LANE_ENABLED=false` → Ollama 단일 경로 즉시 복귀.

### Dimension Lock (1536)

- 인덱스·캐시·폴백 전 구간 차원 계약 = **1536** (`EMBED_DIMENSIONS`).
- `qwen3-embedding:4b` raw 출력 2560 → `EMBED_NORMALIZATION_MODE:SLICE_TO_CONFIGURED_DIM`으로 1536에 맞춤(`EMBED_PROVIDER_RAW_DIMENSIONS:2560`).
- 가드: `EMBEDDING_DIM_GUARD_MODE:WARN_ONLY`, `EMBEDDING_LOG_DIM_MISMATCH:true`. `NovaNoiseTurboFilter`가 "dimension mismatch" 경고를 숨기므로 불일치는 `META_EMB_DIM` 지문·가드 로그로 표출해야 한다.
- 차원이 다른 벡터 검색은 **건너뛰고 "근거 없음"** 처리 — 조용한 오답 금지. 기존 인덱스 삭제·재색인 금지; provider 전환은 shadow index → 100문서 검증 → 설정 1줄 전환.

---

## 3. Fast Cache 만료/축출 정책 (TTL/Eviction Matrix)

| 캐시 | 위치 | 용량/TTL | 축출 | 비고 |
|---|---|---|---|---|
| G2 FastPathCache | `g2.fast.FastPathCache` (Caffeine) | `awx.g2.fast.cache.max-entries=256`(하한 16), `ttl-ms=300000`(5분, **expireAfterWrite**) | 크기 상한(W-TinyLFU 계열 admission) + TTL | 키=정규화 질문 ≤240 codepoints; LOCAL_MODEL·FALLBACK_LLM 성공분만 저장; 사용자 메타데이터 키 미포함 |
| 로컬 모델 프로브 | `LocalModelClient.Ollama` | `probe-ttl-ms=30000`(30s) | TTL 재검증 | `connect-timeout-ms=300`, 스테이지 상한 `max-ms=1800` |
| 임베딩 fast-fail 브레이커 | `embedding.fast-fail` | threshold=1, cooldown=60s(fixed), health ok-ttl=30s | 실패 임계 도달 시 open | embed-probe timeout 1500ms |
| Brave 웹 스니펫 | `BraveSearchService.searchCacheOnly` | 서비스 내부 캐시 | — | Hybrid 라이브 호출 생략 경로로 사용 |
| Upstash Redis | `upstash.cache` | `UPSTASH_CACHE_TTL=600`(10분) | TTL | ultra 프로필 |
| 검색 LLM 응답 | `search.llm` | `cache-ttl-min=5` | TTL | ultra 프로필 |
| RAG brain 스냅샷 | `application-graph-rag.yml` | `snapshot-cache-ttl-seconds=30` | TTL | 상태 스냅샷 |

정책 원칙: (1) TTL은 `expireAfterWrite` 계열로 통일 — 읽기 갱신 없음. (2) 크기 축출은 제공자 라이브러리(Caffeine) 위임, 수동 sweep 추가 금지. (3) 캐시 키에 owner/이력 등 식별자를 넣지 않는다(턴 간 공유 안전). (4) 캐시 미스·만료는 실패가 아니라 다음 단계 진행 신호다.

---

## 4. 벡터 스토어 검색 속도 극대화 가이드

1. **캐시 우선, 단계 예산 분리**: G2 fast 레인은 cache→precomputed(≈0.1s) → local(≈0.1s 첫토큰, 상한 1.8s) → fallback LLM(1~5s) 순으로, 총예산 8s 내 스테이지별 최소 예산 바닥(local 250ms / fallback 500ms)을 둔다. RAG/벡터 경로도 캐시 조회를 실제 스토어 호출보다 앞에 둔다.
2. **API-first 임베딩 + 쿼리 임베딩만**: api-lane은 *질의* 임베딩에 적용된다. 인덱싱(문서 적재) 차원과 무관하게 쿼리 차원이 인덱스 차원 1536과 같을 때만 활성 — 차원 게이트가 곧 속도 가드다(불일치 시 검색 생략이 오탐보다 빠르고 안전).
3. **연합 스토어 병렬화 + per-store 바닥**: `vector.routing.min-per-store=1` — Pinecone(주 인덱스, `pinecone.index.name`)·Upstash Vector(`aw-default` 네임스페이스, read-only 기본) 등 각 스토어에서 최소 1건씩 수집 후 융합. 한 스토어 지연이 전체를 막지 않도록 스토어별 타임아웃을 둔다.
4. **프로브 캐시로 콜드 실패 제거**: Ollama 임베딩/로컬 모델 가용성 프로브는 30s TTL 캐시 — 매 호출 health-check 금지. fast-fail 브레이커(threshold 1, cooldown 60s)로 죽은 로컬 경로에 30s 타임아웃을 태우지 않는다.
5. **캐시 키 정규화 재사용**: 질문 정규화(trim→공백 축약→소문자) 규칙을 모든 응답 캐시에서 공유 — 정규화가 다르면 동일 질의도 미스가 된다.
6. **스니펫 캐시-온리 모드**: `searchCacheOnly`로 웹 스니펫을 라이브 호출 없이 재사용 — 예산 부족·레이트리밋 쿨다운 중 1차 소스로 활용.
7. **차원 지문 관측**: `META_EMB_DIM` 지문과 임베딩 가드 로그를 속도/정합 대시보드에 함께 둔다 — 차원 불일치는 조용한 지연·오답의 주요 원인.

---

## 5. 제로 리절트(0건) 복구 라우팅 매트릭스

원칙: **empty(0건)는 실패가 아니다** — starvation/timeout/rate-limit/disabled/missing-key와 구분해 기록한다. 각 단계는 분류된 실패 정책 후 다음 단계로 넘어가고, 최종 empty 시 "근거 없음"을 명시한다(가짜 결과 합성 금지).

| 단계 | 레인 | 조건 | 동작 | empty 시 |
|---|---|---|---|---|
| 0 | G2 fast path | 짧은 단순 발화 | 캐시→사전계산→로컬→fallback | DEGRADED → `awx.g2.agent.cli.order` 다음 backend |
| 1 | 벡터 검색 | `useRag` 인덱스 조회 | FederatedEmbeddingStore per-store ≥1건 | 차원 일치 재확인 후 단계 2 |
| 2 | 웹 검색 | 벡터 empty/근거 부족 | HybridWebSearchProvider: naver↔brave 상호 폴백 + `domainEvidenceFallbackSearchQuery` 2차 질의 | 단계 3 |
| 3 | 질의 재작성 | 정규화된 empty-result 질의 | `selfAskRewriteFallbackOrNull` + 허가된 **1회** Gemini rewrite(`GeminiGateway:295`) | 단계 4 |
| 4 | 메모리·일반 지식 | 재작성도 empty | 현재 턴 메모리 → 최근 이력 → 세션 메모리 → 일반 개념 설명(`NoEvidenceChatFallback.orEvidenceFallback`) | `emptyAnswerNoEvidenceFallback` — "근거 없음" 명시 응답 |

운영 규칙: 각 전환은 1줄 로그, 401/403/429 재시도 금지, provider 실패는 `disabledReason` 분류, 빈 결과와 고갈을 혼동하지 않는다.

---

## 6. 관측된 공백 및 후속 과제

- `configs/api-routing.yaml`의 live 소스본이 소스 트리에 없다(build 출력본만 존재). SSOT의 `embedding.order` 블록을 live yaml로 되살리는 작업은 Codex 후속 과제 — 본 문서의 `data/agent-handoff/cache-routing-matrix.json`이 임시 기계 판독본 역할을 한다.
- api-secondary 모델 미지정 — E2 bakeoff 결과로 확정 예정.
- `EMBED_PROVIDER` 기본값 `ollama`는 문서상 보조 경로로 잔존 — api-lane ON 상태에서는 실효 순서가 API-first다.

## 7. 검증 및 인수 기준

- [x] `data/agent-handoff/cache-routing-matrix.json` 작성 — 제공자 순서·dimension_lock(1536)·TTL 정책·제로 리절트 매트릭스 포함
- [x] 본 KB 문서 작성 — 속도 극대화 §4 + 폴백 라우팅 §5
- [x] 근거 파일 실독 확인: `DEMO1-EMBEDDING-API-FIRST.md`, `application-llm.yaml` 임베딩 블록, `FastPathCache/FastPathRouter/G2FastAgent/LocalModelClient`, build 출력 `api-routing.yaml`
- [ ] live 18180 동작 검증 — **NOT_RUN**(문서·정책 산출물만 요구된 브리프; 코드 변경 없음)
