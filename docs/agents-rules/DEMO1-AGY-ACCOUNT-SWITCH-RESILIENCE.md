# Antigravity 인증·접근·한도 중단 (2026-12-01)

Agy-Auth.bat과 scripts/agy_auth_switch.ps1은 폐기된 진입점이다. 프로젝트와 외부 도구는 Antigravity 자격 증명 저장소를 추출·복제·복원하거나 계정을 자동 전환하지 않는다. 사용자의 인증 관리는 공식 Antigravity 화면과 CLI가 담당한다.

401, 403 또는 429를 관측하면 기존 실행과 오류 근거를 보존한다. 같은 요청 재실행, 계정 회전, quota 영수증 기반 재활성화를 금지한다. 미완료 작업은 기존 관리 Devin 또는 Codex/SOL 레인으로 배정하고 원래 결과를 보존한다.

[Google FAQ](https://antigravity.google/docs/faq) · [CLI 인증](https://antigravity.google/docs/install)
