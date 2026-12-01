---
name: demo1-relay-collector
description: "Use when a task involves relay collector inspection or diagnostics. Not for tasks outside that trigger. · 릴레이 수집기"
---
# demo1-relay-collector

에이전트 산출물(Devin/Codex/Grok CLI/Antigravity/Grok Bot)을 수집·중복제거·
역할별 큐·지시서화·상태판·종료하는 stdlib 도구 `scripts/relay/`를 쓸 때 사용.
에이전트 교체는 `configs/relay/agents.yaml` 편집만으로 한다.

## When

- 여러 에이전트의 보고/로그를 한 큐로 모으거나, 담당 에이전트를 바꿀 때.
- `python -B -m scripts.relay ingest|triage|status|brief|close` 운용.
- 같은 목표 PARTIAL 3회 자동 종료·에스컬레이션 규칙을 적용할 때.

## How

- 일일 루틴·어댑터 교체법·문제 대처: `docs/runbooks/DEMO1-RELAY-COLLECTOR.md`.
- 설정: `configs/relay/agents.yaml`(JSON 호환, stdlib json). roles→adapter,
  adapters→output_globs/handoff/brief_agent_tag, hot_files→소유 역할.
- 상태: `data/agent-relay/`(git 제외 런타임) — inbox.jsonl, queue.jsonl
  (awx.orch.ticket.v1 호환 필드), closes.jsonl, BOARD.md, briefs/.
- 재사용(재구현 금지): brief_lint.py, devin_queue.py(load/save),
  scripts.orch.intent.launch_conflicts(lease 판정), scripts.orch.queue.add
  (에스컬레이션 티켓), validate_goal_directive_packets._SECRET_VALUE_RES(마스킹).
- 테스트: `python -B -m unittest scripts.relay.test_relay`.

## Rules

- dispatch handoff는 Preview 명령 기록까지만; 실제 실행은 사람 또는
  handoff.auto_run=true(그래도 Preview). 에이전트 세션 무단 시작 금지.
- devin.md는 `- [ ]` append만; 기존 줄 수정 금지. .env/.secrets 열람 금지.
- Codex 대상 brief에는 가드 예산 조항(신규 가드 ≤1/지시서)이 자동 포함된다.
