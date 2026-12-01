계약 ID: DEMO1-DISPLAY-5H-R9-20261015-79248ff8
ProjectRoot: C:\AbandonWare\demo-1\demo-1\src
Goal: 2026-10-15 11:07~16:07 KST 승인 작업의 소스·기존 build·served 정적 자산 실행 반영을 읽기 전용으로 대조하고 과거 PASS의 오용을 막습니다.
file:line: scripts/runtime_source_receipt.py:285 (수집), :349 (canonical build), scripts/run_verified_command.py:250 (recorder artifact servedReceipt), main/resources/static/assets/display/index.html:8 (실제 script 목록), tools/nova-served-build-audit-20261015/collect.py:24 (SHA256 identity).
WP: R9 / 소유 신규 tools/nova-served-build-audit-20261015/; receiver/app/controls 입력 중재는 조정세션 단일 writer, nova_focus_timeline_receipt.py는 지연세션 소유.
Acceptance: source/build/served SHA256와 수집 시각·runId·exit를 연결합니다. source drift는 STALE, 실행 classpath 미관측은 UNKNOWN, 실제기기는 NOT_RUN, 지연 미측정은 null로 둡니다. 기존 원본 로그·영수증을 덮어쓰지 않습니다. recorder ownerRun과 서버 owner-run을 구분합니다.
현재 근거: comparison.json 수집11:23:52KST static10/10 일치, live run ce95af7b-594f-4aaf-9fe9-e65d9a2fd7b6 exit0. receipt unittest10/10 run21d92d76-3aa6-42b5-a360-2e033653fbbe exit0. final-state11:28:15KST flow1개 capture후변경, 최신served미확인. PID12488/start와 current manifest는 일치하나 classpathUNKNOWN.
금지: 제품쓰기, shared build변경, 기동/배포/재시작(main18180 포함), generation, 유료/모델API, guestON, 비밀값/.env/auth.json 열람, 인증/PROTO_OPEN/Caddy/DBschema, Gitcommit/push/reset/stash/clean, 전체suite, 새세션, 접근거절우회, 기존검증기/assert완화. 정적GET10회 상한을 사용했으므로 이 지시서는 추가호출을 실행하지 않습니다.
HOLD: 최신 flow served 결속·실제 JVM classpath·실기기/성능은 미확인. 다른 파일의 읽기·자기 산출물 정리는 계속할 수 있으며 전체repo HOLD가 아닙니다.
말로: 최초일치와 최신반영을 구분하고, flow 변경후의 served 증거는 담당 조정세션에 넘기세요. 서버를 만지지 마세요.
한 줄: source/build/served 대조의 당시증거만 인정하고 최신 flow는 미반영확인 대상으로 남깁니다.
