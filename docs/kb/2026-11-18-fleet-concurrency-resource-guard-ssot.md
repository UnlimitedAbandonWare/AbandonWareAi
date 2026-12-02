# 2026-11-18 대규모 함대 자원 가드 및 고동시성 실행 안정성 SSOT (P1)

> **문서 ID**: `KB-20261118-FLEET-CONCURRENCY-RESOURCE-GUARD`  
> **우선순위**: **P1**  
> **수신 대상**: `grokbot`, `devin`, `codex`, `agy`  
> **기준 일시**: 2026-11-18 KST  
> **실증 출처**: `LIVE_STATE.md` §1-3 (09:19 KST 생성본) + `devin-dispatch/dispatch.config.json` 직독 + 본 세션 실측 (RAM 26.4 GB 여유, CPU 30~79% 변동, devin.exe 8~10기, 18180 HTTP 200)

---

## 1. 개요 및 실시간 자원 상태

2026-11-18 09:38 KST 기준 데빈 헤드리스 런이 백그라운드에서 동시 가동 중이며(devin.exe 8기, 90분 이내 활성 런 디렉터리 19개), 가용 메모리 26.4 GB, CPU 74%(09:19~09:38 표본 범위 30~79%)의 안정적인 여유 마진(Headroom)을 유지하고 있습니다.
2026-11-16 KST 사용자 결정(`_note_restore999_20261116_1447`, 14:47 KST 복구 승인)에 따라 **무제한(999) 모드**가 활성화되어 있으나, 실질적인 기동 제약은 고정된 세션 수가 아니라 **물리적 자원 여유도·레이트리밋 쿨다운·파일 격리 무결성**에 의해 통제됩니다. `honorPoolTargetCap=false`이므로 풀 목표치가 전역 상한을 낮추지 않습니다.

---

## 2. 3대 자원 안전 임계치 (Resource Guards)

1. **가용 RAM 하한선 (Free RAM Guard)**: 신규 워커 시작 시 최소 **4 GB 이상**의 가용 RAM 필요 (`minFreeRamGB=4`, `minFreeRamForSoftCapGB=4`). 미달 시 디스패처가 신규 진입을 일시 유예(Back-off)합니다.
2. **CPU 소프트 캡 (CPU Soft-cap)**: `cpuPegPercent=101`, `cpuSoftCapPercent=101` — 사실상 CPU 게이트는 해제 상태이며, 과열 시(101% = 논리적 최대 초과 불가)에만 스케줄러가 개입하는 구조입니다. 단, 과거 cpu_peg 기록(90%/70%)은 SUPERSEDED이며 적용 금지입니다.
3. **10초 기동 간격 (10s Start Stagger)**: `startStaggerSec=10` — 복수 브리프 동시 접수 시에도 최소 10초 간격 순차 기동으로 프로세스 생성 폭주(Thundering Herd)를 방지합니다. `maxStartsPerTick=999`와 병존하므로 간격만 보장되면 틱당 수는 제한 없습니다.

---

## 3. 무제한 모드 하 프로세스 과부하 방지

무제한(999)은 "아무 제약 없음"이 아니라 "숫자 상한 폐지 + 물리 게이트만 유지"를 의미합니다. 과부하 방지 실질 장치:

- **진입 게이트(Admission)**: 신규 런 1개당 가용 RAM ≥ 4 GB 재확인. 미달이면 큐 대기(브리프 유지, 드롭 아님).
- **레이트리밋 쿨다운**: 429/401/403 히트 시 즉시 재시도 금지. 쿨다운 종료 + 90s 패드(`rateLimitPadSec=90`) 후 `rateLimitRequeueMax=1`로 1회만 자동 재등록.
- **파일-비중복(File-Disjoint)**: pinned 파일·lease·scope가 겹치는 브리프는 신규 진입 유예(`disjointScopeRequired`).
- **스톨 워치독(tfFallback)**: 라이브 로그/이벤트 바이트 증가 없이 프로세스 트리 CPU 성장 < 3s가 300s 지속 = stall로 판정(Devin hard limit = dispatcher TimeboxMin 25). scopeOwners 외 런은 observe 모드(기록만, kill 없음).
- **공정성 잔여 장치**: `perOwnerGuaranteed=1` — 모든 오너에게 최소 1슬롯 보장(독점 방지). perOwnerMax는 999이나 오너 식별 자체는 유지.

---

## 4. 40분 연속 가동 관제 지침

장시간 고동시성 운용 시 다음을 주기적으로 감시합니다(권장 10분 주기):

1. `Get-LiveState.ps1` 재생성 또는 `LIVE_STATE.md` §3 라이브 카운트 갱신 — Free RAM/CPU/Devin·Codex 활성 수.
2. 가용 RAM이 4 GB 하한에 접근하는지 추적 — 런 증가에 따른 단조 감소는 메모리 누수 신호.
3. 좀비 런 점검 — `devin-dispatch/runs/`의 90분 초과 open 디렉터리, 잔류 lock 파일 증가(현재 33개, stale 포함 가능), devin.exe 수와 런 디렉터리 수의 괴리.
4. 18180 주 표면(Primary Surface) HTTP 200 응답 — 포트 고갈·프록시 중단 감시(현재 정상, listen PID 확인).
5. 레이트리밋 상태 — `LIVE_STATE.md` §1 rate-limit 블록의 `active`/`cooldownUntilUtc` (현재 `active=false`, lookback 60분 내 0히트).

---

## 5. 검증 및 인수 기준

- [x] `data/agent-handoff/devin-orchestrator/fleet-resource-health-card.json` 최신 계측치로 갱신 완료 (09:38 KST)
- [x] RAM 26.4 GB, CPU 74%(표본 30~79%), devin.exe 8기, codex exec 0, 18180 HTTP 200 실측 완료
- [x] Free RAM ≥ 4 GB / CPU 101% soft-cap / 10s stagger 3대 임계치 SSOT 확정
- [x] 무제한 모드 과부하 방지 장치 5종 + 40분 연속 관제 절차 5항 문서화
