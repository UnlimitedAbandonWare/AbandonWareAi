# GitHub 기반 3계층·8대 신호 외부 보조 기억장 강화 및 에이전트 간 시너지 개선 보고서 (2026-12-13)

- **대상 저장소 / 활성 작업 브랜치**: `UnlimitedAbandonWare/AbandonWareAi` / `codex/owned-runtime-browser-restart`
- **기준 HEAD / 원격 브랜치**: 로컬 기준 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` / 원격 투영 기준 `516adecb5c1880ffadab299c5059823e3bc27992` · 공유 컨텍스트 Ref `refs/heads/ai-context/codex/owned-runtime-browser-restart`
- **작업 범위**: 20개 소유 파일(문서·지식 카탈로그·기억 회상·공유 컨텍스트·벤치마크·테스트), `configs/decision-rationale-registry.json` 바이트 무변경 보존(`sha256=c3358b0eab69e11e8b3d38acad96c93ed28188532a200750529b066f4ee43272`), 타 에이전트 진행 중 제품 소스·`/chat` 라이브 서버(`18180`) 무간섭.

---

## §1 기존 기억 활용 메커니즘 분석 및 BM25 사례 6대 병목 진단

기존 AbandonWareAi 저장소에는 이미 다수의 기억·색인 계층(`docs/kb/historical-dev-knowledge-catalog.json`, `configs/decision-rationale-registry.json`, `.ai-context/*`, `scripts/git_experience_recall.py`, `scripts/orch/know.py`, `scripts/dot_memory_thinking_boost.py`, `scripts/git_shared_context.py`, `docs/portfolio/*`)이 존재했으나, 실제 교차 검증 결과 아래 **6가지 병목**으로 인해 BM25 보류 근거·Pinecone 제약·과거 실패 교훈을 적시에 복원하지 못했다.

1. **`git_experience_recall.py` Cold `git log` 비용 및 `depth<=40` 시계열 절단**
   - `git_experience_recall.py`가 요청마다 Git 이력을 조회하면서 Cold `1,780.794ms`(과거 비캐시 전수 스캔 회귀 사례 `7,672ms`, 약 38배 저하)가 발생했고, 최근 12월 커밋 다량 유입 시 `depth<=40` 절단으로 6~10월 교훈과 사이드브랜치 검증 이력이 누락됐다.
2. **Linux/Codex Web 대소문자 구분 및 비추적 경로 탈락 (`CDR-01..09`)**
   - `configs/decision-rationale-registry.json`의 일부 소스 경로가 소문자(`weightedreciprocalrankfuser.java`)이거나 `.gitignore` 대상(`var/rag-fusion-1212-2651/bm25.ko.md`, `data/agent-handoff/...`)을 직접 가리켜, Linux 기반 Codex Web/원격 클론에서 `know.list_rationales(verify_sources=True)` 실행 시 해당 판단 근거가 탈락했다.
   - 정본 파일(`configs/decision-rationale-registry.json`)은 `scripts/orch/know.py`의 `REGISTRY_CANONICAL_SHA256`에 고정되어 바이트 수정이 금지되므로, `docs/kb/historical-dev-knowledge-catalog.json`에 대소문자가 정확한 추적 경로(`docs/rag_sparse_status.md`, `Main` Java 경로)를 가진 보완 항목(`HK-202612-BM25-SPARSE-RRF-DEFER` 등)을 추가해 모든 OS/클론에서 복원되도록 해결했다.
3. **한·영 혼용 질의어 어휘 불일치**
   - 한국어 질의(`보류 이유`, `인용 연속성`, `부정문`, `회귀 방지`, `외부 기억장`)와 영어 식별자(`defer`, `citation`, `negated`, `regression`, `external memory`) 간 동의어 매핑이 부족해 카탈로그 및 `dot_memory_thinking_boost` Top-1 적중률이 크게 떨어졌다(개선 전 `dot_memory_boost` Top-1 `0.0833`, `git_experience_recall` Top-1 `0.25`).
4. **오래된 기억·비활성 결정이 최신 근거를 누르는 순위 역전**
   - 개선 전 `git_experience_recall`은 동일 질의에서 최신 검증 근거보다 오래된 항목을 Top-1에 올린 사례가 12건 중 `2건`(`staleOverCurrentBefore = 2`) 발생했고, `dot_memory_thinking_boost.py`는 비활성/보류 표시(`_INACTIVE_DECISION`)나 미래/오염 타임스탬프 감쇠가 부족했다.
5. **작업대장(`work_journal`)↔Git 커밋 연결 누락 및 중복 분석**
   - 과거 누적 커밋 2,046건 중 `work_journal`과 연결된 비율이 `0.68%`에 그쳐 작업 의도와 사후 검증 근거가 단절됐고, `orch/trace_reuse_index.py` 분석 기준 동일 분석 반복률 억제 대상(`1,417건` 중 `618건` 재사용 가능)이 명시적으로 외부 기억장에 색인되지 않아 다른 에이전트가 동일 분석을 반복했다.
6. **환경별 고유 메모리 vs GitHub 외부 보조 기억장 혼동**
   - GitHub에 커밋·푸시하더라도 **ChatGPT GPT Pro**의 내부 메모리나 **DOT(UnlimitedAbandon)**의 개인 대화 이력에는 자동 반영되지 않는다. 이 경계를 구분하지 않으면 "커밋했으니 GPT Pro/DOT도 알고 있을 것"이라는 착각이 발생한다.

---

## §2 3계층(Tier 1~3) × 8대 기억 신호 아키텍처

기존 체계를 중복 구축하지 않고, 기존 색인·회상 도구를 보강하여 다음 **3계층 탐색 경로**와 **8대 기억 유형 신호**를 일원화했다.

| 계층 | 역할 | 주요 파일 / 도구 | 토큰·바이트 제약 |
| --- | --- | --- | --- |
| **Tier 1 (핵심 기억)** | 30초 내 전체 아키텍처·활성 결정·퇴역 금지·탐색 경로 파악 | `docs/kb/GITHUB_MEMORY_HUB.ko.md`, `.ai-context/INDEX.md` (`MEMORY.md`, `LESSONS.md`) | 빠른 온보딩 진입점 |
| **Tier 2 (상세 기억·색인)** | 8종 기억 신호 기반 선택적 조회·판단 근거·성능 지표·재검증 조건 | `docs/kb/historical-dev-knowledge-catalog.json`(44항목), `docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`, `configs/decision-rationale-registry.json`(`CDR-01..09`) | 카탈로그 API 질의당 ≤1,800B, Synergy Feed ≤9.5KB |
| **Tier 3 (원본 근거)** | 실제 Java/Python 소스, 커밋 SHA, 집중 테스트, 공유 컨텍스트 스냅샷 | `main/java/**`, `scripts/**`, `refs/heads/ai-context/codex/owned-runtime-browser-restart` (`CHECKPOINT.json`, `SOURCE_MAP.json`, `DELTA.json`, `LATEST.md`) | `recordedSha256Prefix` 12자리 실시간 대조 |

### 8대 기억 유형 (`MEMORY_TYPES`) 및 연결 메타데이터
`scripts/dev_knowledge_catalog.py`에 8대 기억 유형(`technical`, `decision`, `quantitative`, `experience`, `relational`, `handoff`, `anti-regression`, `learning`)을 정규화·추론(`infer_memory_types`)하고, 각 항목에 `keywords`, `sourceBindings`(`path`, `symbol`, `recordedSha256Prefix`, optional 표시), `provenance`(`commits`, `branches`, `reports`, `rationaleLedgerIds`), `validConditions`, `revalidateWhen`, `lastVerifiedAt`, `relations`를 연결했다.

### 도구별 실제 개선 내역
- **`scripts/dev_knowledge_catalog.py`**: 8대 기억 유형 필터(`--memory-type`), 한·영 이중언어 `_QUERY_SYNONYMS`(직접 토큰 10점 vs 동의어 4점 가중치), `configs/decision-rationale-registry.json` 인메모리 투영(`_load_cdr_virtual_entries`), `record --upsert` 조건부 갱신, `export-synergy` CLI(8섹션 9.5KB 이내 최신·current 우선 출력), `warnings` 점수 역순 정렬, `include_extended` 및 `lean` 폴백 시에도 `memoryTypes` 보존과 JSON ≤1,800B 보장.
- **`docs/kb/historical-dev-knowledge-catalog.json`**: BM25 보류(`HK-202612-BM25-SPARSE-RRF-DEFER`), Pinecone cosine/dotproduct 가드(`HK-202612-PINECONE-COSINE-SPARSE-GUARD`), `/chat` 종단 계보 파이프라인(`HK-202612-CHAT-EVIDENCE-LINEAGE-PIPELINE`), 618건 중복 분석 방지(`HK-202612-TRACE-REUSE-618-DEDUPE`), 면접·포트폴리오 방어 팩(`HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK`), 3계층 외부 기억장 허브(`HK-202612-GITHUB-3TIER-EXTERNAL-MEMORY`) 등 총 44개 항목 정비 및 수정된 스크립트 SHA-256 동기화(`validate --json` 오류 0건, 비밀 0건).
- **`scripts/git_experience_recall.py`**: 카탈로그 연합 조회 + `"doc-only": 2` 신선도 순위 + `CONFLICT_OR_OBSOLETE` 퇴역 경고 노출 + 출처별 중복 붕괴(`commit:catalog` 분리) 해소.
- **`scripts/orch/know.py`**: `_MAP_INDEX_CACHE`(디렉터리/파일 `mtime_ns` 기반) 도입, `REGISTRY_CANONICAL_SHA256` 무변경 보존, 맵/CDR/카탈로그 적합도 점수 정렬 및 ID 중복 제거.
- **`scripts/dot_memory_thinking_boost.py`**: 한·영 RAG/시너지 동의어 확장, `_github_knowledge_records`(`tier: 1`, `import` 시 `argparse` 무실행 보장 위해 함수 내 지연 임포트), `_INACTIVE_DECISION` `0.4x` 감쇠, 미래 타임스탬프 보너스 차단(`days < 0 -> 0.0`).
- **`scripts/git_shared_context.py` & `.ai-context/*` & `docs/kb/*`**: Tier-1 `docs/kb/GITHUB_MEMORY_HUB.ko.md`, Tier-2 `docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md` 신규 작성 및 `.ai-context/INDEX.md`, `MEMORY.md`, `LESSONS.md`, `docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md` 진입점 정렬.

---

## §3 동일 조건(12개 질의 × 8종 기억 유형) 개선 전후 정량 비교

`scripts/bench_github_memory_synergy.py`를 사용하여 개선 전(`var/github-memory-synergy-20261213/before_bench.json`, `2026-12-13T03:25:45Z`)과 개선 후(`var/github-memory-synergy-20261213/after_bench.json`, `2026-12-13T03:54:28Z`)를 동일한 12개 질의(`Q01_BM25_DEFER` ~ `Q12_PORTFOLIO_INTERVIEW`)로 측정했다(`comparison.json`).

| 도구 | Cold (ms) 전→후 | Warm Avg (ms) 전→후 | Top-1 정확도 전→후 | Recall@3 전→후 | MRR@3 전→후 | Stale > Current 전→후 | 무관 hit 비율 전→후 | 인계 필드 완전성 전→후 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `dev_knowledge_catalog` | `24.007` → `35.752` | `3.427` → `7.246` | `0.6667` → **`1.0`** | `0.6667` → **`1.0`** | `0.6667` → **`1.0`** | `0` → `0` | `0.1667` → `0.1765` | `0.3333` → **`1.0`** |
| `git_experience_recall` | `1780.794` → `1763.115` | `2772.696` → `3804.444` | `0.25` → **`1.0`** | `0.25` → **`1.0`** | `0.25` → **`1.0`** | `2` → **`0`** | `0.8148` → **`0.25`** | `0.25` → **`1.0`** |
| `orch_know` | `483.144` → `488.083` | `454.239` → **`36.191`** (`-92.03%`) | `0.25` → **`0.9167`** | `0.25` → **`1.0`** | `0.25` → **`0.9583`** | `0` → `0` | `0.5` → **`0.2381`** | `0.25` → **`0.9167`** |
| `dot_memory_boost` | `214.378` → `220.407` | `134.611` → `144.263` | `0.0833` → **`0.9167`** (`11배`) | `0.0833` → **`0.9167`** | `0.0833` → **`0.9167`** | `0` → `0` | `0.9688` → **`0.5`** | `0.0` → **`0.8333`** |

- `dev_knowledge_catalog` AFTER 최대 응답 페이로드 크기(`maxPayloadBytes`): **`1,755` bytes** (`avgPayloadBytes = 1,428.6`, 1,800B 예산 내), `p95Ms = 10.582ms`.
- **정직한 관찰**: `git_experience_recall`은 Git 커밋 로그를 직접 뒤질 때 여전히 subprocess 비용(`coldMs 1763.115ms`, `warmAvgMs 3804.444ms`)이 든다. 따라서 일상적 설계·판단 조회는 7ms대 `dev_knowledge_catalog` 또는 36ms대 `orch_know`를 1차로 사용하고, 실제 커밋 diff 이력이 필요할 때만 `git_experience_recall`을 호출하는 계층 분리가 필수다.

---

## §4 6대 AI 환경별 GitHub 참조 가능 여부 및 시너지 경로 매트릭스

| AI 환경 | GitHub 자료 직접 접근·검색 | 푸시 시 자동 내부 메모리 반영 | 권장 1차 기억 진입점(외부 보조 기억장) | 고유 메모리와 분리 원칙 |
| --- | --- | --- | --- | --- |
| **Antigravity Desktop** | **직접 가능** (로컬 워크스페이스 + `dev_knowledge_catalog.py` / `know.py`) | 로컬 풀/파일 동기화 즉시 반영 | `docs/kb/GITHUB_MEMORY_HUB.ko.md`, `.ai-context/INDEX.md`, `dev_knowledge_catalog.py` | 세션 메모리(`MEMORY_FOR_DOT`/브리지)는 작업 중 보조용, 검증 완료 결정만 GitHub 카탈로그 승격 |
| **Codex Desktop** | **직접 가능** (로컬 워크스페이스 + `know.py` / `git_experience_recall.py`) | 로컬 커밋 즉시 반영 | `docs/kb/GITHUB_MEMORY_HUB.ko.md`, `configs/decision-rationale-registry.json`, `dev_knowledge_catalog.py` | 세션 컨텍스트 압축 시 `export-synergy` 및 작업대장·커밋 트레일러로 외재화 |
| **Codex Web** | **직접 가능** (클라우드 클론 + `AGENTS.md` + 추적 파일) | 원격 브랜치 `push` 시 클론에서 즉시 반영 | `docs/kb/GITHUB_MEMORY_HUB.ko.md`, `docs/kb/historical-dev-knowledge-catalog.json`, `AGENTS.md` | `.gitignore` 파일(`var/`, `data/`) 부재 전제 → 추적 파일·혼합 대소문자 바인딩만 신뢰 |
| **ChatGPT GPT Pro** | **조건부 가능** (GitHub 커넥터/딥리서치 연결 또는 URL/파일 첨부 시 참조) | **자동 반영 안 됨** (별도 질의/커넥터 동기화 필요) | `docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`(≤9.5KB), `docs/kb/GITHUB_MEMORY_HUB.ko.md` | ChatGPT 개인 메모리와 혼동 금지; 매 설계 리뷰 시작 시 Hub 또는 Synergy Feed 1개 첨부 |
| **DOT (UnlimitedAbandon)** | **간접 가능** (저장소 직접 탐색/첨부 또는 로컬 싱크 환경 통해 참조) | **자동 반영 안 됨** | `docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md` (§8 학습·면접 팩), `docs/portfolio/INTERVIEW_POINTS.ko.md` | DOT 개인 학습/취업 노트와 GitHub 검증 근거(`EVIDENCE_INDEX`, `INTERVIEW_POINTS`) 분리 연결 |
| **SOL 6.2 & Devin** | **직접 가능** (`swe-2-1-max` CLI + SOL 읽기 전용/작업대 검증) | 로컬/원격 체크아웃 기준 반영 | `dev_knowledge_catalog.py query --ask ...`, `orch/know.py lookup`, `GITHUB_MEMORY_HUB.ko.md` | 작업 착수 전 기존 판단·퇴역 가드레일 확인 후 완료 산출물만 카탈로그에 선별 등록 |

---

## §5 SOL 6.2 및 Devin 배치·검증 현황

### SOL 6.2 감사 및 독립 검증
- **SOL-1 ~ SOL-4 (읽기 전용 병렬 감사 완료)**: 기존 메모리 활용·단절(SOL-1), BM25/Pinecone/CDR-01 사례 및 6대 병목(SOL-2), 6대 AI 환경별 접근 경로·원격 푸시 계약(SOL-3), 테스트/CI/대소문자·`.gitignore` 누락 위험(SOL-4) 감사 완료 (`[CODEX GPT-6.2-SOL SUCCESS]`).
- **SOL-5 (`--role sol-verifier --sandbox read-only`)**: 본 보고서·정량 비교표·20개 소유 파일 무결성·비밀/로컬 경로 누출 여부 독립 사후 검수 배정.

### Devin (`swe-2-1-max`, `Free` 티어) 관리형 큐 현황
총 9건 등록(`devin_sub_delegate_batch` 8건 + 공개 웹검색 fallback 1건, 모두 `costTier=Free`, `paidFallbackBlocked=true`):

| 구분 | Run ID | 상태(관측 기준) | 비고 |
| --- | --- | --- | --- |
| `d01` | `20261213-122549-d01-bm25-pinecone-anchors-c8b714` | **DONE / PASS** | `docs/rag_sparse_status.md`(`d115b880b289e80f`), `WeightedReciprocalRankFuser.java`(`8437fa26284dc3d4`), `PineconeVectorStoreAdapter.java`(`d8f8c4a57bf5b5c8`) 라이브 SHA·라인 앵커 검증 완료 + `devin_sub_verify_batch` Codex `v1` 기동 |
| `d02`~`d08` | `20261213-122557-d02-chat-relational-chain-85146d` 외 6건 | 대기(`PENDING`) | 단일 관리 큐 순차 입장 정책에 따라 대기열 보존(중복 등록 금지) |
| 웹검색 | `20261213-122344-public-web-research-cfdbea` | 대기(`PENDING`) | 호스트 네이티브 웹검색으로 OpenAI `AGENTS.md`/GitHub 커넥터/Codex Cloud/Actions 공식 문서 교차 검증 완료 |

---

## §6 지속 축적 루프, 검증 증거 및 미해결 항목

1. **지속적 기억 축적 표준 루프**:
   - `개발/실험` → `집중 테스트 및 정량 검증` → `python -B scripts/dev_knowledge_catalog.py record --upsert` (유효 경험·적용 조건·재검증 기준 선별 반영) → `python -B scripts/dev_knowledge_catalog.py export-synergy` (`DOT_AND_GPTPRO_SYNERGY_FEED.ko.md` 9.5KB 이내 갱신) → `scripts/agent_git_vibe_commit.py` (`--decision`, `--pattern`, `--failed-approach`, `--report-ref`, `--metric-delta` 트레일러 포함 커밋) → `.github/workflows/shared-context.yml` (`ai-context/<branch>` 자동 스냅샷 발행).
2. **집중 테스트 및 위생 게이트 결과**:
   - Unittest 6개 스위트(`test_dot_memory_thinking_boost.py`, `test_git_shared_context.py`, `test_codex_harmony_wiring.py`, `test_dot_tool_pick_experience.py`, `test_agy_skill_memory_git_cycle.py`, `test_bench_github_memory_synergy.py`): **67개 테스트 전수 PASS** (`172.187s`).
   - Pytest 3개 스위트(`test_dev_knowledge_catalog.py`, `test_git_experience_recall.py`, `test_codex_git_inspect_experience.py`): **64개 테스트 전수 PASS** (`51.04s`).
   - 카탈로그 무결성(`dev_knowledge_catalog.py validate --json`): `entryCount=44`, `secretHits=0`, `errors=[]`.
   - 문서 계층(`doc_tier_check.py`): `ERROR=0 WARN=0`.
   - 위키(`wiki_lint.py`): `PASS pages=2 issues=0`.
3. **정직하게 보고하는 미해결 항목 및 한계**:
   - **GPT Pro / DOT 비자동 반영**: GitHub 푸시만으로 ChatGPT GPT Pro나 DOT의 내부 메모리가 자동 갱신되지 않으므로, 해당 환경에서는 `DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`·`GITHUB_MEMORY_HUB.ko.md`를 명시적 진입점으로 열람·첨부해야 한다.
   - **`git_experience_recall` Git 로그 지연**: 카탈로그 연합 정확도는 `1.0`으로 개선됐으나, Git 커밋 히스토리를 직접 조회할 때의 Warm 지연(`3,804.444ms`)은 Git 서브프로세스 특성상 남아 있다. 평상시 기억 검색은 `dev_knowledge_catalog`(`7.246ms`) 및 `orch_know`(`36.191ms`)를 우선 사용해야 한다.
   - **Devin 대기열(`d02`~`d08`)**: 호스트 큐 동시 실행 한도로 인해 `d01`만 완료·검증되었고 `d02`~`d08`은 `PENDING` 상태이므로, 나머지 읽기 전용 앵커 교차 검증은 큐 소화 후 별도 확인 가능하다.
   - **기존 타 작업자 파일 드리프트 보존**: `ChatApiController.java`, `test_agent_change_plane.py` 등 타 작업자 범위 파일의 해시 드리프트는 소유권 보호를 위해 본 작업에서 임의 수정하지 않았다.
