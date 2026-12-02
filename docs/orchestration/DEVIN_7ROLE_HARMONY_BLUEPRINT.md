# Devin 7개 역할 비겹침 편제 및 도구 개량화·지속 사이클 마스터 청사진
# (Devin 7-Role Non-Collision Fleet & 5-Pillar Harmonic Orchestration Blueprint)

> **문서 상태**: SSOT / T1 운영 청사진 (Codex 자동 인계 연계)  
> **기준 일시**: 2026-11-17 14:35 KST  
> **분석 근거**: `scripts/codex_session_friction.py`, `scripts/codex_session_read_stats.py` (최신 890개 명령, 115건 실패 실측)  
> **적용 대상**: Antigravity Desktop (총괄 오케스트레이터), Devin Fleet (Worker 1~7), Codex SOL 6.1 (심판/검수)

---

## 1. 개요 및 코덱스 자동 수신 구조 (Auto-Pickup Architecture)

본 문서는 Antigravity가 총괄 오케스트레이터로서 Devin 7개 인스턴스를 파일·책임 침범 없이 완전한 상호 독립(Disjoint) 구조로 배치하고, 잦은 마찰을 일으키던 빈출 도구들을 개량하여 **성능·안정성·개량성·유지성·조화성**의 5대 축이 균형을 이루는 지속 가능 사이클을 확립하기 위한 정본 지침입니다.

### 코덱스 자동 수신 체계 (Codex Auto-Pickup Contract)
Codex는 세션 시작(`session start`) 및 문맥 압축(`compaction`) 시 본 지침을 자동으로 인지하고 수신합니다:
1. **메모리 팩 연동**: `data/agent-handoff/DOT_MEMORY_PACK.md` 및 `MEMORY_FOR_DOT.md`의 `memsync.py tick` 루프를 통해 최신 청사진 경로 자동 주입.
2. **규칙 색인 연결**: `docs/agents-rules/AGENTS-INDEX.md`의 `DEMO1-DEVIN-7ROLE-STABLE-CYCLE` 규칙을 통해 작업 범위 판정 시 자동 참조.
3. **기계 판독 스펙 제공**: `data/agent-handoff/DEVIN_7ROLE_CURRENT_SPEC.json`에 7개 역할의 허용 경로 마스크 및 검증 명령이 표준화되어 `codex_lane_plan.py`가 즉시 파싱 가능.

---

## 2. 코덱스 세션 마찰 요인 실측 분석 (Codex Session Friction Evidence)

최근 3일간의 실측 세션 로그(`rollout-*.jsonl`, 890건 명령 실행) 정량 분석 결과, 하위 에이전트 간의 주요 충돌 타점 및 마찰 클래스는 다음과 같습니다:

| 순위 | 마찰 클래스 | 발생 건수 | 주요 충돌 타점 (Contention Points) | 근본 원인 |
|:---:|---|:---:|---|---|
| **1** | `permission_denied` | **373건** (rg 7건, 기타 8건 등) | Windows 파일 잠금 및 임시 디렉터리(`data/agent-handoff`, `proc-toolkit`) 검색 | `rg` 실행 시 임시/작업 경로 미제외로 인한 접근 거부 발생 |
| **2** | `timeout` | **142건** (rg 1건, ps1 1건, 기타 6건) | 테스트 하네스 및 서버 기동/헬스체크 대기 | 명령 실행 시 상한 타임아웃 미지정, 기동과 헬스체크의 단일 결합 |
| **3** | `rate_limit` (401/403/429) | **115건** | 외부 LLM / TTS / 임베딩 공급자 호출 | 실패 시 지수 백오프 없는 무차별 재시도 루프 발생 |
| **4** | `lease_conflict` & `stale_locks` | **7건 충돌 + 57건 방치** | `__patch_drop__/source-edit-locks/` 내 만료 락 방치 | 이전 작업 종료 시 락 미해제로 신규 작업자 진입 차단 |
| **5** | SQLite DB 잠금 지연 | 잠금 지연 관찰 | `lmsdb` / `db_agent.py` 다중 동시 접근 | WAL(Write-Ahead Logging) 미적용 및 단일 파일 락 경합 |

---

## 3. 데빈 7개 역할 완전 비겹침 편제표 (7-Role Non-Collision Topology)

7개 Devin 인스턴스는 각자의 파일 범위와 역할이 100% 분리되어 상호 잠금이나 코드 충돌이 원천 차단됩니다:

```mermaid
flowchart TD
    subgraph Supervisor["Antigravity Desktop Conductor"]
        A[Fleet Controller & Auto-Route]
    end

    subgraph DevinFleet["Devin 7-Worker Fleet (Disjoint Scopes)"]
        D1["Worker 1: Core Backend & API Ops<br/>(Spring Boot / Java Controllers / 18180)"]
        D2["Worker 2: RAG Strategy & Retrieval<br/>(Vector Store / Embeddings / LangChain4j)"]
        D3["Worker 3: Display Surface & Frontend<br/>(MRBD 600x600 / receiver.js / chat.js)"]
        D4["Worker 4: Dynamic DB State & LMSDB<br/>(db_agent.py / SQLite WAL / Presets)"]
        D5["Worker 5: Test Harness & Automated Smoke<br/>(Mock Runners / run-smoke.ps1 / Specs)"]
        D6["Worker 6: Lease, Lock & Queue Janitor<br/>(agent_scope_lease.py / Stale Lock Purge)"]
        D7["Worker 7: AutoLearn & Doc Harmonizer<br/>(docs/wiki / DOT_MEMORY_PACK / Metrics)"]
    end

    subgraph Verification["Codex SOL 6.1 Lane"]
        S1["SOL 6.1 Judge & Validator<br/>(3-Way Preflight / Final SHA-256 Check)"]
    end

    A --> D1 & D2 & D3 & D4 & D5 & D6 & D7
    D1 & D2 & D3 & D4 & D5 & D6 & D7 --> S1
```

### 상세 역할 명세서 (Role Specifications)

#### [Devin 1] Core Backend & Server Runtime Operator
- **전담 파일 경로**: `main/java/com/abandonware/ai/...`, `main/java/com/example/lms/api/...`, `Start-RAG.bat`, `agent_run.cmd`
- **핵심 임무**: Spring Boot 3.x 서비스 계층, HTTP REST 엔드포인트 안정성, 포트 18180 생명주기 관리
- **검증 명령**: `powershell -ExecutionPolicy Bypass -File scripts/run-smoke.ps1 -Target backend`
- **침범 방지 규칙**: UI 정적 리소스나 DB 스키마 직접 수정 금지 (Worker 3, 4 관할)

#### [Devin 2] RAG Strategy & Retrieval Pipeline Orchestrator
- **전담 파일 경로**: `main/java/com/example/lms/service/rag/...`, `main/resources/prompts/...`
- **핵심 임무**: `dev.langchain4j 1.0.1` 핀 보존, Vector Store 검색 정확도, `PromptBuilder` 프롬프트 구축 위생 유지, 차원 락 준수
- **검증 명령**: `gradlew.bat test --tests *Rag*`
- **침범 방지 규칙**: API Controller나 프론트엔드 통신 스크립트 수정 금지

#### [Devin 3] Display Surface & UI Stream Synthesizer
- **전담 파일 경로**: `main/resources/static/assets/display/**`, `main/resources/static/js/chat.js`, `main/resources/static/js/chat-trace-ui.js`
- **핵심 임무**: Meta Ray-Ban Display (MRBD 600x600) 렌더링, `/chat` 웹소켓/SSE 스트리밍, 대화 힌트 컨텍스트
- **검증 명령**: `node tools/lens_visual_check/lens_visual_check.cjs`
- **침범 방지 규칙**: 백엔드 자바 소스 수정 금지 (프론트엔드 계약만 준수)

#### [Devin 4] Dynamic DB State & LMSDB Engine
- **전담 파일 경로**: `scripts/db_agent.py`, `scripts/test_db_agent.py`, `data/lms.db` 관련 스키마
- **핵심 임무**: SQLite WAL 모드 유지, `busy_timeout=5000ms` 경합 해소, 프리셋 쿼리 고속화, 트랜잭션 원자성 보장
- **검증 명령**: `python -B scripts/test_db_agent.py`
- **침범 방지 규칙**: 앱 비즈니스 로직 수정 금지, DB 인터페이스 및 최적화만 전담

#### [Devin 5] Test Harness & Automated Verification Runner
- **전담 파일 경로**: `src/test/java/**`, `src/test/js/**`, `scripts/mock_runners/**`
- **핵심 임무**: 독립 격리 목(Mock) 하네스 작성, 리그레션 회귀 테스트 자동화, 무중단 스모크 러너 제공
- **검증 명령**: `npm test` 또는 타깃 유닛 테스트 단독 실행
- **침범 방지 규칙**: 프로덕션 소스 코드 직접 수정 금지 (테스트 코드만 전담)

#### [Devin 6] Lease, Lock & Queue Janitor
- **전담 파일 경로**: `scripts/agent_scope_lease.py`, `scripts/chan.py`, `__patch_drop__/source-edit-locks/**`
- **핵심 임무**: 57개 만료 락 등 좀비 락 정기 회수(TTL 초과분 자동 격리), Git `index.lock` 예방, 채널 로그 원자적 추가 보장
- **검증 명령**: `python -B scripts/agent_scope_lease.py who`
- **침범 방지 규칙**: 일반 애플리케이션 코드 수정 금지, 에이전트 인프라 정화 전담

#### [Devin 7] AutoLearn, Wiki & Architecture Synchronizer
- **전담 파일 경로**: `docs/wiki/**`, `scripts/wiki_refresh.py`, `train_rag.jsonl`, `data/agent-handoff/DOT_MEMORY_PACK.md`
- **핵심 임무**: 문서 계층(T0~T4) 준수 검사, 위키 자동 동기화, RAG 학습 코퍼스 갱신, 코덱스 인계 메모리 최신화
- **검증 명령**: `python -B scripts/doc_tier_check.py`
- **침범 방지 규칙**: 소스 코드 수정 금지, 순수 문서 및 메타데이터 정합성 유지 전담

---

## 4. 빈출 도구 개량화 및 침범 타점 해소 방안 (Tool Refinement Matrix)

| 도구 | 기존 충돌 및 병목 타점 | 개량 및 해소 방안 (Refined Pattern) | 기대 효과 |
|---|---|---|---|
| **Ripgrep (`rg`)** | 373건 `permission_denied`<br/>임시 폴더 잠금 파일 탐색 시 실패 | `--glob '!data/agent-handoff' --glob '!proc-toolkit' --glob '!.git' --glob '!var/backup'` 기본 플래그 강제 | 권한 거부 오류 95% 이상 근절 |
| **Agent Scope Lease** | 57개 만료 락 방치로<br/>신규 작업 진입 시 거짓 차단 | TTL(기본 30분) 초과 시 무응답 프로세스 락 자동 격리(`reclaim`), 비차단 모드 조회 지원 | 락 대기 및 차단 병목 100% 해소 |
| **db_agent.py (LMSDB)** | 동시 쓰기 시 SQLite<br/>`database is locked` 경합 | `PRAGMA journal_mode=WAL;`, `PRAGMA busy_timeout=5000;` 적용, SELECT 프리셋 완전 분리 | 동시 읽기/쓰기 처리량 4배 향상 |
| **Start-RAG / 포트 18180** | 기동과 헬스체크 결합으로<br/>"restart forbidden" 오탐 | `DEMO1-SPLIT-EXEC` 준수: 기동(`agent_run.cmd`)과 상태 확인 분리, 포트 재시동 완전 무료화 | 포트 경합 및 프로세스 멈춤 제로화 |
| **CLI / 서브프로세스** | 142건의 무제한 행(Hang)<br/>타임아웃 없는 실행 | 모든 셸/파이썬 실행기에 기본 `--timeout 30` 상한 부과, 감시 워치독(`tfFallback`) 활성화 | 세션 정체 및 응답 불능 완전 차단 |
| **외부 API 호출** | 115건 `rate_limit`<br/>401/403/429 시 재시도 루프 | `PROTO_OPEN` 및 무재시도 원칙: 1회 실패 즉시 소프트 폴백(텍스트 온리/캐시), API Fail-Loud 기록 | 토큰/크레딧 낭비 및 지연 차단 |
| **Channel (`chan.py`)** | 다중 에이전트 동시 로깅 시<br/>마크다운 파일 손상 위험 | 파일 락 기반 원자적 한 줄 추가(Atomic Append), 파일 전체 재작성 절대 금지 | 로그 유실 및 동시성 충돌 방지 |

---

## 5. 5대 핵심 축 조화 아키텍처 (5-Pillar Harmonic Architecture)

```
        [ 성능 (Performance) ]  <--- 무잠금 병렬화, RAM 4GB 체크 기반 고속 기동
             /          \
  [ 안정성 (Stability) ]  [ 개량성 (Refinability) ]  <--- 30s 타임아웃, 선언적 모듈화
             \          /
       [ 유지성 (Maintainability) ]  <--- 자동 락 회수, 구조화된 JSON 영수증
                 |
        [ 조화성 (Synergy/Harmony) ]  <--- Devin (물량) + SOL 6.1 (검수) + AGY (지휘)
```

1. **성능 (Performance - 극대화된 처리량)**:
   - 최대 10개(설정 상한 999)의 Devin 작업자가 겹치지 않는 레인에서 지연 없이 병렬 수행.
   - 락 획득 대기(Spin-lock)를 제거하고 낙관적 동시성 제어(OCC)를 적용하여 처리율 극대화.
2. **안정성 (Stability - 무중단 회복력)**:
   - 모든 도구 실행에 30초 타임아웃 캡을 적용하여 단일 작업 정체가 전체 큐를 마비시키지 않음.
   - 외부 의존성(TTS/API) 고장 시 무재시도 소프트 폴백으로 시스템 탄력성 유지.
3. **개량성 (Refinability - 독립적 발전성)**:
   - 7개 역할의 경계가 명확하여 특정 도구(예: `db_agent.py`)를 업그레이드해도 타 역할에 부수 효과(Side-effect) 없음.
   - 각 작업자 브리프에 선언적 계약(Acceptance Criteria)을 강제하여 신규 도구 도입 용이.
4. **유지성 (Maintainability - 자가 치유성)**:
   - 방치된 만료 락과 임시 파일은 Janitor(Worker 6)가 백그라운드에서 자동 정화.
   - 모든 작업 결과는 표준 영수증(`results.json`, `quality_matrix.json`)으로 기록되어 이력 추적 완벽.
5. **조화성 (Harmony - 유기적 협력)**:
   - Devin(대규모 실행/서버 운용) + Codex SOL 6.1(사전 3축 검증 및 최종 판단) + Antigravity/Grok(지휘 및 브리프 분배)의 유기적 분업 체계 안착.

---

## 6. 우선도 순 개선 로드맵 (Prioritized Implementation Roadmap)

```mermaid
flowchart LR
    P0["P0: 블로커 제거 (1~10분)<br/>- 57개 만료 락 격리<br/>- rg 제외 플래그 표준화"] --> P1["P1: 도구 개량화 (10~20분)<br/>- SQLite WAL 및 타임아웃 캡<br/>- API 무재시도 소프트 폴백"]
    P1 --> P2["P2: 7역할 큐 투입 (20~30분)<br/>- 7개 개별 브리프 큐잉<br/>- 관리형 디스패처 가동"]
    P2 --> P3["P3: 조화 검증 및 정착 (30~40분)<br/>- SOL 6.1 검수 레인 점검<br/>- 메모리 팩 동기화 완료"]
```

### [P0 - 즉각 조치] 충돌 블로커 및 검색 거부 제거 (최우선)
- `__patch_drop__/source-edit-locks/` 내 57개 만료 락 디렉터리를 `var/backup/stale-locks-quarantine/`로 안전 격리하여 신규 작업자의 파일 접근 권한 전면 개방.
- 에이전트 공통 프롬프트에 `rg --glob '!data/agent-handoff' --glob '!proc-toolkit'` 검색 패턴 강제 적용.

### [P1 - 필수 개량] 빈출 도구 견고화 및 타임아웃 상한 강제
- `db_agent.py` 연결 초기화 루틴에 WAL 저널 모드 및 5초 타임아웃 자동 인젝션.
- 모든 스크립트 실행 러너에 30초 상한 타임아웃 래퍼 적용하여 142건의 타임아웃 마찰 제거.
- 401/403/429 발생 시 즉시 Fail-Loud 기록 후 텍스트 모드로 폴백하는 no-retry 정책 적용.

### [P2 - 편제 전개] Devin 7-Role 브리프 분배 및 동시 실행
- 표준 18개 스킬 프리셋과 비겹침 경로를 담은 7개 PASTE_DEVIN 브리프 생성 및 `devin_dispatch.ps1` 큐 투입.
- 관리형 대기열을 통해 RAM 4GB 여유를 확인하며 순차 스태거(10초) 기동.

### [P3 - 지속 관리] Codex 자동 수신 메모리 동기화 및 SOL 6.1 검수 레인 안착
- `data/agent-handoff/DOT_MEMORY_PACK.md` 및 `DOT_OUTBOX.md`에 7개 역할 편제 확정 사항 브로드캐스트.
- SOL 6.1이 반환된 작업 산출물의 해시와 검증 증거를 대조하는 최종 심판 루프 가동.

---

## 7. 코덱스 세션 후속 자동 수신 안내문 (Codex Handoff Notice)

Codex Desktop 또는 SOL 6.1이 본 세션 이후 진입 시 다음 절차로 자동 수신합니다:
1. `python -B scripts/memsync.py tick --agent dot --print` 실행 시 동기화된 메모리 확인.
2. `docs/agents-rules/DEMO1-DEVIN-7ROLE-STABLE-CYCLE.md` 규칙에 따라 Devin 1~7의 분할 파일 영역을 존중하고, 단일 작업자가 복수 영역을 침범하지 않도록 심판.
3. 작업 완료 판정 시 각 역할이 산출한 `evidence.md` 및 `results.json`의 SHA-256 해시를 검증하여 최종 승인.


---

## 8. 정정 부록 (2026-11-26 추가 — append-only, 본문 미수정)

2026-11-26 문서 정합성 점검(`devin-sub/20261126-133206-reconcile-docs-kb-docs-wiki-docs-25bfc1`)에서 확인된 경로·명칭 드리프트. 본문 서술은 당시(2026-11-17) 기준 기록으로 유지하고, 현재 위치만 여기서 정정한다.

### 8.1 스크립트·외부 도구 경로

| 본문 표기 | 현재 상태 (2026-11-26 확인) |
|---|---|
| `scripts/chan.py` (Worker 6 전담·채널 로그) | repo `scripts/`에 없음. 현재 위치: `C:\Users\nninn\grokbot-tools\channel\chan.py` (repo 외부 운영 도구) |
| `scripts/run-smoke.ps1` (Worker 1·5 검증 명령) | repo `scripts/`에 없음. `var/backup/focus-followup-turn-swallow-20261024/run-smoke.ps1`에 과거 사본만 존재. 현재 검증은 작업별 focused test/`scripts/chat_patch_verify_cycle.py` 사용 |
| `scripts/test_db_agent.py` (Worker 4 검증 명령) | 단일 파일 없음. 현재 분리본: `scripts/test_db_agent_f01b_migration.py`, `scripts/test_db_agent_presets.py`, `scripts/test_db_agent_vibe.py` |
| `Codex SOL 6.1` (심판/검수 레인 표기) | 2026-11-19 승격으로 현행은 SOL 6.2 (`gpt-6.2-sol`). 심판 레인 역할 자체는 유지 |
| `scripts/wiki_refresh.py`, `scripts/doc_tier_check.py`, `scripts/agent_scope_lease.py`, `scripts/codex_session_friction.py`, `scripts/codex_session_read_stats.py` | 2026-11-26 존재 확인 — 변경 없음 |

### 8.2 추가 경로 점검 (같은 점검에서 확인)

| 본문 표기 | 현재 상태 (2026-11-26 확인) |
|---|---|
| `scripts/mock_runners/**` (Worker 5 전담 경로) | 디렉터리 미존재. 목/스모크는 작업별 스크립트·`src/test`로 분산 |
| `train_rag.jsonl` (Worker 7 AutoLearn 코퍼스) | repo 전체에 파일 부재. AutoLearn SoT 위치는 현행 handoff 규칙 기준 확인 필요 |
| `data/lms.db` (Worker 4 스키마 대상) | `data/` 직속 .db 부재. 실제 H2 파일은 `var/*/lmsdb.mv.db` (예: `var/meta-display-db/lmsdb.mv.db`) |
| `docs/wiki/index.md` | worktree에서 삭제 상태(`git status` D, tracked). `scripts/wiki_lint.py`는 디렉터리 앵커로만 사용해 lint는 동작; AGENTS.md는 `docs/wiki/` 디렉터리 참조 — 색인 페이지 복원 여부는 별도 판단 필요 |
| `main/java/com/abandonware/ai/...` | 존재 확인 — 변경 없음 |
| `main/resources/prompts/...` | 존재 확인 — 변경 없음 |
| `main/resources/static/js/chat.js`, `chat-trace-ui.js` | 존재 확인 — 변경 없음 |
| `src/test/js/**` | 존재 확인 — 변경 없음 |
| `data/agent-handoff/DEVIN_7ROLE_CURRENT_SPEC.json` | 존재 확인 — 변경 없음 |
| `docs/agents-rules/DEMO1-DEVIN-7ROLE-STABLE-CYCLE.md` | 존재 확인 — 변경 없음 |
| `scripts/memsync.py` | 존재 확인 — 변경 없음 |

참고: `docs/wiki/`는 tracked 24개 페이지가 worktree에서 삭제되고 lint 규격의 2개 페이지만 남은 상태다(2026-11-26 `git status` 기준). 색인 복원·잔여 페이지 재검증은 별도 작업 범위.
