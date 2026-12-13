# AbandonWareAi GitHub 외부 보조 기억장 허브 (1단계 핵심 기억)

> **역할 경계**: 이 저장소는 각 AI의 고유 기억(ChatGPT Web Memory, `~/.codex/memories/`, Antigravity 세션/로컬 `LIVE_STATE.md`, DOT 자체 학습 문맥)을 대체하지 않는 **공유 외부 보조 기억장(External Auxiliary Memory Bank)**이다.
> **기준 브랜치**: `codex/owned-runtime-browser-restart` · 공유 컨텍스트 참조: `ai-context/codex/owned-runtime-browser-restart` (`main` 스냅샷과 혼합 금지).

---

## 1. 30초 프로젝트 & 아키텍처 핵심 불변식

- **활성 소스셋**: `main/java`, `main/resources`, `src/test/java` (`app/src/main/java_clean`, `project/src/main/java` 편집 금지).
- **스택 핀**: Java 17 · Spring Boot 3.3.4 · `dev.langchain4j` `1.0.1` 고정 (사전 호환 브리프 없이 상향 금지).
- **프롬프트·트레이스**: 프롬프트 조립은 `PromptBuilder.build(PromptContext)` 단일 경로 사용; 공개 `/chat`의 답변별 `AnswerExecutionTrace` 펼치기·접기·이력 보존은 필수(제거/기본 비활성 금지).
- **검색 기본값 (BM25 보류 근거)**: 84질의 저장 순위 재현에서 Dense `Recall@10 95.24% / MRR@10 0.8161` 대비 독립 Lucene BM25 + 균등 RRF(`k=60`) `94.05% / 0.6964`(6승 29패 49무, Lucene 단독 복구 0건)로 기본 Dense+조건부 웹+그래프를 유지하고 독립 BM25를 보류함 (`docs/RAG_SPARSE_STATUS.md`, `CDR-01`). `HybridRetriever` 기본 전략 자체는 `rrf`를 유지하며, Pinecone `cosine` 인덱스에 `sparse` 옵션 결합 금지(`dotproduct` 필요).
- **대량 적재 금지 반례**: 공유 Pinecone 60섹션 일괄 업서트 시 회귀 60문항 `Jaccard 0.0833`·기존 1위 `3/60` 붕괴로 전량 철회 → 개발 기억은 정적 카탈로그(`dev_knowledge_catalog.py`, Git 0회)로 분리.
- **표면·모델 계약**: `/chat` 우선순위 = ChatGPT OAuth / SOL 6.2; MRBD 안경 = `600x600`, `0 URL`; Even G2 = `576x288`, `8초컷`, `120~250자`, `DeviceSurfaceAdapter` 모듈형 재사용. 퇴역: Groq API · DuckDuckGo · `AgyAutoTriggerTick`.

---

## 2. 6대 AI 환경별 기억 경계 및 GitHub 진입점

> **중요**: GitHub에 커밋·푸시했다고 해서 **ChatGPT GPT Pro Web Memory**나 **DOT(UnlimitedAbandon)** 내부 메모리에 자동 반영되지 않는다. 자동 참조가 없는 환경에는 반드시 아래 진입점 또는 정제 패킷을 제공한다.

| AI 환경 | 고유 기억 위치 (혼동 금지) | GitHub 자료 접근 방식 | 권장 진입 경로 (1→2→3단계) |
|---|---|---|---|
| **Antigravity Desktop** | 공식 세션 컨텍스트 + 로컬 `LIVE_STATE.md`·`DOT_MEMORY_PACK.md` | 로컬 체크아웃 + `agy_turn_cockpit` + Orchestra 수동 인계 | `dot_memory_thinking_boost.py recall` / `dev_knowledge_catalog.py query` → `GITHUB_MEMORY_HUB.ko.md` |
| **Codex Desktop** | `~/.codex/memories/` + 세션 `CONTEXT_PACK.md` | 로컬 체크아웃 + `conditional-recall` (~7ms) + `orch/know.py` | [`CODEX_DESKTOP_MEMORY_HANDOFF.ko.md`](CODEX_DESKTOP_MEMORY_HANDOFF.ko.md) → `conditional-recall` → `agent_git_vibe_commit.py` |
| **Codex Web (Cloud)** | 클라우드 태스크 작업트리 (로컬 Desktop과 분리) | 저장소 클론 (`var/`·`data/` 미포함, Linux 대소문자 엄격) | `.ai-context/INDEX.md` → `docs/kb/GITHUB_MEMORY_HUB.ko.md` → `python -B scripts/dev_knowledge_catalog.py conditional-recall` |
| **ChatGPT GPT Pro** | ChatGPT Web Memory + Projects 메모리 (자동 동기화 없음) | Projects 지식 파일 업로드 · GitHub 커넥터 온디맨드 읽기 전용 · Deep Research | [`.ai-context/INDEX.md`](../../.ai-context/INDEX.md) + [`DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) + 고정 SHA 링크 |
| **DOT (UnlimitedAbandon)** | 별도 학습/취업 문맥 (GitHub 자동 반영 없음) | 면접·포트폴리오 팩 + 시너지 피드 (현재 소스 SHA 우선) | [`DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`](DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md) + [`DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) |
| **SOL 6.2 & Devin** | 관리형 실행 매니페스트(`runId`·결과 파일) | 할당된 고정 경로·SHA 기반 읽기/검증 (자동 갱신 호출 0회) | `dev_knowledge_catalog.py query` + `trace_reuse_index.py lookup` → `orch/know.py` |

---

## 3. 3단계 계층적 기억 탐색 & 8대 기억 신호 체계

1. **1단계: 핵심 기억 (30초 진입)**
   - [`.ai-context/INDEX.md`](../../.ai-context/INDEX.md) · [`docs/kb/GITHUB_MEMORY_HUB.ko.md`](GITHUB_MEMORY_HUB.ko.md) · [`docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md`](CODEX_DESKTOP_MEMORY_HANDOFF.ko.md) · [`.ai-context/MEMORY.md`](../../.ai-context/MEMORY.md) · [`.ai-context/LESSONS.md`](../../.ai-context/LESSONS.md)
2. **2단계: 상세 기억 (선택 로드 · 2단계 조건부 검색)**
   - 구조화 정본 카탈로그(`47`항목): [`docs/kb/historical-dev-knowledge-catalog.json`](historical-dev-knowledge-catalog.json) (`python -B scripts/dev_knowledge_catalog.py conditional-recall --ask "<주제>" --json`)
   - 탐색 인덱스 & 판단 원장: [`docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md`](HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md) · [`configs/decision-rationale-registry.json`](../../configs/decision-rationale-registry.json) (`CDR-01..09`)
   - GPT Pro·DOT 시너지 & 면접 팩: [`docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) · [`docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`](DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md)
3. **3단계: 원본 근거 (검증 완료 소스·커밋·테스트)**
   - 고정 SHA Java/JS/Python 소스, `docs/RAG_SPARSE_STATUS.md`, `docs/architecture/feature-status.md`, `docs/ops/*/REPORT.ko.md`

### 8대 기억 신호 유형 (`memoryTypes`)

| 신호 유형 | 축적 대상 | 대표 조회 예시 (`--memory-type`) |
|---|---|---|
| `technical` | 실제 구현 구조·메커니즘·설계 의도 | `--memory-type technical` (`HK-202612-CHAT-EVIDENCE-LINEAGE-PIPELINE`) |
| `decision` | 채택·보류·철회 이유 및 적용 조건 | `--memory-type decision` (`HK-202612-BM25-SPARSE-RRF-DEFER` / `CDR-01`) |
| `quantitative` | 성능 측정 결과·비교 조건·표본 수 | `--memory-type quantitative` (`HK-202612-KB-60-BULK-UPSERT-RETRACTION`) |
| `experience` | 반복 오류와 검증된 해결 방법 | `--memory-type experience` (`HK-202612-COLD-GIT-RECALL-38X-FAIL`) |
| `relational` | 클래스·함수·도구·파이프라인 연결 | `--memory-type relational` (`ChatApiController -> ChatWorkflow -> PromptBuilder`) |
| `handoff` | 완료·미완료 작업 및 다음 실행 조건 | `--memory-type handoff` (`HK-202612-TRACE-REUSE-618-DEDUPE`) |
| `anti-regression` | 과거 구현 오복원 위험과 차단 기준 | `--memory-type anti-regression` (`HK-202612-PINECONE-COSINE-SPARSE-GUARD`) |
| `learning` | 면접·포트폴리오용 검증 개발 지식 | `--memory-type learning` (`HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK`) |

---

## 4. 지속 축적·갱신 폐루프 (`개발 → 검증 → 선별 → GitHub 반영 → 기억 검색`)

1. **작업 시작**: `dev_knowledge_catalog.py query` / `orch/know.py` / `git_experience_recall.py` / `dot_memory_thinking_boost.py recall`로 선행 판단·반례·신선도(`current`/`drifted`/`deleted`) 확인.
2. **검증 후 선별 축적**: 재사용 가치 있는 결과만 `dev_knowledge_catalog.py record --upsert`로 조건(`validConditions`·`revalidateWhen`·`lastVerifiedAt`) 갱신 (일회성 실패를 영구 금지로 굳히지 않음).
3. **공개 안전성·가치 게이트**: `dev_knowledge_catalog.py validate` + `gate-publish` + `git_secret_guard.ps1` 통과 후 `agent_git_vibe_commit.py` 트레일러(`Decision:`/`Report-Ref:`/`Metric-Delta:`)로 커밋, 승인 시 `git_conditional_push.py`로 작업 브랜치 반영.
