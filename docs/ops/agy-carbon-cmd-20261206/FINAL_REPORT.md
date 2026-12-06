# Antigravity Desktop Carbon 주력 지휘 정정 및 조건부 배정·장기 세션 개선 최종 보고서

- **작성 시각**: 2026-12-07 03:19 KST (`2026-12-06` 지시서 실행 완료 보고)
- **지휘 세션 ID**: `c739dd8d-abb0-4f59-b1f4-103438649673` (주력 지휘 모델: **Gemini 4 Carbon (High)**, 트랜스크립트 관측값 `gemini-4-carbon-high`)
- **관리형 실행·캠페인 ID**: `004d3e3e04917948a1c4aaee4b936394bc876ead795d0c0bd315f000c0bbebb7` (`agy-004d3e3e04917948a1c4aaee`, `executionOwner="agy"`)
- **스코프 리스 / 세션 의도 ID**: `agy-carbon-a999c0d0` / `agy-carbon-cmd-20261206`
- **상단 요약**: `실호출(외부 유료 API) 0, 비밀 열람 0, 제품 소스(main/java·resources·frontend) diff 0, Gradle 0, Git 커밋/스테이징 0`
- **최종 수락 판정**: 공통 검증기 `VERIFIED_PENDING_APPROVAL` (`testCount=88`, `failures=0`, `digestMatches=true`) + 독립 비저자 검증기 **`SOL-5` `VERDICT: ACCEPT`** (`AC-1`~`AC-6` 6/6 전 항목 `PASS`)

---

## 1. 로컬 기준선 vs 고정 원격 커밋·도구 버전·스킬 진단·파일 지문

### 1.1 저장소·브랜치·커밋 및 설치 도구 기준선

| 구분 | 확인 값 | 비고 |
| --- | --- | --- |
| 프로젝트 루트 | `C:\AbandonWare\demo-1\demo-1\src` | `DEMO1-PROJECT-ROOT` 정본 일치 |
| 현재 브랜치 | `codex/owned-runtime-browser-restart` | Git 스테이징 `0`개 유지 (`git diff --cached` 빈 상태) |
| 고정 원격 비교 커밋 | `d9e2de28b65c295adbdcf9e44b4074a104c33cfb` (`2026-12-06 17:05:32 +0900`) | 비교 기준선으로 보존 (`UnlimitedAbandonWare/AbandonWareAi`) |
| 세션 착수 시 로컬 `HEAD` | `e60a74dc75105639a7ccb8b944e60f8dbc8a4dac` | `git rev-list --left-right --count d9e2de28...e60a74dc` = `316` / `448` |
| 검증 고정 현재 로컬 `HEAD` | `877b779f93aa5cf890aa97a87127e5dc834c1c67` | 공통 검증기 `baseRevision` 및 `SOL-5` 수락 기준 커밋 |
| 타 세션 활성 스코프 리스 | `dot-relay-wave3-20261206-460f2e9d` | [scope-claim JSON](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/codex-autonomy/dot-relay-wave3-20261206-460f2e9d/scope-claim-dot-relay-wave3-20261206-460f2e9d.json) (`f3b73f65...`), 대상 6개 파일과 겹침 `0`·무수정 보존 |
| 설치된 CLI 버전 | `codex-cli 0.172.0` / `devin 3000.14.30833 (a165b2eb0a68)` | 독립형 `agy` CLI는 로컬 `PATH` 미설치(`rc=1`); 공식 Antigravity Desktop 직접 실행 |
| 스킬 진단 (`skill_doctor`) | 전체 `132`개 중 `122 PASS` / `10 FAIL` | 워크스페이스 `.agents/skills` **`58/58 PASS`**, 글로벌 CLI **`2/2 PASS`**, 글로벌 `~/.gemini/antigravity/skills` `62/72 PASS` (`7`건 frontmatter `name` 대문자·공백 불일치, `3`건 구 `grokbot-*` 폴더 내 `SKILL.md` 부재; 외부 글로벌 디렉터리 미수정 보존) |
| 공개 웹 조사 등록 | `20261206-184451-public-web-research-971c9e` | 공식 원문 `.md` 6건(`models.md`, `plans.md`, `compact.md`, `skills.md`, `subagents.md`, `desktop/models.md`) 본문·해시 대조 완료 |

### 1.2 수정 대상 12개 파일의 원격 기준 · Preimage · Postimage SHA-256 지문

원본 지문 매니페스트는 [preimage_manifest.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/preimage_manifest.json) 및 [postimage_manifest.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/postimage_manifest.json)에 고정되어 있습니다.

| 파일 | 원격 고정 커밋 (`d9e2de28`) SHA-256 | 로컬 착수 Preimage SHA-256 | 최종 검증 Postimage SHA-256 | 증감 (`+`/`-`) |
| --- | --- | --- | --- | --- |
| [GEMINI.md](file:///C:/AbandonWare/demo-1/demo-1/src/GEMINI.md) | `097020ba381ccf9b...` | `e1dc7344c5d6b79c...` | `9b88d7adb4f610fcc87f9dcfbc0f1b44c645bf58f098210f1f5458264ed9e59f` | `+3 / -3` |
| [AGENTS.md](file:///C:/AbandonWare/demo-1/demo-1/src/AGENTS.md) | `e1af40fe1efb33c9...` | `d514349da209e290...` | `5c3e7b64ca7f227fc96d74e701fe70da585cbc503cf29c072f567290e845402b` | `+1 / -1` |
| [DEMO1-SWE21-SOL-ORCHESTRATION.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md) | `6db6f79a782ee648...` | `6db6f79a782ee648...` | `84ac17abd7922614548faa1dde5fde91a1200152aa49b49473231d534fda45ca` | `+8 / -4` |
| [DEMO1-AGY-CONSERVATIVE.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md) | `0d53377b2585a09f...` | `0d53377b2585a09f...` | `4024b42d0a845e86536ae769175b5f3f73cfb89ff396eac5cb70174c644ffb64` | `+2 / -2` |
| [agy_fleet_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py) | `a5ebbc53403446c9...` | `bc6af11537cef0ab...` | `3355bffab83e65b52a6da0843981482e74df25ae04d8434d506114cafc9f97a7` | `+4 / -3` |
| [agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py) | `35b310afb87ebf0c...` | `067ac4a42b5236fe...` | `e94306a1691b6664a555c6e4c52adb23be35d586dbedeed0d4e646047d77dd56` | `+4 / -4` |
| [devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py) | `c5f7b686a4795b28...` | `c5f7b686a4795b28...` | `fbfca0ac2c8ad3dc997f62d7ccfdcbc859c52e1173c8e4ac2013f4b24918acae` | `+887 / -24` |
| [devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py) | `05efa06037f4e781...` | `b23e4c8beddb1a9f...` | `cddfc57c95389b72a06ef9df9c65563af40961846ba706ea4d721d6806abbb54` | `+1100 / -57` |
| [bridges.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/dyn/bridges.py) | `34c95efbebe05160...` | `34c95efbebe05160...` | `842d18b0c100cf46d83d8877459c66f63038c5955c6c13c98e76f4c3c40e4f7a` | `+6 / -0` |
| [test_agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_agy_fleet_mcp.py) | `1665a02d8e3197c1...` | `1665a02d8e3197c1...` | `2473ed126c3e368fa5123415840d599e72f53de5732a80c4903a1eaa5faf0ab1` | `+18 / -0` |
| [test_devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_devin_fleet_rebalancer.py) | `a4ac6cc680a04221...` | `a4ac6cc680a04221...` | `84aa43d9e736a8c11339116d6f51876f4dd207db455138529e9a90723297b78f` | `+2264 / -0` |
| [test_devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_devin_context_reset_plan.py) | `36eb49fbd93dc5d6...` | `99d2969950230f3c...` | `a3481ba4888f9535a54e24805bfa22f7cbdf4657d47e43a61eb65e48a1c453b6` | `+395 / -0` |

---

## 2. `Argon → Neon → Carbon` 정정 적용 범위 vs 원문 보존 목록

### 2.1 정본 정정 기록 및 활성 적용 위치 (5개 표면)

- **단일 정본 정정 기록**: [DEMO1-SWE21-SOL-ORCHESTRATION.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#L154-L156) (`#carbon-primary-commander-correction`)
  - **변경 이력**: `Argon → Neon → Carbon` (2026-12-06 KST 사용자 최신 주력 사용 정정 반영).
  - **원칙**: 모델 간 상대 성능 단정이 아닌 사용자 선호 기준이며, 이번 작업의 워커 수량(`SOL 6.2 ×5`, `Devin ×20`)·관측 세션 시간(`40분~3시간`)·라이브 한도는 영구 전역 상수로 묶어 저장하지 않고 작업별로 기록함.
- **연결된 활성 지침 및 런타임 표면**:
  1. [DEMO1-SWE21-SOL-ORCHESTRATION.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#L37-L44) 및 [L152](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#L152): 단독 지휘 신호 예시를 `Carbon` (`--native-model gemini-4-carbon`)으로 정정하고, `6 SOL + 20 Devin` 절은 명시적 6-SOL 요청 전용(독립 검증자 1명을 포함한 5-SOL 세션에는 비적용)으로 조건을 한정함. 아키텍처·통합 기본 시작점을 `Carbon`으로 두되, `Neon`(High/Extra)은 명시적 선택·동등 비교·Extra 추론 에스컬레이션용으로 유지함.
  2. [GEMINI.md](file:///C:/AbandonWare/demo-1/demo-1/src/GEMINI.md#L37-L81): L37에서 주력 지휘 모델을 **Gemini 4 Carbon**으로 명시하고 `Hydrogen Extra High`·`SOL 2명` 지정을 명시적 배정이 없는 과거 부모 Codex 주도 `/chat` 20역할 점검으로 한정함. L54의 `75/15/5/5` 초기 배분도 명시적 캠페인 배정이 없는 기본 작업으로 한정하고, L79~L81에서 읽기 전용 `plan` 보수 운용과 Carbon 메인 오케스트레이터 모드의 우선순위를 명확히 분리함.
  3. [AGENTS.md](file:///C:/AbandonWare/demo-1/demo-1/src/AGENTS.md#L47): `DEMO1-ROLE-OPT` 요약을 명시적 읽기 전용 `plan`/`MEASURE` 범위로 한정하고 공식 Desktop Carbon 지휘 세션은 `#carbon-primary-commander-correction`을 참조하도록 연결함.
  4. [DEMO1-AGY-CONSERVATIVE.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md#L4-L41): L4 적용 범위를 명시적 읽기 전용 조사로 한정하고, L41의 `handoff_only=true` (`max_sol_fallback=2`) 위임 경로가 `executionOwner="agy"` 직접 캠페인(`SOL 6.2 ×5` + `Devin ≤20`)과 별도임을 명시함.
  5. [bridges.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/dyn/bridges.py#L122-L127) 및 [agy_fleet_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py#L67-L76): 동적 역량 브리지 기본 프로파일에 `agy:gemini-4-carbon-high` (`role_archetype="commander"`)를 등록하고, Desktop 훅이 `carbon-commander`/`agy-carbon` 역할 및 한국어 Carbon 지휘 지시문을 메인 오케스트레이터로 인식하도록 보강함.

### 2.2 원문 그대로 보존한 항목과 근거 (바이트 무결성 검증 완료)

| 대상 경로 | SHA-256 지문 | 보존한 표현 | 보존 근거 |
| --- | --- | --- | --- |
| [vercel_graphrag_db_bridge.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/vercel_graphrag_db_bridge.py) | `1f146d5c1c842db43f505216869ecbe502ecc1fb540723e7c1e8fc83123936f7` | `Vercel Postgres (Neon)`, `--dialect neon` | 동명 외부 데이터베이스 제품 식별자 |
| [test_vercel_graphrag_db.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_vercel_graphrag_db.py) | `767786ed1f1a9bcff56ca2904ddeac33503d2fae9abab0abbe013e796cf93736` | `Neon Postgres` 테스트 픽스처 | 동명 외부 제품의 회귀 검증 |
| [gemini-budget.yaml](file:///C:/AbandonWare/demo-1/demo-1/src/configs/gemini-budget.yaml) | `1c514488a2b5a7c75d56717c3747068e0525baf78786085a538ab91cbaf94fd8` | Gemini 모델별 단가·예산 카탈로그 | 공식 모델표·예산 참조 테이블 |
| [test_fleet_fallback_metrics.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_fleet_fallback_metrics.py) | `9dd77da98de9b690ba3e667f7992e42ce01c7e3727979313de8879a7db7316f7` | `gemini-4-neon` vs `gemini-4-argon` 비교 | 과거 동등 조건(`compare-native`) 비교 재현 픽스처 |
| [test_orchestra_paste.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_orchestra_paste.py) | `a34f629f74bdb6627be200015820fc5aecd55cabde38f8e659dac567ae7305c8` | `register("gemini-4-argon")`, `register("gemini-4-neon")` | 과거 신호 중복 제거·계보 재현 테스트 |
| [bridges.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/dyn/bridges.py#L128-L133) | `842d18b0c100cf46d83d8877459c66f63038c5955c6c13c98e76f4c3c40e4f7a` | `agy:gemini-4-hydrogen-xhigh` (`role_archetype="support"`) | 보조/탐색 모델 프로파일 및 기존 벤치 호환 |
| [devin-pool.md](file:///C:/AbandonWare/demo-1/demo-1/src/.agent/workflows/devin-pool.md) | `6b91ccd87b5098a775bf672fa304aa67cf893fd290f9b8f1f253997a7f52a248` | 과거 공개 `/chat` 20역할 Hydrogen·SOL 2 설명 | 과거 작업별 워크플로우 기록 보존 |

---

## 3. 규칙 유입부터 실행·수락까지의 경로 추적 및 교정 접점

1. **지침 로드 계층 (`GEMINI.md` / `AGENTS.md` / `DEMO1-SWE21-SOL-ORCHESTRATION.md` / `DEMO1-AGY-CONSERVATIVE.md`)**
   - **발견된 충돌**: `GEMINI.md` L37·L47·L54·L79의 과거 작업별 요약(`Hydrogen Extra High`, `SOL 2명`, `75/15/5/5`, 읽기 전용 보수 요약)이 조건 없이 읽히면 현재 공식 Desktop의 Carbon 주력 지휘 및 `SOL 6.2 ×5 + Devin ×20` 캠페인과 충돌할 수 있었음.
   - **교정**: 기존 문구를 일괄 삭제하지 않고 각각의 원래 적용 범위(과거 부모 Codex 주도 `/chat` 20역할 점검, 명시적 배정이 없는 기본 작업, 명시적 `plan`/`MEASURE` 읽기 전용 조사)를 명기하고 정본 정정 기록으로 연결함.
2. **Desktop 훅 진입 계층 ([agy_fleet_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py#L62-L77))**
   - **발견된 충돌**: 한국어로 작성된 `"Antigravity Desktop ... Carbon 지휘 ... SOL 6.2 5개, Devin 20개"` 형태의 지휘서는 기존 영어/Ultra 중심 `ULTRA_TEXT_HINT` 정규식에 매칭되지 않아 일반 3-invocation 위임 경고(`YIELD_INVOCATION=3`)가 오발동할 수 있었음(로컬 세션 감사에서 `hookContradictionCount=152` 확인).
   - **교정**: `ULTRA_TEXT_HINT`와 `ULTRA_ROLES`에 한국어 Carbon 지휘 패턴 및 `carbon-commander`/`agy-carbon` 역할을 추가함.
3. **MCP 런타임·소유권 바인딩 계층 ([agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py#L77-L109), [L405-L415](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py#L405-L415))**
   - **발견된 충돌**: `_record_initial_mtimes()`와 `_refresh_modules()`가 `sup_helper` 모듈을 누락해 장기 세션 중 보조 모듈 변경이 핫리로드되지 않았고, `execution_owner="agy"` 전달 시 `handoff_only` 기본값이 명시적으로 `False`로 고정되어야 했음.
   - **교정**: 핫리로드 감시 목록에 `sup_helper`를 포함하고 `req_owner == "agy"`일 때 `codex_owned=False` 및 `handoff_only=False`를 보장함.
4. **장기 세션 컨텍스트 리셋·교체 스펙 계층 ([devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py#L1181-L1560), [devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py#L834-L2020))**
   - **발견된 충돌**: 장기 캠페인에서 워커 컨텍스트 한계로 `replaces=<이전 run ID>` 교체 스펙을 생성할 때, (a) 직접 보존 수락 검사가 적은 수로 잘리거나 과거 `PASS` 항목이 미완료 슬롯을 차지하고, (b) 9개 이상 수락 검사의 초과분 sidecar(`.overflow-checks.json`)가 다중 교체 시 유실되며, (c) 복수 줄 쉘/POSIX 복합 따옴표 heredoc(`<<'FIRST' <<'SECOND'`, `<<'EN'D`)이나 리터럴 종료 구분자(`recoveryHint=`, `Worktree isolation:`, `[truncated]`)가 포함된 실행 명령이 재파싱 과정에서 변형되거나 `nextCheck`를 잃을 수 있었음.
   - **교정**:
     - 미완료 검사를 최대 8개까지 인라인 보존하고 초과분은 `.overflow-checks.json` sidecar + `fullAcceptance` + `commandChecks`로 영속화하며 과거 `PASS` 항목을 미완료 슬롯에서 제외함.
     - `_render_blocks`([devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py#L1196))에서 모든 후보 그룹에 명시적 역할(`grp_role`: `core_ref`, `base_commit`, `direct_chk`, `next_chk`, `omitted_meta`, `overflow_chk`, `other`)을 부여하고, 실제 선택된 `chosen` 내 `nextCheck` 부분집합에 대해 `nextCheckSig=<count>:<sha8>` 서명을 기록함(서명 없는 레거시 포맷 하위 호환 유지).
     - 단일 직렬화 함수 `render_check_entry`([devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py#L1181))와 무재귀 동적 계획법 파서 `_parse_remaining_block`([devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py#L834))을 결합해 `1,100`개 검사를 `37ms`에 무손실 복원하고, `_split_context_tail`([devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py#L1116)) 문법 검증 및 리터럴 `[truncated]` 종단 오프셋 이중 탐색으로 쉘 실행 가능성(`bash` 종료 코드 `0`)과 바이트 동일성을 확보함.

---

## 4. 파일별 최소 수정 요약 및 독립 검증 영수증

### 4.1 파일별 최소 수정 요약

- [DEMO1-SWE21-SOL-ORCHESTRATION.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md): `#carbon-primary-commander-correction` 정본 추가, 단독 신호 예시 `Carbon` 반영, `6-SOL` 절 적용 조건 한정.
- [GEMINI.md](file:///C:/AbandonWare/demo-1/demo-1/src/GEMINI.md): Carbon 주력 지휘 모델 명시 및 과거 `/chat` 20역할·초기 비율·읽기 전용 보수 요약의 적용 조건 분리.
- [AGENTS.md](file:///C:/AbandonWare/demo-1/demo-1/src/AGENTS.md): `DEMO1-ROLE-OPT` 보수 운용 문구를 읽기 전용 `plan`/`MEASURE`로 한정하고 Carbon 정정 정본 참조(`22,666B`로 `24,000B` 예산 준수).
- [DEMO1-AGY-CONSERVATIVE.md](file:///C:/AbandonWare/demo-1/demo-1/src/docs/agents-rules/DEMO1-AGY-CONSERVATIVE.md): 읽기 전용 조사 경계 및 `handoff_only=true` vs `executionOwner="agy"` 캠페인 분리.
- [bridges.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/orch/dyn/bridges.py): `agy:gemini-4-carbon-high` commander 기본 프로파일 추가(`Hydrogen` 보존).
- [agy_fleet_hook.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_hook.py): 한국어 Carbon 지휘 지시문 및 `carbon-commander`/`agy-carbon` 역할 인식 추가.
- [agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/agy_fleet_mcp.py): `sup_helper` 핫리로드 감시 추가 및 `execution_owner="agy"` 처리 정합성 보강.
- [devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_context_reset_plan.py) & [devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/devin_fleet_rebalancer.py): 장기 세션 `1.2KB~1.6KB` 교체 패킷의 8개 직접 검사 보존, overflow sidecar 다중 세대 계보 유지, POSIX 다중 heredoc·따옴표 구문 보존, `grp_role` 태깅, `nextCheckSig` 서명, 무재귀 `37ms` 문법 역산 파서 및 트레일러/`[truncated]` 정밀 분리 구현.
- [test_agy_fleet_mcp.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_agy_fleet_mcp.py), [test_devin_context_reset_plan.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_devin_context_reset_plan.py), [test_devin_fleet_rebalancer.py](file:///C:/AbandonWare/demo-1/demo-1/src/scripts/test_devin_fleet_rebalancer.py): 기존 단언문 삭제 `0`건 상태에서 Carbon 훅/MCP 및 장기 세션 복구 반례 회귀 테스트 추가.

### 4.2 검증 실행 결과 및 독립 수락 영수증

통합 검증 영수증은 [verification-receipts.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/verification-receipts.json)에 기록되어 있습니다.

1. **집중 `unittest` 회귀 스위트 (8개 모듈)**: `Ran 103 tests in 42.898s — OK` (`exit=0`, 실패 `0`, 건너뜀 `0`)
2. **공통 독립 검증기 (`scripts/common_verifier.py`)**: [common_verifier_result.txt](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/common_verifier_result.txt) (SHA-256 `d4aeec0b52eee2f7ea49314e4e09a5880b9a11b46b89689ba43903b78766c214`)
   - `verdict`: **`VERIFIED_PENDING_APPROVAL`** (`verified=true`, `testCount=88`, `failures=0`, `skipped=0`, `digestMatches=true`, 단언문 제거 `0`)
3. **문서 예산 및 티어 검증**:
   - `python -B scripts/agents_md_budget.py check` → `check ok: AGENTS.md within budgets` (`exit=0`)
   - `python -B scripts/doc_tier_check.py` → `doc_tier_check: ERROR=0 WARN=0` (`exit=0`)
4. **독립 비저자 `SOL-5` 최종 수락 검증**: [sol-5-verdict.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/sol-5-verdict.json) (SHA-256 `906918f7e86812935d23fc47676dbbce4a8b8cd887b046014b3b5e696d0c7be4`)
   - 세션: `threadId = 01a24ad6-bcfe-7302-8a30-62ab04456c8b` (`sol-verifier`, `sandbox="read-only"`, 구현 불참 원칙 엄수)
   - 판정: **`VERDICT: ACCEPT`** (`LOOP_CHECKS: 6/6` — `AC-1`, `AC-2`, `AC-3`, `AC-4`, `AC-5`, `AC-6` 전 항목 `PASS`, 반례 `0`건)

---

## 5. 요청·선택·관측 모델 분리 원장 및 `SOL 6.2 ×5` · `Devin ×20` 배정 원장

전체 JSON 원장은 [fleet_and_sol_ledger.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/fleet_and_sol_ledger.json) (SHA-256 `ab95832243874b4c4a6d6e2230b1fc657076d80bb87f3ba5cb617fbb71bfa62c`) 및 바이트 동일 스냅샷 [fleet-progress.snapshot.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/fleet-progress.snapshot.json) (`67dc07d5...`)에 바인딩되어 있습니다.

### 5.1 계층별 요청(Requested) · 선택(Selected) · 실제 관측(Observed) 모델/추론 수준 분리

| 계층 | 요청 모델 / 추론 수준 | 선택된 설정값 | 실행 로그 관측값 | 근거 위치 |
| --- | --- | --- | --- | --- |
| **Antigravity 주력 지휘** | `Carbon` (지시서 사용자 선호 정정) | `Gemini 4 Carbon (High)` | `gemini-4-carbon-high` / effort `high` | 현재 세션 `transcript.jsonl` (`c739dd8d-abb0-4f59-b1f4-103438649673`) |
| **SOL 6.2 (`SOL-1`~`SOL-5`)** | `gpt-6.2-sol` / `high` | `gpt-6.2-sol` / `high` (`catalogVerified=true`) | `gpt-6.2-sol` / `high` (5개 스레드 전수 확인) | 각 세션 rollout JSONL 및 [preimage_manifest.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/preimage_manifest.json#L105-L130) |
| **Devin (`d01`~`d20`)** | 지시서 자연어 `High` 대조 → 정책 정본 `swe-2-1-max` (Free) / `max` | `swe-2-1-max` (`cost_tier=Free`, `reasoningEffort="max"`, Cloud/Ultrafast 차단) | 완료·수출된 13건: `SWE-2.1 Max (conversation.export)` / 미착수 4건·미확정 3건: `null` (미관측 유지) | `swe21_policy.py` 및 [agy-004d3e3e04917948a1c4aaee.fleet-progress.json](file:///C:/AbandonWare/demo-1/demo-1/src/data/agent-handoff/devin-fleet/agy-004d3e3e04917948a1c4aaee.fleet-progress.json) |

> **Devin 자연어 ‘High’ 대조 결과**: 공식 문서(`docs.devin.ai/desktop/models.md`, `docs.devin.ai/cli/subagents.md`) 및 로컬 `swe21_policy.py` 확인 결과, 로컬 Free CLI의 정본 무료 모델 ID는 `swe-2-1-max`(`reasoningEffort="max"`)이며 `SWE-2 Flash High/Max`나 `SWE-2.1 Ultrafast`(`*-lightning`), `--cloud`는 유료 과금 경로이므로 자연어 표현을 근거로 모델 ID나 무료 가드를 변경하지 않고 기존 `swe-2-1-max` Free 정책을 유지했습니다.

### 5.2 `SOL 6.2 ×5` 세션 원장 (총 5개 엄수, 6번째 세션 미생성)

| ID | 역할 | 상태 | 구현 분리 | Thread ID | 관측 모델 / Effort | 결과 요약 |
| --- | --- | --- | --- | --- | --- | --- |
| `SOL-1` | `sol-architect` (규칙·진입 경로 분석) | `COMPLETED` | 예 | `01a24aca-cc24-7632-9dde-7c5375e969c7` | `gpt-6.2-sol` / `high` | [sol-1.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/sol-1.json) (`exit=0`) |
| `SOL-2` | `sol-architect` (모델·프로파일·비교 계약 분석) | `COMPLETED` | 예 | `01a24aca-cd14-7f51-87d0-c1024cd341ff` | `gpt-6.2-sol` / `high` | [sol-2.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/sol-2.json) (`exit=0`) |
| `SOL-3` | `sol-architect` (장기 세션·컨텍스트 복구 설계) | `COMPLETED` | 예 | `01a24aca-d4dc-7980-b3e8-2b1aaaf40b7a` | `gpt-6.2-sol` / `high` | [sol-3.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/sol-3.json) (`exit=0`) |
| `SOL-4` | `sol-architect` (레거시·동명 제품 보존 경계 분석) | `COMPLETED` | 예 | `01a24aca-cc5c-7fd3-b864-0bb47f6b0213` | `gpt-6.2-sol` / `high` | [sol-4.json](file:///C:/AbandonWare/demo-1/demo-1/src/var/agy-carbon-cmd-20261206/sol-4.json) (`exit=0`) |
| `SOL-5` | `sol-verifier` (독립 반례·최종 수락 검증 전담) | `ACCEPTED` | 예 (`read-only`) | `01a24ad6-bcfe-7302-8a30-62ab04456c8b` | `gpt-6.2-sol` / `high` | 동일 스레드 재개 검증 → Round 58 **`VERDICT: ACCEPT`** (`6/6 PASS`) |

### 5.3 `Devin ×20` 역할 배정 및 상태 집계 (`planSha256: 06c8360b...`)

- **집계 요약**: 계획 `20` / 관리형 큐 등록 `20` (고유 Run ID `20`개, 동료 매니페스트 100개와 중복 `0`) / 착수 관측 `16` / 수락 완료(`PASS`) `13` / 결과 확인 대기(`NEEDS_CONFIRM`) `3` / 큐 입장 대기(`PENDING`) `4`
- **미착수 4건 사유**: 호스트 공유 관리형 대기열의 점진적 동시 입장 상한(`global_devin_canonical_ramp_cap_1_to_2_shared_across_sessions`)을 준수하여 이미 등록된 Run ID를 중복 재출격 없이 유지함.

| 슬롯 작업 ID | Run ID | 단계 / 상태 | 착수 | 관측 모델 |
| --- | --- | --- | --- | --- |
| `d01-gemini-md-scope-audit` | `20261206-185746-audit-gemini-md-carbon-vs-hydrog-5676ad` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d02-swe21-sol-doc-carbon-audit` | `20261206-185751-audit-demo1-swe21-sol-orchestrat-057520` | `NO_RESULT` / `NEEDS_CONFIRM` | 예 | `null` (`PARTIAL` 확인 대기) |
| `d03-skill-discovery-vs-doctor` | `20261206-200300-compare-antigravity-skill-doctor-8bbc85` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d04-preserved-neon-argon-refs` | `20261206-200506-verify-preserved-neon-postgres-p-699d5f` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d05-hook-carbon-entry-repro` | `20261206-190501-verify-agy-fleet-hook-ultra-text-3c9aa1` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d06-sol62-effort-and-pool-budget` | `20261206-190914-audit-select-sol62-reasoning-eff-938fbb` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d07-mcp-launch-and-pulse-contract` | `20261206-202957-verify-agy-fleet-launch-and-agy-4d0f79` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d08-swe21-free-policy-and-bridges` | `20261206-201118-verify-devin-swe-2-1-max-free-po-f2fb9d` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d09-rebalancer-6plus-acceptance-audit` | `20261206-193336-verify-build-replacement-spec-pr-36282b` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d10-fleet-context-policy-isolation` | `20261206-201124-verify-fleet-context-policy-devi-cd8afe` | `NO_RESULT` / `NEEDS_CONFIRM` | 예 | `null` (재확인 대기) |
| `d11-agy-context-sentinel-reanchor` | `20261206-203005-verify-agy-context-sentinel-nati-bf1dc4` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d12-orchestra-resume-hash-binding` | `20261206-205243-verify-orchestra-resume-and-cont-88af21` | `ACTIVE` / `PENDING` | 아니오 | `null` (큐 입장 대기) |
| `d13-coordinator-claim-liveness` | `20261206-203513-verify-central-exec-coordinator-18e217` | `NO_RESULT` / `NEEDS_CONFIRM` | 예 | `null` (`CHANNEL_DONE` 영수증 대조 대기) |
| `d14-delivery-unknown-and-429-fence` | `20261206-204427-verify-delivery-unknown-reconcil-8fc097` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d15-fair-share-and-global-pool-cap` | `20261206-210925-verify-global-devin-20-pool-ceil-ea0eec` | `ACTIVE` / `PENDING` | 아니오 | `null` (큐 입장 대기) |
| `d16-trace-reuse-counterexamples` | `20261206-205249-verify-trace-reuse-index-sha-256-6cd259` | `ACTIVE` / `PENDING` | 아니오 | `null` (큐 입장 대기) |
| `d17-desktop-session-patterns-audit` | `20261206-202840-verify-agy-desktop-session-patte-6c0c16` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d18-matched-native-comparison-contract` | `20261206-210818-verify-fleet-fallback-metrics-co-fcf472` | `ACTIVE` / `PENDING` | 아니오 | `null` (큐 입장 대기) |
| `d19-agents-md-budget-and-doc-tiers` | `20261206-202850-verify-agents-md-24kb-budget-and-7ce8b0` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |
| `d20-end-to-end-carbon-regression-gate` | `20261206-210810-final-regression-rollup-across-h-cfd130` | `PASS` / `DONE` | 예 | `SWE-2.1 Max (conversation.export)` |

---

## 6. 로컬 Carbon 장기 세션 관측 특성·개선 효과·미관측 항목 및 다음 확인

### 6.1 로컬 Carbon 세션 관측 패턴 (`phase4_setup.json`)

- **실측 세션 길이 분포**: 로컬에 등록된 적격 Antigravity Desktop 세션 `64`개(상세 분석 표본 `24`개)에서 `gemini-4-carbon-high` 단독 활성 작업 세션은 주로 **`43.55분`~`166.42분`** 구간(예: `217d1fc9` `43.55분`, `cc1439c1` `60.42분`, `f0fad638` `87.53분`, `6acb7ef4` `98.95분`, `fe14f1b3` `105.33분`, `38a1c5f5` `116.93분`, `70028db7` `120.13분`, `8cde8f72` `132.43분`, `04dd435b` `143.32분`, `642ed5cd` `166.42분`)에 분포하며, `1~4회` 컨텍스트 컴팩션을 거친 연속 캠페인 세션은 `292.17분`~`814.45분`까지 이어짐을 확인했습니다. 이는 사용자가 설명한 `40분~3시간` 내외의 집중 세션 패턴(및 필요 시 컴팩션 연장 패턴)과 정합하며, 강제 종료나 고정 교체 타이머로 삼지 않고 관찰 근거로만 기록했습니다.
- **관측된 병목과 이번 패치의 실질 개선**:
  1. **훅 모순(`hookContradictionCount=152`) 완화**: 한국어 Carbon 메인 지휘 지시문이 일반 보조 턴으로 분류되어 조기 위임 경고를 발생시키던 경로를 `agy_fleet_hook.py`에서 교정했습니다.
  2. **후반부 반복 드리프트(`repeatDriftRatio=5.0962x`, `read_file` 반복 19건) 및 교체 재작업 감소**: 컨텍스트 한계 도달 시 기완료 `PASS` 검사를 다시 실행하지 않고 미완료 검사와 실행 명령(`commandChecks`)·overflow sidecar를 `100%` 보존하며, `1,100`개 규모의 대규모 체크리스트도 `37ms` 안에 결정론적으로 복원하도록 개선했습니다(캐시 히트율 `97.54%` 이점 유지).

### 6.2 미확인·대기 항목 (완료로 간주하지 않고 분리 유지)

1. **관리형 큐 잔여 Devin 7개 슬롯**: `PENDING` 4건(`d12`, `d15`, `d16`, `d18`)은 공유 큐 입장 대기 중이며(`observedModel: null`), `NEEDS_CONFIRM` 3건(`d02`, `d10`, `d13`)은 네이티브 종료 영수증 대조 전이므로 본 보고서의 코어 수락 판정 근거에서 제외하고 로컬 직접 검증 + `SOL-1..SOL-5` 근거로만 수락을 확정했습니다.
2. **실행 중인 stdio MCP 프로세스 메모리**: 디스크의 `scripts/agy_fleet_mcp.py` 수정 및 단위 테스트 검증은 완료되었으나, 이미 떠 있는 Desktop stdio MCP 자식 프로세스는 다음 세션 재연결 시 새 엔트리포인트를 로드합니다.
3. **독립형 `agy` CLI 미설치**: 현재 Windows `PATH`에 `agy` 실행 파일이 없으므로 CLI 전용 플래그(`--effort` 등)의 실기동은 미실행(`NOT_RUN`)으로 남겼습니다.

### 6.3 단일 다음 확인 절차 (Single Next Check)

잔여 큐 대기·확인 대기 Devin 슬롯이 순차 완료된 뒤 중복 배정 없이 기존 Run ID 영수증만 회수하려면 아래 단일 상태 점검 명령을 실행합니다.

```powershell
python -B scripts/devin_fleet_progress.py status --manifest data/agent-handoff/devin-fleet/agy-004d3e3e04917948a1c4aaee.fleet-progress.json
```
