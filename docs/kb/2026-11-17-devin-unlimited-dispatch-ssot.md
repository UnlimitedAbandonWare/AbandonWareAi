# Devin Dispatch 상한 복구 기록 (2026-11-18)

> 이 문서는 당시 상한 회귀 복구의 근거다. 새 실행의 admission은 [LIVE_STATE.md](../../data/agent-handoff/LIVE_STATE.md)를 확인하고 기존 run ID로 상태를 읽는다. 현재 에이전트 정책은 401·403·429에서 STOP_NO_REPLAY다. 아래 당시 숫자와 복구 절차를 현재 실행에 적용하기 전에 관제 규칙을 확인한다.
>
> 작성: 2026-11-18 KST · Devin dispatched run (`unlimited-6x-d1-dispatcher-cap-unblock-20261118-1220`)
> 상태: **확인됨** — 라이브 config·스크립트·LIVE_STATE 교차 검증 완료; 12:30 KST 중복 디스패치 `_1217` 런 제2차 재검증 drift 0; 12:42 KST 3중 디스패치 `_1212` 런 제3차 재검증 cap drift 0 (standingTarget 리포팅 드리프트 1건 — §1 표 주석 참조); 12:45 KST 4중 디스패치 `_20261117-174252` 런 제4차 재검증 cap drift 0 (`devin_dispatch.ps1 -Status` 실측 cap=999/capSrc=config/hardCap=999)
> 기계판독 가드: `data/agent-handoff/devin-dispatch-guard.json`

## 1. 현재 보장 상태 (2026-11-18 12:22 KST 실측, 12:30·12:42·12:45 KST 제2·3·4차 재검증 일치 — 12:45 KST 여유 RAM 24.3GB, CPU 82%, devin headless 5, 18180 HTTP 200, `-Status` cap=999/capSrc=config/hardCap=999)

`C:\Users\nninn\grokbot-tools\devin-dispatch\dispatch.config.json` 라이브 값:

| 필드 | 값 | 의미 |
|---|---|---|
| maxConcurrent / hardCapAbsolute / softCap | 999 | 사실상 무제한 |
| perOwnerMax (+ 전 Overrides) | 999 | 오너별 상한 없음 |
| maxStartsPerTick / capAfterRateLimit | 999 | 틱·쿨다운 후 상한 없음 |
| cpuPegPercent / cpuSoftCapPercent | 101 | CPU 페그 게이트 사실상 해제 |
| minFreeRamGB / minFreeRamForSoftCapGB | 4 | **유일한 실질 게이트: 신규 run당 여유 RAM ≥ 4GB** |
| honorPoolTargetCap | false | pool-target.json이 cap을 내리지 못함 |
| startStaggerSec | 10 | 시작 간격만 유지 |
| standingTargetDevin / Codex | 999 / 999 | 목표치이지 상한 아님. **LIVE_STATE §1 표기는 15/10** — pool-target.json(max 15) 계열 생성값으로 추정, `devin_dispatch.ps1`이 이 필드를 읽지 않아 cap 영향 0 |

근거 사용자 결정: **2026-11-16 14:47 KST (t4s4) "Devin 설정 다시 999 무제한으로 복구"** — 같은 날 12:00 pt1u "devin 상한 무제한, max; codex max"를 GrokBot(자동상화)이 14:11에 pt8u로 되돌린 것을 사용자가 재승인 복구. **이후 더 새로운 사용자 지시가 없는 한 어떤 봇·스크립트도 임의 롤백 금지.**

## 2. 회귀 이력 (왜 가드가 필요한가)

| 시각 | 사건 |
|---|---|
| 10-18 13:05→15:27 | cap 3 → 당일 unlimited 상향 |
| 11-01 12:45→19:56 | rate-limit으로 20→5 → 5→20 |
| 11-05 21:07→21:09 | 오해로 20→10 → 즉시 복구 |
| 11-09 21:07 | perOwnerMax=2, global 20 |
| 11-10 06:3x | global 20→40 |
| 11-11 08:41→13:29 | 60 unblock → cap15 (PC 10~15) |
| 11-12 | softCap 10↔15↔20, hardCap 15→20 |
| **11-16 12:00** | **pt1u 무제한 결정 → 전 cap 999** |
| **11-16 14:11** | **GrokBot 자동상화가 999→20 회귀** (maxConcurrent20/hard20/soft20/perOwner30/tick6/afterRL10/cpuPeg87/ramSoft8 — `*.bak-restore999-20261116-1447`에 보존) |
| **11-16 14:47** | **t4s4 사용자 승인 999 복구 → 현재 라이브** |

역사적 상한(3, 5, 10, 15, 20, 40, 60, per-owner 2, softCap 10)은 전부 **SUPERSEDED**. 메모리·핸드오프 팩·채널 헤더·AGENTS.md 줄·스킬 텍스트에 남은 숫자는 상한으로 적용하지 않는다.

## 3. 회귀 벡터와 탐지

| 벡터 | 효과 | 탐지 |
|---|---|---|
| **CONFIG_MISSING_OR_CORRUPT** | `devin_dispatch.ps1` 폴백 적용. **12:45 재판독: L87 default·L90 `$HardCap`은 이미 999로 경화** — 남은 폴백 위험은 honorPool=true(L99, stale pool-target이 cap 하향 가능), capAfterRateLimit 12(L1056), softCap 10(L1064), ramSoft 8(L1068), perOwnerMax 4(L1605), maxStartsPerTick 4(L1618) | `-Status` JSON의 `cap!=999`, `capSrc='default'`/`'pool-target'` |
| ENV_OVERRIDE | `DEVIN_MAX_CONCURRENT=<n>`가 config를 덮음 | `capSrc='env'` |
| ARG_OVERRIDE | `-MaxConcurrent <n>` 최우선 | `capSrc='arg'` |
| STALE_POOL_TARGET | honorPool=true일 때 15분 내 pool-target.json desired가 cap 하향 | `capSrc='pool-target'` |
| MEMORY_CAP_REAPPLY | 구 봇이 암기한 상한을 config에 재기록 (11-16 14:11 실사례) | config 값 ≠ expectedLive |
| OLD_BACKUP_RESTORE | `*.bak-cap15-*`, `*.bak-maxcap-*` 등 통째 복사 | 복원 후 값 불일치 |

참고: `devin_dispatch.ps1` L79-80 주석("default 6, Clamp 1..16, maxConcurrent=3 롤백")은 devincap-1018 시대 잔재 — 코드가 아니므로 무시하되, 신규 독자를 오도할 수 있음을 인지.

## 4. 에이전트·봇 행동 규칙 (자동화 가이드)

1. **암기한 상한 숫자를 절대 쓰지 않는다.** 상한이 필요하면 `LIVE_STATE.md §1` → 없으면 `dispatch.config.json`을 읽는다.
2. **불일치 발견 시 절차** (guard.json `restoreProcedure`):
   - `Get-LiveState.ps1` 재실행 → §1 확인
   - 회귀 확인 → 999 스냅샷(`dispatch.config.json.bak-prerevert-20261116-1415` = revert 전 999 보존본)의 cap 필드만 필드 단위 복구
   - `data/agent-handoff/LIVE_STATE_CONFLICTS.md`에 1줄 기록
   - `devin_dispatch.ps1 -Status` JSON에서 `cap=999, capSrc='config', hardCap=999` 확인 후 보고
3. **유지되는 실질 게이트** (무제한이어도 유지): 여유 RAM ≥ 4GB/run, 429 쿨다운(재시도 금지, 쿨다운 후 1회 재등록), file-disjoint pinned files, startStaggerSec 10.
4. **`_note_dec1` 주의**: config의 "2026-12-01 과금 시작 시 maxConcurrent=3"은 **미래 예산 제안**이지 현재 적용값이 아니다. 12-01 당일 사용자 재확인 후에만 적용.
5. **스케줄러·풀·보조 스크립트**가 cap을 바꾸려면 최신 사용자 결정 시각(현재 11-16 14:47)보다 새로운 사용자 지시가 있어야 한다. 없으면 변경 자체가 회귀.

## 5. 검증 명령

```powershell
# 라이브 cap 확인
powershell -NoProfile -File C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1 -Status
# → JSON의 cap, capSrc, hardCap 확인 (기대: 999 / config / 999)

# config 직판독
Get-Content C:\Users\nninn\grokbot-tools\devin-dispatch\dispatch.config.json -Raw | ConvertFrom-Json |
  Select-Object maxConcurrent,hardCapAbsolute,softCap,perOwnerMax,maxStartsPerTick,capAfterRateLimit,cpuPegPercent,minFreeRamGB,honorPoolTargetCap
```

## 6. 관련 파일

- 가드 스펙(기계판독): `data/agent-handoff/devin-dispatch-guard.json`
- 라이브 상태: `data/agent-handoff/LIVE_STATE.md` (§0 TOOL_MECHANICS, §1 Devin)
- dispatcher: `C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1` + `dispatch.config.json`
- 회귀 증거 백업: `dispatch.config.json.bak-restore999-20261116-1447`(회귀 상태), `dispatch.config.json.bak-prerevert-20261116-1415`(999 보존본), `devin_dispatch.ps1.bak-unlimited999-20261117`
- 작업 증거: `data/agent-handoff/devin-unlimited-6x-d1-dispatcher-cap-unblock-20261118-1220/` (1차 작성 런), `data/agent-handoff/devin-unlimited-6x-d1-dispatcher-cap-unblock-20261118-1217/` (동일 d1 브리프 중복 디스패치 — 제2차 재검증 런), `data/agent-handoff/devin-unlimited-6x-d1-dispatcher-cap-unblock-20261118-1212/` (동일 d1 브리프 3중 디스패치 — 제3차 재검증 런), `data/agent-handoff/devin-unlimited-6x-d1-dispatcher-cap-unblock-20261117-174252/` (동일 d1 브리프 4중 디스패치 — 제4차 재검증 런)
