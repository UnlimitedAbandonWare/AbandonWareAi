# Codex 세션 마찰(Friction) 분석 및 자율 장애 복구 가이드

- **문서 식별자**: `DEVIN-FRICTION-RECOVERY-v2` (2026-11-18 보강: 전 도구군 30초 타임아웃 일반화 + HOLD(REASON) 격리 기준 정밀화 + 기계 판독 룰셋 연계)
- **적용 대상**: demo-1 Codex/Devin 실행 세션 및 도구 오케스트레이션
- **우선순위**: P0 (장애 회피 및 복구)
- **근거 표본**: 2026-11-15 ~ 2026-11-18 최근 3일간 Codex 세션 분석 (24개 표본, 202건 완료 명령 중 27건 비영/실패, 13.4%)
- **기계 판독 룰셋(SSOT)**: `data/agent-handoff/devin-orchestrator/friction_recovery_ruleset.json` — 본 문서 §3~§4의 판정 기준을 JSON으로 고정
- **분모 병기 (정직성)**: 2026-11-18 09:33 KST 꼬리 1MiB 재표본 재계측은 전체 명령 276건 중 26건 실패로 집계되었다 (`data/agent-handoff/devin-6x-d1-session-lease-20261118-0915/friction-tool-summary.json`). 두 수치는 표본 창·집계 대상(완료 명령 vs 전체 명령)이 달라 병존하며, 차이 원인은 `data/agent-handoff/devin-orchestrator/codex-session-lease-audit.json`의 `snapshotDiscrepancy`에 기록되어 있다.

---

## 1. 세션 마찰 계량 요약 및 원인 분석

`scripts/codex_session_friction.py` 및 `scripts/codex_session_read_stats.py`로 정량 분석한 장애 통계:

| 도구군 (Tool Family) | 총 호출 수 | 실패 건수 | 주 실패 원인 (Failure Class) | 최대 소요 시간 |
|---|---|---|---|---|
| **node** | 10회 | **7회 (70%)** | `other`(6), `timeout`(1) | 6.35s |
| **rg (ripgrep)** | 17회 | **5회 (29.4%)** | `permission-denied`(1), `lease-conflict`(1), `other`(3) | 0.89s |
| **powershell** | 39회 | **5회 (12.8%)** | `timeout`(2), `lease-conflict`(1), `other`(2) | 54.02s |
| **python** | 12회 | **3회 (25%)** | `other`(3) | 32.63s |
| **gradlew.bat** | 3회 | **1회 (33.3%)** | `other`(1, 긴 대기 및 빌드 락 경합) | 39.41s |
| **agent_preflight.py** | 1회 | **1회 (100%)** | `secret-guard` 오탐에 의한 중단 | 41.83s |

---

## 2. 장애 유형별 Devin SWE-2 Max 자율 복구 절차

### 2.1 Node.js 타임아웃 및 스크립트 실행 실패
- **발생 양상**: `lens_visual_check.cjs` 또는 프론트엔드 모듈 검증 중 무응답 대기 후 타임아웃 발생.
- **복구 전략**:
  1. 단일 명령 타임아웃 30초(§3 전 도구군 공통 기준) 초과 시 프로세스 트리 자동 종료 후 `NODE_TIMEOUT`으로 기록.
  2. 사전 모듈 확인: `node -v` 및 `node_modules` 존재 여부를 확인하고, 없을 경우 오프라인 목(Mock) 하네스로 자동 대체.
  3. 헤드리스 렌더링 검사는 결과 파일(`results.json`) 존재 유무로 최종 판정.

### 2.2 Ripgrep(`rg`) 권한 거부 및 Lease 충돌
- **발생 양상**: `.pytest_cache`, 빌드 임시 디렉터리 접근 시 `PermissionDenied` 발생, 타 프로세스 점유 파일에 대한 탐색 실패.
- **복구 전략**:
  1. 전체 검색 시 제외 플래그 표준화: `-g '!build/' -g '!.pytest_cache/' -g '!var/'`.
  2. 에이전트 소유권 충돌 시 `scripts/agent_scope_lease.py who`를 통해 점유자 확인 후 파일 격리 분기.

### 2.3 PowerShell 장기 블로킹 및 인코딩 마찰
- **발생 양상**: 표준 출력 버퍼 블로킹 및 CP949/UTF-8 인코딩 깨짐에 의한 정규식 매칭 실패.
- **복구 전략**:
  1. 모든 PowerShell 명령 앞단에 `[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)` 강제.
  2. 백그라운드 프로세스는 `-NoProfile -ExecutionPolicy Bypass`를 기본 적용하고 세션 간 독립 파이프 분리.

### 2.4 Secret-Guard 오탐 회피
- **발생 양상**: 환경 변수명(예: `OPENAI_API_KEY`)이나 마스킹된 로그 패턴을 실제 키로 오인하여 `agent_preflight.py` 중단.
- **복구 전략**:
  1. 출력 로그는 반드시 `hasKey: true`, `keySource: ENV` 등의 카운트 및 부울값만 반환.
  2. 키 원문, 접두사, 토큰 스트링의 터미널 출력을 절대 금지.

---

## 3. 타임아웃·재시도 한도 및 HOLD(REASON) 격리 표준

### 3.1 단일 명령 타임아웃 30초 (전 도구군 공통)

- **기준**: node, rg, powershell, python, gradlew, bat/cmd 등 모든 도구군의 **단일 명령 실행 벽시계 30초**를 상한으로 한다.
- **적용**: 30초 초과 시 해당 프로세스 트리를 종료하고 `failureClass=timeout`(또는 해당 클래스)으로 기록한다.
- **예외 없음**: 장기 실행이 예정된 작업(서버 기동, 빌드, 대용량 스캔)은 타임아웃을 늘리지 않고, **백그라운드 완전 분리 + 결과 파일 폴링**으로 우회한다. 30초 한도 자체는 완화하지 않는다.
- **hold-window 상한**: lease 보유 구간도 30초 이내를 목표로 한다. 표본 최장 61.8s(`codex_work_checkpoint.py` begin/seal)가 동시 진입 워커 충돌 창을 넓힌 경로이므로, 장기 보유가 필요하면 `heartbeat`으로 TTL을 갱신하며 작업을 분할한다.

### 3.2 재시도 한도: 인자 변경 1회

- 동일 명령 오류 발생 시 **최대 1회**에 한해 **인자·경로·인코딩·지터 중 하나 이상을 변경**한 재시도만 허용한다.
- 동일 인자 무변경 재실행은 재시도로 인정하지 않는다 (재시도 폭풍 방지 — 표본 `repeatExtraCalls=10`).
- lease `exit 7` 계열은 예외적으로 호출자 지터 100~500ms 내 **최대 3회**까지 허용한다 (KB 임차 규약 §2). 그 외 모든 클래스는 1회가 상한이다.

### 3.3 HOLD(REASON) 격리 기준 (1회 재시도 실패 시)

- **발동**: 유효 재시도 1회 후에도 동일 실패가 재현되면 즉시 `HOLD(REASON)`을 선언한다.
- **REASON 형식**: `HOLD(<failureClass>:<toolFamily>:<exitOrSignal>)` — 예: `HOLD(lease-conflict:python:exit7)`, `HOLD(NODE_TIMEOUT:node:hang)`. 클래스 ID는 `friction_recovery_ruleset.json`의 `failureClasses[].id`를 사용한다.
- **격리 범위**: 실패한 **서브태스크와 그 파일 스코프에 한정**한다. 잔여 독립 태스크는 중단 없이 지속 진행한다.
- **기록 의무**: HOLD 선언 시 (a) 실행한 명령, (b) exit code/신호, (c) 벽시계 소요, (d) failureClass, (e) 시도 횟수를 증거 파일에 1줄로 남긴다.
- **해제 조건**: 원인 제거가 확인되고 인간/관제자의 재지시가 있을 때만 해제한다. 자동 un-hold는 금지한다.
- **전파 금지**: 서브태스크 HOLD를 세션·워커 전체 중단(`Global HOLD`)으로 전파하는 것을 엄격히 금지한다.
- **핸드오프**: 자율 복구 불가 사유(규칙 충돌, 소유자 불명 stale lock, 실제 비밀 노출 징후)는 재시도 없이 즉시 HOLD 후 증거와 함께 핸드오프한다.

---

## 4. 기계 판독 복구 룰셋 (자동 판정 SSOT)

클래스별 탐지 신호·복구 절차·재시도 한도·HOLD 사유를 `data/agent-handoff/devin-orchestrator/friction_recovery_ruleset.json`에 구조화했다. 디스패처·워커는 §3 판정 시 해당 JSON의 `failureClasses[].id`·`holdReason`을 그대로 사용한다.

| 클래스 ID | 대표 증상 | 1차 복구 | 격리 사유 |
|---|---|---|---|
| `NODE_TIMEOUT` | node 무응답, results.json 미생성 | 30초 kill → `node -v`/`node_modules` 확인 → 목 하네스 | `HOLD(NODE_TIMEOUT:node:hang)` |
| `LEASE_CONFLICT` | exit 7, claim 경합, stale lock | check→지터 3회→claim; stale는 사망 입증 후 reclaim | `HOLD(LEASE_CONFLICT:<family>:exit7)` |
| `POWERSHELL_BLOCKING` | 출력 버퍼 교착, CP949 깨짐, `$_` 소실 | UTF8 강제 + 단일따옴표/python 대체 | `HOLD(POWERSHELL_BLOCKING:powershell:stall)` |
| `PERMISSION_DENIED_SCAN` | build/.gradle/node_modules 접근 거부 | 제외 플래그 표준화 + 깊이 상한 | `HOLD(PERMISSION_DENIED_SCAN:<family>:eacces)` |
| `SECRET_GUARD_FALSE_POSITIVE` | preflight 오탐 중단 | 마스킹 출력 교정 1회 (가드 약화 금지) | `HOLD(SECRET_GUARD_FALSE_POSITIVE:preflight:abort)` |
| `GRADLE_BUILD_LOCK` | 빌드 락 경합, 출력 충돌 | per-run splitBuildOutputs 분리 + focused task | `HOLD(GRADLE_BUILD_LOCK:gradlew:lock)` |
| `IO_MISSING` | 경로 부재, 이동된 산출물 | Test-Path 후 glob 재탐색 | `HOLD(IO_MISSING:<family>:enoent)` |
| `ENCODING_OR_SHELL_PARSE` | 인용부호 파싱 오류, 인코딩 깨짐 | UTF8 강제 + 스크립트 파일 분리 | `HOLD(ENCODING_OR_SHELL_PARSE:<family>:parse)` |
