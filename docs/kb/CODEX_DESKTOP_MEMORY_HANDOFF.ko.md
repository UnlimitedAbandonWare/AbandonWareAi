# Codex Desktop 중심 개발 기억 인계 및 OpenAI 생태계 연계 운영 가이드

- **기준 저장소 / 작업 브랜치**: `UnlimitedAbandonWare/AbandonWareAi` / `codex/owned-runtime-browser-restart`
- **인계 기준 커밋**: 원격 `70b442fbfe17cccb2b28ca11580f378b68453dbb` (로컬 `d6559ff831e56ddabc2e23a70cb4dcec560efb50`) · 공유 컨텍스트 Ref `refs/heads/ai-context/codex/owned-runtime-browser-restart`
- **전작 검증 근거**: [2026-12-13 1차 보고서](../ops/github-memory-synergy-20261213/REPORT.ko.md) · `common_verifier` (`VERIFIED_PENDING_APPROVAL`, 140 tests, 0 failures) · SOL-5 4/4 PASS

> **핵심 원칙**: GitHub(`UnlimitedAbandonWare/AbandonWareAi`)는 특정 AI에 종속되지 않는 **공통 외부 보조 기억장(External Auxiliary Memory Bank)**이다. Codex Desktop을 현재 주력 인계 허브로 쓰되 영구 고정하지 않으며, 사용량·성능·도구 가용성에 따라 Antigravity Desktop과 양방향으로 역할을 전환할 수 있다.

---

## 1. Codex Desktop 3단계 저토큰 시작 및 조건부 기억 검색

Codex 세션 마찰 측정(`codex_efficiency_audit.py`)에서 24세션 기준 문서 재독 `78회`(`118,863B`), 기동 대기 최대 `4.05s`, 리스 충돌 실패가 관측되었다. 새 Codex 세션은 아래 3단계 순서를 따른다.

1. **1단계: 압축 팩 & 핵심 허브 1회 로드 (`CONTEXT_PACK.md`)**
   - `AGENTS.md`·`PROJECT_STATUS[:60]`·스킬 프런트매터·카탈로그 힌트를 `<=12KB`로 모은 `CONTEXT_PACK.md`를 세션 시작 시 1회 읽고, 신선도 확인은 `python -B scripts/build_codex_context_pack.py --check`로 수행한다.
   - 전체 구조와 아키텍처 불변식은 [GITHUB_MEMORY_HUB.ko.md](GITHUB_MEMORY_HUB.ko.md)에서 30초 내 확인한다.
2. **2단계: 도구 라우팅 & 편집 리스 충돌 선차단**
   - 작업 시작 전 `python -B scripts/dot_tool_pick.py "<작업 요청>" --text`로 정답 도구를 고른다 (`codex 기억 인계`, `조건부 기억 검색` 전용 트리거 연결 완료).
   - 파일 편집 전 `python -B scripts/lease_conflict_autoflow.py scan --root . --targets <대상 파일>`로 타 세션 live lease(예: `uaw-f4-recall`)를 먼저 확인하고, 겹치지 않는 자유 경로만 수정한다.
3. **3단계: 2단계 조건부 기억 검색 (`conditional-recall`, 평상시 ~7ms)**
   ```powershell
   # 1차: 카탈로그·CDR(48항목 + CDR-01..09) 고속 조회 (Git subprocess 0회)
   python -B scripts/dev_knowledge_catalog.py conditional-recall --ask "<질문>" [--target <상대경로>] --json

   # 2차: 커밋 이력/해시 질문("커밋 이력", "git log", 7~40자 SHA) 또는 카탈로그 미적중·드리프트 시 자동 에스컬레이션
   # (강제 실행 시 --force-git 추가, 직접 호출 시 scripts/git_experience_recall.py --ask "<질문>" --json)
   ```
   - **상충 관계 관리**: `dev_knowledge_catalog`는 7~15ms 내 `Top-1 1.0`을 제공하고, `orch/know.py`는 `_MAP_INDEX_CACHE`로 Warm 평균 `36.191ms`에 동작한다. 반면 `git_experience_recall`은 Git 서브프로세스 특성상 `1.7~3.8s` 지연이 있으므로 **커밋 diff·이력 추적이 실제로 필요한 경우에만 조건부로 호출**한다.

---

## 2. OpenAI 생태계 & Antigravity Desktop 연계 · 분리 경계

> **주의**: GitHub에 커밋·푸시해도 **ChatGPT GPT Pro Web Memory**, **DOT 개인 문맥**, **Codex Desktop 로컬 `~/.codex/memories/`**에는 자동 반영되지 않는다.

| 환경 | 접근·검색 가능 범위 | 자동 동기화 여부 | 지원되는 실제 연계 경로 및 수동 인계 방식 |
| --- | --- | --- | --- |
| **Codex Desktop** | 로컬 체크아웃 + `.codex/memories/` + `AGENTS.md` + `devin_sub` MCP | 로컬 커밋/풀 시 저장소 파일 즉시 반영 (`~/.codex/memories/`와는 분리) | `CONTEXT_PACK.md` + `dev_knowledge_catalog.py conditional-recall` + `orchestra_paste.py --continuation` |
| **Codex Web (`chatgpt.com/codex`)** | GitHub 클라우드 격리 클론 (`AGENTS.md` + 추적 파일) | 원격 `push` 후 새 클라우드 태스크에서 반영 | `.ai-context/INDEX.md` + `GITHUB_MEMORY_HUB.ko.md` + 추적 `docs/kb/*` (`.gitignore` 대상 `var/`, `data/` 미존재 및 Linux 대소문자 엄격 적용) |
| **ChatGPT GPT Pro Web** | **Projects 지식 파일**(업로드) + **GitHub 커넥터**(승인 저장소 온디맨드 읽기 전용) + **Deep Research** | **자동 반영 안 됨** (커넥터도 영구 로컬 인덱스가 아닌 온디맨드 조회) | [DOT_AND_GPTPRO_SYNERGY_FEED.ko.md](DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) (<=9.5KB) + [GITHUB_MEMORY_HUB.ko.md](GITHUB_MEMORY_HUB.ko.md)를 Project 지식 파일로 유지하거나 커넥터/딥리서치에 브랜치·SHA 명시 질의 |
| **DOT (UnlimitedAbandon)** | 저장소 직접 열람 또는 정제 문서 첨부 시 참조 | **자동 반영 안 됨** (실제 웹 왕복 라운드트립은 `LIVE_CHATGPT_DOT_NOT_RUN`) | [DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md](DOT_INTERVIEW_AND_PORTFOLIO_PACK.ko.md) + `DOT_AND_GPTPRO_SYNERGY_FEED.ko.md` §8 (출처 커밋·반례·현재 소스 우선 원칙 포함) |
| **Antigravity Desktop ↔ Codex Desktop** | 동일 로컬 워크스페이스 + 공유 작업대장(`work_journal`) + Orchestra 수동 인계 | 수동 인계 신호 기반 (외부 도구의 Antigravity 헤드리스 기동·입력 금지) | `orchestra_signal.py new --continuation` → `orchestra_paste.py --continuation` → `orchestra_resume.py check --expect-sha256` |
| **SOL 6.2 & Devin (`swe-2-1-max`)** | 읽기 전용/격리 실행 워크스페이스 + `devin_sub` 관리 큐 | 체크아웃/실행 시점 스냅샷 기준 | `dev_knowledge_catalog.py conditional-recall` + `orch/know.py` + `trace_reuse_index.py lookup` |

### Antigravity Desktop ↔ Codex Desktop 가역적 역할 전환 (`DEMO1-SWE21-SOL-ORCHESTRATION.md`)
- 두 환경 모두 영구 고정 지휘자가 아니다. Carbon 가용량 `< 30%`(5시간/주간 잔여 중 낮은 쪽) 또는 Hydrogen 선택 시 Codex Desktop으로 지휘권을 이관할 수 있고, Carbon 가용량 `>= 30%` 회복·비Hydrogen 활성·미완료 패치 단위 0건·수신자 ACK 확인 후 다시 Antigravity Desktop으로 복귀할 수 있다.
- 전환 시 실행 중인 `work_journal` 태스크 ID, `devin_sub` 원시 `run_id` 코호트, 대상 파일 SHA-256을 그대로 유지하며 `agent_git_vibe_commit.py` 트레일러(`Task-Id`, `Decision`, `Report-Ref`)로 연결한다.

---

## 3. 기존 SOL 6.2 & Devin 코호트 인계 대장 (중복 출격 금지)

`devin_sub_status(pool=True)` 기준 호스트 대기열이 혼잡하므로(`PENDING=39`, `hostActive=4`, `devinHeadroom=0`, 스냅샷 2026-12-13 13:20 KST → 13:45 KST 기준 `cfdbea` + `d01`~`d07` 8건 `DONE/PASS`, `d08` `RUNNING`, `d0fa50` `PENDING`), Codex Desktop 인계 시 아래 **기존 등록 `run_id`를 우선 회수·재사용**하고 동일 주제를 중복 등록하지 않는다.

1. **`20261213-122549-d01-bm25-pinecone-anchors-c8b714`** — `DONE / PASS` (`docs/RAG_SPARSE_STATUS.md`, `WeightedReciprocalRankFuser.java`, `PineconeVectorStoreAdapter.java` 라이브 SHA·라인 앵커 검증 완료).
2. **`20261213-122344-public-web-research-cfdbea`** — `DONE / PASS` (`accepted: true`, OpenAI `Custom instructions with AGENTS.md` 원문 검증).
3. **`20261213-122557-d02-chat-relational-chain-85146d`** — 초기 `RUNNING` → 13:45 KST 확인 `DONE / PASS` (`accepted: true`).
4. **`20261213-122606-d03-anti-regression-lessons-717fa0`** — 초기 `DISPATCHING` → 13:45 KST 확인 `DONE / PASS` (`accepted: true`).
5. **`d04`~`d08` + `20261213-131712-public-web-research-d0fa50`** — 초기 `PENDING` → 13:45 KST 확인 `d04`~`d07` `DONE / PASS`(`accepted: true`), `d08` `RUNNING`, `d0fa50` `PENDING` (호스트 네이티브 웹검색으로 보완 완료, 중복 재출격 금지).

- 상태 회수 명령: `python -B scripts/fleet_fallback_metrics.py baseline --exact-status --run-id <각 ID>` 또는 MCP `devin_sub_status` / `devin_sub_results_batch`.

---

## 4. 작업 중단 대비 & 지속 축적 폐루프

1. **작업 중단 시 재개 4명령**:
   - `python -X utf8 -B scripts/work_journal.py resume --task <taskId>` (완료 검증·미완료 항목·보존 대상 확인)
   - `python -B scripts/codex_git_inspect.py head-rev` 및 `git --no-optional-locks ls-remote origin refs/heads/codex/owned-runtime-browser-restart`
   - `python -B scripts/agent_scope_lease.py who --no-cache` (타 세션 live lease 보존 확인)
   - `python -B scripts/dev_knowledge_catalog.py conditional-recall --ask "<재개 주제>" --json`
2. **신규 개발 성과의 외부 기억장 환원**:
   - `python -B scripts/dev_knowledge_catalog.py record --entry-json <파일> --upsert`
   - `python -B scripts/dev_knowledge_catalog.py export-synergy --surface all --output docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md --max-bytes 9500`
   - `python -B scripts/agent_git_vibe_commit.py --preserve-foreign-staged ...` → `python -B scripts/git_conditional_push.py --allow-clean-projection`
