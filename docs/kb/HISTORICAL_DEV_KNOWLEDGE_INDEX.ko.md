# AbandonWareAi 역사 개발 지식 인덱스 (`2026-05..12`)

- **1단계 핵심 허브 / Codex 인계**: [`docs/kb/GITHUB_MEMORY_HUB.ko.md`](GITHUB_MEMORY_HUB.ko.md) · [`docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md`](CODEX_DESKTOP_MEMORY_HANDOFF.ko.md) (6대 AI 환경별 진입점·가역 전환·고유 기억 경계)
- **GPT Pro · DOT 시너지 & 면접 팩**: [`docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) · [`docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`](DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md)
- **정본 카탈로그**: [`docs/kb/historical-dev-knowledge-catalog.json`](historical-dev-knowledge-catalog.json) (`awx.dev-knowledge-catalog.v1`, `47`건 `HK-*` + `CDR` 프로젝션 · 8대 기억 신호 `memoryTypes`)
- **2단계 조건부 조회 CLI (권장)**: `python -B scripts/dev_knowledge_catalog.py conditional-recall --ask "<작업 주제>" [--target <경로>] --json` (~7ms 1차 카탈로그, 이력/미적중/드리프트 시에만 2차 Git 폴백)
- **선택 조회 CLI**: `python -B scripts/dev_knowledge_catalog.py query --ask "<작업 주제>" [--memory-type <유형>] [--target <경로>] --json`
- **계약 특성**: 표준 라이브러리 전용 · 평상시 콜드 Git 서브프로세스 `0회` · Windows/Linux 대소문자·SHA-256 실시간 검증 · UTF-8 바이트 상한 준수 · 폐기/실패 반례 자동 경고

---

## 1. 신규 작업 표준 폐루프 (`선택 로드 → 대조 → 검증 → 선별 축적`)

1. **사전 점검 및 선택 로드**:
   - Codex/공용: `python -B scripts/vibe_preflight.py --with-historical-knowledge "<작업>" [--knowledge-target <파일>] --json`
   - 통합 회상/지도: `python -B scripts/git_experience_recall.py --ask "<주제>" --json` · `python -B scripts/orch/know.py <토픽> --json`
   - Antigravity/DOT: `python -B scripts/dot_memory_thinking_boost.py recall "<작업>" --json` · `python -B scripts/grokbot_memory_primer.py --antigravity --query "<작업>" --path <파일>`
   - 도구 라우터 & 컨텍스트 팩: `python -B scripts/dot_tool_pick.py "과거 개발 기록 <키워드>" --text` · `scripts/build_codex_context_pack.py` (`CONTEXT_PACK.md <= 12KB`)
2. **현재 소스와 대조**: 반환된 `sourceFreshness` (`current` / `drifted` / `deleted` / `doc-only`) 및 `validityClass` 확인 후 활성 소스셋(`main/java`, `main/resources`, `src/test/java`)만 대상으로 작업한다.
3. **선별 축적 및 GitHub 반영 게이트**:
   - 검증 완료 경험 카탈로그 반영(신규/조건 갱신): `python -B scripts/dev_knowledge_catalog.py record --entry-json <파일> [--upsert]`
   - GPT Pro/DOT 시너지 피드 재생성: `python -B scripts/dev_knowledge_catalog.py export-synergy --surface all`
   - 가치 평가: `python -B scripts/dev_knowledge_catalog.py gate-publish --verified-checks N --decision ... --report-ref ...`
   - 커밋 트레일러: `scripts/git_auto_commit_orchestrator.py --agent <에이전트> --decision "<판단>" --report-ref "<docs/...>" --metric-delta "<지표>" --require-materiality`

---

## 2. 5단계 현재 유효성 분류 요약 (§7)

### A. 즉시 재사용 (`IMMEDIATE_REUSE`)
- **`HK-202610-RTX3090-API-FALLBACK`** (`577cb7d7`, `847d3238`): RTX3090 전력 피크 실패 분류 + API 임베딩 opt-in(`matchIfMissing=false`) 및 차원 잠금.
- **`HK-202610-RULEBREAKER-MVC`** (`7efc11e9`): RuleBreaker 정본 MVC 인터셉터 단일 등록.
- **`HK-202610-PROTOTYPE-AUTH-GATE`** (`d7c829da`): 일반 RAG 응답과 근거 미검증 메모리 적재 스킵 분리 (`29/29` 게이트).
- **`HK-202610-ORCHESTRA-JSON-VS-SQLITE`** (`550d71f0`, `docs/kb/ORCHESTRA_STORAGE_DECISION.md`): SQLite WAL `10.317ms` vs JSON `350.130ms` (`2,020`건) 측정에도 복구·핸드오프 위해 원자적 JSON 유지 결정.
- **`HK-202610-PERSISTENT-PWSH-WAVE35`** (`d8c566d9`, `199be638`, `46c6ed8e`, `c0e11b6b`): 상주 `pwsh` 호스트·메모이제이션으로 테스트 `77s->20s` 등 가속.
- **`HK-202608-SOURCE-EDIT-PROBE-GUARD`** (`4353e54a`): 소스 편집 3-way preflight 시 비요청 레거시 감사 차단.
- **`HK-202610-P6-VECTOR-CHECKPOINT`**: `VectorFlushOutcome.durable()`, `readOffset != committedOffset`, `ATOMIC_MOVE` 오류 전파.
- **`HK-SURFACE-MRBD-600X600-ZERO-URL` / `HK-SURFACE-EVEN-G2-8SEC-ADAPTER`**: MRBD 600×600·0 URL (`GeminiGateway`), Even G2 8초컷·120~250자·`DeviceSurfaceAdapter` 재사용.
- **`HK-INVARIANT-LANGCHAIN4J-101-PROMPTBUILDER`**: `dev.langchain4j` `1.0.1` 핀 및 `PromptBuilder.build(PromptContext)` 불변식.
- **`HK-202612-RULE-SLIMMING-CONTEXT-PACK`**: 상주 규칙 `3,077B->1,176B` 다이어트 및 `CONTEXT_PACK.md` (`<=12KB`).

### B. 현재 구조에 맞게 보완 활용 (`ADAPT_FOR_CURRENT`) — 다수가 기존 미로드 성과
- **`HK-202607-CITATION-CONTINUITY-RESCUE`** (`b80aca05`, `codex/chat-citation-continuity-owned-v2`): `ChatWorkflow`·`EvidenceAnswerComposer` 최종 복구 인용 보존 수정 및 210줄 테스트 (테스트 파일은 현행 `HEAD` 부재 -> 회귀 복원 후보).
- **`HK-202607-NEGATED-QUERY-GUARD`** (`fabe35af`, `63ba6081`): `QueryTransformerSubQueryFallback` 부정문 오버라이드 차단 및 S8 출력 계약 (단위 테스트 현행 `HEAD` 부재).
- **`HK-202607-CONVERSATION-CONSOLE-RAIL`** (`a76896fa`, `ff422bd1`): `/chat` 근거 레일·컴포저 경계 CSS 및 스트림 계약 테스트.
- **`HK-202608-DESKTOP-LOCAL-MODEL-BENCH`** (`46215ac9`): `LocalLlmProcessManager` GPU 핀닝 및 Ollama 벤치마크 오라클 하네스.
- **`HK-202608-LOCAL-LLM-CIRCUIT-FALLBACK`** (`7d3978c2`): 로컬 LLM 폴백 라우팅 강화 (`LlmGatewayFailureClassifier`는 현행 유지, 구 서킷 레지스트리는 재구성됨).
- **`HK-202608-RATIONALE-LEDGER-597`**: `refs/heads/rationale/ledger` `597건`(명시 `86건`/추론 `511건`) + `refs/notes/rationale` `273건` (명시 근거만 의사결정 인용에 활용).
- **`HK-DORMANT-NEO4J-KG-ANCHOR` / `HK-DORMANT-SELFASK-AND-REFINER` / `HK-DORMANT-ARTPLATE-SSE`**: 구현돼 있으나 `application.yml`에서 기본 `false`인 휴면 기능 (`RETRIEVAL_KG_NEO4J_ENABLED`, `PROMPT_CONTEXT_REFINER_ENABLED`, `ARTPLATE_SSE_ENABLED` 등).
- **`HK-202612-GRAPH-WITNESS-PATH-CAP`**: 압축 경로 상한 중 유일 종단 경로 보존 (후보 UX/렌더러 `12/12` PASS).
- **`HK-202612-DEPTH40-BLINDNESS-AND-PREFIXES` & `HK-202612-AGY-SESSION-TELEMETRY`**: `depth=40` 한계 및 `PREFIXES` 누락 교정, Agy `130`등록(`24`표본) 드리프트(`3.2759`) 대응.

### C. 추가 검증 필요 (`NEEDS_VERIFICATION`)
- **`HK-202607-ENSEMBLE-POSTPROCESS`** (`08653a42`, `codex/ensemble-postprocess-baseline`): 결정론적 최종 응답 소유권 vs 현행 `ensemble.sampling.enabled=false`.
- **`HK-DORMANT-ONNX-CROSS-ENCODER`** (`ONNX_ENABLED:false`, `OCR_ENABLED:false`): 모델 파일 및 CPU 지연 미측정.
- **`HK-DORMANT-LANGGRAPH-AND-INGEST`** (`RAG_LANGGRAPH_MODE:off`, `KNOWLEDGE_CURATION_ENABLED:false`, `agent.kb-doc-ingest.enabled:false`): 순위 보존 검증 전까지 비활성 유지.

### D. 과거 실패 경험 보존 (`FAILURE_LESSON_PRESERVE`)
- **`HK-202612-COLD-GIT-RECALL-38X-FAIL`**: 비캐시 콜드 `git log` 매 요청 호출 -> `201ms -> 7,672ms` (38배 악화) 배제.
- **`HK-202612-KB-60-BULK-UPSERT-RETRACTION`**: 공유 Pinecone 60섹션 일괄 적재 -> 회귀 `Jaccard 0.0833`, 1위 보존 `3/60` (`5%`), P95 `1,111.5 -> 1,319.1ms` -> 전량 철회 (`Jaccard 1.0000`, `60/60` 복구).
- **`HK-202612-JOURNAL-COMMIT-LINK-GAP`**: `codex-autonomy` `4,608`건 중 `verified 2,046`건 대비 커밋 링크 `14건(0.68%)`, orchestrator `--agent` 누락 결함.
- **`HK-202609-JEV-RERANK-BOUNDARY`**: Jev 본문 생성·70ms 하드 컷·비교정 점수 자동승인 금지 (`4150b282`).
- **`HK-202610-P6-FRONT-ROUTER-GATE` / `HK-202610-P6-SUBAGENT-CALLERRUNS-BAN`**: 게이트 분기(`R-GATE-DIVERGENCE`) 및 `CallerRunsPolicy`·무제한 큐 금지.
- **`HK-202610-STALE-18180-RESTRICTION-INCIDENT`**: 만료 브리프 제한 잔존으로 발생한 `92분` 복구 지연 교훈.

### E. 충돌 또는 폐기 (`CONFLICT_OR_OBSOLETE`) — 관련 키워드 입력 시 자동 경고 발생
- **`HK-OBSOLETE-GROQ-API-RETIRED`**: Groq API 영구 퇴역 (xAI Grok CLI와 구분).
- **`HK-OBSOLETE-DUCKDUCKGO-RETIRED`**: DuckDuckGo 전 경로 퇴역.
- **`HK-OBSOLETE-INACTIVE-SOURCESETS`**: `app/src/main/java_clean`, `project/src/main/java` 등 비활성 아카이브 트리 편집 금지.
- **`HK-OBSOLETE-HEADLESS-AGY-SPAWN`**: `AgyAutoTriggerTick` 및 외부 도구의 Antigravity 헤드리스 실행/OAuth 재사용 금지.
- **`HK-202612-ARCHIVE-MAIN-SNAPSHOT`**: `archive/main-old` (`b2eaba46`, 2026-09-23)는 감사 참조 전용이며 소스 복원 대상에서 제외.
