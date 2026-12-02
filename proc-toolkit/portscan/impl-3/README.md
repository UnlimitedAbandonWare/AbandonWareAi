# portscan impl-3

리스닝/연결 포트를 PID·프로세스명·UID/SID 와 함께 `(local_port, pid)` 로 정렬 출력하고,
죽은 프로세스가 붙잡고 있는 포트(`leftover=true`)를 `zombie` 에러로 표시한다.

## 전략

- fixture: `processes`/`orphans`/`connections` 를 한 번 인덱스해서 파이썬에서 조인.
- live (`--live`): PowerShell 한 번에 `Get-NetTCPConnection` + `Get-NetUDPEndpoint` +
  `Win32_Process`/`GetOwnerSid` 를 JSON 으로 받아 같은 조인 함수에 넣는다 (ps-json-join).
- `hang_ms > --timeout-ms` 이면 실제로 기다리지 않고 `timeout` 에러를 낸다.
- 잘못된 레코드는 `schema`, null pid 인덱스는 `crash`, `access_denied_pids` 는 `permission`
  으로 분류하고 항상 `<out>/result.json` 을 남긴다 (exit 0).

## 파일

- `run.py` — CLI (`--case --fixture --out --timeout-ms --live`)
- `lib.py` — 조인/분류 로직
- `RESULTS.json` — harness 요약 복사본
