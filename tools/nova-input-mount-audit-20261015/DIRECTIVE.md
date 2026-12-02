# Display R8 실제 mount 검증 인계

계약 ID: DEMO1-DISPLAY-FIVE-HOUR-20261015-R8-MOUNT-401a9cfe

ProjectRoot: `C:\AbandonWare\demo-1\demo-1\src`

Goal: 2026-10-15 11:07~16:07 KST 승인된 답변속도·터치패드 최적화에서, 단위 PASS와 실제 스크립트 구성의 picker/실행/취소를 교차검사합니다. 아래는 기존 조정 writer에게 넘기는 근거이며 새 writer를 배정하지 않습니다.

Owner: 조정 세션 `01a13d46-bdb4-71e4-9e49-92e2f04f000b`. R8 `nova-input-mount-audit-20261015-401a9cfe`는 제품 읽기 전용이며 신규 `tools/nova-input-mount-audit-20261015/` 산출물만 작성합니다.

file:line:

- `main/resources/static/assets/display/meta/receiver.js:412`: P1 active Focus SELECT. 담당 writer의 최소 수정 후 R8 full mount GREEN 확인.
- `main/resources/static/assets/display/display-focus-controls.js:410`, `:702`: P2 busy open 중 close seq를 선소비; P3 settings readback 전 첫 seq를 선소비.
- `main/resources/static/assets/display/display-focus-controls.js:371`, `:684`: 실제 settings/read 시작/완료 경계.
- `main/resources/static/assets/display/app.js:422`, `:424`, `:427`: TEXTAREA 없는 필드 가드.
- `main/resources/static/assets/display/index.html:109`, `:115`, `:137`, `:173`: 실제 textarea 4곳. `:137`은 줄바꿈 허용을 명시.
- `tools/nova-input-mount-audit-20261015/mount-audit.cjs:49`: 전체 실제 HTML script 구성의 독립 VM mount.

WP:

1. R8은 fixture/RED/해시를 보존하고 제품을 수정하지 않습니다.
2. 조정 writer만 최신 소유/lease/preimage/보호설정 gate 후 P2/P3/P4의 확인된 원인에 최소 수정합니다.
3. 같은 fixture의 --only P2/P3/P4와 전체 케이스를 소스 해시·runId·exit로 다시 검증합니다. 기존 RED/회귀 assertion을 약화하지 않습니다.

Acceptance:

- P1: Focus active + gesture ON에서 Enter→close picker, 두 번째 Enter→close POST1. OFF/idle/취소 보호 유지.
- P2: settings ON인 pending open(seq1) 중 새 close(seq2)가 와도 유실되지 않고 close1. 같은 seq 중복 실행0. 실제 poll tick이며 reconnect 세대 변경 없음.
- P3: settings/read 지연 중 첫 enabled pick(seq3)을 읽은 뒤 ON readback+동일 seq 재poll에서 open1. OFF·owner/epoch 교차 실행 금지.
- P4: 실제 textarea4의 Enter는 preventDefault=false로 줄바꿈 보존. INPUT Enter 및 Focus BACK close1 control 유지.
- 공통: full-script lens7/app13+inline1, harness PASS, sourceStable=true, runId/실제 assertion 수/exit, 실기기·served·provider 결과 별도.

검사:

```powershell
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P2 --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P3 --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --only P4 --assert-fixed
node tools/nova-input-mount-audit-20261015/mount-audit.cjs --assert-fixed
```

기준 RED: full-mount-04 runId `0720ebbf-e951-43d2-88a5-c612a9cd7602`, exit1,17 cases65 assertions,11 PASS/6 FAIL. 기존 단위 focused-units-02 runId `ebb67a14-439d-4e6f-98b2-17cb593ce64c`, exit0, Node XML23/23 PASS. 세부 근거는 같은 폴더 REPORT.md와 runs/의 run.json/command.log/tests.xml입니다.

금지: R8 제품 쓰기, 담당 외 파일 수정, 새 세션/새 framework/추가 비용, 모델/유료 API, 실제 기기 성공·속도 향상 추정, main18180 기동/생성/재시작/배포, guest ON/인증/PROTO_OPEN/Caddy/DB스키마 변경, 비밀값·.env·auth.json 열람, git commit/push/reset/stash/clean, 전체 suite, 기존 접근 거절 우회.

HOLD: P2/P3/P4는 담당 writer의 동일 fixture GREEN 전까지 RED. actual device/served build/provider speed는 NOT_RUN이며 성능 미측정은 null. 정상 lease 경합은 해당 파일만 WAITING; 독립 검증은 계속합니다.

말로: 전체 스크립트에서 재현된 유실·입력 차단만 조정 writer가 최소 수정하고, 같은 fixture와 소스 해시로 GREEN을 보여 주세요. R8은 제품을 건드리지 않습니다.

한 줄: 기존 단위 PASS와 실제 mount RED를 분리하고 P2/P3/P4를 기존 단일 writer에게 인계합니다.
