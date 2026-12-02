실행 반영 대조 결과는 PARTIAL입니다. 11:23:52 KST의 정적 자산 10개는 소스·canonical build·served bytes가 모두 일치했으나, 11:28:15 KST까지 display-focus-flow.js가 바뀌어 그 파일의 최신 served 반영은 미확인입니다.

계약 ID: DEMO1-DISPLAY-5H-R9-20261015-79248ff8
Project Root: C:\AbandonWare\demo-1\demo-1\src
Task: nova-served-build-audit-20261015-79248ff8
Owner: codex-served-build-r9 / native lease nova-served-build-audit-20261015
Scope: 신규 tools/nova-served-build-audit-20261015/만. 표준 intent/journal/lease/checkpoint 메타데이터 외의 다른 범위는 쓰지 않았습니다.

| 판정 | 검증한 범위와 근거 |
|---|---|
| PASS (수집 시점 한정) | comparison.json: 2026-10-15T02:23:52.767893Z, JS8 + HTML2 모두 HTTP200, source SHA256 = build/resources/main SHA256 = HTTP body SHA256. 해당 파일들은 수집 전후 동일했습니다. |
| STALE / 최신 반영 미확인 | final-state.json: 02:28:15.932473Z, display-focus-flow.js 1개가 capture 이후 바뀌었습니다. 이 파일을 최신 served PASS로 재사용하지 않습니다. 다른 9개 소스는 capture hash와 같습니다. |
| 상이한 build 사본 확인 | capture의 build/desktop/resources/main: 8개 hash 상이, display-input-arbiter.js·display-lens.js 2개 부재. 이 사본을 실행 classpath로 확정하지 않았습니다. |
| 관측 | netstat/Get-Process: 18180 Java PID12488, 시작2026-10-13T17:37:39.5513109Z. spring-owned manifest 2개 중 20261014-023541-fe4caece의 PID12488·creationDate가 일치합니다. rootHash 및 runIdHash 계산도 일치했습니다. 과거 PID1412 manifest는 구분했습니다. |
| UNKNOWN | 실제 JVM classpath·class load freshness·최신 Java 반영·브라우저 캐시·쿼리 문자열이 붙은 실제 UI 요청. 기존 receipt의 listener=null은 관측 실패이며 서버 부재 판정이 아닙니다. |
| NOT_RUN | 실제 glasses/mount/물리 터치패드/모델 생성/provider latency. performanceMs=null. 제품·main 기동·재시작·배포·generation·유료/모델API 0회. |

검사와 실행 영수증:

- live-run/run.json: runId ce95af7b-594f-4aaf-9fe9-e65d9a2fd7b6, exit0/verificationExit0. python -B tools/nova-served-build-audit-20261015/collect.py. recorder의 JUnit tests=0은 테스트10개 주장에 사용하지 않았습니다.
- receipt-tests/run.json: runId 21d92d76-3aa6-42b5-a360-2e033653fbbe, exit0/verificationExit0. python -B -m unittest discover -s scripts -p test_runtime_source_receipt.py -v. command.log의 실제 unittest10/10 PASS, failure/error/skip0. source/build stale, served mismatch, classpath mismatch/unknown, multiple listeners, raw-commandline 미저장을 다룹니다. 현재 검사 소스 해시는 그대로입니다.
- followup.json: PowerShell Get-FileHash SHA256 30경로, 파일28개+부재2개. source와 두 build 경로를 재대조했습니다. 추가 HTTP는 0회이며 전체10회에서 멈췄습니다. redirect·proxy는 사용하지 않고 body·cookie·원문 command line은 저장하지 않았습니다.
- final-state.json: 현재 소스와 capture/실행 입력 binding, manifest SHA256/rootHash/runIdHash, drift1개를 별도 보존했습니다. 최초 로그·영수증을 덮어쓰지 않았습니다.

영수증 의미: scripts/run_verified_command.py:250의 servedReceipt와 해당 run.json의 ownerRun은 검증 recorder 산출물의 결속입니다. 서버 배포·서버 소스 반영 증거가 아닙니다. 실제 static served는 comparison.json의 http 배열에 있는 HTTP body SHA256입니다. scripts/runtime_source_receipt.py:285의 기존 수집을 재사용하고, :348의 canonical build 대조와 split-build 관측을 분리했습니다.

제약과 정정:

- comparison.json limits.guestEnabled=false는 수집기의 'guest를 활성화하지 않음'이라는 고정 제약입니다. 실제 runtime guest 상태를 측정한 필드가 아니며 followup/final-state의 guestState=NOT_RUN으로 해석합니다. guest 활성화·인증·PROTO_OPEN·Caddy·DB schema 변경은 없었습니다.
- 첫 후속 보고에서 manifest0/drift0을 잘못 전달했고, 실제 후속 출력은 manifest2/drift1이었습니다. 조정세션에 즉시 정정 전송했으며 journal info에도 정정했습니다. 현재 보고는 원본 출력2/1을 사용합니다.
- 최초 checkpoint를 tools/ 아래에 두려던 요청은 checkpoint-storage-scope로 거부됐습니다. source 쓰기 전에 표준 data/agent-handoff/.../cycle-collector로 옮겨 정상 prepared→sealed→verified를 확인했습니다.
- 직접 Windows PowerShell lease verify는 로컬 실행 정책 때문에 미실행됐습니다. 정상 agent_scope_lease.py verify의 verified=true/exit0을 확인했습니다. 정책을 변경하지 않았습니다.
- device-bus start는 resource-operation-rejected로 기록하고 우회하지 않았습니다. 요청한 source parent thread01a11a23-3c49-7761-8711-d0d39e5bd0f2는 thread not found로 직접 전송되지 않았습니다. 조정세션01a13d46-bdb4-71e4-9e49-92e2f04f000b에는 첫 발견과 정정을 전송했습니다.

소유권과 diff: 제품 파일 변경0, 기존 테스트 변경0, build/log 변경0. 신규 collector 약140줄과 자기 보고·영수증만 작성했습니다. 공유 Gradle 작업·전체 suite·Git mutation·새 세션은 실행하지 않았습니다. 실제 mount 합성 검사는 R8 소유이므로 이 결과를 mount PASS로 확대하지 않습니다. 현재 HTML 근거는 index.html:7~8과 receiver.html:1이며, meta receiver의 실제 mount는 별도 역할의 판정이 필요합니다.

IDEA: 소스/실행 반영의 읽기 전용 대조를 comparison.json·followup.json·final-state.json에 반영했습니다. PLUS: 동일 GET을 반복하지 않고30개 디스크 경로를 로컬 해시로 재대조해 추가 HTTP0회; collector와 자기 보고를 사용하지 않으면 분리해 되돌릴 수 있습니다. CHALLENGE: 최신 flow의 반영 PASS는 새 hash가 수집된 served와 달라 인정할 수 없습니다.

NEXT: 조정세션이 flow writer의 최종 hash와 검증을 묶고, 별도 승인 범위에서 그 hash의 served 증거를 새로 확보해야 합니다. 이 R9 작업은 기동·재시작·배포를 요청하거나 실행하지 않았습니다.

한 줄: 수집 당시 정적10개는 일치했으며, 이후 바뀐 flow1개와 실제 JVM classpath·실기기는 최신 반영 미확인으로 남겼습니다.
