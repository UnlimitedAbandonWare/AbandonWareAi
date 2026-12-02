<!-- 진입 요약은 docs/agents-rules/DEMO1-ENTRY-CARD.md (2026-10-18 add-only pointer) -->
# DEMO1-CODEX-PLAN-SKILL-START (T1, Grok Bot 2026-10-18)

측정 근거: 2026-10-14~18 rollout 8개 세션 전부 `update_plan` 호출 0회. SKILL.md는 읽지만(세션당 4~50회 언급) 계획/진행 표시가 없어 사용자가 진행 상황을 볼 수 없음.

## 세션 시작 규칙 (Desktop·IDE·`codex exec`·subagent 공통)
1. 3단계 이상 작업이면 첫 도구 호출 전에 3~7단계 계획을 만든다. Desktop/IDE(app-server): `update_plan`으로 만들고 단계마다 상태(in_progress/completed)를 갱신. headless `codex exec`(dispatch): update_plan 도구가 없다(2026-11-01 검증) → 첫 메시지에 `PLAN:` 줄 + `- [ ] step` 3~7줄, 진행 시 `PLAN UPDATE: step N done`. session_summary.log 의 plan= 이 이 블록을 센다.
2. 관련 스킬은 `.agents/skills/INDEX.md`에서 이름으로 고른 뒤 해당 SKILL.md **1개씩만** 읽는다. 같은 SKILL.md를 한 세션에서 다시 통째로 읽지 않는다.
3. goal objective 파일이 주어지면 처음에 1회 읽고, Acceptance 항목을 plan 단계로 옮긴다. 이후 재독 대신 plan을 갱신한다.
4. 마지막 메시지 첫 줄: `RESULT: PASS|PARTIAL|BLOCKED — <한 줄 요약>`.
## 추가 (2026-10-18 14:52, 측정)
- 실제 SKILL.md 읽기(도구 호출 기준): 10/12 23:07 세션 111회/고유 32개(work-ledger·three-way-preflight 각 10회), 10/13 58회/25개. 최근 exec 세션은 1~5회로 양호.
- 같은 SKILL.md 재독 금지: 처음 읽을 때 필요한 절차를 plan 단계에 요약해 두고, 이후에는 그 요약을 쓴다. 압축(compaction) 뒤에만 1회 재독 허용.
- 검증: dispatch 실행마다 `C:\Users\nninn\grokbot-tools\codex-dispatch\logs\session_summary.log`에 plan/skillReads 한 줄이 남는다.