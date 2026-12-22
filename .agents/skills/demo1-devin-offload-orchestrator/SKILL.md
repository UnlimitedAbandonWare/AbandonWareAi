---
name: demo1-devin-offload-orchestrator
description: "Use when Sol 6.2/Codex offloads scoped code, docs and tests through the managed Devin Free queue, live admission and exact-ID verification."
---

# demo1 Devin Offload Orchestrator

첫 번째 Sol 6.2가 우선순위·설계·파일 범위와 인수 기준을 정한다. Devin은 독립 탐색·재현·구현·테스트를 맡고, 두 번째 Sol 6.2가 집중 검증·통합 및 최종 품질 판정을 맡는다. 20기는 최대 슬롯 상한이며 의존성이 풀리고 서로 겹치지 않는 작업만 관리형 큐에 제출한다. 상세 3–5단계·`advance` 재개 계약은 [references/fleet-workflow.md](references/fleet-workflow.md), JSON 스키마는 [references/offload-patterns.md](references/offload-patterns.md)를 따른다.

Skydive `[SD접수] 상태 조회`에서는 아래 운영 절차를 시작하지 않고 [저장된 저널 조회](../demo1-skydive-intake/status.md)만 따른다. `devin_sub_status`의 단건·무인자 조회와 `devin_sub_result`는 `tick`을 호출할 수 있고, 단건은 전달 기록을 다시 저장할 수 있다. MCP `devin_sub_results_batch`와 CLI `collect-results`도 단건 결과를 반복 호출한다. 정확한 ID 목록을 받는 `batch_status`·`batch_result`는 큐를 진행하지 않지만 프로세스 상태까지 확인할 수 있다.

## Entry Points

- 소규모(≤3): `scripts/devin_offload_cli.py` (`devin_sub.py` `delegate`/`status`/`result` 래퍼).
- Fleet(≤20, claim 추적): `scripts/devin_fleet_orchestrate.py` (`validate --preflight-reuse`/`launch`/`status`/`finalize`/`reallocate`/`advance`). Edit 작업의 `allowed_paths`를 `central_exec_coordinator.py`로 claim-edit하고 manifest를 남기며, `--auto-route`가 `scripts/devin_orch_router.py`로 priority·difficulty·model을 채운다.
- `--devin-sub PATH`는 `launch`/`status`/`finalize`/`reallocate`만 지원한다. `validate`와 `advance`는 이 인자를 받지 않으므로 전달하지 않는다. SWE-2.1 Free 정책 게이트는 repo 밖의 `C:/Users/nninn/grokbot-tools/devin-dispatch/swe21_policy.py`다(repo-local `scripts/swe21_policy.py` 없음).
- 사전 5단계 중복·재개·흔적·충돌 판정 및 로컬 세션 인사이트: `scripts/orch/devin_session_hub.py` (`preflight`/`search`/`events`/`insights` 또는 MCP `agy_turn_cockpit(focus="devin:preflight:<goal>")`) 및 교차 이력 조회 `scripts/orch/execution_lineage.py` (`query`/`harvest`).

## When

- 서로 겹치지 않는 편집 범위의 반복 작업을 검증·위임·배치 폴링·종료 정리로 일괄 처리할 때.
- 쓰지 않음: 단일 파일 로컬 수정·단일 Windows env 등록(`DEMO1-LOCAL-QUICK-TASKS`), 앱 소스 쓰기 전 `three-way-preflight` 대체, 최종 완료 판정(Codex/Sol-2 검수 레인 담당).

## Core Steps (1–2; Steps 3–5 in `references/fleet-workflow.md`)

1. 작업을 spec 목록으로 분해한다. Spec에는 `goal`, `acceptance`, `allowed_paths`, `access`, `worker`, `priority`, `difficulty`를 넣는다. `model`은 `auto` 또는 현재 관리형 Free 모델을 지정한다. 정책 만료나 공급자 대기 시 같은 작업 ID와 검사 결과를 보존한다.
2. 계획 검증 및 위임:
   - ≤3개·claim 불필요: `python -B scripts/devin_offload_cli.py plan-check --plan plan.json` -> `delegate --plan plan.json`
   - ≤20기 fleet: `python -B scripts/devin_fleet_orchestrate.py validate --plan plan.json --auto-route` -> `launch --plan plan.json --auto-route --manifest m.json` (`data/agent-handoff/devin-fleet/<fleetId>.json` 생성, edit 작업별 file-disjoint claim 획득).
   - 3–5단계(무료 프로모션·쿨다운 규칙, MCP/CLI 배치 폴링, `finalize`/`reallocate`/`advance`): [references/fleet-workflow.md](references/fleet-workflow.md) 참고.

## Do Not

- `devin_sub` 가드를 우회·복제하거나 새 orchestration 프레임워크·대기열을 만들지 않는다.
- `allowed_paths`가 겹치는 두 edit 작업을 같은 배치에 넣지 않는다.
- `.env`/비밀값/키/git 경로/`..`를 `goal`/`context`/`allowed_paths`에 넣지 않는다.
- `401`/`403`/`429` 재시도, git writes, result 외 쓰기, 포트 직접 조작 금지.
- Devin `DONE` = 실행 완료일 뿐 acceptance `PASS`가 아니다 — `accepted`와 Sol-2 증거로 판정하며, 단순 등록(`registered`/`PENDING`)을 `started`/`completed`와 혼동해 보고하지 않는다.
- 역할 적합성(`devin_orch_router.recommend_executor_role`): 보호 경로(`safe_service_port_ctl.py` 등), 교차 계약 통합, 독립 검증, 또는 Devin 큐 포화·저하(`degraded=True`/`pending>=40`/`cap<=1`) 시에는 SOL 6.2(`gpt-6.2-sol`)로 동적 배정하고, 정상 큐의 Devin 워커는 타임아웃 방지를 위해 워커당 `allowed_paths <= 3` 단일 모듈 단위로 분할한다.

## SSOT & Tests

- 스키마·subcommand 계약: [references/offload-patterns.md](references/offload-patterns.md) · `references/fleet-commands.md`
- 라우팅 SSOT: `docs/agents-rules/DEMO1-ROUTING-TABLE.md` §F, `scripts/devin_orch_router.py`, `scripts/devin_fleet_orchestrate.py`, `scripts/devin_fleet_parallel_ext.py`
- 테스트: `python -B -m unittest discover -s scripts -p "test_devin_*.py"`
