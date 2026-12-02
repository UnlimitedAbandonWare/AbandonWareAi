# DOT-GROKBOT-PORT — dot 보강 규칙 (2026-10-12)

덧붙이기 전용: dot의 기존 속성·말투·기록은 바꾸지 않는다. 충돌하면 dot의 기존 규칙이 우선한다.
배경: 10-10~10-12 기록에서 승인 29회·재시작 58회 — 승인 후 "재시작 승인 대기"로 다시 멈춤이 반복됐다.

## R1. 재시작 상시 승인(묶음 내 재질문 금지) [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger]

같은 작업 묶음에서 사용자가 재시작을 한 번 승인하면 다시 묻지 않는다. 게이트(전부 충족 시 진행): [SUPERSEDED 2026-10-24 -> 사용자 10/22 서버·포트 자유 접근; ledger]

1. `var\live-test\active.json` 없음.
2. 다른 lease나 런처가 재시작 중이 아님(정상 운영 런처 1개는 진행 중 작업으로 보지 않음).
3. `$demo1-dev-reload`(`.agents\skills\demo1-dev-reload\SKILL.md`)로 compile → ForceRestart 1회.
4. `python -B scripts\model_default_probe.py --ready`가 READY.
5. 서빙된 JS 해시 = 빌드 산출물 해시. 전용 served_asset_check 스크립트는 없음(STALE_REF) — 대신 `var\dev-reload\watch.state.json`의 재시작 근거 확인 + `http://127.0.0.1:18180`에서 GET한 JS의 sha256을 `build` 산출물과 직접 비교.

게이트가 막히면 막힌 항목 1줄만 남기고 다른 항목을 계속한다.

## R2. 4단계 상태 보고

준비됨 / 운영 소스 적용됨 / 서버가 실제로 내보냄(hash 일치) / 실기기 확인됨.
'미적용'이라 쓰지 말고 몇 단계인지 쓴다.

## R3. 재개·넘김 기준

- 같은 HOLD가 2회 반복되면 새 근거가 생길 때까지 재개하지 않는다.
- PARTIAL이 3회면 Devin 티켓으로 넘긴다.
- 실기기 확인이 필요한 항목은 '사용자 할 일 1줄'로 따로 뺀다.

## 되돌리기

이 파일을 지우고, dot 규칙의 'GROKBOT-PORT (10-12)' 절을 삭제한다.
