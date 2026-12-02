---
name: demo1-devin-offload-orchestrator
description: "Use when Sol 6.2/Codex offloads repeatable scoped code·doc·test tasks to Devin workers — devin_fleet_orchestrate.py validate/launch --auto-route (P0-P3 + swe-2-1-max promo default, legacy swe-2-max/swe-2-flash-max preserved), status/finalize --rollup --sol-digest, reallocate, MCP batch polling · 데빈 위임"
---

# demo1 Devin Offload Orchestrator

첫 번째 Sol 6.2가 우선순위·설계·파일 범위와 인수 기준을 정한다. Devin은 독립 탐색·재현·구현·테스트를 맡고, 두 번째 Sol 6.2가 집중 검증·통합 및 최종 품질 판정을 맡는다. 20기는 최대 슬롯 상한이며 의존성이 풀리고 서로 겹치지 않는 작업만 관리형 큐에 제출한다. 상세 3–5단계·`advance` 재개 계약은 [references/fleet-workflow.md](references/fleet-workflow.md), JSON 스키마는 [references/offload-patterns.md](references/offload-patterns.md)를 따른다.

## Entry Points

- 소규모(≤3): `scripts/devin_offload_cli.py` (`devin_sub.py` `delegate`/`status`/`result` 래퍼).
- Fleet(≤20, claim 추적): `scripts/devin_fleet_orchestrate.py` (`validate`/`launch`/`status`/`finalize`/`reallocate`/`advance`). Edit 작업의 `allowed_paths`를 `central_exec_coordinator.py`로 claim-edit하고 manifest를 남기며, `--auto-route`가 `scripts/devin_orch_router.py`로 priority·difficulty·model을 채운다.

## When

- 서로 겹치지 않는 편집 범위의 반복 작업을 검증·위임·배치 폴링·종료 정리로 일괄 처리할 때.
- 쓰지 않음: 단일 파일 로컬 수정·단일 Windows env 등록(`DEMO1-LOCAL-QUICK-TASKS`), 앱 소스 쓰기 전 `three-way-preflight` 대체, 최종 완료 판정(Codex/Sol-2 검수 레인 담당).

## Core Steps (1–2; Steps 3–5 in `references/fleet-workflow.md`)

1. 작업을 spec 목록으로 분해한다 — 1 spec = 1 concern, `goal`(명령형·파일명, ≥15자), `acceptance`(1–8개 `cmd -> expected`), `allowed_paths`(edit 필수, repo-relative), `access`(`edit`|`read-only`), `worker`(안정 ID), `priority`(`P0`–`P3`), `difficulty`(`low|medium|high`), `model`(`swe-2-1-max`|`auto`; 레거시 `swe-2-max`/`swe-2-flash-max` 호환 유지).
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
