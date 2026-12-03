<!-- moved-from: AGENTS.md L78-L83 sha256=2025a6feb16ba882bafd88ebe868aa852a95aba5f31bb092f02138f2bcaaf5f0 movedAt=2026-10-04T02:47:32.936911+00:00 -->
<!-- BEGIN DEMO1-CODEX-GOAL-INTAKE-CONTINUE -->
## Codex goal intake ≠ Done
- `$demo1-codex-goal-intake-continue` (`.agents/skills/demo1-codex-goal-intake-continue/SKILL.md`): goal-objective/첨부 PASTE 읽기는 intake. Done은 구현·검증 증거만; 등록 목표 제목은 구현 결과이지 "파일 읽기"가 아니다.
- 첨부 전체 읽기·분류는 `$demo1-attachment-coverage` (`docs/agents-rules/DEMO1-ATTACHMENT-COVERAGE.md`): manifest→전부 열기→verdict 표, 구현은 지시서 범위만.
- Completion claims that only assert reading goal-objective (`목표 파일 읽기 완료`, `read the goal … done`) are rejected by `demo1_goal_switch_barrier.py reject-complete` (exit 5).
- 네이티브 Goal 등록은 사용자가 명시적으로 요청하고 설치된 세션이 Goal 기능을 지원할 때 적용한다. `get_goal`이 제공되는 환경에서는 먼저 현재 스레드의 상태를 조회한다. 이후 검증 가능한 완료 조건과 다음 행동을 같은 작업 체크포인트에 연결한다. [장기 실행 경로](DEMO1-CODEX-LONG-LOOP.md#실행-경로-선택)
- 미완료 Goal과 현재 요청이 일치하면 기존 Goal을 이어 간다. 다른 목표로 전환할 때 기존 체크포인트와 영수증을 보존하고 사용자가 지정한 중단·전환 상태를 적용한다. 완료 상태는 실제 수락을 모두 확인한 뒤 기록한다.
- `python -B scripts/demo1_goal_switch_barrier.py check-goal`은 읽기 전용 판단을 반환한다. 호환 라벨 `UPDATE_EXISTING`은 현재 Goal과 요청을 대조해야 하는 상태다. 등록 충돌 시 이 조회 경로를 사용한다. `CREATE_NEW`는 충돌 없는 등록 후보이며 사용자 요청과 설치 기능을 함께 확인한다.
<!-- END DEMO1-CODEX-GOAL-INTAKE-CONTINUE -->
