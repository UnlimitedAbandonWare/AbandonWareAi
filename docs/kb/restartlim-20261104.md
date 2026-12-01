---
title: Start-RagStack-Limited -Restart from Medium-IL caller = REFUSED exit 13 (NEEDS_ADMIN) — elevated 18180 java cannot be stopped by a limited task
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
triggers: [restartlim, Start-RagStack-Limited, elevated 18180, exit 13, NEEDS_ADMIN, Medium IL, /RL LIMITED, awx-rag-limited, restart 18180]
sources:
  - url: scripts/Start-RagStack-Limited.ps1
    note: stop phase runs in the CALLER token; a LIMITED scheduled task can never kill an elevated JVM (PROCESS_TERMINATE denied across ILs) — cmdline-unreadable owner + non-elevated caller => Finish REFUSED 13 (line ~288) (본문 확인 2026-11-04, T1)
  - url: var/nonelevated-launch/20261104-131324/result.json
    note: recorded verdict=REFUSED exitCode=13 callerElevated=false, why="port 18180 owner pid=33568 runs above Medium IL; rerun elevated to stop it (LIMITED task cannot)" (실측 2026-11-04, T1)
---

# restartlim — 2026-11-04 측정 결과: NEEDS_ADMIN (exit 13)

## 한 줄 결론

비승격(Medium IL) 셸에서 `Start-RagStack-Limited.ps1 -Restart -DevWatch`를 1회 실행 →
**REFUSED, exit 13**. 승격된 java(PID 33568)는 Medium-IL 호출자가 멈출 수 없다.
승격 셸에서 같은 명령을 다시 실행해야 한다(escalate/bypass/kill 시도 없음 — 규칙 준수).

## 실행 기록 (사실)

- 명령(1회만 실행): `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Start-RagStack-Limited.ps1 -Restart -DevWatch`
- 호출자: `DESKTOP-M5NOV6K\nninn`, `callerElevated=false`
- 스크립트 출력: `verdict=REFUSED exit=13 why=port 18180 owner pid=33568 runs above Medium IL; rerun elevated to stop it (LIMITED task cannot)`
- result.json: `var\nonelevated-launch\20261104-131324\result.json` (verdict=REFUSED, exitCode=13)
- 포트 상태(실행 후 재측정): 18180 owner = PID 33568 (java, 2026-11-02 22:31:55 시작) — 그대로, kill 없음
- 예약 작업 잔여 없음: `awx-rag-limited-8b91740779` 는 finally 블록이 `/Delete` — 실행 후 `schtasks /Query` 결과 "작업을 찾을 수 없음" 확인

## 후속 단계 상태

- `scripts\POST_RESTART_CHECK.ps1`: **NOT_RUN** — 해당 파일이 리포지토리에 존재하지 않음(리스타트 성공 조건도 미충족)
- 보조 HTTP 프로브(읽기 전용, 재시작과 무관하게 **기존 승격 서버**가 응답한 값):
  - `GET http://localhost:18180/api/display/g2/auth` → **404**
  - `GET http://localhost:18180/assets/g2-display/index.html` → **404**
  - 이 404는 구() 승격 인스턴스의 응답이며 제한 재시작 검증 결과가 아님 — 경로 존재 여부도 미검증

## 다음 액션

- 승격(elevated) 셸에서 동일 명령 1회 재실행 — 그때만 caller-token taskkill이 elevated java에 도달한다.
- 성공 시 스크립트가 PASS(0)/PARTIAL(7)/FAILED(5,6) 판정 후 POST_CHECK + GET 프로브를 수행하면 된다.

## 증거

- `data/agent-handoff/restartlim/run.log` — 콘솔 출력 원문
- `data/agent-handoff/restartlim/result.json` — result.json 사본
