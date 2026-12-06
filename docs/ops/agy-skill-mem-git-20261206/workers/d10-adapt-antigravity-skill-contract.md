# D10 — 얇은 Desktop 연결 스킬 계약 (`adapt-antigravity-development`)

## 결론 (3줄)
1. 현재 `.agents/skills/adapt-antigravity-development/SKILL.md`는 43줄/4,962B의 얇은 연결 스킬로 존재하고, 단일 lint·워크스페이스 lint·doctor·관련 단위 테스트가 모두 통과했다.
2. 핵심 계약은 Self-Ask 본문 비복제와 세 저장소(ChatGPT/Codex 개인 스킬·메모리, Antigravity 로컬 customization, 제품 `/chat` RAG/영속 메모리)의 분리이며, 실측된 동명 스킬 드리프트가 “자동 동기화 가정 금지”의 필요성을 입증한다.
3. 실제 스킬 파일 수정과 Desktop 새 세션 UI 자동 로드 확인은 이번 허용 범위 밖/미실행이므로, 다음 편집 창에서 명시적 sync·발견 검증 문구만 최소 보강하면 된다.

## 검증한 근거

### 1. 실행 명령과 결과
- `python -B scripts/skill_frontmatter_lint.py --path .agents/skills/adapt-antigravity-development/SKILL.md` → exit 0, `files=1 violations=0`.
- `python -B scripts/skill_frontmatter_lint.py` → exit 0, `files=59 violations=0`.
- `python -B scripts/antigravity_skill_doctor.py --scope workspace --json` → exit 0, `total_skills=59 total_passed=59 total_failed=0`.
- `python -B -m unittest scripts.test_skill_frontmatter_lint` → exit 0, `Ran 8 tests ... OK`.
- `python -B scripts/test_agy_skill_memory_git_cycle.py` → exit 0, `Ran 6 tests ... OK` (여기에는 adapt 존재·lint·링크·Self-Ask 단일 소유 검사가 포함).
- `python -B scripts/codex_skills_sync.py --verify --dry-run --skills adapt-antigravity-development --json` → exit 0, `valid=1`, Codex target `absent`, `bytes=4962`.
- 같은 verify dry-run을 `--host antigravity`로 실행 → exit 0, `valid=1`, Antigravity global target `absent`.
- `python -B scripts/codex_skills_sync.py --parity --json` → exit 0, workspace 59개 중 `valid=54 invalid=5`; invalid 5개는 adapt가 아니라 다른 스킬의 기본 8KiB 파일 예산 초과다.

### 2. 파일·계약 근거
- lint 계약은 line 1 `---`, 닫힌 YAML frontmatter, `name == parent folder`, non-empty `description`이다: `scripts/skill_frontmatter_lint.py:3-10`, `:68-98`, 종료 코드 `:172`.
- 현재 스킬의 frontmatter는 `.agents/skills/adapt-antigravity-development/SKILL.md:1-4`이며 이름/설명 요건을 만족한다.
- Self-Ask는 `demo1-vibe-selfask-judge-auto`로 위임하고 본문 복제를 금지한다: `.agents/skills/adapt-antigravity-development/SKILL.md:12`; 회귀 테스트는 `scripts/test_agy_skill_memory_git_cycle.py:332-335`.
- 발견 우선순위·규칙 예산·플랫폼 분리·lint 검증은 각각 `.agents/skills/adapt-antigravity-development/SKILL.md:18-21`에 있다.
- Antigravity 로컬 customization의 물리 루트는 workspace `.agents/skills`, global `~/.gemini/antigravity/skills`, CLI `~/.gemini/antigravity-cli/skills`로 분리된다: `scripts/antigravity_skill_doctor.py:36-40`.
- Codex/ChatGPT 쪽 로컬 메모리 단서는 `~/.codex/config.toml` 플래그와 `~/.codex/memories/MEMORY.md`다: `scripts/vibe_cockpit.py:6-7`, `:168-195`.
- 제품 `/chat` 메모리는 `PersistentChatMemory`와 `./var/meta-display-db/lmsdb`를 포함하는 서비스 데이터다: `docs/agents-rules/DEMO1-CHAT-CORE-ORCHESTRATION.md:5`, `:25`; 구현은 `main/java/com/example/lms/memory/PersistentChatMemory.java:24-29`, 읽기 `:41-47`, 쓰기 `:78-94`다. `/chat` 표면은 `persistent-memory` capability를 노출한다: `main/java/com/example/lms/device/WebChatSurfaceAdapter.java:9`, `:28`.

### 3. 실측 수치와 반례
- 대상 스킬: 4,962B, 43줄, SHA-256 `9a7ee1c6b21743079dbf457261b533de3d7c26968d62343d9d905604b8ef4206`.
- direct `SKILL.md` 보유 수: workspace 59, Codex user 50, Antigravity global 69, Antigravity CLI 2, user `.agents` 3. `adapt-antigravity-development`는 workspace에만 있고 user-level Codex/Antigravity global/CLI에는 없다.
- 동명 스킬 38개 중 workspace↔Codex user는 24개만 바이트 동일하고 14개가 다르다. workspace↔Antigravity global도 동일하게 24/38만 동일하고 14개가 다르다. 따라서 이름 존재만으로 동기화를 주장할 수 없다.
- 반례: 명시적 mirror 도구가 존재하므로 계약은 “동기화 금지”가 아니라 “암묵 동기화 가정 금지 + 명시적 dry-run/hash/대상 승인”이어야 한다. `scripts/codex_skills_sync.py:1`, `:14-24`, Antigravity 적용은 explicit `--target` 요구 `:330-332`.
- 반례의 반례: lint는 frontmatter만 본다. 링크/발견/선택/적용은 별도 테스트·관측이 필요하다. 이 공백은 `scripts/test_agy_skill_memory_git_cycle.py:324-330`의 링크 검사와 별개 라이브 확인으로 메워야 한다.

## 명세 판정
채택 가능한 얇은 계약은 다음 다섯 문장으로 고정할 수 있다.

1. Desktop bridge는 승인 퀴즈 분류를 소유하지 않고 `demo1-vibe-selfask-judge-auto`에 위임한다.
2. workspace `.agents/skills`를 이 저장소의 최우선 customization으로 보고, user/global/CLI 사본은 각각 별도 freshness evidence가 있는 경우에만 인정한다.
3. ChatGPT/Codex 개인 스킬·메모리, Antigravity workspace/global/CLI customization, 제품 `/chat` RAG/영속 메모리를 서로 다른 저장소로 취급하고 권한·검증·기록을 분리한다.
4. cross-host 반영은 이름 일치가 아니라 `codex_skills_sync.py` dry-run/hash 영수증 또는 동등한 read-only 대조로만 주장한다.
5. 파일 생성, lint/link 정적 검사, Desktop discovery, 실제 선택, 과제 적용, Git stage, runtime acceptance를 서로 다른 증거 단계로 기록한다.

## 실행 권고
1. 다음 스킬 편집 창에서 line 20의 한 문장을 세 store bullet로 풀어 ChatGPT/Codex, Antigravity local, product `/chat` memory를 명확히 나눈다.
2. “cross-platform sync” 주장 전에 target path, inSync/action, byte count, hash 비교를 남기는 한 문장을 추가한다.
3. live Desktop 새 세션에서 discovery → selection → task application을 별도 영수증으로 확인하기 전까지 정적 lint PASS를 UI 자동 로드 PASS로 대신하지 않는다.
4. product memory는 서비스 소유 데이터로만 다루고 Desktop customization 메모리로 직접 읽기/쓰기하지 않는다.

## NOT_RUN
- `.agents/skills/adapt-antigravity-development/SKILL.md` 실제 수정: NOT_RUN — 이번 worker의 strict write boundary 밖.
- Antigravity Desktop 새 세션 UI/loader 실측: NOT_RUN — Desktop 자동화 없음. 캠페인 최종 보고도 해당 표면을 `NOT_RUN`으로 분리했다: `docs/ops/agy-skill-mem-git-20261206/FINAL_REPORT.md:91-99`.
- Gradle, 서버 재시작, live `/chat` 쓰기, 유료/실제 provider 호출: NOT_RUN — 브리프 금지.
- `.env*`/`.secrets`/`auth.json` 및 개인 메모리 본문 열람: NOT_RUN — 메타데이터와 해시만 사용.
- 외부 공식 문서의 최신 `defaultRulesBudget` 재확인: NOT_RUN — 로컬 file:line 계약만 사용.

상세 JSON: `var/agy-skill-mem-git-20261206/workers/d10-adapt-antigravity-skill-contract/summary.json`.
