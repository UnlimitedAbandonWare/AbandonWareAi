# GROK-TAKEOVER-RUNBOOK (2026-10-12, devin-grok-takeover-kit-2e59a59f)

Grok 이관 준비 키트 WP9 산출물. 조건부 준비물의 전환·검증·롤백 절차다.
기본 상태: `configs/agent-roles.yaml` 의 `grok_takeover: false` — 이 런북을
읽는 것만으로는 아무것도 바뀌지 않는다.

## 사전 조건 (모두 사용자 작업)

1. Grok Bot 슈퍼세일(67% 할인) 확정.
2. `grok login` 1회 — CLI 인증은 사용자가 수행(에이전트 HOLD).
3. 전환 결정 자체는 사용자 지시로만.

## 전환 순서 (세일 확정 후)

| 단계 | 작업 | 통과 조건 |
|------|------|-----------|
| 1 | `grok login` 후 `grok -p "Reply with exactly: OK" --output-format plain` | OK 응답 |
| 2 | WP8 스모크 재실행: 읽기 전용 과제(18180 /chat 헬스+로그 요약)를 `grok_dispatch.ps1 -DryRun`이 아닌 실행으로 1건 | 응답 수신·근거 로그 존재 |
| 3 | `configs/agent-roles.yaml`의 `grok_takeover: true`로 한 줄 변경 | diff 1줄 |
| 4 | 그림자 운영 1주: Devin 몫 지시서를 PASTE_GROK_*로도 복제 발행하고 결과를 병행 비교 | 아래 실패 기준 미해당 |
| 5 | 판정 후 유지 또는 롤백 | 사용자 결정 |

## 실패 기준 (어느 하나라도 해당하면 롤백 검토)

- 스모크 FAIL — 응답 없음, 인증 오류 지속, 산출물 품질이 Devin 동일 과제 대비 현저히 낮음.
- 같은 목표에서 PARTIAL/HOLD 3회 연속 — ECONOMY §4 무한 재개 방지 규칙과 동일.
- lease·ledger·secret 규칙 위반 관측 1건.

## 롤백

```
configs/agent-roles.yaml: grok_takeover: true  ->  grok_takeover: false
```

한 줄 되돌리면 dispatch-router가 Devin 몫을 즉시 Devin에 되돌린다.
키트(문서·디스패처·스킬·lint 분기)는 그대로 두고 OFF 상태로 보관한다.

## 세일을 못 잡았을 때

- 아무것도 하지 않는다. `grok_takeover: false` 유지, 키트는 보관만.
- PASTE_GROK_* 지시서·grok_dispatch.ps1은 미사용 상태로 남는다(드리프트 감시는
  router_probe NOT_INDEXED와 fk check로 기존 경로 유지).

## 참조

- 역할 SSOT: `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md`
- 갭 표: `docs/agents-rules/GROK-TAKEOVER-GAP.md`
- 실행 규칙: `.agents/skills/demo1-grok-executor/SKILL.md`
- 분기 SSOT: `.agents/skills/demo1-agent-dispatch-router/SKILL.md`
- 플래그: `configs/agent-roles.yaml`
