# Antigravity Desktop 스킬·기억·Git 기록 개선 최종 인계 보고서 (`agy-skill-mem-git-20261206`)

실호출(유료 외부 API) 0 · 비밀 열람/출력 0 · 원격 push/reset/add -A 0 · 종료 시 보유 리스 0 · 외래 리스·스테이징 침범 0

- **총괄 지휘**: Antigravity Desktop (`executionOwner="agy"`, 캠페인 `agy-skill-mem-git-20261206`, 관리형 매니페스트 `data/agent-handoff/devin-fleet/agy-b676e497f565bdc7a02824cb.fleet-progress.json`)
- **원격 비교 기준**: `https://github.com/UnlimitedAbandonWare/AbandonWareAi` · 브랜치 `codex/owned-runtime-browser-restart` · SHA `d9e2de28b65c295adbdcf9e44b4074a104c33cfb` (`2026-12-06 KST`)
- **로컬 실행 기준**: `C:\AbandonWare\demo-1\demo-1\src` · 브랜치 `codex/owned-runtime-browser-restart` · SHA `5480d61e96ed379128110bacc288002d1b5d8017` (`rev-list 316 / 449`, 핵심 대상 4개 스크립트 `task_context.py`·`agent_git_vibe_commit.py`·`grokbot_memory_primer.py`·`grok_to_agy_memory_bridge.py`는 `d9e2de28..HEAD` 바이트 동일)
- **독립 검증 영수증**:
  - `scripts/common_verifier.py`: **`VERIFIED_PENDING_APPROVAL`** (`verified=true`, `testCount=114`, `skipped=0`, `failures=0`, `digestMatches=true`, `specDigest=sha256:81d30001e4805d19dee2f6b1bac2866731c1d5a63950491a841fb73266d08058`)
  - `SOL-E`(`sol-5`, `gpt-6.2-sol` high, `role=sol-verifier`, 스레드 `01a24ade-3d8e-7ca0-9bf1-56215e398e99`, 구현 작성 `0`건): 1~5라운드 반례 재검증 끝에 **`Overall Verdict: PASS` (`LOOP_CHECKS: 32/32`, `validatorOk=true`)**

---

## 1. 로컬 기준 vs 원격 비교 기준 및 실제 적용 범위

| 항목 | 확인 결과 | 처리 |
|---|---|---|
| 프로젝트 루트 / 브랜치 | `C:\AbandonWare\demo-1\demo-1\src` / `codex/owned-runtime-browser-restart` | 로컬 활성 checkout 정본 사용 |
| 원격 참고 SHA(`d9e2de28`) 대조 | 핵심 대상 4파일(`task_context.py`, `agent_git_vibe_commit.py`, `grokbot_memory_primer.py`, `grok_to_agy_memory_bridge.py`)은 `d9e2de28`과 바이트 동일. `git_experience_recall.py`, `agy_fleet_hook.py`, `agy_continuous_engine.py`는 로컬 선행 커밋 반영 상태 | 원격으로 로컬 선행 변경 덮어쓰기 금지 준수 |
| 외래 작업자 보호 | `.agents/hooks.json`(미커밋 외래 변경 SHA-256 `696fea5d6520a854b27c96b321d065bced6026aa3ff43c617e0bf060e94806c1`) 및 `scripts/agy_fleet_hook.py`(외래 라이브 리스 `agy-carbon-a999c0d0`) 확인 | 두 파일 모두 수정 `0`바이트 보존(`DEFERRED_PEER_LEASE`) |
| 역사 파일명·인용 보존 | `docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md` 등 과거 파일명·원문 `6.1` 표기 유지 | 작업 변수에만 `SOL 6.2 ×5`, `Devin ×20` 적용 |

---

## 2. 병목 선택과 긍정·한계·반례 2회차 + `SOL-E` 5라운드 교차 판정

상세 판정표: [CROSSCHECK_VERDICT.md](CROSSCHECK_VERDICT.md)

1. **병목 1 — 상시 규칙(`always_on`) 에피소드·취소 토픽 주입**:
   - 로컬 실측 결과 `.agents/rules/grokbot-session-memory.md`가 `3,077 B / 39줄`(`o200k_base` `914`토큰)로 취소된 `Jev Gateway ZDR`, 종료된 `Clean MAX-PUSH`, 과거 6개 세션 요약을 매 턴 주입하여 Antigravity Desktop의 `20,000`토큰 합산 규칙 예산에서 루트 `AGENTS.md`가 포인터로 밀려나는 압박을 유발함.
   - 반례(`SOL-C`): `trigger: always_on` 프런트매터 삭제 시 `test_skill_frontmatter_lint.py:76` 실패 → 프런트매터·회상 경고·원자적 쓰기·조회 명령은 보존하고 에피소드 본문만 온디맨드 색인으로 분리(`3,077 B → 1,176 B`, `-61.8%`).
2. **병목 2 — 최근순 선절단 기억 선택**:
   - 기존 `recent_briefs()`·`recent_sessions()`가 최신 3건만 잘라 무관한 `NO_NEW_ACTION` 로그가 오래된 유효 근거를 가림(`SOL-C` 반례 d).
   - 전체 후보 풀에 `task_id → 경로 일치 → 검색어 일치 → 최신순` 점수를 먼저 매긴 뒤 `limit`을 적용하고, 선택 인자 미지정 시 기존 최신순을 100% 유지하며, 무일치 시 빈 목록 및 `scopeMatches=0`을 명시하도록 개선.
3. **병목 3 — 작은 `max_chars`에서 후미 절단 및 음수 슬라이스 버그**:
   - 로컬·`SOL-B`·`SOL-C` 실측 결과 `max_chars=450/650`에서 `out[:max_chars-16]` 문자열 절단으로 `T3` 핵심 가드(`secrets`, `no push/pull/commit/add -A`, `other-leases`)가 통째로 잘렸으며, `max_chars < 16`(예: `0`·`8`자)에서는 음수 슬라이스로 `1,057~1,197`자를 반환하는 버그가 재현됨.
   - 다단계 구조적 축약(`T2` 선택 축소 → 필수 권한·리스·오너·무일치 표식·원문 위치 보존 카드 → 초소형 한도 명시적 생략 안내)으로 교체해 모든 `max_chars >= 0`에서 한도 준수와 필수 의미 보존을 달성.
4. **병목 4 — 커밋·Task-Id·경험 저널 → 프라이머 단절 및 다중 출처 지문 귀속**:
   - 콜드 `git log` 서브프로세스 호출 대신 로컬 `work_journal`의 `AUTO:committed=<sha>`·`AUTO:experience`를 무서브프로세스(`0`회)로 병합 조회하고, `mtime` 상위 `max_scan` 스캔으로 4,454개 전수 스캔 부담을 차단.
   - `SOL-E` 1~4라운드 반례를 통해 ① 단순 `os.path.exists()`로 `current`를 주장하던 결함 제거(`unverified_fingerprint` 분리), ② 다중 커밋 저널의 개별 지문 귀속, ③ 후행 `AUTO:experience`의 최신 커밋 포인터 역전 차단, ④ `journal.json`과 `checkpoint.json` 간 `commit` 메타데이터 혼합 차단을 모두 완결(`32/32 PASS`).
5. **병목 5 — 공통 Self-Ask 단일 소유 + Desktop 얇은 연결 스킬 + 체크아웃 지문 범위**:
   - `task_context.py`의 `CHECKOUT_PATH_RE`에 `.agents/skills/<slug>/SKILL.md` 및 `.agents/rules/<slug>.md`를 추가해 새 지문 도구 없이 같은 `HEAD` 바이트 변경 감지를 재사용.
   - 공통 Self-Ask는 `demo1-vibe-selfask-judge-auto` 한 곳에 유지(삭제된 옛 스킬 참조 복구)하고, Desktop 전용 차이만 `.agents/skills/adapt-antigravity-development/SKILL.md`로 분리.

---

## 3. 파일별 최소 변경, 보존 구현 및 산출물 지문 (`postimageSha256`)

| 파일 경로 | 변경 요약 및 보존 계약 | 바이트 | `postimageSha256` |
|---|---|---:|---|
| `scripts/grok_to_agy_memory_bridge.py` | `build_rule_content()` 에피소드·취소 토픽 분리(`trigger: always_on`·경고·원자적 쓰기 보존), `run_sync()` `totalElapsedSeconds` 기록 | `28,918` | `af3bfd09a085cba58f3a548d4610890a9a19e23d79b7ca5390dcddb61ef69fa0` |
| `.agents/rules/grokbot-session-memory.md` | `sync --incremental` 실실행으로 재생성(`3,077 B → 1,176 B`, `39줄 → 20줄`) | `1,176` | `af4a39b704ec6c4611582016223d0fcb382502736054162ad384ea8bcbd90905` |
| `scripts/grokbot_memory_primer.py` | 목표·경로·작업ID 우선 선택, `recent_commit_experiences()` 무서브프로세스 연결 및 문서별 지문 격리(`current`/`drifted`/`unverified_fingerprint`), 음수 슬라이스 수정 및 필수 권한·`scopeMatches=0` 보존 압축, `--task-id`/`--scope`/`--path`/`--query`/`--skip-git` 추가 | `36,961` | `8df585d97c93920228da242e4b75506dc98ede75149fd2b0f7ff7f5013d87ab0` |
| `scripts/task_context.py` | `CHECKOUT_PATH_RE`에 `.agents/skills/*/SKILL.md`·`.agents/rules/*.md` 허용 추가(비밀·비추적·심볼릭 링크 차단 그대로 유지) | `48,992` | `0288a029b2188e64a53c76ffe3bef79e47e696da8c793797842b7c5033775fb3` |
| `.agents/skills/adapt-antigravity-development/SKILL.md` | Antigravity Desktop 발견 우선순위·20k 규칙 예산·지문 현재성·범위 프라이머·상수/변수·6단계 Git/런타임 분리 얇은 연결 스킬 신설 | `4,962` | `9a7ee1c6b21743079dbf457261b533de3d7c26968d62343d9d905604b8ef4206` |
| `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md` | Self-Ask 단일 소유 루프 본문 보존, 삭제된 구 스킬 깨진 링크 4곳을 현행 실존 정본 경로로 교체 | `4,992` | `41e337cf25720f6e4683d7bd52c0d9fbc1531cf9819b7eba425917b8ef5b82be` |
| `docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md` | 삭제된 `positive-negative-neutral-judge` 링크를 실존 `demo1-vibe-selfask-judge-auto` 및 `DEMO1-TRIAD-DELIBERATION.md`로 복구 | `8,798` | `491c71d46f3ed046e8bb07e8396f3c8889eb7163c67ca3b01307e7b02958a208` |
| `scripts/test_agy_skill_memory_git_cycle.py` | §10 필수 반례 및 `SOL-E` 1~4라운드 반례 회귀 테스트 스위트 신설 | `19,041` | `f3a919603382f0fb9da55ae8f2e78b71a97bcd67174a92941eaad10de67e161a` |

### 깨진 참조 교체 내역 (예전 이름 → 새 이름과 이유)
- `$positive-negative-neutral-judge` / `../../.agents/skills/positive-negative-neutral-judge/SKILL.md` → `demo1-vibe-selfask-judge-auto/SKILL.md` 및 `DEMO1-TRIAD-DELIBERATION.md` (과거 스킬 정리에서 디렉터리가 삭제되어 상대 링크가 깨진 상태를 실존 단일 소유 스킬·규칙 정본으로 복구)
- `$demo1-triad-deliberation` → `docs/agents-rules/DEMO1-TRIAD-DELIBERATION.md` (삭제된 스킬 별칭을 실존 심의 규칙 문서로 연결)
- `$demo1-stepwise-ask-report` → `docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md` (현행 범위·마감 판정 정본으로 연결)
- `$demo1-agent-api-spend-guard` / `$demo1-codex-auto-decide` → `docs/API_ROUTING_SPEC.md` / `scripts/codex_question_classifier.py` (실존 정본 문서·스크립트로 연결)

---

## 4. 전·후 정량 비교 및 실제 검증 결과

| 측정 항목 | 기존(Baseline) | 개선 후보(Candidate) | 비고 |
|---|---|---|---|
| `.agents/rules/grokbot-session-memory.md` 크기 | `3,077 B` / `39줄` | **`1,176 B` / `20줄`** (`-61.8%`) | `d13` JTokkit 실측: 에피소드·2토픽 제거만으로도 `914 → 503` 토큰 절감 |
| 취소/종료 토픽 상시 주입 (`Jev`, `Clean MAX-PUSH`) | `True` (매 턴 주입) | **`False` (`0`건)** | 원본 색인(`GROKBOT_MEMORY_INDEX.md`, `sessions_index.json`)은 보존 |
| `build_primer(max_chars=0 / 8)` 길이 준수 | `1,197자` / `1,057자` (음수 슬라이스 초과) | **`0자` / `1자`** (`100%` 준수) | `max_chars < 16` 버그 해결 |
| `build_primer(max_chars=450 / 650)` 권한·가드 보존 | `False` (`T3` 전체/부분 절단) | **`True`** (`secrets`, `no push/pull/commit/add -A`, `other-leases`, `scopeMatches=0`, 조회 경로 보존) | Markdown·text 양쪽 검증 |
| 최신 무관 3건 뒤 오래된 범위 일치 근거 선택 | `0건` (최신순 선절단 누락) | **`1순위` 회수** | 전체 풀 점수 산정 후 `[:limit]` 적용 |
| `work_journal` 다중 커밋·교차 출처 지문 현재성 | 미지원 (`0`건 노출) | **`current` / `drifted` / `unverified_fingerprint`** 정확 분리 (서브프로세스 `0`회) | `SOL-E` 5라운드 적대적 픽스처 통과 |

### 실행한 검증 명령과 결과
1. `python -B scripts/grok_to_agy_memory_bridge.py sync --incremental` → `exit 0` (`164` 세션 재사용·동기화, 파싱 오류 `0`, 3개 산출물 원자적 갱신)
2. `python -B scripts/test_agy_skill_memory_git_cycle.py` → `exit 0` (`Ran 6 tests in 0.170s — OK`, 다중 서브테스트 포함)
3. `python -B -m unittest scripts.test_skill_frontmatter_lint scripts.test_grok_memory_recall scripts.test_grokbot_memory_kit.PrimerTests scripts.test_grokbot_memory_kit.IncrementalSyncTests scripts.test_grokbot_memory_kit.MemoryTopicsTests scripts.test_grokbot_memory_kit.RecallTests` → `exit 0` (`Ran 29 tests — OK`)
4. `python -B scripts/doc_tier_check.py` → `exit 0` (`ERROR=0 WARN=0`)
5. `python -B -m pytest -q -p no:cacheprovider --basetemp C:\Temp\agy_pt scripts/test_task_context.py scripts/test_task_context_handoff.py scripts/test_agent_git_vibe_commit_experience.py scripts/test_git_experience_recall.py scripts/test_agy_skill_memory_git_cycle.py` → `exit 0` (`127 passed, 1 skipped, 16 subtests passed`)
6. `python -B scripts/common_verifier.py verify --spec var/agy-skill-mem-git-20261206/eval/common_verifier_spec.json --root .` → `exit 0` (**`verdict=VERIFIED_PENDING_APPROVAL`, `verified=true`, `testCount=114`, `failures=0`, `digestMatches=true`**)
7. `python -B scripts/agent_git_vibe_commit.py --repo . --dry-run --preserve-foreign-staged --task-id agy-skill-mem-git-20261206 ...` → `exit 0` (`outcome="plan"`, `deferred=null`, `secretTotal=0`, `candidatePathCount=8`)
8. **기존 무관 회귀 분리 기록**: `test_grokbot_memory_kit.py` 내 은퇴 스킬 `.agents/skills/demo1-grokbot-role/SKILL.md`를 참조하는 `CatalogTests`/`LauncherBatTests` 6건과 압축된 `AGENTS.md` 문구를 찾는 `test_skill_harmony_contract.py` 1건은 패치 전 로컬 `HEAD 5480d61e`부터 존재하던 선행 드리프트임을 분리 확인(기존 assert 약화·삭제 0건).

---

## 5. 스킬·규칙 등록 및 발견·선택·적용 확인 상태

| 단계 | `.agents/skills/adapt-antigravity-development/SKILL.md` | `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md` | `.agents/rules/grokbot-session-memory.md` |
|---|---|---|---|
| 작성·저장 | 완료 (`4,962 B`) | 완료 (`4,992 B`) | `run_sync()` 생성·저장 완료 (`1,176 B`) |
| 린트·상대링크 검사 | `skill_frontmatter_lint` `0`건, 링크 전수 실존 | `skill_frontmatter_lint` `0`건, 깨진 링크 `4 → 0`건 | `trigger: always_on` 프런트매터 테스트 통과 |
| 발견·우선순위 확인 | 워크스페이스 `.agents/skills/` 최우선 경로 배치(동명 전역 스킬 충돌 `0`건) | 워크스페이스 `.agents/skills/`가 전역 `~/.gemini/antigravity/skills/` 사본보다 우선 선택됨을 현재 세션 `<skills>` 목록으로 확인 | `.agents/rules/` 누적 로드 확인 |
| 과제 적용·수락 | 이번 사이클 절차에 직접 적용 및 `SOL-E` 독립 수락 완료 | `SELFASK_JUDGE AUTO` 저널 기록 및 단일 소유 검증 완료 | 재동기화(`sync --incremental`) 멱등성 확인 |
| 새 대화 자동 로드 / UI 표시 | **미실행(`NOT_RUN`)** — 현재 열린 대화의 초기 `<skills>` 스냅샷은 세션 시작 시 생성되므로 신규 스킬의 UI Customizations 자동 노출은 다음 새 대화에서 관측 대상(불필요한 강제 재시작 생략) | 현 세션 활성 확인 완료 | 다음 턴/새 세션 규칙 예산 반영 대상 |

---

## 6. 에이전트 모델·수량·실제 투입·대기·미실행 내역

### SOL 6.2 (`gpt-6.2-sol`, `effort="high"`, `observedModelSource="rollout_turn_context"`) — 요청 5 / 실제 실행 5 / 완료 5
- `SOL-A` (`sol-1`, `01a24acc-afb5-7741-b94b-fdfdf04a56b9`): 잠정 목표·긍정 조합 탐사 (`PASS`, [sol-01-report.md](sol/sol-01-report.md))
- `SOL-B` (`sol-2`, `01a24acc-afa6-7c72-9980-0cc6eaa0b7f4`): 한계 측정·규칙 예산·지연·훅 분기 실측 (`PASS`, [sol-02-report.md](sol/sol-02-report.md))
- `SOL-C` (`sol-3`, `01a24acc-b4ba-79b3-b1b2-3620a95f611b`): 6대 반례 실증 (`PASS`, [sol-03-report.md](sol/sol-03-report.md))
- `SOL-D` (`sol-4`, `01a24acc-b023-7fd0-9dd4-d7b9dfbdb630`): 최소 통합 명세 및 회귀 설계 (`PASS`, [sol-04-report.md](sol/sol-04-report.md))
- `SOL-E` (`sol-5`, `01a24ade-3d8e-7ca0-9bf1-56215e398e99`, `role=sol-verifier`, 패치 작성 `0`건): 1~5라운드 독립 반례 검증 최종 수락 (`PASS`, `LOOP_CHECKS: 32/32`, [sol-05-report.md](sol/sol-05-report.md), 이력 `sol-05-r1..r4-report.md`)

### Devin (`swe-2-1-max` Free, `agy-b676e497f565bdc7a02824cb.fleet-progress.json`) — 요청 20 / 실제 착수·회수 3(`d01`, `d02` 실행 중 + `d13` 완료 검증) / 대기 17 / `4xx` 차단 0 / 실패 0
- 공용 디스패처 라이브 가용량(`canonical_ramp` `effectiveModelCap=2` 및 호스트 `cpu_wait` 가드)에 맞춰 중복 출격 없이 관리형 감독기(`PID 48980`)에 단일 등록됨.
- 완료 회수(`VERIFIED`): `d13-always-on-rule-slimming` ([d13-always-on-rule-slimming.md](workers/d13-always-on-rule-slimming.md), JTokkit 토큰 실측 포함).
- 실행 중(`IN_FLIGHT_EXECUTING`): `d01-local-vs-remote-structure`, `d02-active-paths-and-call-graph`.
- 대기(`READY_QUEUED`): 나머지 17개 역할(핵심 소스 패치·반례 검증·독립 수락은 Antigravity 총괄 + `SOL-A~E` + `common_verifier.py`로 선행 완결되어 목표 달성에 블로커 없음).

---

## 7. Git·원격·실서비스 반영 구분 및 다음 한 단계

- **로컬 수정 및 지문 검증**: 8개 소유 파일 디스크 반영 및 `common_verifier.py`·`SOL-E` SHA-256 일치 완료.
- **로컬 선택 커밋(`agent_git_vibe_commit.py`)**: `--dry-run --preserve-foreign-staged` 계획 검증 완료(`deferred=null`, `secretTotal=0`, 외래 스테이징 보존). 세션 전역 가드(`No git commit/push/add -A`)를 존중해 실제 커밋 실행은 아래 단일 승인 명령으로 즉시 실행 가능하게 준비함:
  ```powershell
  python -B scripts/agent_git_vibe_commit.py --repo . --preserve-foreign-staged --task-id agy-skill-mem-git-20261206 --agent agy --message-file var/agy-skill-mem-git-20261206/eval/commit_message.txt --pattern "per-commit postimage sha256 binding and compact preservation of T3 guards + scopeMatches=0" --failed-approach "cross-source commit metadata bleed and raw markdown tail slice" --follow-up "apply ULTRA_TEXT_HINT regex after peer lease agy-carbon-a999c0d0 releases scripts/agy_fleet_hook.py" --acceptance "common_verifier 114 tests + SOL-5 32/32 PASS" --path scripts/grok_to_agy_memory_bridge.py --path scripts/grokbot_memory_primer.py --path scripts/task_context.py --path .agents/rules/grokbot-session-memory.md --path .agents/skills/adapt-antigravity-development/SKILL.md --path .agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md --path docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md --path scripts/test_agy_skill_memory_git_cycle.py
  ```
- **원격 반영(`git push`) 및 라이브 런타임 재기동**: **`NOT_RUN`** (명시 미승인 범위; 제품 `18180` Java 소스는 변경 `0`건이며, Desktop 장기 실행 MCP 프로세스는 기존 프로세스 메모리를 유지함을 분리 확인).
- **남은 반례 및 다음 한 단계**: 외래 라이브 세션 `agy-carbon-a999c0d0`이 `scripts/agy_fleet_hook.py` 리스를 반납한 뒤 `agent_scope_lease.py check --path scripts/agy_fleet_hook.py`가 `allowed=true`가 되면 `SOL-D` 명세의 한국어 단일 총괄 선언 정규식 1줄(`ULTRA_TEXT_HINT`)을 반영하고 단위 테스트로 마감합니다.
