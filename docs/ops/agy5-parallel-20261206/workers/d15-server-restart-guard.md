# D15. 공용 서버 재기동 직렬화 안전성 분석

## 결론(3줄)

중앙 `portAuth` 단일 토큰은 존재하지만 main boot promote에만 강제 연결돼 있고, dev·main recovery·post-boot recovery·legacy launcher는 별도 또는 무토큰 경로를 남겨 5세션 동시 운용에서는 아직 단일 재기동 직렬화가 아니다.
로그상 단기 반복 재기동이 확인된다: dev start attempt 7회/18분·최소간격 44.5초, spring-dev authorization 4회/16분, main start attempt 최대 9회/30분이다.
권고는 **patch**: 중앙 `portAuth`를 SSOT로 유지하면서 dev/recovery/legacy 경로를 여기에 결합하고, eye guard는 admission 입력으로 연결하며 retry counter와 `verify-restart` 관리포트 결함을 수정한다.

## 범위와 방법

- 읽기 전용 분석이며 서버 재기동·Gradle·제품 소스 변경·외부 provider 호출은 하지 않았다.
- 재기동 빈도는 `var/chat-vibe-refresh/cycles/*/receipt.json`, `run/g2-runtime/runs/{main,dev}-*`, `var/post-boot-recovery/restart-guard-state.json`, `var/rag-launcher` 디렉터리명을 스캔했다. 생성 스크립트와 전체 기계판독 결과는 `var/agy5-parallel-poc/d15-server-restart-guard/scan_restart_evidence.py`, `var/agy5-parallel-poc/d15-server-restart-guard/summary.json`이다.
- `start_attempt_recorded`는 launcher가 기록한 프로세스 시작 시도이며 readiness 성공 증명은 아니다. 이 주의는 `var/agy5-parallel-poc/d15-server-restart-guard/evidence.md:3`에도 명시했다.

## 재기동 빈도 근거

- dev(18190)는 `run/g2-runtime/runs` 기준 94개 start attempt가 있고 최소 간격 44.526초, 10분 이하 연속 쌍 46쌍, 임의 30분 창 최대 7회다. 가장 큰 클러스터는 2026-12-04 18:03:57Z부터 18:21:19Z까지 7회다. `var/agy5-parallel-poc/d15-server-restart-guard/evidence.md:5-12`, `var/agy5-parallel-poc/d15-server-restart-guard/summary.json:7-15`, `summary.json:1396-1403`.
- post-boot recovery의 `spring-dev` authorization은 같은 날 18:06:55Z, 18:11:55Z, 18:16:55Z, 18:22:02Z로 16분 안에 4회다. `evidence.md:13-17`, `summary.json:1458-1465`; 원본 상태 파일의 해당 연속 이벤트는 `var/post-boot-recovery/restart-guard-state.json:1796-1823`이다.
- main(18180)은 `run/g2-runtime/runs` 기준 248개 start attempt, 최소 간격 52.022초, 10분 이하 연속 쌍 93쌍, 임의 30분 창 최대 9회다. 대표 클러스터는 2026-12-01 15:25-15:58Z 11회다. `evidence.md:21-29`, `summary.json:560-568`, `summary.json:1526-1533`.
- 중앙 cycle 영수증만 보면 main 완료 rollout도 2026-12-06 07:10:52Z와 07:20:43Z처럼 590.721초 간격으로 반복됐다. `evidence.md:18-20`, `summary.json:1499-1521`.
- legacy `var/rag-launcher` 이력도 stop/managed 디렉터리가 2026-12-04 13:12-13:23Z에 번갈아 나타난다. `evidence.md:33-41`. 이것은 과거/보조 경로이지만, 공용 18180을 다루는 실행자가 여전히 여러 세대라는 점을 보여준다.

## 18180/18190 ownership과 eye:server-guard

- 관리 대상 포트 묶음에는 18180/18181/18182와 18190/18191/18192가 함께 들어 있다. `scripts/orch/eye/port_server_guard.py:30-37`; cycle target도 main web 18180/mgmt 18181, dev web 18190/mgmt 18191이다. `scripts/chat_patch_verify_cycle.py:33-36`.
- ownership은 listener PID, mixed owner, repo 경로/클래스/manifest/lease 일치로 판정하고 mixed owner는 repoOwned=false로 격리한다. `scripts/orch/eye/port_server_guard.py:371-387`.
- `precheck_server_restart`는 계약상 read-only이며 프로세스를 죽이거나 lock을 바꾸지 않는다. `scripts/orch/eye/port_server_guard.py:444-454`. worker는 거절하고, foreign/unproven owner, 보호 프로세스, peer portAuth, 다른 세션 lease, peer claim 또는 활성 연결을 각각 거절/보류한다. `port_server_guard.py:456-539`. 마지막으로 문제가 없을 때만 `ALLOW_RESTART`를 돌려준다. `port_server_guard.py:541-554`.
- 따라서 eye guard는 좋은 ownership/admission 판정기지만 직렬화 장치가 아니다. 두 coordinator가 동시에 `ALLOW_RESTART`를 읽을 수 있고, 실제 배타성은 뒤의 중앙 토큰 획득 여부에 달려 있다. stale/degraded snapshot에서는 `DEFER_OBSERVATION_UNAVAILABLE`로 fail-closed 한다. `scripts/orch/eye/snapshot_bus.py:484-501`.

## 중앙 portAuth와 cycle

- 중앙 coordinator 문서는 `state.lock` byte-range lock 아래 source-edit claim, 하나의 serialized port-restart authority, verify queue를 직렬화한다고 명시한다. `scripts/central_exec_coordinator.py:4-12`. coordinator만 `acquire-port-auth`/`release-port-auth`를 갖는다. `central_exec_coordinator.py:40-48`.
- `acquire-port-auth`는 role이 coordinator가 아니면 거절하고, 다른 worker가 보유 중이면 conflict를 반환하며, 같은 mutex 안에서 `portAuth`를 교체한다. `central_exec_coordinator.py:731-753`. release는 holder만 할 수 있다. `central_exec_coordinator.py:756-769`.
- `chat_patch_verify_cycle.py`는 worker를 `enqueue-verify`로 돌리고 coordinator만 `acquire-port-auth`를 얻는다. `scripts/chat_patch_verify_cycle.py:270-293`; 이후 writer-check에서 자신의 worker가 현재 holder인지 다시 확인한다. `chat_patch_verify_cycle.py:304-310`. rollout은 target에 따라 `promote` 또는 `refresh-dev`를 호출한다. `chat_patch_verify_cycle.py:951-954`.
- 즉 cycle이 정확한 진입점이면 중앙 직렬화가 작동한다. 다만 cycle은 `eye:server-guard` 사전판정을 rollout 절차에 직접 결합하지 않고, cycle 밖의 recovery/direct manage 경로가 남아 있다.

## 직렬화 gap 분석

1. **main promote만 중앙 토큰을 강제한다.** `require_promote_authority`는 `portAuth.role=coordinator`, `fenceWriters=true`, coordinator ancestor를 요구한다. `run/g2-runtime/manage.py:89-95`. 그런데 CLI에서 이 검사는 `action=='promote' and boot_jar`일 때만 호출된다. `manage.py:1724-1732`.
2. **main recovery는 우회한다.** `ensure()`는 트랜잭션 복구, rollback restore, stop_failed_main 후 restore, 또는 committed release의 신규 `start('main', ...)`를 수행할 수 있다. `manage.py:1573-1614`. 그러나 `ensure` action은 위 중앙 권한 검사 없이 실행된다. `manage.py:1724-1757`.
3. **dev도 우회한다.** `refresh-dev`는 기존 dev를 stop하고 새 프로세스를 start하며, `ensure-dev`/`dev`도 restart/recover를 수행한다. `manage.py:1163-1180`, `manage.py:1617-1646`. 하지만 실행 분기는 operation.lock만 공유하고 central `portAuth` 검사가 없다. `manage.py:134-148`, `manage.py:1757-1761`.
4. **post-boot recovery는 별도 권한계를 사용한다.** `spring-dev` 서비스는 post-boot spec에 있고 최대 2회로 표시돼 있다. `scripts/post_boot_recover.py:292-295`. 그러나 recovery command는 `manage.py ensure-dev` 직행이며 `scripts/post_boot_recover.py:1494-1498`, 자체 retry guard의 authorization 후 representative recovery를 실행한다. `scripts/post_boot_recover.py:945-990`, `scripts/post_boot_recover.py:1750-1780`. 이 토큰은 central `portAuth`가 아니다.
5. **restart budget 회피 결함이 있다.** post-boot guard는 기본 3회/30분 제한을 갖지만 `authorize_restart`가 restartEvents를 기록할 때 `healthySince`를 지우지 않는다. `scripts/post_boot_restart_guard.py:29-37`, `post_boot_restart_guard.py:760-776`. 이후 healthy probe는 기존 `healthySince`를 유지한 채 15분 이상 sustained로 계산해 counter를 reset할 수 있다. `post_boot_restart_guard.py:923-964`. 실제 spring-dev authorization이 16분 안에 4회 기록된 점과 정합한다. `var/post-boot-recovery/restart-guard-state.json:1796-1823`.
6. **`verify-restart`는 사후검증일 뿐이고 기본 health endpoint가 현재 runtime 계약과 어긋난다.** 함수는 old PID exit/new repo-owned bind/health/build freshness를 검사한다. `scripts/orch/eye/port_server_guard.py:570-636`. 그러나 `agent_obs_cli.py`는 `health_url` 인자를 노출하지 않고 `verify_post_restart`를 호출하며 `scripts/agent_obs_cli.py:41-56`, 기본 URL은 18180/18190의 `/actuator/health`다. `port_server_guard.py:606-614`. 실제 runtime은 management를 port+1로 시작한다. `run/g2-runtime/manage.py:795-797`.
7. **worker hook은 방어선이지만 universal serializer가 아니다.** Devin worker의 direct manage/restart/kill 명령은 hook이 차단하고 enqueue-verify로 우회시킨다. `scripts/agent_work_guard.py:799-847`, `scripts/agent_work_guard.py:1135-1149`. 하지만 coordinator/scheduler/post-boot/직접 로컬 실행은 이 hook 밖이다.
8. 스캔 시점 중앙 상태는 `portAuth=null`, claims 49, verify pending 1이었다. `var/agy5-parallel-poc/d15-server-restart-guard/summary.json:1732-1740`. 즉 유휴 시점에는 토큰이 없고, 5세션이 동시에 진입하면 check-then-act race를 중앙 토큰 획득 단계에서만 막을 수 있다.

## 판정

- 단일 토큰 자체는 **존재한다**: 중앙 `portAuth`가 byte-lock 상태 파일과 coordinator-only role로 구현돼 있다.
- 그러나 전체 공용 서버 재기동에 대한 단일 직렬화는 **아직 없다**: main recovery, dev refresh/ensure/dev, post-boot recovery, legacy launcher가 중앙 토큰 없이 또는 별도 budget으로 움직일 수 있다.
- 빈도 로그는 이미 5세션 확장에 unsafe한 패턴을 보여준다. 특히 dev 7회/18분과 spring-dev authorization 4회/16분은 rate limit이 실제로 막지 못한 사례다.

## 권고: patch

1. 중앙 `portAuth`를 18180/18190 공용 재기동의 단일 SSOT로 유지한다.
2. `manage.py`의 `ensure`, rollback/restore가 있는 recovery, `refresh-dev`, `ensure-dev`, `dev`, `stop-main/stop-dev` 중 실제 shared process를 바꾸는 경로에 같은 authority 검사 또는 coordinator delegation을 추가한다.
3. post-boot recovery는 자체 authorization을 재기동 권한으로 사용하지 말고 central `portAuth` 획득 또는 `enqueue-verify` 위임 후 실행하도록 결합한다. legacy rag-launcher 경로는 retire하거나 같은 delegate shim으로 제한한다.
4. `eye:server-guard`는 계속 read-only ownership/admission 판정기로 유지하되, 중앙 cycle/recovery가 토큰을 얻은 뒤 반드시 호출하도록 연결한다. eye 자체는 토큰을 발급하지 않는 현재 경계를 유지하는 편이 안전하다.
5. `post_boot_restart_guard.authorize_restart`에서 restart를 기록하는 순간 `healthySince`를 초기화하고, recovery만이 아니라 process identity가 바뀐 후 uptime을 다시 증명하도록 수정한다.
6. `agent_obs_cli verify-restart`에 `--health-url`을 전달하거나 18180/18190 기본값을 management port+1로 바꾸고, post-restart 판정을 central cycle receipt와 연결한다.

기계판독 요약의 권고도 `patch`로 기록돼 있다. `var/agy5-parallel-poc/d15-server-restart-guard/summary.json:1819-1828`.
