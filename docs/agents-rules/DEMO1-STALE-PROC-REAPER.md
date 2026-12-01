# DEMO1-STALE-PROC-REAPER

- 10~20시간(설정 `window_min_h`~`window_max_h`)·유휴 판정을 통과한 고아/일회성 잔여 프로세스만 `scripts\stale_proc_reaper.ps1`이 정리한다. 기본은 `-DryRun`, 실제 종료는 `-Apply`(예약 작업 `Demo1-StaleProcReaper`, 로그온+PT10H, RunLevel Limited).
- 보호(항상 우선): 18180·7474·7687·11434·11435·443·80 LISTEN PID와 조상, Caddy·Ollama·Neo4j·Grok Bot·Codex·Devin 이름/명령줄 PID와 후손, `var\live-test\active.json` 소유 PID, live lease 18190~18199, 자기 자신+조상, 비-현재-사용자 프로세스.
- 기록은 삭제가 아니라 `var\_archive\<yyyymmdd>\` zip 이동(7일 회전). `data\agent-handoff`·ledger·journal·STATUS/EVIDENCE·.secrets·DB·데이터셋은 절대 대상 아님(deny 패턴).
- 안전장치: `-Apply` 전후 `health_url` 확인, 사후 실패 시 `var\stale-proc-reaper\DEGRADED` 플래그 생성 후 이후 회차 자동 DryRun 강등(사용자가 플래그 삭제 시 복귀). 설정 SSOT: `configs\stale-proc-reaper.yaml`.
