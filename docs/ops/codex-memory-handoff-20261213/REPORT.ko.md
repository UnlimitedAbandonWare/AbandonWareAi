# Codex Desktop 중심 개발 기억 인계 및 OpenAI 생태계 연계 최적화 보고서 (2026-12-13)

- **작업 ID**: `codex-memory-handoff-20261213-0a477d3b`
- **기준 저장소 / 브랜치**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart`
- **인계 기준 커밋**:
  - 로컬 기준 HEAD (Wave 1): `d6559ff831e56ddabc2e23a70cb4dcec560efb50`
  - 원격 기준 HEAD (Wave 1): `70b442fbfe17cccb2b28ca11580f378b68453dbb`
  - 보고된 공유 컨텍스트 참조 (Wave 1): `ce6398b5d22e3bb41d74f1774af8eb632fdc4bdc` (로컬 조회 `e336ddc12f4379916d3b048e699d509f05cb4c3b`)
- **타 에이전트 진행 중 작업 및 보호 범위 보존**:
  - `scripts/git_experience_recall.py`, `scripts/test_git_experience_recall.py` (`uaw-f4-recall` live lease 보존 · 무수정)
  - `scripts/codex_turn_start_cli.py` (`2a2e2a6b-4df4-4ff5-9398-d1e465339fa4` active journal 및 `test_codex_turn_start_experience.py` mock 계약 보존 · 무수정)
  - `AGENTS.md`, `configs/decision-rationale-registry.json`, `docs/portfolio/*`, `main/java/**`, 라이브 `/chat`(`18180`), `.ai-context/PACK.md` 무수정 보존

---

## 1. 핵심 요약

1. **Codex Desktop 인계 진입점 정비 및 2단계 조건부 기억 검색 구현**:
   - [`docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md`](../../kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md)를 신규 작성하고 [`.ai-context/INDEX.md`](../../../.ai-context/INDEX.md), [`.ai-context/MEMORY.md`](../../../.ai-context/MEMORY.md), [`.ai-context/LESSONS.md`](../../../.ai-context/LESSONS.md), [`docs/kb/GITHUB_MEMORY_HUB.ko.md`](../../kb/GITHUB_MEMORY_HUB.ko.md), [`docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md`](../../kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md)를 연결했습니다.
   - [`scripts/dev_knowledge_catalog.py`](../../../scripts/dev_knowledge_catalog.py)에 2단계 조건부 검색(`conditional_recall` / `conditional-recall`)을 추가하여 **1차 정적 카탈로그(`~8.2ms` fast path)를 우선 조회**하고(`score>=35` & `current`/`doc-only` & 비`NEEDS_VERIFICATION` 적중 또는 카탈로그 `warnings`가 있으면 `catalog-fast` 유지), **명시적 커밋·이력 질의(`git log`, `sha`, `커밋 이력`), 카탈로그 미적중(적중·warning 모두 부재), 또는 소스 SHA-256 드리프트·미검증 상태일 때만 2차 `git_experience_recall`(단독 cold `1.43~1.70s`/warm `2.46~2.68s`, Q07 조건부 에스컬레이션 `1.99~2.21s`, H07/H08 홀드아웃 `4.08~4.37s`)로 에스컬레이션**하도록 전환했습니다.
   - Windows NTFS에서 숨겨져 있던 대소문자 불일치 버그(`docs/rag_sparse_status.md` vs 실제 Git 추적 `docs/RAG_SPARSE_STATUS.md`)를 탐지·교정(`_exact_disk_rel_path`)하여 Linux 기반 Codex Web 클론에서도 바인딩 깨짐 없이 동작하도록 보강했습니다.
   - [`scripts/build_codex_context_pack.py`](../../../scripts/build_codex_context_pack.py)가 카탈로그 1건(~210B) 적중 시 불필요하게 `git_experience_recall`로 떨어지던 조건(`if len(lines) < 2:`)을 `if not lines:`로 교정하고, [`scripts/dot_tool_pick.py`](../../../scripts/dot_tool_pick.py)에 `codex-memory-handoff` 라우트와 우선순위 교정(`dot-memory-recall` 단일 키워드 선점 방지)을 적용했습니다.
   - [`scripts/orchestra_paste.py`](../../../scripts/orchestra_paste.py)가 `--continuation` 패킷과 `gptpro` 브리프에 외부 보조 기억장·`conditional-recall`·Synergy Feed(수동 반영 필요 명시) 포인터를 자동 포함하도록 확장했습니다.

2. **OpenAI 생태계 연계 경계 및 DOT 면접·포트폴리오 팩 정비**:
   - [`docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`](../../kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md)에 라이브 소스(`ChatWorkflow.java`, `HybridRetriever.java`, `WeightedReciprocalRankFuser.java`, `PineconeVectorStoreAdapter.java`, `DeviceSurfaceAdapter.java`, `awx_codex_review_adapter.py`, `ChatGptOAuthRegistration.java` 등)와 1:1 앵커링된 6대 면접·포트폴리오 방어 포인트를 구축했습니다.
   - OpenAI 생태계 7개 환경(`Codex Desktop`, `Codex Web`, `ChatGPT GPT Pro 웹`, `DOT(UnlimitedAbandon)`, `GitHub`, `Antigravity Desktop`, `SOL 6.2 & Devin`)의 자동 연계 가능 범위와 수동 전달 경계를 공식 문서 근거 및 로컬 저장소 검증으로 명확히 구분했습니다.

3. **기존 Devin 10개 코호트 무중복 회수 + SOL 6.2 5기 유기적 배합**:
   - 기존 10건 Devin 코호트를 중복 출격 없이 회수하여 **`DONE/PASS` 8건**(`cfdbea`, `d01`~`d07`, 중 `7`건 `accepted: true`), **`RUNNING` 1건**(`d08`), **`PENDING` 1건**(`d0fa50`) 상태를 확인하고 그 분석 근거를 카탈로그·인계 문서·보고서에 직접 통합했습니다.

---

## 2. SOL 6.2 5기 및 Devin 코호트 배치·회수 결과

### 2.1 SOL 6.2 5기 (`gpt-6.2-sol` / `agy_codex_sol.py`, 5/5 배치)

| 역할 | Run ID | 담당 범위 | 핵심 결과 |
|---|---|---|---|
| **SOL-1** (`sol-architect`) | `20261213-132404-exec-573qtskw` | Codex Desktop 인계 단절·지연 원인 분석 | `docs/rag_sparse_status.md` 대소문자 불일치, `build_codex_context_pack` 카탈로그 미스 폴백, `dot_tool_pick` `"handoff"` 오인 라우팅 규명 |
| **SOL-2** (`sol-reviewer`) | `20261213-132343-exec-tnma6` | Antigravity ↔ Codex 가역 전환 및 OpenAI 생태계 연계 경계 | `DEMO1-SWE21-SOL-ORCHESTRATION.md:217` Carbon `<30%`/Hydrogen 전환 절차, `.gitignore:304` Codex Web 제외 범위, `LIVE_CHATGPT_DOT_NOT_RUN` 경계 확인 |
| **SOL-3** (`sol-architect`) | `20261213-132344-exec-mxxxpp4r` | 2단계 조건부 검색 및 비과적합 홀드아웃 설계 | `conditional_recall` 에스컬레이션 규칙, 후행 노이즈 컷오프(`min(45, max(25, int(top*0.35)))`), `H01..H08` 미공개 홀드아웃 제안 |
| **SOL-4** (`sol-researcher`) | `20261213-132346-exec-56svuphe` | DOT 기술 면접·포트폴리오 6대 축 소스·반례 검증 | 18개 Java/Python/Doc 심볼·줄번호(`ChatWorkflow.java:6712`, `WeightedReciprocalRankFuser.java:123`, `PineconeVectorStoreAdapter.java:43`, `DeviceSurfaceAdapter.java:10` 등) 실측 확인 |
| **SOL-5** (`sol-verifier`) | `20261213-134811-exec-vfi3dq2m` (v1 FAIL), `20261213-135147-exec-zqk42fi1` (v2 FAIL → 문구·해시 교정 완료) | 최종 산출물·보안·20파일 소유권 경계·허위주장 독립 감사 | v1·v2에서 지적된 수치 표현·코호트 시각 대조·`warnings` 분기 정확도·미완료 단계 표기를 모두 교정 |

### 2.2 Devin 기존 10개 코호트 회수 (`devin_sub_status` / `devin_sub_results_batch`, 중복 출격 0건)

- 모든 실행은 `swe-2-1-max` (`reasoningEffort=max`, `STANDARD_SELF_SERVE_FREE`, `paidFallbackBlocked=true`, `chargeObserved=false`)로 확인되었습니다.

| 구분 | Run ID | 상태 (`state` / `acceptanceStatus` / `accepted`) | 회수된 핵심 기여 |
|---|---|---|---|
| **웹연구-1** | `20261213-122344-public-web-research-cfdbea` | `DONE` / `PASS` / `accepted: true` | OpenAI 공식 Codex `AGENTS.md` 계층 로딩 문서(`learn.chatgpt.com/docs/agent-configuration/agents-md`) 원문 검증 |
| **d01** | `20261213-122549-d01-bm25-pinecone-anchors-c8b714` | `DONE` / `PASS` / `accepted: false` | `docs/RAG_SPARSE_STATUS.md`, `WeightedReciprocalRankFuser.java`, `PineconeVectorStoreAdapter.java` SHA-256·라인 앵커 및 cosine-only 제약 검증 |
| **d02** | `20261213-122557-d02-chat-relational-chain-85146d` | `DONE` / `PASS` / `accepted: true` | `/chat` 정규 흐름(`Controller -> Service -> Workflow -> Retrieval -> DynamicRetrievalHandlerChain -> Prompt -> Trace`) 7개 Java 파일 SHA-256 확인 |
| **d03** | `20261213-122606-d03-anti-regression-lessons-717fa0` | `DONE` / `PASS` / `accepted: true` | 반복 결함·회귀 방지 규칙의 상대 경로 `file:line` 앵커 검증(비밀·절대경로 0건) |
| **d04** | `20261213-122615-d04-dormant-retired-flags-2fd0b3` | `DONE` / `PASS` / `accepted: true` | 활성 / 조건부 비활성(휴면) / 퇴역(`Groq`, `DuckDuckGo`) 플래그 및 프로퍼티 추출 |
| **d05** | `20261213-122621-d05-gptpro-codexweb-paths-fbcd1e` | `DONE` / `PASS` / `accepted: true` | GPT Pro·Codex Web이 공식 GitHub 커넥터를 공유하나 `.gitignore`로 인해 `var/`·로컬 캐시·아웃박스는 로컬 전용임을 교차 확인 |
| **d06** | `20261213-122631-d06-dot-interview-linkage-95bf16` | `DONE` / `PASS` / `accepted: true` | DOT/포트폴리오 역링크 공백, 티어 분류 충돌, `think` 모드의 GitHub 근거 우회 등 6가지 연계 틈새 식별 |
| **d07** | `20261213-122637-d07-handoff-trace-reuse-1920a4` | `DONE` / `PASS` / `accepted: true` | `618 / 1,417` 중복분석 방지, `14 / 2,046 (0.68%)` 저널-커밋 링크 손실 계측 및 `work_journal`/`trace_reuse_index`/`memsync` 인계 필드 매핑 |
| **d08** | `20261213-122643-d08-security-path-audit-dddf7b` | `RUNNING` / `UNKNOWN` / `accepted: false` | 기존 큐에서 실행 중(중복 재출격 안 함) |
| **웹연구-2** | `20261213-131712-public-web-research-d0fa50` | `PENDING` / `UNKNOWN` / `accepted: false` | 대기 중(호스트 네이티브 `search_web`으로 선행 보완 완료) |

---

## 3. Codex Desktop 인계 아키텍처 및 연결점 정비

```text
AGENTS.md / .ai-context/PACK.md (<=12KB 상시 패킷)
   ├─▶ build_codex_context_pack.py: PRIOR_CYCLE_HINTS 1차 dev_knowledge_catalog 우선 조회 (lines==0일 때만 Git 폴백)
   ├─▶ .ai-context/INDEX.md ─▶ docs/kb/GITHUB_MEMORY_HUB.ko.md (3계층 진입점)
   │                             └─▶ docs/kb/CODEX_DESKTOP_MEMORY_HANDOFF.ko.md (Codex 전용 런북)
   ├─▶ dot_tool_pick.py
   │     ├─ `codex-memory-handoff` ("Codex 기억 인계" 등) ─▶ conditional-recall + orchestra_paste --continuation
   │     └─ `historical-knowledge-recall` ("조건부 기억 검색" 등) ─▶ conditional-recall (~8.2ms fast / 선택적 Git 폴백)
   ├─▶ dev_knowledge_catalog.py
   │     ├─ 1차 `catalog-fast` (~8.2ms): score>=35 & current/doc-only & not NEEDS_VERIFICATION
   │     ├─ 2차 `catalog+git-fallback`: explicit-commit-history / freshness-drift-or-verify / catalog-miss
   │     ├─ `_exact_disk_rel_path`: Windows/Linux 대소문자 불일치 자동 검출
   │     └─ 후행 무관 노이즈 컷오프: min(45, max(25, int(top_score * 0.35)))
   └─▶ orchestra_paste.py (--continuation / --agent gptpro)
         └─ 외부 기억장 + conditional-recall + Synergy Feed + "자동반영 안 됨" 경계 자동 삽입
```

---

## 4. OpenAI 생태계 및 7개 환경 연계 매트릭스

| 환경 | GitHub 저장소 접근 | 자동 메모리 동기화 여부 | 권장 진입점 및 인계 방식 | 확인된 제약 / 미지원 사항 |
|---|---|---|---|---|
| **Codex Desktop** | 로컬 워크트리 직접 R/W (`AGENTS.md` 계층 자동 로드 · `.ai-context/` 온디맨드 참조) | 로컬 파일·카탈로그 즉시 참조 (`PACK.md` 해시 검증) | `build_codex_context_pack.py` → `dot_tool_pick.py` → `dev_knowledge_catalog.py conditional-recall` | `git_experience_recall` 단독 호출 시 `2.46~3.80s` 지연 → 조건부 검색으로 해결 |
| **Codex Web** | GitHub 앱 연동 원격 클론(커밋된 파일만 가시, `AGENTS.md` 계층 로드) | 원격 `push` 후 **새 클라우드 태스크 시작 시** 체크아웃 반영 (열려 있는 기존 태스크 자동 갱신 아님) | `.ai-context/INDEX.md` + `docs/kb/GITHUB_MEMORY_HUB.ko.md` + `CODEX_DESKTOP_MEMORY_HANDOFF.ko.md` | `.gitignore`로 인해 `var/`·로컬 캐시·오케스트라 아웃박스 미포함; 파일 대소문자 엄격 구분 필수(`RAG_SPARSE_STATUS.md` 교정 완료) |
| **ChatGPT GPT Pro 웹** | `Settings > Connected Apps` GitHub 커넥터 연결 시 **질문 시점 온디맨드 읽기 전용** 검색 가능 | **자동 반영 안 됨** (Web Memory/Project Knowledge는 Git push로 자동 갱신되지 않음) | [`docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`](../../kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md)(`<=9.5KB`) 및 `orchestra_paste.py --agent gptpro` 브리프 수동 첨부 | 라이브 ChatGPT UI 계정의 실제 커넥터 응답은 본 로컬 세션에서 `NOT_RUN` |
| **DOT (UnlimitedAbandon)** | 사용자가 GitHub URL·파일 첨부 또는 ChatGPT 프로젝트로 전달 | **자동 반영 안 됨** (내부 메모리·프로젝트 파일 수동 갱신 필요) | [`docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`](../../kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md) + Synergy Feed 1페이지 요약 전달 | 원격 push만으로 DOT 기억이 자동 최신화된다고 가정 금지 |
| **GitHub** | 중앙 정본 저장소(`UnlimitedAbandonWare/AbandonWareAi`, `codex/owned-runtime-browser-restart`) | 푸시 시 원격 브랜치·공유 컨텍스트 갱신 | `agent_git_vibe_commit.py` → `git_shared_context.py` → `git_conditional_push.py` | 시크릿 스캔 및 clean projection 통과 필수; 타 에이전트 staged/lease 보존 |
| **Antigravity Desktop** | 로컬 워크트리·네이티브 플릿 지휘·`orchestra_paste.py` | `data/agent-handoff/`·카탈로그 즉시 공유 | `orchestra_signal.py new --continuation` + `orchestra_paste.py --agent codex --continuation` | 공식 클라이언트 창 외부 자동 입력 금지; Carbon `<30%` 시 Codex 인계 |
| **SOL 6.2 & Devin** | `agy_codex_sol.py`(로컬 읽기/쓰기 샌드박스) 및 `devin_sub` 큐 | 동일 워크트리/체크아웃 기준 참조 | SOL 6.2 = 설계·교차검토·독립검증, Devin = `swe-2-1-max Free` 병렬 근거 수집·회귀 검사 | 공급자 한도/대기열(`PENDING=39`, `hostActive=4`) 준수, 중복 출격 금지 |

---

## 5. 정량 벤치마크 및 홀드아웃 검증 결과

- 측정 도구 및 근거 JSON: [`scripts/bench_github_memory_synergy.py`](../../../scripts/bench_github_memory_synergy.py) (`after_bench.json`, `after_bench_wave2.json`, `comparison_vs_initial.json`, `comparison_vs_wave1.json`, `pack_timing_before.json`, `pack_timing_after.json`), [`scripts/build_codex_context_pack.py`](../../../scripts/build_codex_context_pack.py). (참고: `2,462.758ms`는 `comparison_vs_wave1.json` / `after_bench_wave2.json` 측정값입니다.)

### 5.1 Context Pack 빌드 타이밍 (`pack_timing_before.json` vs `pack_timing_after.json`)

| 구분 | Uncached Build | `--check` | Check Exit | 크기 (`bytes` / `lines`) | 비고 |
|---|---:|---:|---:|---:|---|
| **수정 전** | `3,568.28ms` | `506.99ms` | `0` | `11,935B` / `139`줄 | `pack_timing_before.json` |
| **최종 수정 후 (`if not lines:`)** | **`3,676.28ms`** | `583.36ms` | `0` | **`11,882B` / `136`줄** | `pack_timing_after.json` (카탈로그 1건 적중 시 Git 폴백 완전 차단) |

### 5.2 12개 회귀 질의(`Q01..Q12`) Wave-0 → Wave-1 → Wave-2 비교

| 도구 | 지표 | Wave-0 (Initial) | Wave-1 (이전 보고) | Wave-2 (이번 개선) | 해석 및 트레이드오프 |
|---|---|---:|---:|---:|---|
| **`dev_knowledge_catalog`** | Top-1 / Recall@3 | `66.67%` / `66.67%` | `100.0%` / `100.0%` | **`100.0%` / `100.0%`** | 47개 카탈로그·최신성 검증 포함도 `100%` 유지 |
| | Warm Avg Latency | `3.427ms` | `7.246ms` | **`8.741ms`** (`cold 36.903ms`) | SHA-256 신선도 검사 포함 10ms 미만 유지 |
| | Irrelevant Hit Rate | `16.67%` | `17.65%` | `17.65%` | Handoff 필드 완전성 **`100.0%`** |
| **`dev_knowledge_catalog_conditional`** *(신규)* | Top-1 / Recall@3 | `—` | `—` | **`100.0%` / `100.0%`** | Handoff 완전성 **`100.0%`**, Stale **`0`**, maxPayload **`1663B`** |
| | Fast-Path Warm Avg (`Q02..Q12` 중 10건) | `—` | `—` | **`8.231ms`** (`p95 13.957ms`) | 평상시 Git 미호출로 ~8ms 응답 |
| | Total Warm Avg (`Q07` Git 에스컬 포함) | `—` | `—` | **`188.434ms`** (`cold 12.788ms`) | `Q07`의 명시적 `"git log"` 키워드로 1건만 `git_experience_recall` 호출 (전체 대비 ~14배, fast-path ~325배 단축) |
| **`git_experience_recall`** *(타 에이전트 소유 · 무수정)* | Top-1 / Recall@3 | `25.0%` / `25.0%` | `100.0%` / `100.0%` | `100.0%` / `100.0%` | Stale `2 -> 0`, Irrelevant `81.48% -> 20.83%` |
| | Warm Avg Latency | `2,772.696ms` | `3,804.444ms` | `2,675.561ms` (2차 `2,462.758ms`) | Windows git subprocess 비용 때문에 2차 폴백으로만 제한 사용 |
| **`orch_know`** | Top-1 / Recall@3 | `25.0%` / `25.0%` | `91.67%` / `100.0%` | `91.67%` / `100.0%` | Warm `454.239ms -> 29.712ms` |
| **`dot_memory_boost`** | Top-1 / Irrelevant Rate | `8.33%` / `96.88%` | `91.67%` / `50.0%` | `91.67%` / `47.06%` | Handoff 완전성 `0% -> 83.33%`, Warm `143.878ms` |

### 5.3 미공개 Codex 홀드아웃(`H01..H08`, 8개 질의) — 과적합 방지 검증

- **`top1Accuracy`: `1.0` (`8/8`)**, **`recallAt3`: `1.0` (`8/8`)**, **`escalationAccuracy`: `1.0` (`8/8`)**, **`maxPayloadBytes`: `1681B`** (사전 설계된 고정 평가 세트 기준)
- **Fast-Path (`H01..H06`, 6건)**: 평균 **`8.370ms`** (`H01` Codex 인계 `17.827ms`, `H02` Lease 경계 `4.169ms`, `H03` 루프백 OAuth `5.356ms`, `H04` 3계층 Hub `9.943ms`, `H05` 18180 만료 규칙 `5.342ms`, `H06` LangChain4j `7.583ms`) — 전부 `catalog-fast`, `gitFallbackTriggered=false`.
- **Intentional Git Escalation (`H07..H08`, 2건)**: 평균 **`4,225.426ms`** (`H07` `4,374.71ms`, `H08` `4,076.141ms`) — 명시적 `"과거 커밋 이력 git log sha"` 표현에 정확히 반응하여 `catalog+git-fallback` 작동.

---

## 6. 세션 마찰 계측 및 도구·지침 조화 개선

- `codex_efficiency_audit.py` / `codex_session_friction.py` (24개 Codex 세션 실측):
  - 총 `781`개 명령(실패 `144`건), 문서 재독 **`113`회 호출 / `78`회 재독 이벤트 / `118,863B` 낭비**, `compactions=3`, 시작 지연 평균 `0.86s` / 최대 `4.05s`.
  - **`build_codex_context_pack.py` 카탈로그 우선 힌트 + `conditional-recall` 2단계 검색**으로 반복 `git log` / 전체 문서 재독 원인을 직접 완화했으나, **세션 간 실제 재독 감소량의 장기 재계측은 향후 후속 세션 축적 후 측정 필요(`NOT_RUN`)**.
- `agy_desktop_session_patterns.py` (24개 Antigravity 트랜스크립트 실측):
  - 도구 실행 성공률 `99.15%`, 후반 반복률 상승비 `repeatDriftRatio=7.3529` (`earlyRepeatRate=0.0034 -> lateRepeatRate=0.025`).
- `dot_tool_pick.py` 조화 개선:
  - 기존 `"handoff"`(개발 인계 vs Devin 보고), `"기억"`(`dot-memory-recall` 단일 키워드) 충돌을 교정하여 `--verify` `allOk: true` 및 신규 인계·조건부 검색 라우팅 단위 테스트 통과.

---

## 7. DOT 기술 면접·포트폴리오 연계 및 가역 전환·중단 복구

- **DOT 면접·포트폴리오 팩** ([`docs/kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`](../../kb/DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md)):
  1. Chat 실행·출처 계보·트레이스 (`ChatWorkflow.java`, `RagEvidenceAttributionService.java`, `AnswerExecutionTrace.java`)
  2. 하이브리드 RRF vs BM25 보류 정량 방어 (`HybridRetriever.java`, `WeightedReciprocalRankFuser.java`, `docs/RAG_SPARSE_STATUS.md`, `0.8161 vs 0.6964`)
  3. Pinecone 단일 인덱스 `cosine` vs `sparse` 가드 (`PineconeVectorStoreAdapter.java`)
  4. 멀티 서피스 기기 어댑터 아키텍처 (`DeviceSurfaceAdapter.java`, `G2FastAgent.java` 8초컷, MRBD `600x600` 0 URL)
  5. 멀티 에이전트 리스·SOL 6.2·Devin 오케스트레이션 (`awx_codex_review_adapter.py`, `fleet_context_policy.py`)
  6. 루프백 OAuth 수락 검증 vs 운영 경계 (`ChatGptOAuthRegistration.java`, `test_model_policy_isolated_oauth.py`)
- **가역 전환 및 중단 복구**:
  - 로컬 Orchestra 연속 신호 `a75e08ad8a5a` 및 인계 패킷(`autoSent: false`)을 생성·검증했으며, Carbon `<30%`/Hydrogen 규칙과 `work_journal.py` + `git_shared_context.py`를 통해 어느 환경이든 최소 컨텍스트로 재개 가능하도록 연결했습니다.

---

## 8. 최종 인수 조건별 상태 판정 (`DONE` / `PARTIAL` / `PENDING` / `NOT_RUN` / `UNSUPPORTED`)

| 항목 | 판정 | 근거 |
|---|---|---|
| Codex Desktop 진입점 정비(`INDEX`/`MEMORY`/`LESSONS`/허브/인계팩/`dot_tool_pick`/`build_codex_context_pack`/`orchestra_paste`) | **`DONE`** | 20개 소유 파일 내 구현 및 단위·통합 검증 통과 |
| 2단계 조건부 기억 검색(`conditional-recall`), 바이트 예산 준수(`<=1800B`), Windows/Linux 대소문자 가드 | **`DONE`** | Fast-path `8.231ms` (`H01..H06` `8.370ms`), Top-1 `100%`, escalation 정확도 `100%`, `test_dev_knowledge_catalog.py` + `test_bench_github_memory_synergy.py` 통과 |
| DOT 면접·포트폴리오 팩 & Synergy Feed 재생성 (`<=9.5KB`) | **`DONE`** | `DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md`, `DOT_AND_GPTPRO_SYNERGY_FEED.ko.md` (`9,500B`, 54항목) 및 카탈로그 `validate` (`47`항목, `secretHits: 0`) 통과 |
| 기존 10개 Devin 코호트 무중복 회수 & SOL 6.2 5기 활용 | **`PARTIAL`** (`8 DONE / 1 RUNNING / 1 PENDING`) | 중복 출격 0건; `cfdbea` 및 `d01`~`d07` 완료 회수, `d08` 실행 중·`d0fa50` 대기 보존 |
| 로컬 정적 위생·단위 검증(`doc_tier_check.py`, `wiki_lint.py`, `dot_tool_pick --verify`, 52 pytest + `test_orchestra_paste.py`) | **`DONE`** | `doc_tier_check ERROR=0 WARN=0`, `wiki_lint PASS`, `dot_tool_pick --verify allOk=true`, 52 pytest 통과 |
| 최종 `common_verifier.py` 집행 및 조건부 GitHub 로컬 커밋·원격 반영 | **`PENDING_POST_REPORT`** *(Step C/D 실행)* | 본 보고서 파일(`REPORT.ko.md`)이 커밋·해시 고정 대상(`sourceFiles`)이므로, 최종 `common_verifier.py`, `agent_git_vibe_commit.py`, `git_conditional_push.py` 실행 결과·커밋 SHA·원격 refs는 최종 실행 응답과 Git 이력에서 확정 확인 |
| 장기 후속 세션에서의 실제 재독률/작업시간 감소 재측정 | **`NOT_RUN`** | 24세션 baseline(`118,863B` 재독) 측정 완료, 패치 후 장기 재측정은 후속 세션 누적 필요 |
| ChatGPT GPT Pro 웹·DOT(UnlimitedAbandon) 라이브 커넥터 실응답 테스트 & Git push 자동 메모리 동기화 | **`NOT_RUN` / `UNSUPPORTED`** | GitHub push만으로 GPT Pro Web Memory/DOT 내부 기억이 자동 갱신되지 않음(공식 커넥터 온디맨드 조회 또는 Synergy Feed/문서 수동 첨부 필요; 라이브 ChatGPT 계정 UI 접속은 범위 외 미실행) |

---

## 9. 검증 영수증 요약

- `doc_tier_check.py`: `ERROR=0 WARN=0`, `wiki_lint.py`: `PASS (pages=2, issues=0)`, `dot_tool_pick.py --verify`: `allOk: true`
- `scripts/dev_knowledge_catalog.py validate --json`: `ok: true`, `entryCount: 47`, `errors: []`, `secretHits: 0`
- `scripts/test_orchestra_paste.py`: `0 failures` (100+ assertions incl. `continuation external memory pointer` & `gptpro synergy feed pointer`)
- `pytest`: `test_build_codex_context_pack.py` (28) + `test_dot_tool_pick_experience.py` (10) + `test_dev_knowledge_catalog.py` (13) + `test_bench_github_memory_synergy.py` (1) = `52`건 통과
- 최종 `common_verifier.py` / `SOL-5` 2차 감사 / 조건부 GitHub 푸시 SHA는 본 보고서 고정 이후 최종 실행 응답 및 `git log` / `git ls-remote`로 확인합니다.
