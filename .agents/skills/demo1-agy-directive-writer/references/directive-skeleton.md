# demo1-agy-directive-writer — directive-skeleton

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## 5. Write the directive (Korean, paste-ready; skeleton in references/directive-template.md)

Grok Bot 앱 규격 차이(2026-10-02 인계 팩, `references/grokbot-current/HANDOVER.md` §4;
단 팩의 다수 태그 기본 세트는 AGENTS.md Skill And Prompt Routing의 단계당 primary 하나가
이긴다 — 2026-10-02 skill-harmony 계약으로 폐기):
- `[ANTI-STOP]`은 위·아래 두 군데 둔다(맨 위 + 맨 아래).
- 섹션 순서 고정: 0 한 줄 목표 → 사실(KST 시각 포함) → 공통 규칙 → 항목(DV/WP) →
  HOLD → ASK_ONCE(기본값 포함) → 절대 금지 → Acceptance(미실행은 NOT_RUN+사유) → 보고 형식.
- **Devin 지시서**:
  - 첫 줄 `@skill` 줄은 **주제별로 고른 2~5개**만 쓴다. 맨 앞이 primary(이번 일을 실제로 하는 스킬), 나머지는 안전·기록용. `.agents\skills\<이름>\SKILL.md`가 실제로 있는 것만(Test-Path), `@SKILL.md` 같은 가짜 태그 금지. (2026-10-07 교체: 예전 "표준 18개 고정 헤더"는 정리·설정 작업에도 Meta Display·RAG 스킬 11개를 붙여 primary가 흐려졌다 — 이 문서 아래 SKILL_SCATTER 규칙과도 모순이었음.)
  - 고르는 예: 정리/삭제 → `@demo1-copy-residue-cleanup` · 앱/도구 설정 → `@demo-1-agent-config-repair-brief` · Codex 옆 조수 → `@demo1-devin-source-orchestrator` · Display → `@meta-rayban-display` · RAG/검색 → `@rag-search-diagnosis`. 공통으로 붙여도 되는 것: `@objective-executor`, `@safe-source-edit`. 이름은 쓰기 전에 Test-Path로 확인.
  - ### DEVIN_MISREAD_GUARD (2026-10-07, Devin 세션 요약에서 확인된 오독)
    1. 실행자 줄 필수: 제목 바로 아래 `실행자: DEVIN (이 지시서를 직접 수행)`. 다른 에이전트 몫(Codex 구현, Devin 감시 등)이 섞이면 그 절 제목에 `[DEVIN은 하지 않음: CODEX 몫]`을 붙인다. 근거: buttery-saxophone(10-07 09:41) — Codex 구현 지시서 안의 "Devin 판정" 절 때문에 Devin이 구현 대신 감시만 하고 NOT_STARTED로 끝남.
    2. 정리·삭제 WP는 저장소 자체 도구의 분류를 먼저 돌려 그대로 인용한다(`scripts\copy_residue_cleanup.py plan`, `Safe-Cleanup.bat` WhatIf, `scripts\prune_build_artifacts.ps1` dry-run). 72h 규칙·보호 목록을 건너뛰는 "즉시 삭제"를 쓰지 않는다. 근거: PASTE_DEVIN_extra-gradle-cleanup(10-07) — 72h 안 폴더를 Remove-Item으로 바로 지우라고 씀, 경로 출처(%USERPROFILE% 사본 여부)도 미확인.
    3. 공통 규칙은 포인터(`COMMON_RULES: … 참조`)만 두지 말고 이번 일에 걸리는 금지 3~6줄을 본문에 직접 쓴다(Devin이 포인터 파일을 안 열고 지나간 사례 대비).
    4. Acceptance에 "diff 0 / 해시 동일"을 쓰지 않는다. "이 세션이 보호 대상에 쓴 횟수 = 0, 다른 세션 변경은 EXTERNAL_DRIFT"로 쓴다(공유 트리라 거짓 FAIL).
    5. 숫자·원인은 직접 잰 것만 사실 절에 쓰고, 추측은 "확인 필요"로 표시한다.
  - 첫 명령 `Set-Location C:\AbandonWare\demo-1\demo-1\src`, 보고는 `외부 API:` 줄로 시작.
- **Codex 지시서**: 첫 줄은 `$skill` 줄 — resolved primary 하나(+ 독립 필요 시 보조 ≤1),
  고정 세트 나열 금지. Codex는 목표 파일만 읽고 멈추는 버릇이 있어 [ANTI-STOP]이 필수.
Fragmentary user ideas go through `references/idea-burst-rubric.md` first:
3-hypothesis burst → adversarial check → triad deliberation → THE ONE mapped
into the skeleton. A fully specified brief skips the burst and verifies directly.
Must contain: goal (1 sentence) · live facts with timestamps · baseline sha12 table ·
lease steps · WPs ≤ 5 · one executable focused RED check per WP matched to the target's
file kind — JVM source → `.\gradlew.bat :test --tests <FQCN> --no-daemon --console=plain; "exit=$LASTEXITCODE"`,
script/validator → its existing `python -B scripts/test_*.py` entry, doc-only → the real
validator/lint or link check; never a token Gradle run ·
multi-session build rules only when a WP actually compiles (AWX_SPLIT_BUILD_OUTPUTS=1, AWX_BUILD_HOST_ID, focused only, no clean/full test) ·
no commit/push/add -A · no secrets · no live paid calls beyond an approved budget ·
legit end states (DONE_OFFLINE / ALREADY_COVERED / BLOCKED_LEASE / NOT_RUN_ENV / APPROVAL_REQUIRED) ·
loop (self-fix ≤ 3 → finite stop: hand off to the task's explicitly granted owner via
FOR_<owner>, or ASK — roles are the default convention, not fixed routing) ·
AUTO for local reversible in-contract work · ≤ 6 user decisions, each with a recommended value.
Verify every FQCN/path/script you cite exists (Test-Path / Select-String) before writing it.


### 스킬 생성·개편 WP — Skill Pack 등급 (2026-10-05)
- WP가 `.agents/skills/` 스킬을 만들거나 개편하면 등급 S/M/L을 먼저 고르고
  `docs/agents-rules/DEMO1-AGY-SKILL-PACK.md`의 최소 산출표를 지시서
  § SKILL_PACK 칸(template §4-1)에 옮긴다. "스킬 만들어"는 **M이 기본** —
  SKILL.md 단독 산출 WP는 pack check FAIL이다.
- 저장 전 `python -B scripts/agy_skill_pack_check.py --brief <파일>`:
  WARN 이하여야보낸다. `@skill` 5개+ 나열에 primary 불명이면
  `SKILL_SCATTER` FAIL — companion은 태그 산포가 아니라 파일 산출이다.


### 채팅 HOLD/검증 보류 지시서 체크 (2026-10-05 실수 재발 방지)
- `applyEvidenceReleasePolicy`(근거 0 → 공개)와 `applyFinalVerificationReleaseGate`(검증 결과)를 분리해 적는다.
- fail-soft/unknown(`markFailSoft`·`outcomeKnown=false`)은 "검증 실패"가 아니라 판정불능 — Codex 지시서에 `verification_unknown_release`(본문 유지·releaseAllowed=true·knowledgeWriteAllowed=false) 계약이 빠지면 반려. 상세 `docs/agents-rules/DEMO1-EVIDENCE-ZERO-RELEASE.md` fail-soft 절.
- dot의 최종 사용자 지시서만 Downloads + `scripts/brief_save.py` 경로로 저장 — `src\agent-prompts\...\BRIEF.txt` 사본 금지, Devin용 lint 규격으로 Codex 브리프를 재저장하지 않는다.
