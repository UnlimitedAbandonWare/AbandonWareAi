# OAuth 하위 에이전트 (ops/oa-subagent.ps1)

평시에 Codex ChatGPT 로그인(gpt-6.2-sol)으로 하위 에이전트를 띄우는 런처.
- 역할: `judge|reviewer|fixer|explorer` — judge/reviewer/explorer는 read-only, fixer만 workspace-write.
- 순서: `codex login status`(성공 코드+ChatGPT 확인) → `pc_codex_gate.ps1` 슬롯(만석이면 30초 간격 최대 10분 → GATE_TIMEOUT) → `codex exec` → `runs\<ts>_<role>_<id>\meta.json` 기록(동시 실행별 분리).
- 401/403/429/usage limit은 재시도 없이 errorClass만 남기고 종료. 토큰·자격증명 파일은 절대 읽지 않는다.
- `-DryRun`은 실행할 명령줄만 출력하고 아무것도 실행하지 않는다. `-Effort high|ultra`(기본 ultra).

예시:

    powershell -NoProfile -File ops\oa-subagent.ps1 -Role judge -Prompt brief.md -Workdir . -DryRun
    powershell -NoProfile -File ops\oa-subagent.ps1 -Role reviewer -Prompt review.md -Workdir .\src -Effort high
    powershell -NoProfile -File ops\oa-subagent.ps1 -Role fixer -Prompt fix.md -Workdir . -Effort ultra
