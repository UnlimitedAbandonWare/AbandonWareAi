---
name: demo1-session-friction-audit
description: "Use when asked to quantify Codex session friction, efficiency, or doc-read stats — run the one-shot bounded telemetry scripts (codex_efficiency_audit, codex_session_friction, codex_session_read_stats) instead of ad-hoc repeated loops · 세션 마찰 감사"
---

# Codex 세션 마찰·효율 1회 감사

세션 friction·efficiency·read 지표 요청은 즉석 반복 호출(3일 friction 40회 사례) 대신 아래 bounded 스크립트를 요청당 1회 실행하고 집계 결과만 보고한다.

## 표준 1회 절차

1. `python -B scripts/codex_efficiency_audit.py --days <N> --max-files 24 --json --out <task>/efficiency.json` — top 반복 스크립트·실패 클러스터·토큰 낭비·offload 후보를 한 리포트로 묶는다(내부에서 friction·read_stats·uaw를 in-process 재사용).
2. friction 세부가 따로 필요할 때만 `python -B scripts/codex_session_friction.py --days <N> --pretty`.
3. 문서 읽기 지표가 따로 필요할 때만 `python -B scripts/codex_session_read_stats.py --days <N> --top 15 --json`.

`--days`는 사용자가 창을 주면 그 값, 없으면 스크립트 기본값(3일/7일)을 쓰고 적용된 창을 보고에 명시한다. 루프·폴링·재실행 금지; 1번이 이미 묶은 지표를 같은 창에 다시 돌리지 않는다.

## 보고 규칙 (session-evidence-analysis와 동일)

- `AWX_SESSION_ANALYSIS_DISABLE=1`이거나 사용자가 metrics 스킵을 원하면 스캔하지 않고 그 사유만 기록한다.
- 집계 수치만 보고한다: counts·비율·구조화된 failure class. 원문 프롬프트/응답·세션 ID·raw rollout 경로는 로컬에 둔다.
- 분모·창·커버리지(eligible/selected/read, tail cut, invalid record)를 함께 쓴다. coverage가 빠지면 미검증이다.
- 401/403/429나 스크립트 부재는 재시도 0, `NOT_RUN`+사유로 남긴다.

지표 뜻·플래그·출력 스키마·장애 분류는 [references/metrics-guide.md](references/metrics-guide.md)를 따른다.
