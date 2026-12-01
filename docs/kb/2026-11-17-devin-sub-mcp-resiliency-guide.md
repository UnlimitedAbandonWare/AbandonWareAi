# devin_sub FastMCP 비동기 디스패치 현대화 및 서브에이전트 위임 복원력 지침서

- 작성: 2026-11-18 · 작성자: devin · 태스크: `PASTE_DEVIN_unlimited-6x-d2-subplugin-mcp-modernizer_20261117-1743` → r2 `..._20261118-1212` → r3 `..._20261118-1218` → **r5 갱신 `..._20261118-1222`** (devin_sub.py 라이브 편집 중 1328행 스냅샷 기준 앵커 전수 재검증 + IM-7~IM-10 신규 관찰 + PD-4 부분 구현 반영)
- 기계판 규격: `data/agent-handoff/devin-sub-resiliency-spec.json` (`awx.devin-sub-resiliency.v1`) — 이 문서와 충돌 시 코드가 정본, 그다음 JSON 규격.
- 분석 코드: `C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py`(**스냅샷 1328행, 68648B, sha256:e22b4816131bbaaf, mtime 2026-11-18 13:14:24 KST**), `devin_sub_mcp.py`(77행), `devin_sub.config.json`
- 범위 메모: 대상 코드는 프로젝트 루트 밖(`grokbot-tools`)이라 이 브리프는 분석·규격·지침만 산출한다. 실제 코드 반영은 grokbot-tools 편집 권한을 가진 후속 브리프 몫이다.
- r5 주의: devin_sub.py가 **활발한 라이브 편집 중**이다(12:53:55→13:07:40→13:10:55→13:14:24에 1269→1283→1318→1321→1328행 성장 — 누군가 이 규격의 PD-4·IM-7을 실시간 구현 중). 행번호는 위 스냅샷 기준이며 이후 편집으로 어긋날 수 있다. **함수 정의(def)와 상태명·필드명이 장기 정본 앵커**다.

## 1. 현재 구조 한눈에 (분석 결과 D1)

### delegate_to_devin 호출 흐름

```
Codex/에이전트 ──MCP stdio──> devin_sub_mcp.py (FastMCP)
    delegate_to_devin() ──_bridge_call──> ThreadPoolExecutor(max_workers=1) [devin_sub_mcp.py:15,18-19,29-36]
        -> devin_sub.delegate() [devin_sub.py:740]
            재귀 가드 DEVIN_SUB_DEPTH/DEVIN_SUB_DISABLE [742-743]
            spec 검증(목표>=15자, 수용조건 1~8개, allowed_paths 정규화, 비밀 패턴 차단) [745-766]
            spec_hash dedupe -> ledger.json [767-775, tick() 호출 772]
            rec 생성 -> 'DISPATCHING' 선저장(티커 이중 기동 차단) [787-789]
            own cap 확인 [796-797] / free RAM 확인 [798-799] -> start_devin [353, 호출 801]
                devin_dispatch.ps1 -Brief 실행 (run_ps1 최대 240s, devin_sub.py:131) -> RUNNING | PENDING | BLOCKED | DELIVERY_UNKNOWN
            rec['ticker'] = ensure_ticker() [811-812] -> 싱글턴 백그라운드 티커
```

### 티커 생명주기

- `ensure_ticker()` (devin_sub.py:572-603): `tick.pid`의 pid가 살아 있으면 재사용. 없으면 **WMI `Win32_Process.Create`로 `pythonw.exe -B devin_sub.py tick-loop`를 분리 기동**(586-587) — 호출자(codex exec / MCP 서버)의 프로세스 트리·job object 밖이어서 호출자가 죽어도 생존한다. WMI 실패 시 `Popen` 폴백(595-599).
- `tick_loop(poll=60, max_hours=4)` (604-624): `tick.pid`에 자기 pid 기록(605-606) -> `tick(start=True)` 반복(608-617, 예외는 로그 후 계속 610-613) -> **busy 레코드(DISPATCHING|RUNNING|PENDING|검증 RUNNING, 614-616)가 0이면 즉시 종료**, 상한 4시간(607-609). finally에서 자기 pid면 tick.pid 삭제(618-623). busy 필터의 DISPATCHING 포함으로 인라인 디스패치 창 동안 티커가 idle-exit하지 않는다.
- `tick(start=None)` (513-566): 갱신(refresh)은 누구나 하지만, **PENDING 기동(start)은 티커가 살아 있으면 티커만, 죽어 있으면 호출자가 직접** 수행하는 단일 기동자 규약(517-518). `status()`(1109)·`delegate()` dedupe 경로(772)가 `tick()`을 호출해 자가 치유한다. r5: 틱 진입 시 trackingOnly DISPATCHING 레코드를 `reconcile_brief_intent`로 정리(521-525), 티커가 PENDING을 집을 때 DISPATCHING+`registrationPid=os.getpid()`로 소유권 표시(545-547), sourceBrief 레코드의 기동 예외는 `DELIVERY_UNKNOWN`으로 격리(548-555), save 전 RUNNING 교차검증(556-558).
- **지연 판정 복구**: pid가 verdict.txt 없이 사라진 run은 `NEEDS_CONFIRM`+`PID_GONE_NO_VERDICT`가 되고(447-455), 이후 `missing_terminal_verdict`(433-435) → `late_terminal_verdict`(972-1017)가 meta.json·runner-summary.json·runner-output/run.json·uaw-evidence.json·exit_code.txt를 상호 대조해 verdict(DONE|CHANNEL_DONE)를 복구, result.json도 DONE이면 `DONE`으로 reconcile한다(463-470).
- **내구 DISPATCHING 보장(submit_brief 경로)**: `submit_brief()`(663-737)는 DISPATCHING rec 저장 후 디스패치 시도 **전에** `ensure_ticker()`를 호출(716-724)하고, 실패 시 `BLOCKED 'sub_tracker_unavailable'`로 내린다(주석: 'DISPATCHING is durable and cannot be picked by the ticker'). `brief_receipt()`(631-643)는 `queued=PENDING|DISPATCHING`+`deduped` 내구 수신을 반환하고 `--wait-start` 폴링(~1299-1306)도 같은 rec만 관찰한다.
- **r5 신규 — 등록 소유자 사망 감지**: `reconcile_brief_intent(rec)`(646-660)는 trackingOnly DISPATCHING 레코드의 `registrationPid`가 tasklist에서 확인 불가면 `DELIVERY_UNKNOWN 'sub_registration_owner_exited'`로 강등한다 — PD-4의 소유자-사망 변종 부분 구현. 호출지점: tick()(521-525), refresh() 진입(439), submit_brief dedupe(699-701).
- **r5 신규 — 브리프별 모델 핀**: `submit_brief(model=)`(663)가 요청 모델을 `rec.requestedModel`에 고정(714), dedupe 재등록 시 다른 모델이면 `source_model_conflict` 거부(696-697). `start_devin`은 '-Model'에 requestedModel 우선 적용(370-371).

## 2. ownMaxInFlight 999 — 현재 상태와 의미

- **이미 적용됨**: `devin_sub.config.json:2` `ownMaxInFlight=999` (`_note_unlimited_20261117`, 백업 `devin_sub.config.json.bak-unlimited999-20261117-174154`). 코드 기본값은 `DEFAULTS['ownMaxInFlight']=10` (devin_sub.py:46)이나 설정 파일이 덮어쓴다.
- 정본 근거: `LIVE_STATE.md` §1 — `dispatch.config.json maxConcurrent=999` (2026-11-16 12:00 pt1u, 14:47 복구, 2026-11-18 사용자 지시 확정). **메모리·문서의 상한 숫자(3/5/10/15/20/40/60)는 전부 역사 기록이며 적용 금지.**
- 999는 '세션 무제한 선언'이지 자원 무제한이 아니다. 실제 게이트 4개가 그대로 유효하다:
  1. `minFreeRamGB=4` — 새 run마다 여유 RAM 4GB (delegate 798-799, submit_brief 727-729)
  2. 디스패처 `cpu_wait`/`cpu_peg` — CPU 점유 시 PENDING 재큐 + tries 셀프 감산 (409, 415-417)
  3. rate-limit cooldown — 401/403/429 응답은 `BLOCKED auth_no_retry`, 재시도 금지 (410-412)
  4. file-disjoint lock — 디스패처의 pinned-files 충돌 검사 (TRANSIENT `conflict`/`lease`, devin_sub.py:50)
- **r5 관찰 유지**: 999 스케일에서는 상한 자체보다 PD-6(§4)의 인라인 기동 병목이 더 먼저 발현한다. verify 측 상한도 config은 `verifyMax=6, codexExecGlobalMax=20`으로 상향됐으나 docstring은 2..4를 말한다(DRIFT-3).

## 3. 티커 고사(사망) 모드와 워치독 규격 요약

세부 스키마는 규격 JSON `tickerWatchdog` 참조. 사망 모드 4가지 — **TW-1·TW-4는 부분 완화됐다(§3.5 IM-7·IM-10)**:

| ID | 모드 | 발생 지점 | 결과 |
|---|---|---|---|
| TW-1 | idle-exit 경합 (부분 완화) | tick_loop busy 검사(614-616)와 tick.pid 삭제(618-623) 사이에 delegate가 새 레코드 저장 | DISPATCHING이 busy 필터(614)에 포함되어 delegate의 DISPATCHING 선저장(787-789) 이후 창은 닫힘. 잔여: DISPATCHING 저장 '전' 구간 + ensure_ticker가 stale pid 반환 시 |
| TW-2 | max_hours 종료 | 4시간 경과 시 busy 잔존 여부 무관하게 종료(607-609) | RUNNING 판정·PENDING 기동 중단 |
| TW-3 | 티커 crash/kill | pythonw 비정상 종료, tick.pid stale | `ticker_alive()=0`(497-502)이라 다음 호출 시 자가 치유 — 단, 호출자가 없으면 무기한 방치 |
| TW-4 | busy-스캔 예외 (부분 완화) | `tick()`은 보호되고(610-613) sourceBrief 기동 예외는 DELIVERY_UNKNOWN 격리(548-555)되나, `all_recs()` busy 스캔(614)은 미보호 | 레코드 파일 손상·디스크 오류 시 티커 루프 이탈 사망 |

**워치독 규격 요지**: (a) delegate도 submit_brief처럼 디스패치 전 ensure_ticker로 순서를 바꾸고, 반환 pid를 레코드 생성 이후 생존 여부로 1회 재검증(TW-1 잔여), (b) 티커 finally에서 busy 잔존 시 WMI 경로로 자기 재기동 1회 + `tick.meta.json.respawnCount` 누적, 연속 3회 즉사 시 900s hold(TW-2), (c) busy 스캔도 try/except 안으로 이동(TW-4), (d) 싱글턴 보장은 기존 `tick.pid`+`alive(pid)` 이중 확인 규약 유지 — 워치독은 pid 파일을 읽기만 한다.

### 3.5 이미 구현된 복원력 기제 (규격 JSON `observedResiliencyMechanisms`)

| ID | 기제 | 앵커 | 효과 / 경계 |
|---|---|---|---|
| IM-1 | 지연 판정 복구 | devin_sub.py:433-435, 463-470, 950·956, 972-1017 | `PID_GONE_NO_VERDICT` run을 디스패치 폴더 최종 영수증들로 상호 검증해 DONE 복구. DELIVERY_UNKNOWN(PD-5)·티커 재기동 자체는 미커버 |
| IM-2 | 승인 관찰 게이트 | 819-924, 927-947, 1023-1059, 1062-1079, 1082-1094 | `acp-events.jsonl`에서 `session/request_permission` 대기 관찰(없으면 TUI 'Approve once' 패널 fallback). `accepted`는 대기 승인 0건 요구. 명령은 해시로만 기록 |
| IM-3 | scoped context 핀 | 1232-1250, CLI ~1262/~1287-1291 | auto-route 컨텍스트를 argv 대신 `handoff.json` 경로+SHA-256으로 전달(16KB 상한·canonical digest). MCP delegate 경로는 미적용 |
| IM-4 | 검증 슬롯 재활용 | ~1202-1213 | `uaw_brief_gate` 사전거절 verifier를 `verifyAttempts`로 이관, 신규 시도 판정 오염 방지 |
| IM-5 | 단일 기동자 규약 | 513-518, 787-789, 545-547 | '기동은 티커 1개 또는 티커 부재 시 호출자' + DISPATCHING 선저장으로 이중 기동 경합 구조적 차단 — r5에서 티커 기동 경로도 DISPATCHING+registrationPid로 소유권 표시 |
| IM-6 | 원자 레코드 쓰기 + RUNNING 교차검증 | 86-90, 556-558 | `wjson` tmp+os.replace라 동시 save_rec에도 부분 파일 없음. lost-update 창은 tick()의 cur 재로딩(542-544)과 'cur이 RUNNING이면 유지' 교차검증(556-558)으로 추가 축소 |
| IM-7 | 내구 DISPATCHING + 사전 티커 보장 | 716-724, 614, 631-643, ~1299-1306 | submit_brief가 디스패치 전 `ensure_ticker()`를 호출해 실패 시 `BLOCKED 'sub_tracker_unavailable'`로 강등 — 기동 주체 없는 DISPATCHING 방지. busy 필터의 DISPATCHING 포함(614)으로 인라인 디스패치 창 동안 티커 생존. `brief_receipt`/`--wait-start` 내구 수신. 경계: delegate()는 미적용(811-812 말미 호출만) |
| IM-8 | 등록 소유자 사망 감지 reconcile (r5 신규) | 646-660, 호출지점 521-525/439/699-701, registrationPid 546·714 | trackingOnly DISPATCHING rec의 registrationPid가 죽으면 `DELIVERY_UNKNOWN 'sub_registration_owner_exited'`로 강등 — PD-4의 소유자-사망 변종 부분 구현. 경계: delegate() rec은 registrationPid 부재로 미커버, owner-alive-but-hung 미감지, 시간 TTL 없음 |
| IM-9 | 브리프별 모델 핀 (r5 신규) | 663, 668·672, 696-697, 714, 370-371·403, ~1297 | submit_brief의 model 인자를 `requestedModel`에 고정·dedupe 불일치 시 `source_model_conflict` 거부·'-Model' 우선 적용 — '같은 브리프는 같은 모델' 무결성. delegate() 경로는 미적용 |
| IM-10 | 티커 측 디스패치 예외 격리 (r5 신규) | 548-555, 610-613 | sourceBriefSha256 레코드의 start_devin 예외는 `DELIVERY_UNKNOWN 'dispatch_exception:*'` 표시 후 continue — 배달 실패가 rec으로 남고 틱이 계속됨. 비-sourceBrief는 재던져 TICK error 로그 경로(612-613)로 — 티커는 생존하나 rec 상태 표시는 안 됨. 경계: busy 스캔 자체 예외(TW-4)는 미보호 |

드리프트(정정 대상, 전부 화장품이나 DRIFT-2는 클라이언트 가시):

| ID | 앵커 | 내용 |
|---|---|---|
| DRIFT-1 | devin_sub.py:10, :46 | docstring 'caps own in-flight runs (10)' + `DEFAULTS['ownMaxInFlight']=10` 폴백 — 실제 상한 config 999 |
| DRIFT-2 | devin_sub_mcp.py:34 | `delegate_to_devin` docstring 'own cap 10 in flight' — MCP 클라이언트가 상한을 오인할 수 있는 문구 |
| DRIFT-3 | devin_sub_mcp.py:69 등 | `devin_sub_verify` docstring 'n (2..4, capped at 4)' — config은 `verifyMax=6, codexExecGlobalMax=20`, 코드 클램프는 cfg 값 사용(~1149-1157)이라 동작은 맞고 문구만 거짓 |

## 4. PENDING 데드락 방지 (규격 `pendingDeadlockPrevention`)

| ID | 교착류 | 앵커 | 수정 방향 |
|---|---|---|---|
| PD-1 | 선두 TRANSIENT break | devin_sub.py:565-566 | 레코드별 `nextRetryAt`+지수 백오프로 교체; 기한 미도달은 continue, 전역 자원 신호만 break 유지 |
| PD-2 | learning_only 래치 | 540-541, 562-564 | 틱 전역 래치 → 연속 cap 조건으로 축소, 비러닝 레코드에 틱당 최소 시도 예산 |
| PD-3 | 무기한 TRANSIENT 재시도 | 421-426 | `firstPendingAt`+`pendingMaxAgeSec`(기본 6h, 러닝풀 24h) 초과 시 NEEDS_CONFIRM 강등 |
| PD-4 | DISPATCHING 고착 (**부분 구현됨**) | 646-660, 521-525, 439, 699-701; delegate rec 787-789 | r5에서 `reconcile_brief_intent`가 소유자 사망 DISPATCHING을 DELIVERY_UNKNOWN으로 강등. 잔여: delegate() rec 미커버(registrationPid 부재)·owner-alive-but-hung·시간 TTL 부재. delegate rec에도 registrationPid 부여 + `dispatchingTtlSec`(600s) 강등 추가 |
| PD-5 | DELIVERY_UNKNOWN 방치 | 413-414, 732-733, 802-806 | adopt 후보 runDir 1회 재검사(382-392) -> RUNNING 승격 또는 `deliveryUnknownTtlSec`(1800s) 초과 시 NEEDS_CONFIRM |
| PD-6 | 인라인 틱 스탬피드 | 517-518, 535-566, 1108-1109; devin_sub_mcp.py:15 | 티커 사망 시 status()/dedupe가 `start=True`로 모든 PENDING을 직렬 기동(건당 run_ps1 최대 240s) → 단일 브리지 워커 장기 점유. 호출자 인라인 기동을 `inlineStartBudget`(기본 1~2건)으로 제한 + 나머지는 `ensure_ticker()`에 위임. 장기안: '기동은 항상 티커' 규약 |

불변 조건: TTL 초과 레코드는 삭제가 아니라 **NEEDS_CONFIRM 강등** — 증거 없이 자동 판정 금지(판정은 verdict.txt/result.json DONE+evidence, devin_sub.py:14 주석 규약). 호출자의 인라인 기동은 예외 경로로 건수 상한을 둔다(PD-6).

## 5. FastMCP 비동기 디스패치 표준화 지침

현재 `devin_sub_mcp.py:15`의 `_bridge_worker = ThreadPoolExecutor(max_workers=1)`은 **모든** 브리지 호출을 직렬화한다. `delegate` 내부의 `run_ps1`은 최대 240s(devin_sub.py:131)까지 블록하므로, 그동안 `devin_sub_status`/`devin_sub_result` 같은 가벼운 호출도 전부 뒤에 줄 선다 — ownMaxInFlight=999에서는 PD-6과 합쳐져 수 분~수십 분 단위 정지가 가능하다.

현대화 표준(후속 구현 브리프용):

1. **블록 경계만 스레드로 보낸다.** 디스패처 파생(run_ps1), tick.pid 확인, 레코드 파일 I/O는 각각 독립 경계. `devin_sub_status`/`result`처럼 읽기 전용 + 짧은 호출은 별도 executor로 분리해 디스패치 호출 뒤에 줄 서지 않게 한다.
2. **동시성 제어는 '전역 직렬화'가 아니라 '상태 단위 락'으로.** 단일 워커 직렬화의 실질 목적은 ledger.json/레코드 파일의 lost-update 방지와 '기동은 단일 주체' 규약이다. 이 둘은 (a) `wjson`의 tmp+os.replace 원자 쓰기(86-90, 이미 구현됨, IM-6)와 (b) asyncio.Lock 1개(레코드 쓰기 경로만)로 유지 가능하다.
3. **기동 권한은 호출자가 아니라 티커로.** PD-6 해결의 일환으로, delegate/status/result는 큐 등록과 `ensure_ticker()`까지만 하고 `start_devin`을 직접 부르지 않는 것이 최종 형태. submit_brief의 사전 ensure_ticker(716-724)가 이 방향의 선행 사례다. 이 transition 동안에는 `inlineStartBudget`으로 인라인 기동을 제한한다.
4. **디스패처 호출은 asyncio 서브프로세스로.** 장기 과제는 `run_ps1`을 `asyncio.create_subprocess_exec` + 타임아웃으로 옮겨 240s 블록을 이벤트 루프 양보로 바꾼다. 단기 호환은 run_in_executor 유지하되 디스패치 전용 executor와 조회 전용 executor를 분리.
5. **`devin_sub_wait` 패턴 유지.** 현행처럼 MCP 측에서 `asyncio.sleep` 폴링(devin_sub_mcp.py:46-58)하되 내부 상한 270s(49)는 유지 — 호출자 재폴링 프로토콜은 그대로.
6. **환경 부트스트랩 유지.** devin_sub.py:56-63의 Windows env 기본값 채우기(MCP 서버는 필터링된 env로 기동됨)는 현대화 후에도 반드시 import 시점에 유지한다.
7. **종료 시 드레인.** `_bridge_worker.shutdown(cancel_futures=True)`(devin_sub_mcp.py:74-77)는 진행 중 run_ps1을 잘라 DELIVERY_UNKNOWN을 낳을 수 있다. FastMCP lifespan에서 짧은 drain(예: 5s) 후 shutdown하고, 잘린 레코드는 PD-5 재검사 경로가 흡수하게 한다.

## 6. 에이전트 간 서브에이전트 위임 현대화 지침

- **두 평면 분리**: 작업 전달 = `orchestra_signal.py` 신호 저장소(`data/agent-handoff/orchestra/`, lock+fingerprint로 lost-update 차단, 네트워크 무호출), 실행 접수 = `devin_dispatch.ps1` 관리형 대기열(단일 창구, 중복 등록 금지 — AGENTS.md 2026-11-16 운영 전환). 본 브리지(devin_sub)는 Codex→Devin 경로에서 두 번째 평면의 클라이언트다.
- **dedupe는 스펙 해시로**: `spec_hash(goal, allowed, acceptance, access)` (devin_sub.py:194-197) + `ledger.json` — 같은 스펙 재위임은 `deduped:true`로 기존 run을 돌려준다(767-775). 현대화 후에도 이 계약은 유지한다.
- **재귀 방지**: `DEVIN_SUB_DEPTH>=1` 또는 `DEVIN_SUB_DISABLE=1`이면 delegate 거부(742-743) — 검증용 codex exec이 다시 Devin을 부르는 루프 차단. 다른 에이전트 쌍의 위임 브리지도 이 'depth env' 패턴을 표준으로 따른다.
- **판정 분리**: 실행(Devin swe-2-max)과 검수(SOL 6.1 `verify` 2~6, `codexExecGlobalMax`)는 별도 레인 — 판정 SLA·역할표는 `DEMO1-ROLE-OPT-20261018` 준수.
- **수용 게이트 3중**: `summary()`의 `accepted`(1082-1094) = (a) result.json DONE+evidence+수용 전부 PASS (b) 승인 관찰 pending 0건(§3.5 IM-2) (c) 모든 verifier accepted — 어느 하나라도 부족하면 미수용. 완료 주장은 `verdict.txt`+`result.json` DONE+evidence이지 exit 0이 아니다(refresh 447-470). NOT_RUN은 NOT_RUN으로 기록한다.
- **컨텍스트 전달 표준**: auto-route 경유 대용량 컨텍스트는 argv가 아니라 `--context-file`+`--context-sha256` 스코프드 파일로 전달(§3.5 IM-3). 다른 브리지/플러그인도 argv에 대용량 컨텍스트를 싣지 말고 이 패턴을 따른다.
- **submit_brief 경로** (663-737): 원문 브리프 파일을 경로+SHA-256으로 고정 등록(`brief-<sha>`), 변경된 브리프는 `source_brief_changed`로 거부 — '같은 요청은 한 번 등록' 규칙의 기계적 강제 장치. r5부터 사전 `ensure_ticker` 보장(716-724), 소유자 사망 감지 `reconcile_brief_intent`(646-660), 모델 핀 `requestedModel`(714), 내구 수신 `brief_receipt`(631-643)+`deduped` 플래그(704), `wait-start` 폴링(~1299-1306)이 같은 rec만 관찰해 이중 기동하지 않는다.

## 7. 적용 순서 제안 (후속 구현 브리프)

1. P0: PD-1/PD-3 — 큐 진행성·TTL은 코드 한 함수(tick) 범위 수정으로 해결 가능.
2. P0: PD-4 잔여 — delegate() rec에 registrationPid 부여 + owner-alive-but-hung용 `dispatchingTtlSec` 강등(IM-8 연장).
3. P0: TW-1 잔여(delegate 사전 ensure_ticker + pid 재검증)/TW-2/TW-4 — submit_brief의 IM-7 패턴을 delegate에도 적용, 티커 자기 재기동 + busy 스캔 보호.
4. P0: PD-6 — inlineStartBudget 도입(999 스케일 병목, 코드 수준 낮음).
5. P1: PD-2/PD-5, tick.meta.json 도입, DRIFT-1/2/3 docstring·DEFAULTS 정정.
6. P2: FastMCP executor 분리 → asyncio 서브프로세스 전환(§5), lifespan drain.

## 8. 검증 계획 (구현 후 수용 조건)

- PENDING 1건 생성 -> 티커 pid 강제 종료 -> `status()` 1회로 새 티커 기동 및 RUNNING 진행 확인.
- tick_loop 즉시 종료 직후 `delegate()` 호출 -> 반환 `rec.ticker` pid가 실제 생존 프로세스.
- 선두 PENDING에 TRANSIENT 사유 주입 -> 뒤 PENDING이 같은 틱에 기동되는지 확인(PD-1 회귀).
- PENDING N건 + 티커 kill 상태에서 `status()` 호출 -> 인라인 기동이 `inlineStartBudget` 이하로 제한되고 신규 티커가 나머지를 인계받는지 확인(PD-6).
- `all_recs()`가 던지게 만든 뒤 티커가 다음 반복을 계속하는지 확인(TW-4).
- `submit_brief`가 ensure_ticker 실패 시 `BLOCKED 'sub_tracker_unavailable'`로 내리는지 확인(IM-7 회귀).
- registrationPid를 죽은 pid로 조작한 trackingOnly DISPATCHING rec이 다음 tick에서 `DELIVERY_UNKNOWN 'sub_registration_owner_exited'`로 강등되는지 확인(IM-8 회귀).
- sourceBrief PENDING의 start_devin이 던질 때 `DELIVERY_UNKNOWN 'dispatch_exception:*'`로 표시되고 틱이 계속되는지 확인(IM-10 회귀).
- 소유자 생존 + 무응답 DISPATCHING이 `dispatchingTtlSec` 초과 후 강등되는지 확인(PD-4 잔여).
- `max_hours`를 tick-loop 인자로 노출 후 짧은 값으로 종료-재생 시나리오 재현.
- 모든 판정은 verdict.txt/result.json 증거로 — exit 0 단독 PASS 금지.
