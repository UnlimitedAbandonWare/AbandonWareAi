# D09 — 공통 Self-Ask 단일 소유·삭제 스킬 참조 점검

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## 결론 (3줄)
1. 공통 Self-Ask 본문은 `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md`가 단일 소유하고, `adapt-antigravity-development`는 본문 복제 없이 위임하는 얇은 연결 구조가 확인됐다.
2. 그러나 대상 3파일 안에 삭제된 스킬 참조 2건(`demo1-triad-deliberation`, `demo1-deadline-scope-guard`)이 남아 있고, 연결된 triad 규칙 문서와 스킬 인덱스에도 같은 계열의 깨진 참조가 남아 있다.
3. 대상 3파일의 Markdown 링크 9/9는 실존하지만, 링크 존재 검사만으로는 frontmatter/plain skill token의 삭제 스킬 참조를 잡지 못한다는 한계가 확인됐다.

## 검증 범위

- 대상: `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md`, `docs/agents-rules/DEMO1-VIBE-SELFASK-JUDGE-AUTO.md`, `docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md`.
- 보조 확인: `.agents/skills/adapt-antigravity-development/SKILL.md`, `docs/agents-rules/DEMO1-TRIAD-DELIBERATION.md`, `.agents/skills/INDEX.md`, `scripts/test_agy_skill_memory_git_cycle.py`.
- 분석/증거 모드: 제품·스크립트 수정 0, Gradle 0, 서버 재시작 0, 유료 API 0, 비밀 파일 열람 0.

## 검증된 근거

### 1. 단일 소유 구조 — positive

- canonical 스킬이 승인 퀴즈 전 루프를 소유한다: `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:17-32`.
- AUTO/ASK_ONCE/HOLD 판정 후 journal 기록 의무도 같은 파일이 소유한다: `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:57-64`.
- always-on 규칙은 루프 전문을 복제하지 않고 canonical 스킬 경로와 판정 형식만 가리킨다: `docs/agents-rules/DEMO1-VIBE-SELFASK-JUDGE-AUTO.md:4-6`.
- deadline/scope 규칙도 기존 절차로 canonical Self-Ask 스킬을 가리킨다: `docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md:19`.
- 얇은 Desktop 연결 스킬은 “single canonical owner”를 선언하고 Self-Ask를 `demo1-vibe-selfask-judge-auto`에 위임한다: `.agents/skills/adapt-antigravity-development/SKILL.md:8,12`.
- 261개 skill/rule 문서 스캔(inline `python -B -` -> exit 0)에서 루프 제목 `## The loop (mandatory before any user-facing ASK)`는 canonical 파일 1곳에만 있었다: `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:17`.
- 같은 스캔에서 영어 루프 직렬 표기는 `adapt-antigravity-development`에 1회 있지만, 그 줄은 “복제하지 말라”는 금지 문장이다: `.agents/skills/adapt-antigravity-development/SKILL.md:12`.

### 2. 링크/경로 실측 카운트

- 워크스페이스 skill 문서 수: 59 (`Get-ChildItem .agents\skills -Directory ...` -> exit 0).
- 대상 3파일 Markdown 링크: 9개 중 missing 0 (inline `python -B -` reference inventory -> exit 0).
- 대상 3파일의 명시적 `.agents/skills/<slug>/SKILL.md` 참조: 3개 중 missing 1 (같은 inventory -> exit 0).
- 삭제 스킬 존재 확인: `positive-negative-neutral-judge`, `demo1-stepwise-ask-report`, `demo1-triad-deliberation`, `demo1-deadline-scope-guard`, `demo1-codex-selfask-triad`는 모두 MISSING; `demo1-vibe-selfask-judge-auto`와 `adapt-antigravity-development`는 EXISTS (`Test-Path` 배치 -> exit 0).
- 입력 파일 SHA-256은 `Get-FileHash` -> exit 0으로 확인: canonical Self-Ask `41e337cf...82be`, adapt `9a7ee1c6...4206`.

### 3. 대상 파일 안의 깨진 참조

- `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:3`은 broad deliberation을 `demo1-triad-deliberation`에 연결하지만 `.agents/skills/demo1-triad-deliberation/SKILL.md`는 존재하지 않는다.
- 같은 파일 `:13`은 실존하는 `docs/agents-rules/DEMO1-TRIAD-DELIBERATION.md`로 연결되므로 Markdown 링크 자체는 깨지지 않았지만, frontmatter의 plain skill token은 여전히 삭제된 스킬명이다.
- `docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md:71-73`은 스킬 진입을 `.agents/skills/demo1-deadline-scope-guard/SKILL.md`로 안내하지만 해당 디렉터리는 없다. 실제 CLI와 테스트는 각각 `scripts/deadline_scope_guard.py:1-25`, `scripts/test_deadline_scope_guard.py:1-6`에 존재한다.

### 4. 연결 문서/인덱스의 추가 깨진 참조 — counterexample

- 대상 파일이 가리키는 `docs/agents-rules/DEMO1-TRIAD-DELIBERATION.md:4`도 `$demo1-triad-deliberation`과 `.agents/skills/demo1-triad-deliberation/SKILL.md`를 안내하지만 그 스킬은 없다. 따라서 `:13`/`:19`의 Markdown 링크 생존과 실제 라우팅 가능성은 다르다.
- `.agents/skills/INDEX.md:17-26`은 missing `demo1-stepwise-ask-report`를 `status: active`로 유지한다.
- `.agents/skills/INDEX.md:47-55`는 missing `demo1-triad-deliberation`을 `status: active`로 유지한다.
- `.agents/skills/INDEX.md:142-150`은 missing `demo1-codex-selfask-triad`를 `status: active`로 유지한다.
- `.agents/skills/demo1-stack-fit-pushback/SKILL.md:42-44`은 canonical Self-Ask로 정상 위임하면서도 challenger 축을 missing `demo1-codex-selfask-triad`로 연결한다.
- focused missing-slug unique-line scan(inline `python -B -` -> exit 0)은 `.agents/skills/*/SKILL.md` + `docs/agents-rules/*.md`에서 12개 고유 라인을 찾았다: positive-negative-neutral-judge 2, stepwise 1, triad 6, deadline-scope-guard 1, codex-selfask-triad 2.

## 한계 / NOT_RUN

- 기존 회귀 테스트는 Markdown 상대 링크가 디스크에 존재하는지만 검사한다: `scripts/test_agy_skill_memory_git_cycle.py:324-330`. frontmatter/plain skill token이나 INDEX의 `status: active` 정합성은 검사하지 않는다.
- 같은 테스트의 단일 소유 검사는 adapt가 canonical 이름을 포함하고 journal 문자열을 포함하지 않는다는 수준이다: `scripts/test_agy_skill_memory_git_cycle.py:332-335`. 본 점검은 이를 파일 읽기와 문자열 스캔으로 확인했지만 테스트 자체는 실행하지 않았다(NOT_RUN — 분석 전용, 출력 오염 방지).
- 실제 라우터/Desktop loader가 삭제 스킬명을 어떻게 처리하는지는 NOT_RUN — 런타임 호출 없이 정적 파일만 확인했다.
- `.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md`, `docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md` 실제 수정은 NOT_RUN — 이번 worker의 허용 쓰기 경로 밖이다.

## 실행 권고 (후속 구현자용)

1. `demo1-triad-deliberation`을 복구할 계획이 없다면 canonical Self-Ask frontmatter `:3`과 `DEMO1-TRIAD-DELIBERATION.md:4`를 실존 규칙 문서/절차 기준으로 정리한다.
2. `DEMO1-DEADLINE-SCOPE-JUDGMENT.md:71-73`은 missing skill 진입 대신 `scripts/deadline_scope_guard.py`와 `scripts/test_deadline_scope_guard.py`를 직접 가리키게 정리한다.
3. `.agents/skills/INDEX.md`의 missing active 항목(`demo1-stepwise-ask-report`, `demo1-triad-deliberation`, `demo1-codex-selfask-triad`)을 retired/redirect로 표시하거나 실제 스킬을 복구한다.
4. `scripts/test_agy_skill_memory_git_cycle.py:324-335`에 Markdown 링크 외 `.agents/skills/<slug>/SKILL.md` plain/path token 존재 검사를 추가해 이번 반례를 고정한다.
