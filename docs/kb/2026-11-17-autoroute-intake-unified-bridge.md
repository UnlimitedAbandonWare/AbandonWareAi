# 2026-11-17 auto_route ↔ Antigravity agy_intake 통합 브리지 규약 (P1)

> **문서 ID**: `KB-20261117-AUTOROUTE-INTAKE-UNIFIED-BRIDGE`
> **우선순위**: **P1**
> **수신 대상**: `agy` (1차), `grokbot`, `devin`, `codex`
> **기준 일시**: 2026-11-18 KST
> **실증 출처**: `auto_route.py`, `agy_intake.py`, `agy_devin.py`, `devin_runner.py`, `devin_dispatch.ps1`, `dispatch.config.json` 직독 + `data/agent-handoff/LIVE_STATE.md` §0-1 + `data/agent-handoff/autoroute-bridge-contract.json`

---

## 1. 목적과 핵심 결론

**목표**: 6~10+ 작업을 인위적인 "3개 상한" 또는 재귀 차단 없이 **단일 디스패처(devin_dispatch.ps1)로 즉시 위임**하는 연동 규약.

**핵심 결론**: 과거 "Devin 3개" 상한은 이미 폐기되었고(2026-11-16 12:00/14:47 KST 사용자 999 복구, SUPERSEDED 목록 참조), 현재 fan-out을 막는 실제 장치는 두 가지다.

1. `auto_route.py` **재귀 가드** — 디스패치된 자식이 `route`를 다시 호출하면 exit 5.
2. `devin_runner.py auto` **싱글톤 경합** — `_dispatch.singleton.lock` 점유가 `--wait-slot` 예산을 넘으면 exit 5(같은 번호, 다른 의미).

둘 다 **우회 대상이 아니라 우회 경로가 이미 존재**한다: `PASTE_DEVIN_*.txt`를 Downloads 인박스에 직접 기입하고 `DevinDispatchWatch`만 깨우는 **DIRECT-BRIEF 레인**. 이 레인은 auto_route를 전혀 거치지 않으므로 재귀 가드와 무관하고, 디스패치된 자식 내부에서도 사용 가능하다.

---

## 2. 단일 디스패처 원칙 (Single Admission Owner)

- **수용자는 하나**: `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1`만 devin.exe를 실행한다.
- **인박스는 하나**: `C:\Users\nninn\Downloads\PASTE_DEVIN_*.txt`.
- **생산자는 admission을 소유하지 않는다**: cap/RAM/file-disjoint/dedupe/싱글톤은 전부 디스패처 몫. 생산자가 devin.exe를 직접 spawn하거나 cap을 우회하면 계약 위반.
- **깨우기만 한다**: 인박스 기입 후 `schtasks /Run /TN DevinDispatchWatch` 1회(60초 디바운스). 생산자가 `devin_dispatch.ps1`을 직접 실행하면 싱글톤 직렬화 위반.

라이브 상한(2026-11-18, `dispatch.config.json` + LIVE_STATE §1): `maxConcurrent=999`, `hardCapAbsolute=999`, `softCap=999`, `perOwnerMax=999`, `cpuPeg/Soft=101`, `minFreeRamGB=4`. 실질 게이트는 **새 run당 가용 RAM ≥4GB, 429 쿨다운(재시도 금지), 브리프 간 file-disjoint**뿐이다.

---

## 3. 3개 인입 레인 (Intake Surfaces)

### 3.1 ROUTE 레인 — `auto_route.cmd route`

- **대상**: 최상위 Codex Desktop 세션/스케줄러.
- **동작**: classify → dedupe(sha256, 6h) → admission → 자체 상태기계(DEVIN→ESCALATE→CODEX follow-up)로 결과까지 추적.
- **재귀 가드**(`auto_route.py:393-415`): `AWX_AUTO_ROUTE_DEPTH`/`DEVIN_SUB_DEPTH`/`CODEX_LOOP_ID`/`AWX_AUTO_ROUTE_DISABLE` 설정 또는 조상 프로세스가 `codex exec`/`devin.exe`이면 **exit 5**. 자식에게는 `AWX_AUTO_ROUTE_DEPTH=1`(+codex 자식은 `DEVIN_SUB_DEPTH=1`)이 자동 부여된다(`:885-887,:1043`).
- **병렬 위임**: 최상위 호출자는 요청 N개를 **순차 N회 route 호출**로 위임 가능 — 각 호출이 독립 admission을 받는다. 단, 6~10개 fan-out이면 DIRECT-BRIEF가 더 단순하고 추적 비용이 없다.
- **규칙**: 자식이 DEPTH 환경변수를 지워 가드를 우회하는 것은 금지. 자식의 fan-out은 DIRECT-BRIEF로만.

### 3.2 DIRECT-BRIEF 레인 — 인박스 직결 (권장 fan-out 경로)

- **대상**: 모든 환경 — **디스패치된 자식 내부 포함**(auto_route 미경유이므로 재귀 가드 무관).
- **절차**:
  1. `PASTE_DEVIN_<owner>-(NN-)<name>.txt`를 Downloads에 원자적으로 기입(임시파일→rename 또는 단일 WriteAllText).
  2. 헤더에 `- 상태: QUEUED #n` 마커와 `owner:` 줄 명시.
  3. 브리프마다 `수정 허용:` 핀 파일 목록 — **배치 내 다른 브리프와 경로 비겹침 필수**.
  4. `schtasks /Run /TN DevinDispatchWatch`로 예약 스윕 1회 기동.
- **실사용자**: `agy_intake.py`(agy/agydesk 오너), `agy_devin.create_brief`, `devin_unlimited_6x_orchestrator.launch-all`.

### 3.3 RUNNER 레인 — `devin_runner.py auto`

- **대상**: 즉시 `runDir` 영수증이 필요한 호출자(`agy_devin.run_devin_runner_auto` 경유).
- **동작**: reap → capacity → preflight → `devin_dispatch.ps1 -Brief` 직접 제출(auto_route 미경유). 경합 시 최소 15초(`DISPATCH_CONTEND_WAIT_FLOOR_SEC`) 재제출.
- **종료코드**: 0 수용/완료 · 4 capacity BLOCKED(LOW_RAM/SLOTS_FULL) · **5 SINGLETON_BUSY** → `-Brief` 재시도 대신 인박스 기입+킥으로 전환.

---

## 4. 병렬 fan-out 규약 (6~10+ 동시 위임)

```
1 user 입력 → file-disjoint 서브브리프 N개 → 인박스 동시 기입
            → DevinDispatchWatch 킥 1회 → 디스패처가 RAM/file-disjoint 게이트로 병렬 수용
```

| 생산자 | 배치 상한 | outstanding 상한 | 비고 |
|---|---|---|---|
| `agy_intake --once --live` | MAX_PER_BATCH=6/입력 | OUTSTANDING_CAP=12 (waiting+running) | QUEUED #600-889, 텍스트 해시 dedupe |
| `agy_intake --desktop` | DESKTOP_CAP=10 | 동일 cap 내 allocation | 파일 미지정=research-only; allocation≥2면 독립검증 서브브리프 추가 |
| 오케스트레이터/기타 | 디스패처 실질 게이트만 | 생산자 자체 상한 권장 | 6~10 동시 기입은 999 cap에서 수용 가능 |

- **file-disjoint**: 첫 섹션이 경로를 소유하고 이후 섹션은 read-only로 강등(agy_intake `claimed` 로직). 디스패처 pinned-file 검사가 겹침을 거부하므로 **생산자가 사전 분할에 책임**을 진다.
- **dedupe 2층**: 생산자 측(텍스트 해시/route ledger sha) + 디스패처 측(채널 DONE 매칭·run lock). 같은 요청은 한 번만 등록.

---

## 5. Antigravity Desktop 통합 지점

- **훅**: `.agents/hooks.json` → `agy_intake.py --desktop-hook pre`(`register_desktop` 마킹) / `--desktop-hook stop`(모델 종료 시 `allow` 또는 `continue`+진행 ephemeralMessage 주입, `agy_intake.py:705-740`).
- **수집**: brain transcript의 `USER_EXPLICIT/USER_INPUT` 워터마크 → grace 6분 → agy 자체 위임 감지(`DEVIN_CALL_RE`) → classify → split → `PASTE_DEVIN_agydesk-<conv>-<step>-NN.txt` 기입 → kick.
- **route-supervision**: `agy_devin.py` `_router`는 job별 `AWX_AUTO_ROUTE_STATE` 스코프로 `auto_route route` 호출. DEPTH를 설정하지 않으므로 최상위 agy는 route 가능; **agy가 디스패치 자식이면 exit 5 → RUNNER/DIRECT-BRIEF로 폴백**.
- **entitlement**: `DESKTOP_FREE_UNTIL=2026-12-01` — 만료 후 `--desktop` intake 전체 HOLD.

---

## 6. 알려진 드리프트 / 주의

1. **CPU 게이트 비대칭**: `auto_route.py:67`이 `cpuSoftPercent=cpuPegPercent=87`을 하드코딩해 `dispatch.config.json`의 101을 덮어쓴다. CPU 87~101% 구간에서 ROUTE만 CPU_WAIT하고 인박스 경로는 통과 — 라이브 값은 LIVE_STATE §0이 우선.
2. **exit 5 이중의미**: route 5=recursion_guard, runner 5=SINGLETON_BUSY — 로그에 출처 명시.
3. **과거 상한 전부 SUPERSEDED**: 3/5/6/10/15/20/40/60, per-owner 2, softCap 10 — 기억이 아니라 라이브 파일을 읽는다(LIVE_STATE §6).

---

## 7. 검증 체크리스트

- [x] `data/agent-handoff/autoroute-bridge-contract.json` 기계판 계약 작성(3레인/종료코드/fan-out 규약)
- [x] 재귀 가드·싱글톤·인박스·킥·Desktop 훅 지점 소스 확인(`auto_route.py:393`, `devin_dispatch.ps1:72,391`, `agy_intake.py:517,705`, `agy_devin.py:463`)
- [x] 6x 오케스트레이터 보드의 d3 `DISPATCH_FAILED exit=5` 실사례를 SINGLETON_BUSY로 귀인(재귀 가드 아님)
- [x] 금지 사항 준수: DEPTH 해제 우회 금지, devin.exe 직접 spawn 금지, 401/403/429·exit4·route exit5 재시도 금지
- [x] **재검증 2026-11-18 12:46 KST** (dispatch-20261118-124354_d937b291): 본 문서와 계약 JSON의 모든 `file:line` 인용을 라이브 소스에 대조 — 전부 일치. 증거 `data/agent-handoff/devin-unlimited-6x-d3-autoroute-intake-bridge-20261118-1218/verify-source-checks.log`
- [x] **재검증 2026-11-18 13:05 KST** (dispatch-20261118-130328_201ddd49): 동일 브리프 재큐잉분 — 모든 `file:line` 인용 재대조 전부 일치, agy P1 신호 `8f38ce232bcf` validate PASS(중복 발행 없이 기존 신호 유지), 보드 스냅샷 갱신. 증거 `data/agent-handoff/devin-unlimited-6x-d3-autoroute-intake-bridge-20261118-1222/verify-source-checks.log` + `board.json`
