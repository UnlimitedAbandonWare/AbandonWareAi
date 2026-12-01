# DOT-RUNBOOK (2026-10-12) — dot의 재시작·적용·보고 고정 순서

대상: dot(지시·검증 담당). 목적: 밤샘 정지를 만든 5가지 습관을 도구로 막는다.

## 재시작 전 (D1·D2)
1. `python -B scripts\runtime_launcher_classify.py`
   - MAIN_LAUNCHER = 정상 운영 런처 → 충돌 아님, HOLD 금지.
   - NONE = 비어 있음. SECOND_INSTANCE/FOREIGN_RESTART = 기다림(exit 3). UNKNOWN = exit 2.
2. `python -B scripts\restart_approval.py check --task <id>` (선택사항 — 10/22 재시작 자유화로 토큰 없이 진행 가능)
   - VALID → 재질문 없이 진행, 끝나면 `consume --task <id>`(토큰 있는데 묻는 것 = 규칙 위반).
   - NO_TOKEN/EXPIRED/EXHAUSTED → 토큰 없이 바로 진행 가능(재시작 자유); 절차를 쓸 경우에만 사용자 1회 `grant --task <id>`.

## 적용 (D3)
3. `$demo1-dev-reload` 절차(DevWatch/ForceRestart)로 반영한다.
   격리 검증 패치는 `python -B scripts\safe_apply_patch.py --patch <diff>` 만 사용 —
   전체 파일 덮어쓰기 금지(충돌 시 exit 3, 파일 불변). base가 바뀌었으면 STALE_BASE 확인 후 재검증.

## 준비 확인
4. `python -B scripts\model_default_probe.py --ready` → NOVA_READY=READY 일 때만 "테스트해도 됩니다".

## 보고 (D4·D5)
5. `python -B scripts\deploy_stage_report.py <파일...> [--session <id>]`
   - STAGE 단어만 쓴다: PREPARED / SOURCE_APPLIED / SERVED / DEVICE_CONFIRMED.
   - "아직/미적용" 금지 — 표의 STAGE를 그대로 옮긴다.
   - 세션 수치는 `--session`이 있을 때만; 없으면 GLOBAL_ONLY로 표시하고 전역 수치를 기기 것처럼 말하지 않는다.

## dot에게 보내는 한 줄
`docs\agents-rules\DOT-RUNBOOK.md 읽고, 재시작·적용·보고는 이 순서와 도구로만 해. MAIN_LAUNCHER는 충돌이 아니고, 승인 토큰이 있으면 다시 묻지 마.`
