# R8 입력 수정본 독립 재검수 — 17/17 PASS

2026-10-15 15:17:49 KST, 기존 동결 fixture를 한 번 실행해 17개 모두 PASS, 실행 assertion 65회, exit0을 확인했습니다. 원래 실패했던 P2 닫기 경합·P3 설정 전 선택·P4 textarea Enter가 같은 assertion으로 GREEN입니다. 제품은 읽기 전용이었습니다.

- ProjectRoot: `C:\AbandonWare\demo-1\demo-1\src`
- Task: `nova-input-mount-recheck-20261015-1517-9206814e`
- 요청 출처: 부모 `01a11a23-3c49-7761-8711-d0d39e5bd0f2`의 수정본 독립 재검수 1회 지시.
- 입력 참고자료: `C:\Users\nninn\Downloads\DISPLAY_INPUT_RESUME_RESULT_20261015_1515.md`, `data/agent-handoff/codex-autonomy/display-lease-host-approved-20261015-0559/REPORT.md`를 직접 읽었습니다. 그 자료의 64/64 주장은 이번 재실행 횟수에 포함하지 않았습니다.
- 독립 실행: `node tools/nova-input-mount-audit-20261015/mount-audit.cjs --assert-fixed`
- runId: `fbaa17db-c880-4e28-a761-4be6bb03ffe7`; exitCode=0, verificationExitCode=0.
- 근거: `run/run.json`, `run/command.log`. productStatus=GREEN, harnessStatus=PASS, sourceStable=true, changedInputs=[].
- 실제 구성: lens 외부 JS7개, app 외부 JS13개+inline1개, 전체 제품 스크립트 원문 실행. 실제 Conversate poll tick을 쓰고 reconnect로 pending 요청 세대를 바꾸지 않습니다.

## 직접 읽은 현재 수정

| 원인 | 현재 소스 / 의미 | 독립 재현 결과 |
|---|---|---|
| P1 active Focus SELECT | `main/resources/static/assets/display/meta/receiver.js:412` — gesture ON일 때 기존 close picker를 엽니다 | picker 표시, close POST1 |
| P2 진행 중 open과 close | `main/resources/static/assets/display/display-focus-controls.js:410`, `:412` — 선행 gestureJob이 있어도 close는 cancelGesture 뒤 진행합니다. `:414`~`:416`의 epoch/signal fencing 유지 | open1 pending 중 seq2 close, 늦은 open 응답/재poll 뒤 close1 |
| P3 설정 전 첫 선택 | `main/resources/static/assets/display/display-focus-controls.js:703` — settings 미수신의 enabled pick을 선소비하지 않고 stored 준비 후 처리합니다 | settings/read 지연 중 open0 → ON readback+동일 seq poll에서 open1 |
| P4 Enter 차단 | `main/resources/static/assets/display/app.js:422`, `:424`, `:427` — 두 필드 가드 모두 TEXTAREA 포함 | 실제 textarea4 Enter preventDefault=false; INPUT control 유지 |

## 실제 17개 개별 결과

| # | 실행 case ID | 결과 | 해당 case의 assertion 수 |
|---:|---|---|---:|
| 1 | C0_complete_script_mount | PASS | 5 |
| 2 | C1_slim_active_select_close | PASS | 5 |
| 3 | P1_full_active_select_close | PASS | 6 |
| 4 | C2_full_idle_select_cancel | PASS | 6 |
| 5 | C3_full_focus_off | PASS | 4 |
| 6 | C4_full_edit_repeat_guard | PASS | 4 |
| 7 | C5_full_pagehide_disposes | PASS | 5 |
| 8 | C6_full_app_mount | PASS | 7 |
| 9 | P4_full_app_textarea_enter_nf-camera-aliases | PASS | 3 |
| 10 | P4_full_app_textarea_enter_nf-luna-scripts | PASS | 3 |
| 11 | P4_full_app_textarea_enter_nf-answer-instruction | PASS | 3 |
| 12 | P4_full_app_textarea_enter_nf-memory-text | PASS | 3 |
| 13 | C7_full_app_input_enter | PASS | 1 |
| 14 | C8_full_app_active_back_closes | PASS | 1 |
| 15 | C9_full_app_settings_contract | PASS | 2 |
| 16 | P2_full_app_close_during_open | PASS | 3 |
| 17 | P3_full_app_first_pick_waits_for_settings | PASS | 3 |

case별 64회와 최소 한 case가 실행됐는지 확인하는 전역 assertion1회를 합해 65회입니다. runner totals=0은 이 독자 JSON fixture의 결과가 JUnit XML이 아니기 때문입니다. 위 집계는 command.log의 실제 cases/assertions를 읽었으며, exit0만으로 17건 실행을 추정하지 않았습니다.

## 소스 결속과 이전 RED

| 파일 | SHA-256 |
|---|---|
| 동결 mount-audit.cjs | 738c19d01b188a25588e29465d30ab7352e38356b8a06dc093b2a1a6d0cca508 |
| app.js | 7736c9b32aad0dc2d80f781de928820b2b8595a6117aaf185b0d1eeb1d19936b |
| display-focus-controls.js | 4ea0c7d651879a4b407ccd4eeddb10d09b540187d89deac44b97d52c7fc4d612 |
| meta/receiver.js | cfd571208e1a1e5efaf89e9b9c96b9b9f8041676e9f40e10e27f196a74a20a30 |

동결 fixture는 최초 R8 인계와 해시가 같습니다. 제품 함수/기존 assertion/fixture는 이번에 수정하지 않았습니다. 최초 독립 RED `0720ebbf-e951-43d2-88a5-c612a9cd7602`, exit1,17 cases/65 assertions/11PASS6FAIL은 원본 그대로 보존합니다. 이번 단일 재실행에서 동일 P2/P3/P4가 PASS로 바뀌었습니다. 전체 입력별 해시는 command.log의 sourceHashes에 있습니다.

## 범위와 남은 한계

이번 새 쓰기는 독립 recheck 하위 경로의 검증 receipt/보고서와 정상 작업 metadata뿐입니다. 최초 보고서·Downloads 지시서·기존 runs를 덮어쓰지 않았습니다. 보고서 checkpoint가 lease를 요구해 중단한 뒤, 승인된 정상 agent_scope_lease.py의 명시된 pwsh -NoProfile -NonInteractive -File 경로로 자기 REPORT.md만 claim/verify했습니다. Bypass/ExecutionPolicy 인자·정책 변경·fallback·타인 lease 조작은 없습니다.

실제 서버/모델/API 호출0, main18180 기동·재시작·생성·HTTP·배포0, shared Java build0, 제품/인증/guest/PROTO_OPEN/Caddy/DB/Git/비밀값 변경0, 새 세션0입니다. fetch는 fixture 내부 합성 응답입니다. 실제기기·네이티브 브라우저의 줄바꿈 발생·served 적용·provider wire/속도는 NOT_RUN이며 지연 수치는 null입니다. 이 PASS는 현재 해시에 묶인 합성 mount 범위만 증명합니다.

한 줄: 원래 fixture와 assertion을 유지한 단 한 번의 독립 재검수에서 17/17 PASS를 확인했습니다.
