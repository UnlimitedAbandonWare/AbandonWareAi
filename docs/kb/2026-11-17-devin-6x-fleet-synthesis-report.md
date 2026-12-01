# KB-20261117-DEVIN-6X-UNLIMITED-FLEET-SYNTHESIS (P0, 수신: agy/grokbot/codex/devin)

작성: d6-fleet-synthesis-lead (devin-dispatch `20261118-121937_..._df5ae4a6`) — 2026-11-18 KST
원장 SSOT: `data/agent-handoff/orchestra/DEVIN_6X_EXECUTION_LEDGER.json` (본 문서와 1:1 대응)
보드: `data/agent-handoff/devin-orchestrator/ORCHESTRATOR_BOARD_6X_UNLIMITED.json` (supervise 자동 갱신, 수동 편집 안 함)

## 1. 함대 정체와 두 번의 오케스트레이션 창

- fleet `unlimited-6x` (워커 d1~d5 + 종합 d6): 디스패처·플러그인·동시성 병목의 "원천 해소"를 목표로 하는 6-워커 무제한 동시성 실험.
- **wave-1 (2026-11-17 17:42 KST)**: agy 발주 신호 6건 발행 → 17:51-17:54 관리형 큐가 6개 run 전원 디스패치 → **6/6 무산출 종료** (run dir에 meta/admission/build-receipt만, stdout·stderr·exit_code·shared-receipt·verdict 전무, deliverable 0/12, evidence dir 0/6). admission ok=true로 접수 단계는 정상 — 자식 프로세스 조기 사망.
- **wave-2 (2026-11-18 12:12 KST)**: 보드 `ORCHESTRATOR_BOARD_6X_UNLIMITED` 생성(active_loop, target 40m). 보드 내부 디스패치 경로는 **6/6 exit=5** 기록(12:12, `Dispatch returned exit=5`) → 보상으로 브리프 재페이스트(_1217~_1220) → **관리형 큐 경유로 전원 기동·완결 성공**: d6 12:19:37(_1212), d1 12:21:27(_1220), d2 12:23:27(_1743), d3 12:24:09(_1744), d4 12:24:51(_1745), d5 12:25:21(_1746). 부산물로 7x-d4 잔여 재시도(122248)도 동시 소화·성공(agy 신호 78b6f350d524).
- 판정 원칙(7X와 동일): DONE = 채널 DONE 라인 + 산출물 실재 + rulecheck 근거; 무산출은 `DISPATCH_FAILED_NO_ARTIFACT`; 미실행은 `NOT_RUN + 사유`.

## 2. 워커별 상태 원장 (12:40 KST 확정 — 상세는 ledger `workers[]`)

| 워커 | 우선 | 산출물(2종, SHA-256은 원장) | wave-1 | wave-2 | verdict·rulecheck | 상태 |
|---|---|---|---|---|---|---|
| d1 dispatcher-cap-unblock | P0 | dispatch-ssot.md + devin-dispatch-guard.json (parse OK) | 무산출(_45e9f145) | 122127(_1220)+122642(_1217)+123346(_1212) | DONE×2·PASS | **DONE_VERIFIED** |
| d2 subplugin-mcp-modernizer | P0 | sub-mcp-resiliency-guide.md + devin-sub-resiliency-spec.json (parse OK) | 무산출(_e6337ba5) | 122327(_1743) | DONE·PASS BLOCK=0 | **DONE_VERIFIED** |
| d3 autoroute-intake-bridge | P1 | autoroute-intake-unified-bridge.md + autoroute-bridge-contract.json (parse OK) | 무산출(_dd9257d9) | 122409(_1744) | DONE·PASS 0/0/0 | **DONE_VERIFIED** |
| d4 singleton-lock-hygiene | P1 | lock-hygiene-and-reaper-ssot.md + lock-janitor-report.json (parse OK) | 무산출(_9f95a81a) | 122445(_1745) | DONE·PASS 0/0/0 | **DONE_VERIFIED** |
| d5 fleet-surface-sentinel | P1 | fleet-surface-health.md + fleet-surface-health-card.json (parse OK) | 무산출(_31d539d8) | 122521(_1746) | PASS·PASS 0/0/0 | **DONE_VERIFIED** |
| d6 fleet-synthesis-lead | P0 | 본 문서 + DEVIN_6X_EXECUTION_LEDGER.json | 무산출(_dd80f535) | 121937(_1212, 본 런) | 종료 시 기록 | RUNNING→DONE |

- 산출물 **12/12 존재**, JSON 5/5 `json.load` OK, 워커 rulecheck 전원 PASS(BLOCK=0). result 신호 6건 확정(§5).
- **중복 기동 실측**: d1이 서로 다른 브리프 파일명(_1220/_1217/_1212)으로 3회 기동 — _1217 런은 형제 산출물 감지 후 2차 검증+refresh로 수렴(Verdict DONE, 신호 b5e0d6bc2607 "drift 0"), _1212 런도 형제 감지 후 수렴 중(12:40). 파일 충돌 0이나 동일 요청 다중 등록의 실비용(슬롯·CPU) 실증 → dedupe 게이트 요구 정당화.

## 3. 병목 원천 분석 (디스패처·플러그인·동시성)

### 3.1 확인된 병목 3종 (증거 기반)

1. **무산출 자식 사망 (wave-1, 6/6)**: `admission.json ok=true` + `build-receipt evidence=configured-not-executed` + meta.json까지 쓰인 뒤 stdout/stderr/verdict/shared-receipt가 하나도 없음 — 디스패처가 자식을 만들었으나 runner가 출력을 남기기 전에 사망. 7X-fleet의 d4와 동일 패턴(접수 게이트 통과 후 조기 종료). 재발 방지는 자식 기동 직후 liveness 프로브(첫 stdout 바이트 감시)가 필요.
2. **보드 내부 디스패치 경로 exit=5 (wave-2, 6/6)**: 12:12 보드가 직접 발사한 6건 전원 `Dispatch returned exit=5`. devin_dispatch.ps1 코드상 exit=5는 (a) `shared_receipt_unavailable` — shared-dispatch 어댑터의 JSON 영수증 파싱 실패, (b) reservation release mutation 실패 두 경로뿐. 같은 시각 관리형 큐(`-Brief` 경유)는 정상 기동했으므로 **실패는 수용 게이트가 아니라 orchestrator→dispatcher 직접호출 경로**(shared-run/reservation 계층)에 국한됨.
3. **재페이스트 다판본 누적**: 같은 요청이 브리프 파일 타임스탐프만 바꿔 최대 3판(_1212/_1217/_1220, d6도 _1212/_1219 2판) 등록됨. 관리형 큐가 wave-1의 _174x 브리프까지 긁어 기동(d2-d4) — **같은 요청 다중 등록 → 중복 기동 위험**. 현재까지 워커당 실기동은 1회(d1=_1220, d2=_1743, d3=_1744, d4=_1745, d6=_1212)로 수렴했으나, 잔여 마커(_1212/_1217/_1218)가 큐에 남아 있으면 이후 틱에서 2차 기동 가능 — 7X에서 12건 누적된 '중복 디스패치 무해 수렴' 패턴 재현 가능성. dedupe 게이트(요청 해시=태스크 id 기준 1회 등록) 필요.

### 3.2 병목이 아닌 것 (반증)

- **수용 용량**: dispatch.config.json 실측 maxConcurrent=999 / hardCapAbsolute=999 / softCap=999 / perOwnerMax=999 / maxStartsPerTick=999 / cpuPegPercent=101 / minFreeRamGB=4 / startStaggerSec=10 (LIVE_STATE §1과 일치, `_note_restore999_20261116_1447`). 상한이 병목이 아니라는 d1 워커의 전제를 원장 차원에서 재확인.
- **자원**: 관측 시점 devin.exe 최대 8개 동시 + FreeRAM ~25GB — RAM 4GB 게이트 여유 충분, CPU 80-90%대는 시작 게이트(cpuPeg 101) 미해당.
- **표면**: 18180 /chat HTTP 200 (LIVE_STATE 12:20, java PID 85080).
- **신호 스토어**: inbox order 신호는 wave-1 원본 6건만 존재 — 보드 재발주는 로그 기록이며 signal store 중복 파일 0.

## 4. 완전 무인 운영 체계 (synthesis 판정)

현재 관측으로 도출되는 무인 운영 필수 요소:

1. **단일 진입 큐만 허용**: 보드/오케스트레이터의 직접 `-Brief` 호출을 금지하고 관리형 대기열(QUEUE 마커 소비) 단일 경로로 강제 — exit=5 계열 제거의 직접 해법. (d3 autoroute-intake-bridge 산출물과 합류 예정)
2. **요청 해시 dedupe**: 태스크 id(파일명 타임스탐프 제외 정규화 키) 기준으로 큐·보드·신호 스토어 3층에서 1회 등록 보장 — 재페이스트가 보상 경로일 때도 자식 중복 기동 0 유지.
3. **자식 liveness 프로브**: run dir 생성 후 N초 내 첫 stdout/runner-output 바이트 없으면 `CHILD_SILENT_DEATH`로 분류하고 즉시 재큐 — wave-1형 전멸을 방치하지 않음.
4. **락 위생**: `locks/` 아래 활성 락 9건 + `_dispatch.singleton.lock`(12:21:48) + `_stale_20261118` — 고아 락 리핑(reap --dead-held)과 pid 검증이 d4 산출물로 규격화 예정; 관측상 활성 락 다수는 실기동과 대응(무해)으로 보이나 11:31/11:37 잔여 3건은 stale 의심 → d4 보고서 결과로 확정.
5. **감독 루프의 SSOT 분리**: 보드 상태는 supervise가 산출물 파일 존재로만 갱신(수동 편집 금지, 7X와 동일). 종합 리드는 원장+KB+patch-report 신호로 최종 PASS를 기록 — 본 런 동일 적용.

## 5. 신호 회계 (signalAudit 요약)

- order 신호 6/6 확인: grokbot `b87030d6acab`(d1 P0)·`62a90469296d`(d5 P1), codex `3c28fa1bdc11`(d2 P0)·`42bed94d8d3c`(d4 P1), agy `573021417a9b`(d3 P1)·`8e23858e077c`(d6 P0) — 모두 11-17 17:42 원본.
- 보드 재게시 12행(12:12 + 12:17-12:19)은 로그성 재발주; signal store 파일 중복 0.
- result 신호 6건 확정: `832c416ebddc`(d1 _1220→grokbot P0), `b5e0d6bc2607`(d1 _1217 dup→grokbot P0, drift 0), `5c7e0db1271f`(d2→codex P0), `800f3f6464e5`(d3→agy P1), `16679740edba`(d4→codex P1), `d41b74335332`(d5→grokbot P1). 부가 관측: `78b6f350d524`(7x-d4 재시도 성공→agy, 본 함대 외). d6 최종 patch-report는 본 런 종료 시 발행(parent=8e23858e077c).

## 6. 수용 조건 대조 (본 런)

- A1: 본 런 수정 파일 = 원장 JSON(NEW) + 본 KB(NEW) — 파일 생성·JSON parse 검증은 종료 시점 로그로 기록.
- A2: 수정 허용 외 파일 무변경 — chat.js/.env/타 에이전트 lease·보드 파일 미편집.
- A3: 미실행 항목 NOT_RUN 명시 — Gradle/테스트/LENS/MRBD 게이트는 본 태스크 범위(문서+JSON) 밖이라 NOT_RUN.
- A4: 증거 = `data/agent-handoff/devin-unlimited-6x-d6-fleet-synthesis-lead-20261118-1212/` (monitor.ps1/monitor.log/REPORT.md/diff.patch/red.log·green.log).

## 7. 잔여 리스크와 권고

- wave-1 6/6 무산출의 근본 원인은 '자식 프로세스 조기 사망'까지 확정(로그 부재로 그 이하는 미확정) — 자식 spawn 경로에 첫-바이트 liveness 프로브 + 실패 시 PROMPT 보존 재큐 권고.
- 동일 요청 다중 등록은 현재 verify-refresh 경로로 무해 수렴하나 슬롯·CPU 비용 실측됨(d1 3회 기동) — 요청 해시 dedupe 게이트를 관리형 큐·보드·신호 스토어 3층에 적용 권고(브리프 파일명 타임스탐프를 제외한 정규화 키 기준).
- 보드 supervise의 상태 반영이 산출물 감지 기반으로 지연(12:30:31 d3 첫 DONE, 나머지 순차) — 종합 리드 런 종료 후에도 DISPATCH_FAILED 잔존 가능; 보드 표시값이 아닌 원장/산출물을 판정 SSOT로 유지.
- rulecheck CLI 계약 노트: 헤더 예시 `--worktree --files` 조합은 argparse 상호배타로 exit 2 — 전 워커가 `--files` 단독으로 우회 PASS. 헤더 생성기의 예시 수정 권고(반복 발생).

## 8. 변경 이력 (provenance)

- 12:26 KST 초판: wave-1 회계 확정 + wave-2 T+14 관측 + 분석 초고.
- 12:40 KST 확정판: d1-d5 전원 DONE_VERIFIED(산출물 12/12·JSON parse·rulecheck PASS), result 신호 6건, 중복 기동 3건 실측 반영. d1 _1212 3차 런 수렴 추적은 원장 잔여 체크포인트로 계속.
