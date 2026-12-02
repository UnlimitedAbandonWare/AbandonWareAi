# agent-run launcher (pointer)

PowerShell/Python/스크립트 실행이 ExecutionPolicy·cp949·PATH·cwd 드리프트로
실패하면 통합 런처를 경유한다:

    C:\Users\nninn\grokbot-tools\agent-run\agent_run.cmd [-Cwd dir] <cmd> [args...]

- `.ps1`(Bypass) `.py`(UTF-8) `.js/.cjs`(node) `.cmd` 자동 분기, cwd = demo-1 src 고정.
- env 변경은 그 프로세스 트리 안에서만 — setx/사용자 env/레지스트리 변경 없음.
- 실행 로그: `grokbot-tools\agent-run\logs\agent_run_YYYYMMDD.log` 1줄 기록.
- 바이브 DB 읽기: `AWX_DB_VIBE=1` 또는 `db_agent.py --vibe` — 락이면 스냅샷
  사본 레인 시도 후 기존 live/locked 동작으로 퇴행, apply는 백업 + 테이블 허용
  목록 완화(금지 DDL 그대로).
