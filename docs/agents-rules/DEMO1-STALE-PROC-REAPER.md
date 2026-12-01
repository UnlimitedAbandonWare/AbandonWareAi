# DEMO1-STALE-PROC-REAPER

- 예약 작업 `Demo1-StaleProcReaper`는 사용자 로그온 및 5분 주기로 `scripts\stale_proc_reaper.ps1 -Tick -ReapTracked`를 실행한다. 제한 권한의 동일 사용자 작업이며 Codex와 독립적으로 실행된다. 예약 작업의 `IgnoreNew`와 파일 잠금 `var/stale-proc-reaper/tick.lock`으로 중복 실행을 막는다.
- 자동 종료는 시작 시각이 기록된 직접 소유 PowerShell 헬퍼에 한정된다. 실행 중인 소유자, CPU 변화, 네트워크·서비스·GUI·종속 프로세스가 있으면 보존한다. 소유자가 사라진 뒤 연속 관측에서 20분의 유휴 시간이 증명되면 회차당 최대 1개를 처리한다. 살아 있는 테스트 서버는 서버 소유 경로로 관리한다.
- 보호(항상 우선): 18180·7474·7687·11434·11435·443·80 LISTEN PID와 조상, Caddy·Ollama·Neo4j·Grok Bot·Codex·Devin 이름/명령줄 PID와 후손, `var\live-test\active.json` 소유 PID, live lease 18190~18199, 자기 자신+조상, 비-현재-사용자 프로세스.
- 종료 영수증 보존 검사는 30분 간격으로 진행하고 일별 감사 로그는 7일 보존한다. 동일 사용자로 동작하는 Resource Watch는 5분 주기 관측과 계보 집계, 학습 및 풀 관리에 사용한다. 주기 관측에서는 정리기를 다시 호출하지 않는다.
- 자동 실행은 `health_url`과 네트워크 조회가 정상일 때만 적용한다. 종료 후 상태 확인에 실패하면 `var\stale-proc-reaper\DEGRADED`로 후속 종료를 차단한다. 기존 넓은 유휴 후보 스캔은 예약 작업에서 관측 모드로 남으며, 수동 실행 계약의 설정 SSOT는 `configs\stale-proc-reaper.yaml`이다.
