# Campaign Brief: `agy-skill-mem-git-20261206`

- **총괄 지휘**: Antigravity Desktop (`executionOwner="agy"`, managed stem `agy-b676e497f565bdc7a02824cb`)
- **원격 비교 기준**: `https://github.com/UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart` @ `d9e2de28b65c295adbdcf9e44b4074a104c33cfb` (`2026-12-06 KST`)
- **로컬 실행 기준**: `C:\AbandonWare\demo-1\demo-1\src` · `codex/owned-runtime-browser-restart` @ `5480d61e96ed379128110bacc288002d1b5d8017` (`rev-list 316 / 449`, 대상 4개 핵심 스크립트 `task_context.py`·`agent_git_vibe_commit.py`·`grokbot_memory_primer.py`·`grok_to_agy_memory_bridge.py`는 `d9e2de28..HEAD` 바이트 동일, `git_experience_recall.py`·`agy_fleet_hook.py`는 로컬 선행 반영 존재, `.agents/hooks.json` 외래 미커밋 변경 보존)
- **배치 구성 (이번 작업 변수)**:
  - `SOL 6.2` (`gpt-6.2-sol`) 5세션: `SOL-A`(`sol-1` 잠정 목표·긍정 탐사), `SOL-B`(`sol-2` 한계 측정·현재성), `SOL-C`(`sol-3` 반례·반대 근거), `SOL-D`(`sol-4` 소스·스킬 통합), `SOL-E`(`sol-5` 구현 불참 독립 최종 수락)
  - `Devin` (`swe-2-1-max` Free) 20역할: `d01..d04`(구조·경로·중복), `d05..d08`(커밋·Task-Id·경험 연결), `d09..d12`(Self-Ask·Desktop 연결·발견 우선순위), `d13..d16`(목표 기반 기억 선택·상시 규칙 축소·압축 의미 보존), `d17..d20`(반례 재현·회귀·비교·영수증 회수)

## 잠정 목표 및 병목 우선순위

1. **상시 규칙(`always_on`) 사건 기억 분리 (`scripts/grok_to_agy_memory_bridge.py`)**:
   - 현재 `build_rule_content()`가 과거 종료/취소 토픽(`Jev Gateway ZDR`, `Clean MAX-PUSH 2026-10-11 종료`)과 최근 6개 에피소드 요약을 `always_on`으로 주입하여 Antigravity Desktop의 `20,000` 토큰 규칙 예산을 잠식(`AGENTS.md` 인라인 제외 관측).
   - `---\ntrigger: always_on\n---`, 회상 전용 경고, 원자적 기록(`_write_text_atomic`), 최소 지속 사실 및 조회 입구는 유지하되 사건별·세션별 본문은 색인(`sessions_index.json`, `GROKBOT_MEMORY_INDEX.md`) 온디맨드 조회로 분리.
2. **목표·범위 기반 기억 선택 (`scripts/grokbot_memory_primer.py`)**:
   - `recent_briefs()`, `recent_sessions()`, `tier2_episodic()`, `build_primer()`에 선택적 `task_id` / `scope` / `paths` / `query` 인자를 하위호환(미지정 시 기존 시간순 유지)으로 추가하여 최근 무관한 기록보다 현재 목표·범위에 부합하는 오래된 유효 근거를 우선 선택.
3. **압축 뒤 필수 의미 보존 (`scripts/grokbot_memory_primer.py`)**:
   - JSON 구조 보존을 유지하고, Markdown·text에서도 작은 `max_chars` 한도에서 목표·권한·담당·미해결 반례·다음 행동(T1 활성 리스/저널 + T3 핵심 가드·진입점)이 뒤쪽 문자열 절단으로 잘리지 않도록 단계적 축약 + 생략 항목 및 원문 위치 표기를 적용.
4. **커밋·Task ID·경험 저널 → 프라이머 연결 (`scripts/grokbot_memory_primer.py` ↔ `work_journal` / `git_experience_recall`)**:
   - `agent_git_vibe_commit.py`가 기록한 `AUTO:committed=<sha>` 및 `AUTO:experience`(`Pattern`/`Failed-Approach`/`Follow-Up`/`Acceptance`)를 서브프로세스 지연(콜드 Git 스캔 반례 `CEX-COLD-RECALL-001` 방지) 없이 로컬 저널에서 바운드 회수하여 다음 작업 기억 선택에 연결하고, 파일 변경 여부는 지문으로 대조.
5. **공통 Self-Ask 단일 소유 및 Desktop 얇은 연결 스킬·훅 개선**:
   - 공통 Self-Ask는 `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md` 단일 담당을 유지(삭제된 스킬 깨진 참조 정리).
   - Antigravity Desktop 전용 차이는 `.agents/skills/adapt-antigravity-development/SKILL.md` 얇은 연결 스킬로 구성.
   - `scripts/agy_fleet_hook.py`의 `ULTRA_TEXT_HINT`에서 한국어 단일 총괄 지휘 문구 누락을 최소 보완.

## 절대 보호 경계

- 유료 외부 API 실호출 0 · 비밀 파일(`.env*`, `.secrets`, `auth.json`) 열람/출력 0 · 원격 push/reset/add -A 0
- 외래 수정(`.agents/hooks.json` 등) 및 타 에이전트 리스/스테이징 보존
- 원문 인용·과거 파일명(`DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md` 등)의 `6.1` 표기 일괄 치환 금지
