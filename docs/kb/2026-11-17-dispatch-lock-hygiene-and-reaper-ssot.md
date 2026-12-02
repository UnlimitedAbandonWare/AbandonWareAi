# Devin Dispatch 락 하이지엔 · 리퍼(Reaper) SSOT 가이드

> 작성: 2026-11-18 KST · Devin dispatched run (`unlimited-6x-d4-singleton-lock-hygiene-20261117-1745`)
> 개정: 2026-11-18 12:39 KST · 후속 run(`...-20261118-1212`)이 `reap --dead-held`를 실제 실행해 §5를 사후 상태로 갱신
> 개정2: 2026-11-18 12:47 KST · 후속 run(`...-20261118-1218`)이 12:44~12:47 재실측 + dead-pid 싱글턴 자가회수 실증(F6) + 앵커 라인번호 현행화
> 상태: **확인** — locks/ 실측 + 리핑 실행(exit 0) + devin_runner.py·devin_dispatch.ps1 코드 앵커 교차 검증 완료
> 기계판독: `data/agent-handoff/lock-janitor-report.json`

## 1. 락 두 종류 — 역할 분리

| 락 | 경로 | 보유 주체 | 수명 |
|---|---|---|---|
| 싱글턴 스윕 락 | `locks/_dispatch.singleton.lock` | devin_dispatch.ps1 스윕 프로세스 1개 | 스윕 전체 구간 (`CreateNew`+`FileShare::None`, finally Dispose, ps1:1654) |
| 런 예약 락 | `locks/<hash12>.json` | 디스패처가 runDir 아티팩트보다 **먼저** 발행(dedupe-261101b) | 검증된 exit 수신까지; 실패·불명 시 펜싱 유지 |

- `.lock` 확장자(싱글턴)는 `locks\*.json` 런 스캔에서 제외됨 — 두 락은 같은 폴더, 다른 규약.
- 싱글턴 본문 86바이트: `{pid, host, startedAt}` — 소유자 식별용 마커일 뿐 뮤텍스 본체는 OS 핸들.

## 2. 싱글턴 대기 병목 — 실측과 계약

- **설계상 직렬화 지점**: 스윕 전체(admission→enqueue→launch)를 하나의 `FileShare::None` 핸들이 직렬화. state.json 클러버·CreateNew 레이스 방지가 목적(ps1:385-390 주석).
- **실측(2026-11-18 12:19~12:28 KST)**: 같은 스윕이 4개+ 런치를 내보내는 동안 싱글턴이 연속 held_locked — 읽기 시도 시 공유 위반.
- **대기 경로(있음, 써야 함)**:
  - ps1 관리 틱: `Enter-ManagedDispatchSingleton` 최대 ~11초 재시도(ps1:397-401)
  - runner: `wait_for_singleton(--wait-slot)` 지수백오프 0.5→8.0s(devin_runner.py:466-489)
  - `_submit_dispatch` 경쟁-사유 재시도: `DISPATCH_CONTEND_WAIT_FLOOR_SEC=15`(devin_runner.py:59)
- **계약**: 싱글턴 점유는 "빠르게 지나가는 스윕"이 정상. 피어는 fail-fast가 아니라 wait 경로로 타야 하며, 스윕은 범위를 좁게 유지할 책임이 있다.

## 3. 런 락 수명주기와 리핑 규약 (TTL)

```
reserved(hash12.json, pid=null, receiptContract=v2, generation=GUID)
  -> launched(pid 채움, run.json 생성)
  -> running(outcomePending: no-run.json≤90s / run.json running≤runTimeout+40s / timeout=0→Test-ActiveUnboundedRun)
  -> terminal(검증된 exit 수신) => dispatcher가 generation+sha256 지문 확인 후 Delete(ps1:921-940)
  -> fenced(불명·스코프손상·세대충돌) => 파일 펜싱 유지, handoffRequired, 자동해제 없음(ps1:872-905)
```

runner 측 분류(`classify_lock`, devin_runner.py:389-418):

| 클래스 | 조건 | 리핑 경로 |
|---|---|---|
| live/fresh | pid 생존 또는 age<5분 | 리핑 안 함 |
| stale | 비계약 락: pid 사망+age>5분 또는 종결 runnerCompletion | `reap` → `_stale_YYYYMMDD/` **rename**(삭제 아님) |
| held | `receiptContract`/`generation` 락 + 관측 pid 사망 | **`reap --dead-held`만** (아래 4조건 전부) |

dead-held 4조건(전부 충족 필요, devin_runner.py:974-1006):
1. `age > DEAD_HELD_MIN_AGE_MINUTES`(60분, :349)
2. 관측 pid 사망(`lock_observed_pid`: run.json pid→launchObservation.pid→lock pid 순, :360-372)
3. 세션 헬퍼 전멸(`runDir`·`runner-output`의 모든 `*.pid` 사망, :957-970)
4. 락 파일에 독점 핸들 없음(`_file_held_exclusive`, :288-302)

싱글턴 리핑(양쪽 경로):
- runner `singleton_gate`: 읽기 성공+pid 사망/공백/재활용 → 이중읽기 동일성 확인 후 unlink(devin_runner.py:421-463). 파손 JSON은 `invalid_lock` → cmd_reap이 비점유 시에만 제거(:1023-1036).
- ps1 인라인: 취득 실패 시 소유자 pid 사망/재활용/비점유-파손 → 삭제 후 재시도(ps1:403-431).

pid 검증 체인: `is_pid_alive`(OpenProcess+STILL_ACTIVE, :225-239) → 재활용 탐지 `pid_start_time`(GetProcessTimes StartTime>startedAt⇒재활용, :246-285) → 헬퍼 전멸 → 독점점유 프로브.

## 4. 멀티에이전트 파일 비겹침 핀 계약

1. 브리프의 `수정 허용/허용 파일/pinned/allowed files/write scope` 줄 → `Get-PinnedFiles`(ps1:462-…).
2. admission `files[]`가 예약 락에 **불변 스냅샷**으로 기록(`files` 필드). 이후 브리프 편집은 스코프를 바꾸지 못함(ps1:1078 주석).
3. 새 디스패치는 모든 라이브 예약의 `files`와 `Test-AwxTargetPathOverlap` 교집합 검사 → `conflict` 거부(ps1:1072-1081). 빌드 출력 경로 충돌은 `build_outputs_conflict`(ps1:1096-1104). 네이티브 lease는 `lease_scope_conflict`/`parent_scope_conflict`(ps1:519-526).
4. **fail-closed**: 스코프 판독 불가·손상·세대 불일치 → `runlock_scope_unconfirmed`/`corrupt_lock_scope_unknown`/`reservation_generation_conflicts_with_pinned_state` → 자동 해제 없이 `dispatch_owner_reconcile_*` handoff.

## 5. 실측 스냅샷 + 리핑 실행 (2026-11-18 12:19~12:39 KST)

- 런 락 10개(리핑 전): **live 7**, **dead-held 대기 3** (pid·tf-watch 헬퍼 전멸 확인):
  - `6ad2a3c6546d` flash-prefilter, 66.4분, run.json=running이나 pid 24868 사망 → **archived**
  - `a46337745d02` concurrency-mgr, 67.0분, pid 27052 사망 → **archived**
  - `ef6a42157ca7` doc-refresh, 60.4분, **run.json 자체 부재**(영수증 전 사망 고아 예약) → **archived**
- **리핑 실행**: `python -B scripts/devin_runner.py reap --dead-held` (12:38 KST, exit 0) → 3건 전부 `_stale_20261118/`로 **rename 아카이브**(삭제 아님). 사후 `status --json`: activeRuns=7, **deadLocks=0**, freeSlots=992/999.
- 싱글턴: 관측 구간 내내 held_locked(스윕 진행 중) — 정상 직렬화, 리퍼가 올바르게 SKIP.
- 아카이브: `_stale_*` 18디렉터리/617파일. 스파이크 11-09(201), 11-10(148), 11-11(117) = 무제한 전환 churn. 보존 TTL 없음.

### 5b. 재실측 + dead-pid 싱글턴 자가회수 실증 (2026-11-18 12:44~12:47 KST, run `...-20261118-1218`)

- 런 락 5개 전부 **live**: 09778cb4712d(d6-fleet-synthesis, pid 80632, 27.1m), 81b588b0ee80(d1-cap, 84908, 4.0m), 52e5fe2d7397(d2-subplugin, 79668, 3.4m), c9190eb8ab0c(d3-autoroute, 88752, 2.8m), a8edfdf7364d(본 run d4, 88768, 2.3m). dead-held 후보 **0** — 12:38 수동 리핑이 누적을 정리한 상태 유지 확인.
- **싱글턴 dead-pid 잔여 마커 실증(12:46)**: 12:41:48에 스윕(pid 89768)이 쓴 `_dispatch.singleton.lock`이 Dispose 정리 없이 남아(파일은 판독 가능, 점유 핸들 없음) 약 4분간 방치 → 관측자의 `singleton_gate` 프로브가 `state=reaped reason=dead-pid`로 즉시 unlink. 이후 차기 라이브 스윕이 재취득해 12:47에는 다시 held_locked. **자가회수 경로가 설계대로 동작함을 실증** — 어떤 게이트 호출이든 dead-pid 마커를 접촉 즉시 회수하며, ps1도 취득 실패 시 인라인 리핑.
- **2차 리핑 실행**: `reap --dead-held`(12:47, exit 0) — dead 락 0건, 싱글턴 held_locked 정상 SKIP. 사후 `status --json`: activeRuns=5, deadLocks=0, freeSlots=994/999, freeRam=24.68GB. 큐 open=438, Downloads 대기 브리프=2011.
- 아카이브 불변: `_stale_*` 18디렉터리/617파일(본 run 이동 0건).

## 6. 갭과 권고 (코드 변경은 이 레인 범위 밖 — codex 신호로 이관)

| ID | 심각도 | 내용 | 권고 |
|---|---|---|---|
| F1 | HIGH | `cmd_auto`의 자동 리핑이 `Namespace(force=True)`만 전달 → `--dead-held` 영원히 미적용(devin_runner.py:1249↔1088-1089). 실증: 3개 held 락이 60~67분 누적 후 12:38 수동 리핑으로 회수됨. **12:47 재확인: :1249 미수정, 신호 0d55e0bf04f1 status=new** | `reap_args`에 `dead_held=True` 포함(4조건 게이트로 여전히 안전) — codex 레인 신호 이관 |
| F2 | MED | `cmd_status` 경고 문구가 `reap`만 안내(:690) — held 락은 그 명령으로 안 지워짐. 12:47 재확인 미수정 | held 클래스 존재 시 `reap --dead-held`로 문구 분기 |
| F3 | MED | run.json 부재 고아 예약도 60분 바닥 적용 → 핀 펜싱 최대 ~59분 | run.json 부재(영수증 미개봉) 시 바닥을 15분 등으로 단축 검토 |
| F4 | LOW | `_stale_*` 아카이브 무제한 누적(617파일, 12:47 불변) | N일(권고 14일) 초과분 프루닝 또는 일자별 인덱스 압축 |
| F5 | INFO | 싱글턴 장시간 점유 시 피어 대기 증가 | wait 경로 강제 + 스윕 범위 최소화(§2 계약) |
| F6 | INFO | 스윕 종료 시 Dispose 미경유 dead-pid 싱글턴 마커 잔존 확인(12:46, pid 89768, ~4분) — 게이트 접촉 즉시 자가회수됨 | 결함 아닌 설계상 잔여로 기록; 별도 조치 불필요 |

## 7. 리퍼 메트릭 규격 (자가 회수 관측성)

자니터 호출 1회당 `data/agent-handoff/lock-janitor-metrics.log`에 JSON 1객체 append(스키마 `awx.lock-janitor-metrics.v1`):

`janitorRunId, startedAtUtc, finishedAtUtc, durationMs, locksDir, mode, scanned, classified{live,fresh,stale,held,deadHeld,corrupt}, reaped{stale,deadHeld,singletonDeadPid,singletonRecycledPid,singletonBlankPid,corruptSingleton}, skipped{heldLivePid,freshUnderGrace,exclusiveHolder,sessionHelperAlive,reapFailed,heldNoDeadHeldFlag}, archive{dir,moved,renamed}, singleton{state,pid,action}, failures, exitCode`

규칙: 예약은 삭제 금지·rename 아카이브만. dead-held는 4조건 전부 충족 시에만. 메트릭은 카운트 전용(브리프 본문·비밀·env 값 금지).

## 8. 근거

- `scripts/devin_runner.py`: :348-349 TTL, :389-418 classify_lock, :421-463 singleton_gate, :974-1006 dead_held_locks, :1009-1111 cmd_reap, :1236-1382 cmd_auto(자동리핑 :1249), :690 status 힌트
- `devin-dispatch/devin_dispatch.ps1`: :385-431 싱글턴 취득·인라인 리핑, :840-945 Get-LiveRuns 리컨실, :1060-1104 admission 비겹침, :1114-1117 예약 발행, :1654 finally Dispose
- 실측: `python -B scripts/devin_runner.py status --json`(12:26·12:38 사후·12:47), 락 JSON·run.json·*.pid 직접 판독, is_pid_alive 프로브, `classify_lock`/`dead_held_locks`/`singleton_gate` 직접 호출
- 실행 증거 1: `data/agent-handoff/devin-unlimited-6x-d4-singleton-lock-hygiene-20261118-1212/` — `reap --dead-held` exit 0, 3건 아카이브, 사후 deadLocks=0
- 실행 증거 2: `data/agent-handoff/devin-unlimited-6x-d4-singleton-lock-hygiene-20261118-1218/` — 2차 `reap --dead-held` exit 0(후보 0), dead-pid 싱글턴 자가회수 실증(pid 89768), 사후 deadLocks=0·active 5/999
- 미실행: dispatch -DryRun, live 18180 확인(범위 밖), devin_runner.py/ps1 코드 수정(F1·F2는 codex 레인 신호로 이관)
