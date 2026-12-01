# 데스크톱 자원 회수와 프로세스 수명주기

Windows 예약 작업 `Demo1-StaleProcReaper`가 로그온과 30분 주기에 `scripts/stale_proc_reaper.ps1 -Tick -ReapTracked`를 실행한다. 예약 작업의 `IgnoreNew`와 기존 `tick.lock`이 중복 실행을 막는다. 운영 상태는 예약 작업 결과, `var/stale-proc-reaper/report-YYYYMMDD.md`, `audit-YYYYMMDD.jsonl`에서 확인한다.

## 회수 결정

- 소유 런처가 직접 등록한 v2 PowerShell 헬퍼에 한해 강제 종료를 검토한다. 런처와 세션 보호 프로세스의 PID 및 시작 시각, 활성 작업·리스 정보, 사용자 소유권을 대조한다. 부모가 사라진 뒤 20분 이상 떨어진 두 관측에서 CPU 시간이 그대로일 때까지 정상 종료를 기다린다. 관측 공백이 45분을 넘거나 CPU가 증가하면 유휴 관측을 다시 쌓는다.
- 실행 직전에 프로세스 핸들을 고정하고 신원, 보호 프로세스, CPU, 종속 자식, 사용자 화면, Windows 서비스 귀속, TCP·UDP 활동을 재확인한다. 한 회차에 최대 한 건의 회수를 시도한다. 일반 Java, Node.js, Python, 브라우저, MCP 및 대기 중인 에이전트에는 종료 권한을 부여하지 않는다. v1 등록에서 프로세스가 살아 있으면 수동 소유권 확인을 위해 보류한다.
- 테스트 JVM은 자연 종료한 뒤에만 자동으로 포트 할당을 회수한다. 기존 ATS 잠금 아래 PID·시작 시각, 작업 영수증과 리스를 대조한다. 포트 할당 엔진이 같은 할당 잠금 안에서 하트비트 만료와 포트 사용 여부를 다시 확인한 뒤 해제한다. 실행 중인 JVM은 기존 소유자 관리 경로에서 점검한다.
- 공개 경로 뒤의 로컬 `/chat`에 HTTP 200이 있어야 프로세스 회수를 시작한다. 회수 시도에서 변경 가능성이 있으면 사후 HTTP 상태도 기록한다. 사후 검사에 실패하면 `DEGRADED`가 추가 회수를 차단한다.
- 종결 영수증은 7일 보존 후 한 회차 최대 2,000개를 제거한다. 파일명, 스키마, PID와 생성 시각이 일치하는 작은 일반 파일만 해당한다. 대기 영수증과 재분석 지점은 유지한다. 제거 건수와 바이트 수는 감사 로그에 기록한다. 기존 영수증에는 등록 수정 시각이 남아 있을 수 있고, 새 영수증은 종결 시각을 수정 시각으로 기록한다.
- 일반 서비스와 등록되지 않은 프로세스는 포트·CPU·메모리·트리·최근 작업 로그를 대조해 보고한다. 편집권은 `agent_scope_lease.py gc --dry-run`과 해당 도구의 소유자 확인 경로를 이용한다. Devin 예약 잠금은 디스패처의 세대 및 종료 영수증 규칙을 따른다. 공용 `tick.lock` 파일의 존재만으로 잠금 소유자를 판단하지 않는다. GrokBot ZombieWatch는 관측 전용으로 둔다.

## 검증과 중지

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File scripts\stale_proc_reaper.ps1 -Tick -ReapTracked -DryRun
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File scripts\test_stale_proc_reaper.ps1 -UnitOnly
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File scripts\test_stale_proc_reaper.ps1 -TrackedOnly
python -B -m unittest scripts.test_agent_port_lease
```

예약 작업은 `Get-ScheduledTaskInfo -TaskName Demo1-StaleProcReaper`로 마지막 종료 코드와 다음 실행을 확인한다. 실운영 회수를 잠시 차단하려면 `var/stale-proc-reaper/DISABLED` 제어 파일을 사용한다. `DEGRADED`는 마지막 HTTP 상태와 리스·프로세스 증거를 확인한 뒤 기존 운영 절차에서 해제한다. `-DryRun`은 상태 파일이나 영수증을 변경하지 않는다.
