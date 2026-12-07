# d02 live process / port ownership audit

## 결론
1. `codex_turn_start_cli`와 `env_session_ensure`는 같은 `ensure_environment()`를 쓰므로 두 출력은 논리 충돌이 아니라 티커 수명주기/큐 스캔 시점 차이로 읽힌다.
2. 요청 7개 논리 포트는 현재 모두 예상 owner에서 healthy였다(7 listener rows, 6 unique PID); main/dev runtime receipt도 `aligned`였다.
3. 다만 PID=0 owner가 healthy로 통과하는 반례와 일부 약한 command marker가 확인되어 guard 보강이 필요하다.

## 검증된 증거

### 1. 정적 감사
- `post_boot_health.py`는 read-only probe이며 PID/startTime/executable/command substring을 검사한다고 명시한다: `scripts/post_boot_health.py:2-17`.
- 대상 spec: main `18180-18182` `scripts/post_boot_health.py:166-185`, Caddy `80/443` `:187-198`, Ollama `11435` `:199-208`, dev `18190-18192` `:221-240`, rule-breaker `18290` `:241-250`, AWX MCP `8765` `:397-407`.
- owner 판정은 `evaluate_listener_port`에서 distinct owner/mismatch/missing/partial을 foreign 또는 identity failure로 분류한다: `scripts/post_boot_health.py:2587-2636`; 공유 포트는 common owner intersection을 요구한다: `:2878-2887`.
- env fast path는 port owner identity가 아니라 socket/receipt 중심의 얕은 probe다(18180/443/11435/18190 socket, ticker/core receipt 포함): `scripts/env_session_ensure.py:82-95`, `:571-640`.
- Codex turn-start는 별도 판정 없이 `ensure_environment()`를 호출하고 상태만 compact tri-state로 매핑한다: `scripts/codex_turn_start_cli.py:252-300`, `:235-249`.

### 2. 라이브 포트/프로세스
- focused probe command: `python -B scripts/post_boot_health.py --service spring-main --service caddy-gateway --service ollama-embed-11435 --service spring-dev --service rule-breaker --service awx-mcp-http --json` -> exit 0, 6/6 services healthy.
- 독립 `Get-NetTCPConnection` 조사: 7 listener rows, 6 unique owner PID, 중복/foreign owner 0.
- runtime receipt probe: `python -B scripts/post_boot_health.py --service spring-main --service spring-dev --json` -> exit 0, main/dev 둘 다 `alignment=aligned`, deltaSec=0.0.

| port | owner | identity | 비고 |
|---|---:|---|---|
| 18180 | PID 29720 `java.exe` | verified | 18181/18182와 같은 owner; start `2026-12-06T22:27:25.937000Z` |
| 18190 | PID 7300 `java.exe` | verified | 18191/18192와 같은 owner; start `2026-12-06T22:26:23.309000Z` |
| 80 | PID 16724 `caddy.exe` | verified | 443과 같은 owner |
| 443 | PID 16724 `caddy.exe` | verified | public `/chat` 200 |
| 11435 | PID 10288 `ollama.exe` | verified | `/api/tags` 200 |
| 18290 | PID 24264 `node.exe` | verified | `/health` 200 |
| 8765 | PID 6680 `python.exe` | verified | `awx_mcp_http_server.py` marker |

### 3. 티커 불일치 설명
- `ticker-idle-clean`은 runtime 파일이 없고 busy=False + fresh `last-watch.json` actions list가 확인된 경우에만 나온다: `scripts/env_session_ensure.py:481-492`, `:455-465`.
- 반대로 같은 absent-file 상태라도 busy=True면 `tick-runtime-missing-with-busy-runs`, scan inconclusive면 `ticker-queue-unverified`로 down이다: `scripts/env_session_ensure.py:436-453`.
- runtime 파일이 있으면 dead/invalid/reused PID 분기는 idle-clean fallback 없이 down이다: `scripts/env_session_ensure.py:495-537`.
- ticker는 lock 획득 후 runtime/pid 파일을 publish하고 종료 시 제거한다: `C:/Users/nninn/grokbot-tools/devin-sub/devin_sub.py:2270-2286`, `:2339-2346`.
- 실제 로그 카운트: 2026-12-07 spawn=12/exit=11, 07:40-08:09 spawn=9/exit=9. active_index ids도 관찰 중 279 -> 278로 변했다. 따라서 수초 차이의 두 probe가 다른 분기를 볼 수 있다.
- 현재 상태는 재현이 아니라 정상화됨: `env_session_ensure --json` -> exit 0, `devin-sub-ticker healthy tickRuntimePid=8452;alive=true`. 현재 `codex_turn_start_cli`도 `down=-`였지만 HELD를 degraded로 매핑했다.

### 4. positive / negative / counterexample
- positive: focused unittest 4개 실행 -> exit 0, 4 pass. 포함: verified owner healthy, foreign command conflict, distinct shared owner conflict, idle ticker agreement (`scripts/tests/test_post_boot_03_health.py:182-226`, `scripts/test_post_boot_e2e_dryrun.py:371-406`).
- negative: nonzero owner PID missing process synthetic case는 `identity_unverified/owner-process-unavailable`로 올바르게 실패했다.
- counterexample: listener가 `pid=0`이면 ownerPids가 empty인데도 TCP ok 경로에서 `healthy`가 나왔다. 원인은 `owner_pids` empty를 missing으로 처리하지 않는 분기다: `scripts/post_boot_health.py:2600-2625`.
- counterexample: `C:/temp/awx_mcp_http_server.py` 같은 unofficial copy가 8765를 소유하면 현재 marker만으로 healthy가 된다. Ollama `serve`, rule-breaker `dist/main.js`, AWX basename marker는 강한 canonical ownership 증거가 아니다: `scripts/post_boot_health.py:199-208`, `:241-250`, `:397-407`.

## 권고
1. P0: rows는 있지만 ownerPids가 empty면 `owner-pid-unavailable/identity_unverified`로 실패시키고 pid=0 회귀 테스트를 추가한다.
2. P0: tick-runtime에 `pidStart` FILETIME ticks와 exe/command schema를 기록하고 env probe에서 exact ticks+command marker를 요구한다.
3. P1: `post_boot_health.py:2416-2429`에서 계산만 하는 `startTimeDeltaSeconds`를 `tick_valid` 조건에 실제로 사용한다.
4. P1: Ollama/rule-breaker/AWX에 canonical path, runtime receipt 또는 port-specific config anchor를 추가한다.
5. P1: idle queue scan inconclusive를 down과 분리해 probe_inconclusive/unknown으로 표면화하고 recovery trigger는 확인된 down에만 둔다.
6. P2: compact env line에 heldServices/ticker detail을 짧게 포함한다.

## NOT_RUN / 확인 필요
- exact historical subcase reconstruction: NOT_RUN. 원본 `down=devin-sub-ticker` 출력의 timestamp/raw ensure payload가 보존되지 않아 absent-file scan 실패인지 stale/reused runtime인지는 확인 필요하다.
- Gradle/full suite: NOT_RUN. brief가 Gradle을 금지했고 scoped Python unittest 4개만 실행했다.
- server/Caddy restart, mutation, paid provider API, secret/.env/auth.json read: NOT_RUN.
