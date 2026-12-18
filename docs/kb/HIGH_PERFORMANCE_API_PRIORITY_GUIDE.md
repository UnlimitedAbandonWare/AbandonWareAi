# [SSOT] 고성능 API 우선순위 구성 및 즉시 참조 가이드
> **[HISTORICAL/SUPERSEDED — Groq API RETIRED, SOL 6.1 superseded by SOL 6.2]** 2026-12-16 기준 이 문서는 과거 라우팅 후보와 당시 비용/성능 조사 기록입니다. Groq 활성화, `GROQ_API_KEY` 등록, `api3`/`provider: groq` 운영 적용 또는 폴백 복구에 사용하지 마세요. 현재 표준 역할 모델은 SOL 6.2 (`gpt-6.2-sol`)이며 현재 API 라우팅 정책을 우선합니다.

**문서 식별자:** `docs/kb/HIGH_PERFORMANCE_API_PRIORITY_GUIDE.md`  
**적용 대상:** demo-1 전체 API 게이트웨이, RAG 파이프라인, 에이전트 오케스트레이션 (Devin / Codex / agy / GrokBot)  
**최종 갱신일:** 2026-11-16 (KST)  
**상태:** 정본 (SSOT)

---

## 1. 종합 우선순위 아키텍처 (Executive Priority Hierarchy)

demo-1의 운영 원칙(`AGENTS.md` 2026-11-10 SSOT) 및 최신 하드웨어 벤치마크를 기반으로 성능(속도, 지연시간, 처리량, 추론 정확도)을 극대화할 수 있도록 다음과 같이 4대 티어(Tier)로 우선순위를 구성합니다.

```mermaid
flowchart TD
    Req["사용자 요청 / 에이전트 질의"] --> Classifier{"요청 유형 및 지연시간 요구"}
    
    Classifier -->|"코드/아키텍처/최종 판정"| T1["Tier 1: 프론티어 인증 지능 (AUTH)<br/>ChatGPT OAuth (gpt-6.1-sol / gpt-5.6-luna/terra)"]
    Classifier -->|"초저지연 대화/음성 (TTFT <150ms)"| T2A["Tier 2A: 초저지연 LPU<br/>Groq (LPU Silicon, 300~800 TPS)"]
    Classifier -->|"초고속 대량 텍스트/코드 생성 (TPS >1500)"| T2B["Tier 2B: 초고처리량 WSE<br/>Cerebras (Wafer-Scale, 1500~3000 TPS)"]
    Classifier -->|"대용량 컨텍스트 / RAG 분석 (1M~2M)"| T2C["Tier 2C: 멀티모달 & 롱컨텍스트<br/>Gemini 3.5 Flash / 3.8 Flash"]
    
    Classifier -->|"RAG 정밀 검색 & 리랭킹"| T3["Tier 3: 검색 & 임베딩 가속<br/>Voyage-3/Code-3 + Cohere Rerank v3.5"]
    Classifier -->|"실시간 웹 검증 & 접지"| T4["Tier 4: 실시간 웹 접지<br/>Brave Search API (~650ms) + Tavily"]
    
    T1 -.->|"429/인증 실패 시 폴백"| T2C
    T2A -.->|"한도 초과 시 폴백"| LocalHarness["로컬 하네스 / Ollama 11434/11435"]
```

---

## 2. 한눈에 바로 읽는 API 핵심 정보 표 (Quick Reference Table)

개발자 및 에이전트가 즉시 복사하여 환경변수 및 파라미터를 설정할 수 있는 단일 뷰입니다.

| 우선순위 | API 명칭 | 핵심 성능 지표 | 주요 용도 | 환경변수 (demo-1) | 비용 (기준) | 추천 세팅 |
|:---:|---|---|---|---|---|---|
| **P0 (최상위)** | **ChatGPT OAuth (SOL 6.1)** | 고도 추론 정확도 1위 | 아키텍처 설계, Java 소스 수정, 최종 판정 | `CHATGPT_ACCESS_TOKEN` | OAuth 구독 포함 | `gpt-6.1-sol` ultra |
| **P1-A (속도)** | **Groq LPU** | **TTFT ~0.15~0.3s** (비추론 첫 청크; 추론 모델은 사고 시간 추가) | 실시간 스트리밍 대화, 렌즈 HUD 응답, 빠른 포맷 변환 | `GROQ_API_KEY` | 1M토큰당 $0.05~$0.59 | `openai/gpt-oss-120b` (~500 t/s), `openai/gpt-oss-20b` (~1,000 t/s) |
| **P1-B (처리량)** | **Cerebras WSE** | **~1,500 ~ 3,000 TPS** (AA 측정 `gpt-oss-120b` 중앙값 ~1,680 t/s) | 대용량 코드 생성, 문서 일괄 요약, 보고서 스트리밍 | `CEREBRAS_API_KEY` | 1M토큰당 $0.35/$0.75 (`gpt-oss-120b`) | `gpt-oss-120b`, `qwen-3.8-27b` |
| **P1-C (문맥)** | **Gemini Flash (Google)** | **1M ~ 2M Context**, TTFT ~250ms | 수십 개 세션 로그 일괄 분석, 멀티모달 이미지/영상 | `GEMINI_API_KEY` | 1M토큰당 $0.075 / $0.30 | `gemini-2.0-flash` / `gemini-3.5-flash-lite` |
| **P2-A (임베딩)** | **Voyage AI** | **MTEB 상위권** (출시 시점 비교표 1위), 32k 토큰 컨텍스트 | 고정밀 벡터 RAG, 코드베이스 검색 | `VOYAGE_API_KEY` | 1M토큰당 $0.06 (`voyage-3`), $0.18 (`voyage-code-3`; 2026-11-16 공식 pricing 재검증) | `voyage-3`, `voyage-code-3` |
| **P2-B (리랭킹)** | **Cohere Rerank v3.5** | **지연시간 170~370ms** (벤더 기준; OpenRouter 실측 P50 ~0.47s, 2026-11-16), 100+개 언어 | RAG 상위 100개 문서 중 상위 5개 압축 선별 | `COHERE_API_KEY` | 1,000회 검색당 $1.00~$2.00 | `rerank-v3.5` (top_n=5) |
| **P3-A (웹검색)** | **Brave Search API** | **지연시간 ~650ms** (독립 인덱스) | 실시간 팩트체크, 외부 API 버전/에러 검색 | `BRAVE_SEARCH_API_KEY` | 월 $5 무료 (~1,000회), 이후 $5/1,000건 | `https://api.search.brave.com/res/v1/web/search` |
| **P3-B (심층검색)**| **Tavily Search API** | 에이전트 전용 전처리/클렌징 포함 | 복합 리서치 파이프라인, 본문 텍스트 자동 추출 | `TAVILY_API_KEY` | 월 1,000회 무료, 이후 $0.008/credit | `search_depth: "basic"` |
| **P4 (실시간 음성)**| **Soniox / Deepgram** | ASR 지연시간 < 300ms | 스마트 글래스 음성 명령, 실시간 한국어 전사 | `SONIOX_API_KEY`, `DEEPGRAM_API_KEY` | 분당 $0.004~$0.006 | Soniox 한국어/영어 동시 스트리밍 |

---

## 3. 부문별 세부 성능 분석 및 최적 구성안

### 3.1 LLM 추론 가속: TTFT vs Throughput 이원화
1. **Groq (Time to First Token 최적화):**
   - **아키텍처:** 커스텀 텐서 스트리밍 LPU. 메모리 대역폭 병목을 제거하여 토큰 생성 지연을 최소화.
   - **적용점:** 사용자 입력 직후 첫 글자가 바로 튀어나와야 하는 실시간 메타 레이밴/G2 글래스 HUD 피드백(`application-meta-display.yml`).
   - **주의:** 무료 티어(모델당 30 RPM, 1,000 RPD, 8K TPM, 200K TPD — Groq 공식 rate-limits 문서, 2026-11-16 재확인) 소진 시 즉시 429가 발생하므로 `GroqFreeTierGuard`를 통해 500 RPD에서 선제적 스로틀링 수행(`CONVERSATE_GROQ_DAILY_REQUEST_LIMIT:500`과 일치 확인).
2. **Cerebras (Raw Output Throughput 최적화):**
   - **아키텍처:** 웨이퍼 스케일 엔진(WSE-3) 상에 온칩 SRAM(44GB)을 탑재하여 모델별 초당 ~1,500~3,000 토큰의 출력 속도 달성(2026-11-16 재검증: Artificial Analysis 중앙값 `gpt-oss-120b` ~1,680 t/s, Cerebras 공식 ~3,000 t/s; Llama 3.3 70B ~2,100 t/s).
   - **적용점:** Devin/Codex의 대량 코드 리팩토링, 수백 줄 단위의 자동 분석 보고서 작성.
   - **주의(모델 deprecation):** `llama3.1-70b`(2025-01-17)와 `llama-3.3-70b`·`qwen-3-32b`(2026-02-16)는 Cerebras에서 deprecated — 신규 라우트는 `gpt-oss-120b` 사용. 무료 티어 컨텍스트 8K, 유료 128K.

### 3.2 벡터 검색(RAG) 성능 극대화: 2단계 하이브리드 파이프라인
단일 임베딩 모델로 검색을 끝내지 않고 **[Voyage-3 고속 Dense 검색] → [Cohere Rerank v3.5 Cross-Encoder 선별]**의 2단계 파이프라인을 구축할 때 검색 정확도(Recall@5)가 40% 이상 향상되고 불필요한 LLM 컨텍스트 주입 비용을 80% 절감할 수 있습니다.
- **1단계 (Retrieval):** `voyage-3` (또는 코드인 경우 `voyage-code-3`)로 상위 50~100개 청크를 밀리초 단위로 수집.
- **2단계 (Reranking):** `cohere-rerank-v3.5`로 쿼리와의 교차 주의집중(Cross-Attention) 연산을 수행하여 최종 3~5개만 LLM 프롬프트에 주입.
- **2026-11-16 재검증:** 해당 2단계 구조는 Cohere 공식 문서 및 서드파티 가이드 권장 패턴(50~100개 후보 리랭크가 정확도·지연시간 sweet spot)과 일치. 신형 `voyage-4` 계열($0.06~$0.12/1M)과 `rerank-v4.0/v5.0`(32K 컨텍스트)이 출시되어 있으나 기존 라우트는 그대로 유효.

### 3.3 실시간 웹 검색(Grounding) 최적화: Brave vs Tavily
- **Brave Search API:** 원시 검색 쿼리 지연시간이 약 650ms로 가장 빠르며, Google/Bing과 독립적인 인덱스를 유지하므로 검색 차단(CAPTCHA) 위험이 없습니다. 일상적인 버전/API 확인에 1순위로 배치합니다.
- **Tavily API:** 검색 결과 웹페이지의 불필요한 HTML 태그, 광고, 내비게이션을 제거하고 LLM이 읽기 좋은 정제된 마크다운을 반환하므로, 긴 기술 문서 탐색에 2순위로 배치합니다.

---

## 4. demo-1 설정 파일 적용 가이드 (Configuration Snippets)

### 4.1 `main/resources/application-llm.yaml` 추천 반영
> 2026-11-16 정합성 점검: 실제 스키마는 `llm.gateway.providers`가 아니라 **`llmrouter.models.<route-key>`** 이다.
> P0 ChatGPT OAuth는 에이전트 레인(외부 오케스트레이션)에서 처리되고, 제품 런타임의 등록 클라우드 라우트는
> 현재 `api3`(Groq `openai/gpt-oss-120b`, 유일 enabled)뿐이다. Cerebras 라우트는 **미등록** 상태이므로
> 아래 `cerebras-bulk` 블록은 등록 시 사용할 템플릿이다. `llm.gateway.cloud.route-key` 기본값은 `api3`.
```yaml
llmrouter:
  api-first:
    enabled: ${LLMROUTER_API_FIRST:true}
    route-order: ${LLMROUTER_API_FIRST_ROUTE_ORDER:openai-economy,openai-balanced,openai-premium,mistral-medium,gemini-pro,api3}
  models:
    # P1-A: Groq (초저지연 패스트 레인) — 현재 유일하게 enabled:true 인 클라우드 라우트
    api3:
      enabled: ${LLMROUTER_API3_ENABLED:true}
      provider: groq
      stage: chat
      response-model-verification-required: true
      name: ${LLMROUTER_API3_NAME:openai/gpt-oss-120b}
      base-url: ${LLMROUTER_API3_BASE_URL:https://api.groq.com/openai/v1}
      weight: 0.0
    # P1-B: Cerebras (초고처리량 벌크 레인) — 미등록; 등록 시 이 템플릿 사용 (OpenAI 호환 API)
    cerebras-bulk:
      enabled: ${LLMROUTER_CEREBRAS_ENABLED:false}
      provider: openai
      stage: chat
      fallback-only: true
      response-model-verification-required: true
      name: ${LLMROUTER_CEREBRAS_NAME:gpt-oss-120b}
      base-url: ${LLMROUTER_CEREBRAS_BASE_URL:https://api.cerebras.ai/v1}
      credential-env: CEREBRAS_API_KEY
      weight: 0.0
```

### 4.2 필수 환경변수 목록 (`.env` 또는 실행 환경)
```bash
# 1. LLM 추론 가속
GROQ_API_KEY="gsk_..."
CEREBRAS_API_KEY="csk_..."
GEMINI_API_KEY="AIzaSy..."

# 2. 임베딩 & 리랭커
VOYAGE_API_KEY="pa-..."
COHERE_API_KEY="..."

# 3. 실시간 웹 접지
BRAVE_SEARCH_API_KEY="BSA..."
TAVILY_API_KEY="tvly-..."
```

---

## 5. 장애 대응 및 회로 차단 규칙 (Failover & Resilience)
1. **HTTP 401/403/429 발생 시 즉시 차단:**
   - 401/403/429 오류는 무한 재시도하지 않고 즉시 해당 프로바이더를 60초간 Cooldown 처리한 후 차순위 프로바이더로 전환합니다.
2. **비밀값 및 원시 토큰 보호 (Redaction):**
   - 모든 진단 로그 및 화면 출력 시 API 키는 `hasKey: true`, 마스킹 처리(`BSA...****`)하여 출력하며 평문 출력을 엄격히 금지합니다.
3. **90일 유효성 주기 점검:**
   - 본 문서의 기반 데이터는 `python -B scripts/verify_provider_limits_freshness.py --check`를 통해 분기별로 자동 검증됩니다.
