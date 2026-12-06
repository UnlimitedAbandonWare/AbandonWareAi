# SOL-1 Report (`agy-skill-mem-git-20261206`)

- Thread ID: `01a24acc-afb5-7741-b94b-fdfdf04a56b9`
- Session Dir: `C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-190057-exec-9kvhjxsw`
- Requested / Observed Model: `gpt-6.2-sol` / `gpt-6.2-sol`
- Effort: `high`
- OK / Elapsed: `True` / `124.95s`

---

## 1. 주장

**채택 가능성이 가장 높은 조합은 `work_journal.py` → `task_context.py` → `grokbot_memory_primer.py`입니다.** 같은 `Task-Id`의 목표·담당·검증 상태와 최근 커밋 경험을 작업 시작·재개 시 한 번 읽습니다.  
이전 유사 작업은 `git_experience_recall.py`로 필요할 때 조회하고, Grok 사건 기억은 `grok_to_agy_memory_bridge.py`의 기존 색인에서 검색합니다.  
얇은 `adapt-antigravity-development`는 Desktop에서 이 경로를 안내하고, 승인 판단은 기존 `demo1-vibe-selfask-judge-auto`에 맡깁니다.

## 2. 근거

- **같은 작업 재개:** 승인된 커밋 경로는 `Task-Id` 저널에 `AUTO:committed`와 `AUTO:experience`를 남깁니다. 저널의 인계 추출기는 재사용 패턴·실패 접근·다음 행동을 이미 뽑고, `task_context.py`는 검증 영수증의 SHA-256을 현재 파일과 대조해 `VERIFIED_PASS`와 `STALE_PASS`를 구분합니다. [커밋 기록](C:/AbandonWare/demo-1/demo-1/src/scripts/agent_git_vibe_commit.py:613) · [저널 인계](C:/AbandonWare/demo-1/demo-1/src/scripts/work_journal.py:765) · [현재성 판정](C:/AbandonWare/demo-1/demo-1/src/scripts/task_context.py:120)
- **유사 작업 탐색:** 프라이머의 T2는 현재 최신순입니다. 목표·경로가 주어졌을 때 관련 항목을 우선하고, 미지정 시 최신순을 유지하는 변경이 작습니다. Git 회상은 이미 경로·키워드·현재성으로 순위를 매깁니다. [프라이머 선택](C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:166) · [회상 순위](C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:214)
- **Desktop 연결:** 브리지는 `always_on`에 과거 토픽과 최대 6개 세션을 넣고, 기존 색인과 `search`도 제공합니다. 상시 규칙에는 회상 전용 경고와 조회 입구를 두면 됩니다. 공통 Self-Ask는 판정을 같은 저널에 기록하는 계약이 이미 있습니다. [브리지](C:/AbandonWare/demo-1/demo-1/src/scripts/grok_to_agy_memory_bridge.py:427) · [Self-Ask](C:/AbandonWare/demo-1/demo-1/src/.agents/skills/demo1-vibe-selfask-judge-auto/SKILL.md:57)

## 3. 반대 근거와 비용

프라이머는 이미 `git status`를 호출합니다. 여기에 전체 회상을 붙이면 Git 이력 조회와 미캐시 SHA별 조회가 추가됩니다. 작은 Markdown·text 예산에서는 후미 절단으로 핵심 가드와 조회 입구가 잘릴 수 있습니다. 저널 인계 추출기는 `Acceptance`를 구조화하지 않으므로, 수락 상태는 `task_context.py`의 검증 영수증에서 가져와야 합니다. [프라이머 Git 호출](C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:142) · [회상 비용](C:/AbandonWare/demo-1/demo-1/src/scripts/git_experience_recall.py:114) · [후미 절단](C:/AbandonWare/demo-1/demo-1/src/scripts/grokbot_memory_primer.py:305) · [저널 필드](C:/AbandonWare/demo-1/demo-1/src/scripts/work_journal.py:106)

## 4. 적용 조건과 결정 검사

1. **귀속:** 정확한 `Task-Id`와 대상 경로가 있으면 같은 작업의 저널부터 읽습니다. 공유 다이제스트상 세션은 `unbound`이며, 지정된 로컬 경로에 어댑터 파일은 없었습니다. Desktop 로딩과 실제 채택률은 미확인입니다.
2. **채택:** 다음 실제 Desktop 재개 작업 1건에서 기존 프라이머와 후보를 비교합니다. 최신 무관 기록보다 오래된 관련 반례를 먼저 회수하고, 그 반례가 다음 행동이나 검증을 바꿨는지 저널에서 확인합니다.
3. **회귀:** 같은 비교에서 작은 출력 예산에도 목표·담당·반례·다음 행동이 남는지, 시작 시 추가 Git 이력 조회가 0건인지, 대상 파일 변경 시 이전 PASS가 `STALE_PASS`로 표시되는지 확인합니다.

`LOOP_CHECKS: 4/4`
