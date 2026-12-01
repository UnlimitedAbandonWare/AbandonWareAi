R7 최종 표시 흐름 자산은 STALE입니다. 새 소스는 기존18180의 served JS에 반영되지 않았습니다.

- ProjectRoot: C:\AbandonWare\demo-1\demo-1\src
- Task: nova-served-r7-recheck-20261015-6018fe4e
- 대상서버/포트: http://127.0.0.1:18180
- 실제 조회 URL: http://127.0.0.1:18180/assets/display/display-focus-flow.js?v=nova-stay-alive-20261010
- 수집: 2026-10-15 11:35:12.207870 KST / 02:35:12.207870 UTC
- 결과: STALE_SOURCE_NOT_SERVED, HTTP200 text/javascript, 수집 전후 source/build3경로 안정성 확인.

| 단계 | SHA256 |
|---|---|
| 최신 source / R7 최종 기대값 | c86375b09b55a917fc16f07c4197a9929fa83651683c34cfbb8114ede10acdc0 |
| build/desktop/resources/main/static/assets/display/display-focus-flow.js | c86375b09b55a917fc16f07c4197a9929fa83651683c34cfbb8114ede10acdc0 |
| build/resources/main/static/assets/display/display-focus-flow.js | 2f1225251d2fef5f4f5649eed93e4b045fd3433b3990c738598c786ca8ac7e1f |
| served HTTP body | 2f1225251d2fef5f4f5649eed93e4b045fd3433b3990c738598c786ca8ac7e1f |

R7의 REPORT.md/results.json을 읽어 변경 파일 두 개 중 main/resources/static/assets/display/display-focus-flow.js만 HTTP 대조 대상으로 골랐습니다. src/test/js/display-focus-flow.test.cjs는 served 자산이 아니며 재실행하지 않았습니다. 실제 index.html의 script query string을 그대로 사용했습니다.

읽기 전용 대조 runId: 85b499b6-09c6-40da-8c8b-573594794fc9 / exit0 / verificationExit0. exit0은 수집 명령의 성공이며 제품 반영 PASS가 아닙니다. 원본 결과는 receipt.json, 실행 로그는 run/command.log, 소스 결속은 run/run.json에 있습니다. PowerShell Get-FileHash SHA256으로 같은 source/build 해시를 추가 확인했습니다.

직전 R9 결과를 덮어쓰지 않고 이 신규 하위 디렉터리에 후속 증거만 남겼습니다. HTTP1회, 기존10개 전체 재조회0, 새 모델/유료API0, 빌드0, 배포0, 기동/재시작0, 제품변경0입니다. 실제 기기 NOT_RUN, 성능 미측정 null, 실제 JVM classpath UNKNOWN입니다. 기존 desktop build가 새 소스와 같다는 관측을 실제 served 반영으로 확대하지 않습니다.

HOLD: 이 조회 시점에는 R7의 새 표시 이벤트 조건이 served 자산에 없으므로 최신 런타임 반영은 확인되지 않았습니다. 이 역할은 서버/build를 변경하지 않고 증거만 인계하며 종료합니다.

한 줄: 18180 served는 이전2f1225251d2f이고 R7 최신c86375b09b55는 미반영입니다.
