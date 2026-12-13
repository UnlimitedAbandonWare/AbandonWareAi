# TOOL_SELECTION_GUIDE (자동 생성 - 직접 편집 금지)

- 생성: 2026-12-13 09:17 KST | 분석 세션 30개 | 교훈 150개 | 재생성: `python scripts/tool_learning_rag.py grow`
- 점수는 근거를 보고한 원본의 우선순위 참고값이다. 같은 교훈이 반복되면 원본 수만 늘어난다. 정확도는 별도 평가가 필요하다.
- 비용 순서/모델 SSOT: configs/agent-api-spend-guard.yaml, docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md. JEV 라이브는 ledger gate 때문에 NOT_RUN(아래 INDEX 참고).

## 도구별 요약 (task_type x tool 교훈 수)

| tool | 교훈 수 | 평균 참고 점수 | task_type 분포 |
|---|---|---|---|
| devin | 28 | 0.78 | {'debug-rootcause': 1, 'dispatch-infra': 5, 'docs-rules': 3, 'java-source-fix': 4, 'other': 1, 'python-tooling': 3, 'research-readonly': 4, 'test-writing': 1, 'verification-judge': 6} |
| rg | 26 | 0.78 | {'config-ops': 2, 'debug-rootcause': 4, 'dispatch-infra': 2, 'python-tooling': 2, 'research-readonly': 8, 'test-writing': 2, 'verification-judge': 6} |
| powershell | 22 | 0.79 | {'debug-rootcause': 5, 'java-source-fix': 1, 'python-tooling': 1, 'research-readonly': 5, 'test-writing': 1, 'verification-judge': 9} |
| python-script | 19 | 0.79 | {'config-ops': 1, 'debug-rootcause': 2, 'dispatch-infra': 3, 'docs-rules': 5, 'java-source-fix': 1, 'python-tooling': 2, 'research-readonly': 3, 'verification-judge': 2} |
| codex-sol-ultra | 8 | 0.78 | {'debug-rootcause': 1, 'dispatch-infra': 3, 'docs-rules': 1, 'python-tooling': 1, 'research-readonly': 1, 'test-writing': 1} |
| gradle-focused | 7 | 0.80 | {'config-ops': 1, 'java-source-fix': 4, 'test-writing': 1, 'verification-judge': 1} |
| http-probe | 5 | 0.79 | {'debug-rootcause': 1, 'python-tooling': 1, 'research-readonly': 1, 'verification-judge': 2} |
| node-test | 4 | 0.80 | {'debug-rootcause': 1, 'other': 2, 'test-writing': 1} |
| git-read-only | 4 | 0.77 | {'python-tooling': 1, 'research-readonly': 1, 'verification-judge': 2} |
| grokbot-direct | 4 | 0.78 | {'test-writing': 2, 'verification-judge': 2} |
| read | 3 | 0.80 | {'debug-rootcause': 1, 'research-readonly': 2} |
| functions.exec | 3 | 0.80 | {'docs-rules': 1, 'verification-judge': 2} |
| pytest | 3 | 0.80 | {'verification-judge': 3} |
| log-targeted-search | 1 | 0.80 | {'other': 1} |
| file-preimage-manifest | 1 | 0.76 | {'other': 1} |
| unittest-mock-sse-server | 1 | 0.80 | {'python-tooling': 1} |
| functions.exec-promise.a | 1 | 0.80 | {'research-readonly': 1} |
| junit-xml | 1 | 0.80 | {'test-writing': 1} |
| stop-and-label | 1 | 0.80 | {'test-writing': 1} |
| exec-+-get_output | 1 | 0.80 | {'test-writing': 1} |
| write | 1 | 0.80 | {'verification-judge': 1} |
| sha256-before-after | 1 | 0.80 | {'verification-judge': 1} |
| get-filehash-sha256-post | 1 | 0.80 | {'verification-judge': 1} |
| not_run | 1 | 0.80 | {'verification-judge': 1} |
| logs-debug-events.ndjson | 1 | 0.80 | {'verification-judge': 1} |
| ta[redacted] | 1 | 0.74 | {'verification-judge': 1} |
| +-not_run | 1 | 0.70 | {'verification-judge': 1} |

## java-source-fix

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| PowerShell에서 gradlew.bat에 -Pname=value 형태의 프로젝트 프로퍼티를 넘길 때 | **gradle-focused** <br>gradle-focused | 미따옴표 인자는 PS가 마침표에서 분해해 gradle이 '.splitBuildOutputs=true'를 task로 오인해 BUILD FAILED; 따옴표 처리 후 같은 명령이 BUILD SUCCESSFUL이 됨이 로그로 확인됨 | 따옴표 없는 -P 인자 — 첫 실행부터 실패 + 격리 캐시 재다운로드 비용 | 0.8 (1) | 20261110-1438/devin-13 |
| devin-dispatch TTY 캡처 로그(스피너 ANSI)에서 증거를 뽑을 때 | **powershell** <br>script/powershell ANSI-strip + 패턴 검색 | 1MB stdout 대부분이 스피너 재렌더라 통째 읽기/head-tail로는 명령·결과 신호 추출 불가 | 큰 TTY 로그 통째 읽기 | 0.8 (1) | 20261110-1438/devin-20 |
| 단일 패키지 Java 가드/인터셉터 수정 + 기존 테스트 클래스 확장하는 한정된 brief | **devin** <br>devin | swe-2-max가 6개 파일 정독→설계→편집 8회→focused 테스트 GREEN(24/0)을 ~8분 tool-time에 완료 — 구현 역량은 검증됐고 실패 원인은 모델이 아니라 디스패치 승인 인프라 | 동일 작업을 수동으로 재검증하러 가는 것 — focused 테스트 XML이 이미 증거 | 0.8 (1) | 20261110-1438/devin-13 |
| 25분 타임박스 디스패치에서 늦은 RED 테스트를 만났을 때 | **devin** <br>devin + 시간 예산 분배 (마지막 5분은 보고서/채널 고정) | 이 런은 파일 작성과 테스트 증거까지 했으나 디버깅에 빠져 report.md/채널라인 없이 kill돼 무증거 반쪽 쓰기로 끝남 | 타임박스 말미 탐색성 디버깅 래빗홀 | 0.8 (1) | 20261110-1438/devin-20 |
| 헤드리스 devin-dispatch(accept-edits) 실행 막바지에 필수 산출물보다 선택적 게이트/신규 명령을 먼저 돌리려 할 때 | **devin** <br>devin | 신규 명령 패턴은 승인 메뉴(Approve once/bypass/No)를 띄우고 헤드리스는 응답 불가 → 25분 hard kill로 DONE이 TIMEOUT_STOP_UNCONFIRMED로 전락. 필수 산출물(REPORT/채널라인)을 먼저 쓰고 선택적 점검은 마지막에 | 타임박스 말미의 미검증 신규 셸 명령(미허용 python 등) — 응답할 사람이 없음 | 0.8 (1) | 20261110-1438/devin-13 |
| per-run 격리 gradle-user-home/project-cache가 지정된 디스패치 환경 | **gradle-focused** <br>gradle-focused 호출을 한 커맨드로 묶기 (compileJava compileTestJava test --tests ...) | 런마다 Gradle 8.7 래퍼 ~150MB+데몬 콜드스타트라 호출 횟수가 곧 타임박스 소모 | 여러 번의 개별 Gradle 호출 | 0.8 (1) | 20261110-1438/devin-20 |
| devin dispatch의 stdout.txt(TUI 녹화, ~1MB, ANSI/스피너 범벅)에서 사실을 확인할 때 | **python-script** <br>script:ansi-strip | raw tail/head는 브라이유 스피너와 ANSI 잔해만 보여 판독 불가; \x1b\[[0-9;?]*[ -/]*[@-~] 정규식으로 스트립한 파일에 Select-String을 해야 Edited/BUILD/Exited 마커가 드러남 | 정제 없는 raw 로그 직독 — 시간만 쓰고 결론 못 냄 | 0.8 (1) | 20261110-1438/devin-13 |
| 이모지 등 유니코드 surrogate pair/ZWJ 시퀀스 제거 필터를 구현할 때 | **devin** <br>codepoint 기반 기검증 패턴 처음 적용 (devin/codex-sol-ultra) | char-range 정규식은 UTF-16 단위라 family·ZWJ 시퀀스 잔여로 3/15 테스트 실패; 실패 후 Temp 프로브에 남은 시간 소모 | ad-hoc char-class 정규식 + Temp 스크래치 실험 | 0.8 (1) | 20261110-1438/devin-20 |
| PowerShell 5.1에서 Gradle -P/-D 프로퍼티 인자를 넘길 때 | **gradle-focused** <br>gradlew --% (stop-parsing) 또는 스크립트 래퍼 | 생 인자가 =에서 쪼개져 .splitBuildOutputs=true가 task명으로 오인돼 44s+래퍼 다운로드 낭비; --% 재시도는 즉시 정상 동작 | bare .\gradlew.bat -P... 직접 호출 | 0.8 (1) | 20261110-1438/devin-20 |
| per-run 격리 gradle-user-home/project-cache로 첫 Gradle 실행을 할 때 | **gradle-focused** <br>gradle-focused | 격리 홈이라 wrapper가 gradle-8.7 배포판을 새로 다운로드(로그 Downloading 확인) — 첫 빌드 비용 ~30s+를 예상하고 인자 실수로 이중 비용을 내지 않아야 함 | 인자 오타로 인한 재실행 — 다운로드+구성 비용을 두 번 지불 | 0.8 (1) | 20261110-1438/devin-13 |

## test-writing

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| 브리프가 file:line 앵커와 수정 허용 목록을 이미 준 한정 mock/테스트 설계 | **rg** <br>read + grep(지목 파일만) | web_search·MCP·subagent 0회로 충분했고 10분 완주; 탐색 낭비 없이 브리프 앵커가 곧 설계 근거가 됨 | 범용 codebase 탐색·외부 조사 — 앵커가 있는데 재탐색은 시간 낭비 | 0.8 (1) | 20261110-1438/devin-14 |
| demo-1 JUnit 회귀 작업에서 변경 경계만 검증할 때(브리프가 테스트 클래스를 지정) | **gradle-focused** <br>script:run_verified_command.py + gradlew test --tests | runId·exit·증거 경로를 자동 기록해 checkpoint finish와 work_journal note에 바로 연결됨; 본 세션에서 62/62 PASS exit0 runId=03ac48ea로 Acceptance A1을 채움 | 필터 없는 전체 gradlew test — 브리프 금지이고 25분 timebox에서 과잉 | 0.8 (1) | 20261110-1438/devin-14 |
| 취소/레이스 같은 타이밍 버그를 실패 테스트 1개로 증명 또는 반증하는 RED-first 작업 | **devin** <br>devin(swe-2-max) 무인 dispatch | pre-check, 소스 fence 확인, 테스트 작성, 실행, 판정, 채널 보고를 5.7분 한 세션에서 끝냈고 허용 범위(테스트 파일만)를 정확히 지킴 | 승인을 묻는 대화형 세션 — 무인 one-shot이 이 유형에 더 적합 | 0.8 (1) | 20261110-1438/devin-18 |
| run_verified_command 등 래퍼의 totals/통계 필드를 Acceptance 근거로 쓸 때 | **junit-xml** <br>JUnit XML(build/test-results) 교차확인 후 보고 | 래퍼 JSON이 totals.tests=0으로 오표기했고 XML tests=15/5/42 합산 62가 실측; 래퍼 숫자만 믿으면 0건 PASS로 오보고할 뻔함 | 래퍼 totals 필드 단독 인용 | 0.8 (1) | 20261110-1438/devin-14 |
| demo-1 display JS(display-focus-controls/display-snapshot 등)의 비동기·취소 타이밍 테스트 작성 | **node-test** <br>node:test + 기존 fixture 재사용(실제 모듈 마운트 + fake DOM/client/navigator) | 실제 DisplaySnapshot과 controls를 마운트하고 getUserMedia를 deferred로 제어해 진짜 cleanup/identity-guard 경로를 검증; 브라우저·Gradle 없이 node 1회 실행으로 끝남 | Gradle이나 전체 test suite — scoped node 실행이면 수 초 | 0.8 (1) | 20261110-1438/devin-18 |
| 작성한 재현 테스트가 unmodified source에서 전부 통과해 RED가 나오지 않을 때 | **stop-and-label** <br>stop-and-label (NOT_REPRODUCED/HOLD로 즉시 종료) | 브리프 설계(2c)대로 소스 미수정·red.log 라벨·기존 suite sanity 후 종료했고, 깨지지 않은 fence를 억지로 고치는 drive-by patch가 없어 diff 0 유지 | 통과한 fence를 '보강'하는 패치 — 재현 없는 수정은 회귀 위험만 낳는다 | 0.8 (1) | 20261110-1438/devin-18 |
| PowerShell 5.1에서 채널 로그나 UTF-8 문서를 append/rewrite할 때 | **powershell** <br>exec + \ 선빌드 Add-Content 또는 [IO.File]::WriteAllText(UTF8 no-BOM) | -Value 인라인 + 연결은 ParameterBindingException; WriteAllText no-BOM은 한글이 깨지지 않고 콘솔 mojibake와 파일 바이트를 구분 가능 | 인라인 문자열 연결·BOM 기본 인코딩 | 0.8 (1) | 20261110-1438/devin-14 |
| demo-1 dispatch run에서 파일 변경이 포함된 모든 작업 | **codex-sol-ultra** <br>script:work_journal.py open → source_edit_session.ps1 begin → codex_work_checkpoint.py ass | preimage 보존·scope 등록·lease 충돌 방지·검증 ref 연결이 규약; end에는 -OwnerId/-TaskId, close에는 --result verified(enum)가 필요해 에러 메시지로 즉시 보정 가능 | git 기반 백업/커밋 — 금지 목록 | 0.8 (1) | 20261110-1438/devin-14 |
| 버그 재현 브리프를 다른 에이전트에게 보낼 때 선행 read-only 조사 결과가 이미 있는 경우 | **grokbot-direct** <br>grokbot-direct read-only pass -> 브리프에 file:line 근거 맵 포함 | GrokBot의 fence 맵(:463/:477/:484/:497/:501 등)이 브리프에 있어 Devin은 확인만 하고 곧바로 미커버 조합을 골랐다; 근거 없는 브리프면 같은 탐색을 반복한다 | file:line 없이 '재현해 봐'만 적은 브리프 | 0.8 (1) | 20261110-1438/devin-18 |
| Gradle/JVM 실행이 수 분 걸려 foreground exec이 10초에 끊길 때 | **exec-+-get_output** <br>exec(background) + get_output(shell_id, timeout 280s) | 자동 백그라운드 전환 후 get_output으로 완료까지 한 번 대기; 재실행 없이 runId 회수 | 짧은 timeout 재발사 — Gradle JVM 중복 기동 비용 | 0.8 (1) | 20261110-1438/devin-14 |
| 여러 에이전트가 같은 worktree에서 도는 병렬 환경에서 작업을 시작하기 전 | **grokbot-direct** <br>exec: Get-Content GROK_DOT_CHANNEL.md -Tail (claim/lease pre-check) | 세션 첫 tool call이 채널 tail + 대상 파일 lease 확인이었고, 동시에 6개 CLAIM이 돌던 상황에서 충돌 없이 진행; 비용은 사실상 0 |  | 0.75 (1) | 20261110-1438/devin-18 |
| file:line 수준의 fence 존재 확인이 목적인 검증 단계 | **rg** <br>grep(포인트 확인) — 필요 시 read와 병용 | 이번 세션은 read x10으로 대형 JS를 통독해 prompt token ~1.17M이 들었다; 라인 단위 확인이 목적이면 grep으로 존재만 확인해 토큰을 크게 줄일 수 있다 |  | 0.6 (1) | 20261110-1438/devin-18 |

## python-tooling

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| SSE 스트림의 stall/flood/silent-close/refused 같은 네트워크 엣지를 테스트해야 할 때 | **unittest-mock-sse-server** <br>unittest mock SSE server | live 서버로는 재현 불가능한 엣지(이벤트 경계 버퍼 초과, 무응답 stall, refused)를 mock이 결정적으로 커버; 신규 9개 테스트 추가로 GREEN 달성 | live 서버만으로 검증 — 엣지 재현 불가, flaky, 유료 호출 위험 | 0.8 (1) | 20261110-1438/devin-19 |
| devin-dispatch run이 작업을 끝냈는데도 자식 프로세스/세션 잔존이 우려될 때(종료 위생) | **devin** <br>demo1-devin-detached-exit (skill) + timeout-bounded probe | 본 세션은 DONE 출력까지 갔으나 descendants_unconfirmed로 exit 124 → TIMEOUT_DONE_STOP_UNCONFIRMED. 장수 프로세스·프로브는 반드시 timeout 한정 + 보고 전 exec 세션 종료, 디스패처는 '작업 DONE'과 'stop 미확인'을 분리 판정해야 재실행 유발을 막음 | 프로브를 무제한 대기로 두거나 마지막 순간까지 exec 세션 유지 | 0.8 (1) | 20261110-1438/devin-19 |
| 브리프에 적힌 경로/포트/명세가 라이브 소스와 다를 수 있을 때(구현 전 확인 단계) | **rg** <br>rg | 브리프의 /chat/stream을 실 소스에서 검색해 /api/chat/stream(chat.js:7668, POST+JSON+Accept:text/event-stream)으로 교정 — mutable-spec-policy의 '스펙은 변수, SSOT 재확인'을 정확히 수행 | 브리프 명세를 그대로 구현 — 존재하지 않는 경로에 프로브를 붙는 결과 | 0.8 (1) | 20261110-1438/devin-19 |
| lease를 잡는데 허용 파일 일부가 repo 밖(예: %USERPROFILE%\grokbot-tools)에 있을 때 | **powershell** <br>script:source_edit_session.ps1 | lease는 repo-relative 대상만 가능 — repo 밖 파일은 백업+sha12로 보호하고 repo 안 ledger 파일만 lease로 묶어 scope 위반 0 유지 | repo 밖 경로를 lease target에 포함(실패/무의미) | 0.8 (1) | 20261110-1438/devin-15 |
| repo 밖 단독 Python 도구에 모드 추가와 테스트가 필요할 때 | **devin** <br>devin | 허용 파일 2개+ledger로 범위가 좁고 TDD RED->GREEN이 바로 가능해 swe-2-max 한 세션이 5.9분에 끝냄 | codex-sol-ultra/gradle — Java 소스 품질 작업이 아니고 빌드도 불필요 | 0.8 (1) | 20261110-1438/devin-15 |
| 외부 유료 API 호출 금지 상태에서 live 18180 엔드포인트 연결성/진단 출력을 검증해야 할 때 | **http-probe** <br>script:stardust_stream_audit.py --probe-live-stream (또는 동등한 경량 HTTP 프로브) | 잘못된 메서드(GET)와 빈 body(POST {})로 405/400을 받아 엔드포인트 도달+거절 분류를 provider 호출 0으로 증명 가능; 3초 timeout 예산으로 bounded | 정상 prompt로 실스트림 전송 — 유료 provider 호출 발생, 금지 규칙 위반 | 0.8 (1) | 20261110-1438/devin-19 |
| 실행 중 서버가 어느 build 레이어/classpath를 쓰는지 판정하는데 프로세스 조회가 권한으로 막힐 때 | **rg** <br>rg | Get-CimInstance access denied 후 dev_reload_watch.ps1:163-166(STATIC-tier 무재시작)과 런처 인자를 읽어 classpath를 귀속 — 정적 근거가 실행 근거를 대체 | Get-CimInstance/프로세스 attach 재시도, pid kill (금지) | 0.8 (1) | 20261110-1438/devin-15 |
| 허용 파일 1-2개의 python 스크립트 기능 추가 + focused unittest가 전부인 dispatch 브리프 | **devin** <br>devin | swe-2-max가 편집+RED→GREEN+live 실증+증거 묶음을 한 세션에서 완주함(33/33 exit 0, DONE 출력). 단, 브리프에 '분 ~20부터 보고 먼저' 시간 예산을 명시해야 함 | Gradle/전체 스위트 호출(불필요·금지 조항 위반 위험) | 0.8 (1) | 20261110-1438/devin-19 |
| '서빙 파일이 소스와 같은가, 어느 build 산출물에서 왔나' 같은 배포 레이어 진단 | **python-script** <br>script:served_asset_check.py | --layers 한 번으로 21 GET(cap 40) 내에서 served vs source vs build/* 레이어 판정을 자동화 — 재사용 가능하고 서버 restart 불필요 | 브라우저/수동 GET 비교, 18180 restart(금지) | 0.8 (1) | 20261110-1438/devin-15 |
| unittest 기반 테스트에 헬퍼 메서드를 추가할 때 | **python-script** <br>python-unittest | 헬퍼명 run이 TestCase.run과 충돌해 6 errors로 즉시 드러남 — 구현 전 RED 실행이 충돌을 조기 발견시킴 | 테스트 없이 구현 먼저 — 충돌이 GREEN 단계까지 숨음 | 0.75 (1) | 20261110-1438/devin-15 |
| 수정 대상 파일이 git-untracked라 git diff로 증거를 만들 수 없을 때 | **git-read-only** <br>script:git diff --no-index (+ *.orig 재구성) | 세션 시작 전 원본을 *.orig로 복원 재구성한 뒤 git diff --no-index로 변경 hunk 포함 diff 산출 — untracked 파일에서도 diff.patch 증거 요구를 충족 |  | 0.7 (1) | 20261110-1438/devin-19 |
| dispatch run의 stdout이 DONE을 보고했을 때 그것을 최종 판정으로 쓸지 | **codex-sol-ultra** <br>codex-review | verdict.txt=EXITED_UNVERIFIED — dispatcher는 자체 보고를 검증하지 않으므로 DONE은 독립 검증자가 확인해야 할 '주장'일 뿐 | stdout의 STATUS: DONE을 교차검증 없이 그대로 신뢰 | 0.65 (1) | 20261110-1438/devin-15 |

## config-ops

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| 재시작 경로 여러 개가 서로 다른 단계에서 실패하면 각 경로의 최초 오류를 분리한다. | **rg** <br>rg | 제한 런처는 권한 거부 exit 13이고 fallback은 런타임 세대 증명 실패였다. 둘의 동일 근본 원인은 입증되지 않았다. | 상위 보고서의 BLOCKED_ELEVATION 하나로 모든 실패 원인을 확정하지 않는다. | 0.8 (1) | 20261110-2246/sol-02 |
| PowerShell에서 Gradle 속성이 태스크 이름으로 잘못 해석되면 빌드 호출 인자를 먼저 점검한다. | **gradle-focused** <br>gradle-focused | 첫 compileJava는 .splitBuildOutputs=true 태스크 오류로 실패했고, 속성 인자를 인용한 재호출은 60초에 성공했다. | 인자 전달 오류를 Java 소스 결함으로 보고 코드를 수정하지 않는다. | 0.8 (1) | 20261110-2246/sol-02 |
| 컴파일 성공 후 최신 코드가 실행 중인지 판정해야 한다. | **python-script** <br>script:Verify-RAG.bat | compileJava 성공과 HTTP 200에도 freshness가 stale-candidate로 실패하여 이전 JVM 실행을 구분했다. | 컴파일 성공이나 페이지 HTTP 200만으로 배포 완료를 선언하지 않는다. | 0.8 (1) | 20261110-2246/sol-02 |
| 채팅 요청에 rate_limited 또는 provider_error가 나타나면 추가 호출 전에 기존 진단 로그로 실제 경로를 확인한다. | **rg** <br>rg | 당시 보고서는 ndjson에서 groq 시도를 확인했으며 추가 재시도에도 503이 지속됐다고 기록한다. provider 순서 전체는 이 분석에서 독립 검증하지 않았다. | 쿨다운 중 동일 호출을 반복하거나 실패한 마지막 provider만으로 최초 라우팅을 단정하지 않는다. | 0.76 (1) | 20261110-2246/sol-02 |

## research-readonly

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| devin-sub 읽기전용 증거 복구/역사 산출물 회수 태스크 | **rg** <br>rg | 파일명 glob + 내용 검색 + read + Get-FileHash 조합으로 충분. gradle/서버/브라우저는 지시서상도 실제로도 불필요 | gradle-focused, server restart, browser | 0.8 (1) | 20261110-1438/devin-16 |
| Codex 세션의 turn 수·토큰·압축·정체 원인을 감사할 때 | **python-script** <br>script:python -B + sqlite3 | ~/.codex/logs_2·queue_1·memories_1 sqlite에 ro 질의하면 turn/token/jobs/queued_items를 집계 쿼리 한 번에 얻어 입력 기아 vs 크래시·한도·압축을 확정할 수 있다. | 수MB jsonl 세션 export 통독 — 느리고 필드 노이즈(예: auto_compact_scope_limit를 압축 이벤트로 오독)에 취약. | 0.8 (1) | 20261110-1438/devin-01 |
| gitignore된 data/** 경로(agent-handoff 등)에 산출물을 쓸 때 | **powershell** <br>script:[IO.File]::WriteAllText | 에디터 write 도구는 .gitignore 매칭 경로를 skip해 성공 표시가 무의미 — WriteAllText + UTF8 no-BOM이 실제 기록을 보장 | gitignored 경로에 editor write tool 사용 | 0.8 (1) | 20261110-1438/devin-02 |
| 같은 날 유사한 읽기 전용 점검 레인이 이미 돌았을 때 | **rg** <br>rg + prior-lane artifact reuse | devin-sessionhealth-261104h18의 probe_sessions.py·SESSIONS.md를 재사용하고 수치만 갱신해 중복 탐색 없이 Acceptance를 채웠다. | 프로브를 처음부터 새로 작성하는 것 — 레인 산출물이 있으면 낭비. | 0.8 (1) | 20261110-1438/devin-01 |
| 읽기 전용 집계·감사·제안-only 브리프(소스 수정 0, 채널 한 줄+ledger 산출물)를 디스패치할 때 | **devin** <br>devin | swe-2-max 단독이면 충분 — 본 세션은 exec/read/write만으로 CHANNEL_DONE을 냈고 MCP 관제·codex-sol·gradle·subagent·웹검색이 전부 불필요했다 | codex-sol-ultra/서브에이전트/MCP 병행 — 읽기 전용 리포트 작업에 품질 모델·외부 도구를 얹어도 이득이 없고 비용만 든다 | 0.8 (1) | 20261110-1438/devin-06 |
| 제품 전달 경로와 호스트 작업 큐처럼 이름은 비슷하지만 책임이 다른 계층의 재사용 여부를 판단할 때 사용한다. | **codex-sol-ultra** <br>codex-sol-ultra | 이 모델의 읽기 전용 판정은 Meta relay와 호스트 큐를 구분하고, seal을 편집 직전 preimage 검증으로 오인하지 않았으며 미입증 계약을 EVIDENCE_NEEDED로 남겼다. | 이름이 비슷하다는 이유로 새 공통 서비스나 구현 작업부터 시작하지 않는다. 다른 모델 대비 성능 우위는 NOT_RUN이다. | 0.8 (1) | 20261110-1438/sol-05 |
| 서로 의존하지 않는 문서 확인과 소스 검색을 읽기 전용으로 묶어야 할 때 사용한다. | **functions.exec-promise.a** <br>functions.exec:Promise.allSettled | 독립된 두 exec_command를 Promise.allSettled로 실행하고 결과를 각각 수거했다. 첫 구간의 셸 실행 8회는 모두 exit_code=0이며 병렬화의 시간 절감량은 측정하지 않았다. | 출력 한도 없이 여러 결과를 한꺼번에 인쇄하지 않는다. 이 관찰을 의존 작업이나 쓰기 작업의 병렬 안전성 증거로 확대하지 않는다. | 0.8 (1) | 20261110-1438/sol-05 |
| 한국어 등 비ASCII 텍스트가 patch/JS 산출물 안에 들어가야 할 때 | **powershell** <br>exec(powershell) | JS 런타임용 문자열은 \uXXXX 이스케이프로 ASCII-safe하게 두면 exec 전송·diff·검토 전 구간의 인코딩 파손 경로를 제거한다 | 비ASCII 주석/문자열을 패치 원문에 그대로 삽입 | 0.8 (1) | 20261110-1438/devin-02 |
| 같은 레인의 주기 반복 태스크(h00/h04/h06 계열 틱)를 이어받을 때 | **read** <br>read | 직전 런의 EVIDENCE/FOR_GROK/metrics-raw 3~4개 파일만 읽으면 스키마·컷오프·출력 형식을 그대로 상속해 재설계 비용이 0이 된다 | 방법론 재발명 — 이전 런과 형식이 어긋나면 비교·집계 일관성이 깨진다 | 0.8 (1) | 20261110-1438/devin-06 |
| '오늘 rules/config에 새 제한이 들어왔나'를 점검할 때 | **rg** <br>powershell mtime-filter + grep | Get-ChildItem에 오늘 날짜 컷을 걸어 후보만 추린 뒤 바뀐 파일만 grep하면 전체 규칙 통독 없이 신규 규칙 0건을 증명할 수 있었다(config.toml 히트는 전부 이력 주석). | 모든 rules 파일을 열어 읽는 방식. | 0.8 (1) | 20261110-1438/devin-01 |
| data/agent-handoff 같은 거대 트리에서 이름 있는 산출물을 찾을 때 | **rg** <br>rg | rg --files / rg <이름> 한 방이면 끝. Get-ChildItem -Recurse 광역 리스팅은 출력이 잘려 11회 반복해도 못 읽음 | Get-ChildItem -Recurse / -match (수백 파일 리스팅) | 0.8 (1) | 20261110-1438/devin-16 |
| exec 콘솔에서 비ASCII가 깨져 보여 파일 손상 여부를 판단해야 할 때 | **read** <br>read | Get-Content의 ANSI 디코딩은 UTF-8 정상 파일도 mojibake로 보여준다 — read 도구가 실제 바이트를 보여 오판·불필요 재작성을 막았다 | 콘솔 출력만 근거로 파일을 재작성(이미 정상인 파일을 망가뜨릴 수 있음) | 0.8 (1) | 20261110-1438/devin-02 |
| 여러 에이전트가 공유하는 단일 파일(채널/로그)에 한 줄 append할 때 | **powershell** <br>exec(powershell) | [IO.File]::ReadAllText/WriteAllText + 쓰기 직후 바이트 tail 재검증이 필요 — 이번 세션에서 1차 append가 stray \r\n을 남겼고 검증 없이는 오염된 채 종료될 뻔했다 | 검증 없는 Add-Content/문자열 append — 경합 시 빈 줄·개행 오염을 놓친다 | 0.8 (1) | 20261110-1438/devin-06 |
| 여러 파일이나 긴 문서의 출력이 잘려 핵심 근거를 잃을 수 있을 때 사용한다. | **rg** <br>rg | 초기 문서 묶음과 넓은 소스 범위 출력은 truncation 경고를 냈다. 마지막 호출은 좁힌 행 범위와 심볼 검색으로 전환해 잘림 없이 cmd_seal의 검증 범위와 relay.publish 호출을 확보했다. | Get-Content의 전체 문서 출력과 수백 줄 범위를 반복해서 합치지 않는다. 처음부터 필요한 심볼·행 범위와 결과량을 제한한다. | 0.8 (1) | 20261110-1438/sol-05 |
| 제품 파일을 건드리지 않는 조건에서 git apply 가능한 proposal.patch 산출물이 필요할 때 | **git-read-only** <br>git diff --no-index | 임시 orig/patched 실파일로 diff를 만들고 헤더 경로만 치환하면 형식이 항상 유효 — 손작성 diff는 exit 128로 1회 실패했다 | here-string으로 @@ hunk와 헤더를 직접 조립(줄수·EOF 개행 오류로 corrupt patch) | 0.8 (1) | 20261110-1438/devin-02 |
| 리포 전체에서 특정 URL/문자열의 생성·참조 지점을 전수 인벤토리할 때 | **rg** <br>grep | ripgrep 스윕으로 39곳을 file:line으로 먼저 매핑하고 hit만 정독 — 36스텝 8.1분 완주로 비용 최소 | 후보 파일을 read로 전수 정독(토큰·시간 낭비) | 0.8 (1) | 20261110-1438/devin-02 |
| 수십~수백 개 동형 디렉터리의 작은 상태 파일(verdict/summary)을 읽고 집계하는 메트릭스·감사 작업 | **powershell** <br>exec(powershell) | Get-ChildItem+Select-String 파이프라인 한 번이 파일별 read 반복보다 빠르고, 사용한 scan.ps1을 ledger에 보존하면 그 자체가 재현 증거가 된다 | read 툴로 디렉터리마다 개별 호출 — 호출 수만 늘고 집계 로직이 증거로 남지 않는다 | 0.8 (1) | 20261110-1438/devin-06 |
| 25분 타임박스의 읽기 전용 감사·상태표 산출 작업 | **devin** <br>devin | swe-2-max 단독 23 steps/4.4분/92% 캐시로 끝냈고 외부 API 0·쓰기 허용 2파일+채널 1줄 범위를 지켰다. 분할 오케스트레이션 오버헤드가 불필요한 크기다. | 다중 에이전트 분할이나 codex 위임 — 단일 감사에는 핸드오프 비용만 커짐. | 0.8 (1) | 20261110-1438/devin-01 |
| GROK_DOT_CHANNEL.md에 DONE/PARTIAL 한 줄을 붙여야 할 때 | **python-script** <br>script:chan.py | chan.py는 기본 타겟이 ~/Downloads/GROK_DOT_CHANNEL.md로 헤더 요구와 일치하고 형식·인코딩을 스크립트가 책임진다. --help→dry-run→실append 순서가 검증 비용을 최소화한다. | Add-Content 직접 append — UTF-8 BOM·형식·경로 불일치 리스크(devin-io-pitfalls). | 0.8 (1) | 20261110-1438/devin-01 |
| 라이브 URL의 도달 가능성·상태를 호출 cap 안에서 실측해야 할 때 | **http-probe** <br>Invoke-WebRequest -Method Head | URL별 HEAD 1회로 상태+바이트를 기록 — /assets/g2-hub/ 디렉터리 404 실측이 패치 설계(목적지 index.html)를 바꿨다 | 추정으로 URL 상태를 주장하거나 cap 초과 재시도 | 0.8 (1) | 20261110-1438/devin-02 |
| 기존 구현의 실제 생산자와 소비자 또는 호출 소유자를 찾아야 할 때 사용한다. | **rg** <br>rg | rg --files와 rg -n으로 relay.publish, 컨트롤러와 receiver 진입점을 좁힌 뒤 최종 보고서에서 소스가 입증한 Meta 경로와 미입증 Even·LLM/RAG 경로를 구분했다. | 메서드 이름이나 파일 존재만으로 다중 타깃 동작 또는 전체 writer 보호를 완료 판정하지 않는다. | 0.8 (1) | 20261110-1438/sol-05 |
| 자기 산출물의 형식·규칙 준수를 종료 전에 확인할 때 | **devin** <br>script:scripts/devin_report_gate.py | 게이트가 전체 레인을 스캔하므로 출력을 자기 레인으로 좁혀야 함 — 1473 problems는 타 레인 기존 노이즈였고 자기 레인은 clean으로 확인됐다 | 전체 문제 카운트를 그대로 판정 근거로 사용 — 기존 노이즈를 자기 결함으로 오인한다 | 0.75 (1) | 20261110-1438/devin-06 |
| 비밀 인접 파일(.env·auth.json·config.toml)의 존재·제한 유무만 판정하면 될 때 | **rg** <br>powershell Test-Path/Get-Item(mtime) + pattern-grep | 내용 열람 없이 mtime·파일명·패턴 매칭만으로 '신규 제한 규칙 있/없'을 답해 비밀 열람 금지와 판정 요구를 동시에 만족했다. | 파일 본문 열람 — HOLD 위반. | 0.75 (1) | 20261110-1438/devin-01 |
| conhost TUI에서 도구 출력이 깨져 같은 명령을 다시 치고 싶을 때 | **python-script** <br>script:출력을 파일로 저장 후 head/tail 슬라이스 | 재실행해도 출력은 또 잘림. 파일 저장 + 부분 읽기가 유일한 탈출. 이 세션은 그걸 못해 루프 | 동일 명령 3회 이상 재실행 | 0.75 (1) | 20261110-1438/devin-16 |
| Temp/외부 증거 루트의 존재 여부를 판정할 때 | **powershell** <br>powershell Get-ChildItem -Filter <이름> 1회 | 한 번의 targeted 검색으로 NOT_FOUND 확정 후 drop. 느슨한 regex 광역 검색은 잡음만 생산 | -match에 다수 키워드 OR 조건 광역 검색 | 0.7 (1) | 20261110-1438/devin-16 |
| 25분 timebox dispatch run에서 result.md/json을 써야 할 때 | **devin** <br>devin | BREADCRUMB 포함 스켈레톤을 첫 5분에 쓰고 마지막에 갱신하면 중간 종료에도 PARTIAL 증거가 남는다. 이 세션은 마지막에만 쓰려다 exit 1 | 최종 단계 1회 쓰기 | 0.7 (1) | 20261110-1438/devin-16 |

## verification-judge

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| Windows PowerShell에서 UTF-8 한글 브리프의 허용 경로나 테스트 계약을 읽어야 할 때 사용한다. | **powershell** <br>powershell:Get-Content | 인코딩을 생략한 첫 읽기에는 깨진 한글이 나타났고 -Encoding UTF8로 선택 행을 다시 읽자 허용 범위와 Node 명령이 정상 표시됐다. | 기본 인코딩에 의존해 깨진 텍스트를 계약으로 해석하거나 파일 전체를 반복 출력하지 않는다. | 0.8 (1) | 20261110-1438/sol-01 |
| 다른 에이전트의 ACK·적용 여부만 확인하는 대기 상태 검증 틱 | **devin** <br>devin | 읽기 전용 존재 확인과 채널 tail만으로 1.7분 DONE 판정; 비대화형 one-shot에 최적 | codex-sol-ultra — 단순 Test-Path/채널 확인에 고비용 ultra 모델은 낭비 | 0.8 (1) | 20261110-1438/devin-03 |
| 브리프가 '수정 허용' 파일 목록을 명시한 디스패치 런 | **write** <br>write (lane 폴더 전용) | admission.files에 기록된 3개 파일만 써서 product/pack writes=0, A2 PASS; 범위 일치가 자동 검증됨 | 허용 목록 밖 임의 파일 생성 — admission 불일치로 범위 위반 | 0.8 (1) | 20261110-1438/devin-03 |
| 완료 주장의 근거가 종료 영수증과 누락 가능성이 있는 결과 파일일 때 사용한다. | **powershell** <br>powershell | Test-Path·Get-ChildItem·Get-Content로 원장 부재, stdout 부재, -1 및 STOP_UNCONFIRMED를 확인해 증거 미확보로 분류할 수 있었다. | task_complete 이벤트나 digest의 DONE? 표시만으로 제품·테스트 성공을 확정하거나 같은 실행을 즉시 재위임하지 않는다. | 0.8 (1) | 20261110-1438/sol-01 |
| 서로 의존하지 않는 정책 읽기·허용 스크립트 존재 확인·정적 검색을 수행할 때는 읽기 호출을 한 묶음으로 처리한다. | **functions.exec** <br>functions.exec | Promise.allSettled 두 묶음이 하위 셸 명령 3개와 2개를 실행했고, 다섯 명령 모두 exit_code=0이었다. 읽기 준비 단계의 성공만 증명하며 브라우저 성공은 증명하지 않는다. | 각 읽기를 별도 대화 왕복으로 늘리거나, 읽기 성공을 실제 시나리오 PASS로 해석하지 않는다. 배치의 비교 속도 우위는 측정하지 않았다. | 0.8 (1) | 20261110-1438/sol-04 |
| demo-1 18180 재기동과 Verify/smoke 실증이 필요한 라이브 검증 | **powershell** <br>script:Close-Meta-Display.bat + Start-Meta-Display.bat + Verify bats + 기존 run-smoke.ps1 재사 | 당일 데일리체크가 같은 쌍으로 검증한 절차이며 재사용으로 모든 Verify exit 0과 증거 JSON을 확보했다 | 손코딩 HTTP 호출이나 generic ForceRestart (wear 런타임은 보호되어 멈추지 않음) | 0.8 (1) | 20261110-1438/devin-11 |
| gitignore된 data/** 경로(agent-handoff·tool-learning-rag 등)에 산출물을 기록할 때 | **powershell** <br>script:[IO.File]::WriteAllText | 에디터 write 도구는 .gitignore 매칭 경로를 skip해 성공 표시가 무의미 — WriteAllText UTF-8 no-BOM이 실제 기록을 보장했다 | gitignored 경로에 editor write tool 사용 | 0.8 (1) | 20261110-1438/devin-04 |
| 라이브 루프백(127.0.0.1) HTTP 엔드포인트의 상태코드를 빠르게 실측해야 할 때 | **http-probe** <br>Invoke-WebRequest | PS5.1에서 -UseBasicParsing -TimeoutSec + try/catch 한 명령으로 status·본문 길이를 확보 — 두 엔드포인트 200과 schemaVersion·phase까지 확인했다 | 브라우저 프리뷰·외부 MCP — 로컬 루프백에 과하고 '외부 API 0' 제약에 걸린다 | 0.8 (1) | 20261110-1438/devin-04 |
| baseline 비교가 요구되는 반복 관측 작업을 시작할 때 | **grokbot-direct** <br>read-tool로 이전 REPORT.md·FOR_GROK.md·probe 스크립트 병렬 선독 | 분류 규칙과 관례(creds mtime 기록 방식 등)를 미리 알아야 산출물 형식이 이전 run과 호환돼 DELTA가 성립한다 | baseline 미확인 상태로 프로브부터 실행(표기·분류 불일치로 비교 불가) | 0.8 (1) | 20261110-1438/devin-05 |
| PowerShell Copy-Item -Recurse로 작업용 미러를 만들 때 | **powershell** <br>복사 직후 Test-Path 레이아웃 스모크 | Copy-Item이 scripts\scripts처럼 중첩시키는 함정이 실제로 발생해 baseline이 깨졌고, Test-Path 확인 후 Move-Item 한 번으로 복구했다 | Copy-Item -Recurse 후 검증 없이 바로 테스트 실행 | 0.8 (1) | 20261110-1438/devin-07 |
| 공유 작업 트리의 읽기 전용 레인에서 무결성(before==after)을 증명할 때 | **sha256-before-after** <br>sha256 before/after 스크립트(스윕 전에 기록, 후에 append) | 15개 중 1개의 외부 변경(병렬 레인 커밋)을 정확히 포착했다 | 변경 원인 포렌식에 무제한 파고들기 - 잔여 타임박스를 다 태워 산출물을 잃는다 | 0.8 (1) | 20261110-1438/devin-12 |
| 읽기 전용 제약에서 live 포트 프로브 전에 프로세스 동일성과 서버 UP을 증명해야 할 때 | **http-probe** <br>powershell Get-NetTCPConnection + Invoke-WebRequest GET / | 리스너 PID before/after 일치로 재시작 없음을 증명하고, 200 게이트로 후속 유료 call 낭비를 막는다 | 증상 호전을 위해 프로세스 kill/재시작(스코프 위반이며 타 레인과 충돌) | 0.8 (1) | 20261110-1438/devin-05 |
| 이전 원장·지시서가 인용한 file:line 주장(문서 부재 등)을 재확인할 때 | **rg** <br>powershell exec (Test-Path, Select-String) | 원장 내용을 복사 전달하지 않고 인용 위치를 직접 재검증해 판정 근거를 확보; 두 문서 모두 False 확인 | 이전 원장의 주장을 그대로 전달하는 read-only 요약 | 0.8 (1) | 20261110-1438/devin-03 |
| devin-dispatch가 격리된 per-run GRADLE_USER_HOME을 주는 환경에서 Gradle 컴파일 | **gradle-focused** <br>gradle-focused (온라인 gradlew, -P 인자 따옴표) | 격리 홈은 캐시가 비어 --offline 플러그인 해석이 불가하고 온라인 재시도로 exit 0을 받았다 | --offline (빈 격리 캐시에서는 반드시 실패) | 0.8 (1) | 20261110-1438/devin-11 |
| 특정 커밋이 느리거나 깨진 테스트를 실제로 고쳤는지 검증할 때 | **pytest** <br>pytest 단일 파일 직렬 실행 + git show 읽기 전용 | 0f65959c의 두 파일 diff를 git show로 확인한 뒤 pytest 재실행으로 13 passed/26.67s GREEN을 직접 증명했다 | diff 내용만 보고 GREEN을 추정하는 것 | 0.8 (1) | 20261110-1438/devin-12 |
| 이전에 검증된 패치를 재증명(recheck)할 때 | **get-filehash-sha256-post** <br>Get-FileHash SHA256 post-image 비교 | staging post-image 해시가 이전 증거(wave28 기록값)와 전부 일치하면 byte-identical로 전면 재검증을 대체하는 강한 근거가 된다 | 해시 없이 '같다'고 주장만 하는 보고 | 0.8 (1) | 20261110-1438/devin-07 |
| Windows PowerShell에서 Gradle -P 속성 전달이나 2>&1 사용 | **powershell** <br>powershell-exec (인자 따옴표 + 빌드 텍스트로 성공 판정) | 따옴표 없는 -Pawx.*는 점에서 분리되고 2>&1 NativeCommandError는 성공을 exit 1처럼 보이게 한다 | 인용 없는 -P 인자와 종료코드만 믿는 판정 | 0.8 (1) | 20261110-1438/devin-11 |
| 빌드와 무관한 순수 파일-상태 검증 브리프 | **rg** <br>rg | meta.json build.evidence='configured-not-executed'; Gradle 미실행이 정답이며 25분 타임박스의 7%만 사용 | gradle-focused — 컴파일 무관한 검증에 습관적으로 gradlew를 돌리면 타임박스만 소모 | 0.8 (1) | 20261110-1438/devin-03 |
| 재시작·수정 없이 라이브 상태만 재확인하는 25분 읽기 전용 브리프일 때 | **devin** <br>devin | swe-2-max headless 단일 dispatch가 스킬 라우팅+프로브+ledger 기록+채널 append를 5.5분에 완주 — Codex SOL 판정이나 대화형 세션은 오버스펙 | gradle-focused — 빌드/테스트와 무관한 라이브 판정에 불필요; codex-sol-ultra — 소스 품질 판단이 아님 | 0.8 (1) | 20261110-1438/devin-04 |
| 기존 브라우저 러너를 제한된 쓰기 경로·정확한 프롬프트·전송 예산 안에서 실행해야 할 때는 시작 전에 인자와 부수 쓰기 지점을 확인한다. | **rg** <br>rg | 원본의 인자 표에는 프롬프트·출력 경로 재정의가 없고 출력 디렉터리가 고정되어 있어, 검색과 읽기만으로 실행 전 범위 충돌을 찾았다. | 러너 파일이 존재한다는 이유만으로 바로 실행하지 않는다. 스크린샷 경로뿐 아니라 사용량 기록도 허용 범위를 벗어날 수 있다. | 0.8 (1) | 20261110-1438/sol-04 |
| 타임박스 안에서 다수 대상을 직렬 측정/스윕한 뒤 JSON·리포트를 내야 하는 작업 | **python-script** <br>script:점진 기록 드라이버(측정 결과를 파일 단위로 즉시 산출 JSON에 append) | 이 세션은 15개 측정을 모두 끝냈지만 보고를 끝에 몰아 써서 kill에 전량 소실(exit 124); 점진 기록이었으면 최소 PARTIAL 산출물이 남았다 | 모든 측정 후 마지막에 REPORT/JSON을 몰아쓰는 순서 | 0.8 (1) | 20261110-1438/devin-12 |
| 직전 run이 검증해 둔 canonical 경로·사실을 재확인하는 reaffirm 작업일 때 | **powershell** <br>exec(powershell) | data/agent-handoff/*/EVIDENCE.md를 먼저 조회해 canonical -cp를 가져오고 프로브는 최소만 — 재귀 재스캔은 보조로만 써서 5.5분 완주 | 전체 트리 재스캔만으로 canonical 경로를 재도출(시간·토큰 낭비) | 0.8 (1) | 20261110-1438/devin-04 |
| 레인 경계상 실행 불가한 검증이 있을 때 | **not_run** <br>NOT_RUN 명시 기록 | compileJava를 억지로 돌리지 않고 NOT_RUN으로 적어 read-only 경계를 지키면서 CHANNEL_DONE을 유지했다 | 범위 밖 실행 강행 또는 생략 후 은폐 | 0.8 (1) | 20261110-1438/devin-07 |
| 판정 자체가 산출물이고 적용 권한이 다른 에이전트에게 있는 브리프(WAITING_DOT도 PASS) | **devin** <br>devin | 권한 밖 apply를 시도하지 않고 판정+lane 원장+채널 라인으로 종료해 A1(WAITING_DOT) PASS | 확인만 하라는 태스크에서 복원·수정을 직접 시도하는 것 | 0.8 (1) | 20261110-1438/devin-03 |
| 파일 단위 타임아웃으로 잘린 pytest 출력에서 실패 신호를 복구할 때 | **pytest** <br>pytest -q + tests.log tail/Select-String (F 마커 검색) | W21이 TIMEOUT 문자열만 보고 놓친 ~6개 사전 실패를 partial output의 F 마커로 확인하고, 최근 커밋 무관함을 git log로 반증했다 | TIMEOUT을 실패 0건으로 간주하기 | 0.8 (1) | 20261110-1438/devin-12 |
| 5xx를 fresh provider_error vs stale breaker vs breaker collateral로 분류해야 할 때 | **logs-debug-events.ndjson** <br>logs/debug-events.ndjson 윈도우 tail 필터(route.attempt·breaker 패턴) | errorClass와 breaker mint 시각이 로그에 있어 추가 live call 없이 분류됐다; 재호출은 cap만 소진하고 upstream 미입증 상태를 재생산할 뿐이다 | 같은 호출을 다시 쏴서 '복구됐나 보기'(401/403/429 no-retry 원칙 위배·cap 소진) | 0.8 (1) | 20261110-1438/devin-05 |
| 세션 digest가 FAIL인데 실행 오류가 없으면 완료 메시지와 실제 명령을 좁게 대조해 미실행과 제품 실패를 구분한다. | **rg** <br>rg | digest의 FAIL·오류 0건과 달리 원본은 마커 누락 후 러너 범위 충돌을 보고했다. 도구 기록은 읽기뿐이고 최종 브라우저 결과는 NOT_RUN이었다. | 요약의 FAIL만으로 서버·모델·브라우저 결함을 확정하거나, 공급자 호출·전체 테스트로 진단 범위를 넓히지 않는다. | 0.8 (1) | 20261110-1438/sol-04 |
| 무인·시간박스·엄격스코프 dispatch로 라이브 서버의 반복 헬스 스모크를 돌릴 때 | **devin** <br>devin + script:기존 probe.ps1 -replace 복사 재사용 | probe map이 run 간 동일해야 DELTA 비교가 유효하고, 스크립트 재작성 없이 바로 실행돼 3.5분 내 완료됐다 | 매번 새 프로브 스크립트 작성(맵 drift로 DELTA 무의미), codex-sol-ultra(소스 추론이 필요 없는 순수 실행 작업) | 0.8 (1) | 20261110-1438/devin-05 |
| gitignore에 걸린 handoff/evidence 경로에 보고 파일을 써야 할 때 | **powershell** <br>powershell [IO.File]::WriteAllText UTF-8 no-BOM | 에디터 write 도구가 gitignored 경로를 건너뛰므로 PowerShell 직접 기록이 확실하고 인코딩 계약(UTF-8 no BOM)도 만족한다 | 일반 write/edit 도구로 시도 후 빈 파일·인코딩 불일치 발견 | 0.8 (1) | 20261110-1438/devin-05 |
| GROK_DOT_CHANNEL.md 등 채널에서 상대방 최신 ACK 유무를 판정할 때 | **rg** <br>powershell exec (Get-Content -Tail + Select-String) | tail 40줄로 최신성 제한 후 키워드 검색으로 ACK 라인 유무 판정; 전체 파일 정독 불필요해 토큰·시간 절약 | 채널 전체를 읽는 read — 수천 줄 규모에서 낭비 | 0.8 (1) | 20261110-1438/devin-03 |
| 공유 작업 트리에서 허용된 소수 파일의 변경만 확인하거나 다른 경로의 접근 오류가 섞일 때 사용한다. | **git-read-only** <br>git-diff-scoped | 전체 diff --stat는 권한 오류로 실패했지만 git diff HEAD -- <허용 경로>는 실제 diff를 반환했다. 해시와 diff만으로 특정 실행의 작성자나 테스트 성공을 입증할 수는 없었다. | 전체 트리 통계의 실패를 제품 실패로 해석하거나 묶음 최종 exit 0을 모든 하위 명령 성공으로 취급하지 않는다. | 0.8 (1) | 20261110-1438/sol-01 |
| 서로 독립적인 문서 존재 확인·파일명 검색·허용 경로 diff를 한 번에 수집해야 할 때 사용한다. | **functions.exec** <br>functions.exec | Promise.allSettled가 독립적인 읽기를 묶어 각 결과를 반환했다. 원본에는 fulfilled 및 최종 exit 0과 함께 중간 Git 오류도 남아 결과별 내용 확인이 필요했다. | 의존 작업이나 쓰기를 같은 병렬 묶음에 넣거나 fulfilled만으로 성공을 확정하지 않는다. 시간 절감·모델 비용 우위는 비교 측정 없이 주장하지 않는다. | 0.8 (1) | 20261110-1438/sol-01 |
| 읽기 전용 레인인데 apply와 테스트 재현까지 증명해야 할 때 | **pytest** <br>%TEMP% 스테이징 미러 (Copy-Item) + staging 내 git apply/pytest/PS1 | 라이브 sha before==after를 유지하면서 baseline RED→apply→GREEN 전 과정을 실제로 재현할 수 있다 | 라이브 트리에서 직접 apply/test 실행 | 0.8 (1) | 20261110-1438/devin-07 |
| 패치 묶음이 아직 라이브에 적용 가능한지 판정만 필요할 때 | **git-read-only** <br>git apply --check + git show --stat | 라이브를 수정하지 않고 적용 가능성(exit 0)과 간여 커밋의 파일 집합이 번들과 disjoint인지를 한 번에 확인할 수 있다 | 라이브에 git apply 실실행 — read-only 레인 위반 | 0.8 (1) | 20261110-1438/devin-07 |
| dispatch 런이 서버나 JVM 같은 장수 프로세스를 재기동해야 할 때 | **devin** <br>devin + detached spawn (Start-Process -RedirectStandard* -WindowStyle Hidden 또는 schtasks), | 이 run은 작업을 12분에 DONE했지만 자식 JVM이 파이프를 잡아 devin.exe가 종료하지 못해 25분 hard kill, TIMEOUT_STOP_UNCONFIRMED가 됐다 | cmd /c Start-Meta-Display.bat를 세션을 닫지 않은 채 실행하고 종료 시도 | 0.8 (1) | 20261110-1438/devin-11 |
| 타 세션/타 사용자 JVM의 CommandLine·classpath가 Win32_Process ACL로 읽히지 않을 때 | **powershell** <br>exec(powershell) | Get-CimInstance가 null을 돌려줘도 빌드 산출물 class mtime ≤ PID start + Get-FileHash 동일성 + 직전 EVIDENCE의 canonical -cp로 동일 판정 가능 — 실제 이 우회로 DONE을 유지했다 | 관리자 권한 상승·우회 도구 — HOLD 위반이며 불필요 | 0.8 (1) | 20261110-1438/devin-04 |
| 여러 dispatch 실행 중 특정 작업의 영수증 경로를 찾아야 할 때 사용한다. | **rg** <br>rg | --files와 -g stdout/exit_code/verdict 필터 및 작업명 필터가 대상 R4 실행 폴더를 찾아 후속 검증 범위를 줄였다. | 모든 실행 로그 본문을 먼저 읽는 방식은 피한다. 경로 발견만으로 실행 성공을 판정하지 않는다. | 0.8 (1) | 20261110-1438/sol-01 |
| 공유 트리에서 판정·편집 작업을 시작할 때 | **python-script** <br>script:scripts/lease_conflict_autoflow.py --for-dot-compact scan | active claim 0·conflict 0을 먼저 확인해 다른 에이전트와의 충돌 없이 진행했고 stale lease는 무시 가능으로 분류했다 | 리스 스캔 없이 바로 파일 판정/편집 | 0.75 (1) | 20261110-1438/devin-07 |
| 읽기 전용 스모크가 N회 연속 class-for-class replay만 보고할 때 | **grokbot-direct** <br>grokbot-direct로 restart+resmoke 승격 브리프 발행(같은 스모크 재실행 아님) | 07:47→10:43→13:46 세 창이 동일 클래스라 정보 증분이 0이었다; read-only로는 원인 제거가 불가능해 다음 단계는 승격된 재시작 브리프뿐이다 | 같은 read-only 스모크 무한 반복(런 비용 대비 신규 정보 0) | 0.75 (1) | 20261110-1438/devin-05 |
| 전용 검증자의 필수 무수정 러너로 요청한 프롬프트와 출력 경로를 표현할 수 없으면 허가된 작업별 브라우저 프로브를 선택한다. | **ta[redacted]** <br>ta[redacted] | 역할은 기존 golden 러너의 무수정 사용을 요구했고, 최종 응답은 부모의 작업별 프로브를 대안으로 제시했다. 대안의 실제 실행 효과는 NOT_RUN이다. | 같은 제약의 검증자에게 재위임하거나 금지된 러너 수정으로 우회하지 않는다. 입력 마커를 보완해도 러너의 출력 범위 충돌은 남았다. | 0.74 (1) | 20261110-1438/sol-04 |
| 예상 스윕 시간이 타임박스의 절반을 넘는 측정 브리프를 받았을 때 | **+-not_run** <br>범위 축소(top-N)+점진 산출, 나머지는 NOT_RUN 명시 | 15개 x ~60s+ = ~15분이 25분 박스의 60%; 전체를 다 돌리려다 보고를 못 쓰는 실패 모드를 반복하지 않으려면 시작 시 top-N으로 잘라야 한다 | 브리프 리스트를 무조건 끝까지 돌리고 보고는 나중에 쓰는 순서 | 0.7 (1) | 20261110-1438/devin-12 |
| 25분 타임박스 안에 컴파일과 재기동과 검증을 끝내야 할 때 | **devin** <br>devin (백그라운드 exec + get_output 폴링 병렬 진행) | 콜드 그레이들 캐시에도 컴파일을 백그라운드로 두고 smoke와 evidence를 병렬 준비해 약 12분에 완료했다 | 직렬 실행 (compile 대기 후 준비를 시작하면 타임박스 위험) | 0.7 (1) | 20261110-1438/devin-11 |

## docs-rules

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| Windows에서 Python 검증기가 한글 UTF-8 파일을 cp949로 읽다 실패하면 사용한다. | **python-script** <br>python -X utf8 | 기본 실행에서 UnicodeDecodeError와 exit_code=1이 발생했고 UTF-8 모드로 전환한 실행은 validatorExit=0으로 통과했다. | 같은 명령을 그대로 반복하거나 validator·문서 내용을 불필요하게 수정하지 않는다. | 0.8 (1) | 20261110-1438/sol-07 |
| 작은 스킬 Markdown 파일의 frontmatter 형식을 검증할 때 사용한다. | **python-script** <br>script:skill_frontmatter_lint.py | 대상 파일 하나에 --path를 지정한 저장소 lint가 위반 0건을 반환했다. 별도 Python 구조 검사는 크기·표 행 수·명령 수·링크를 확인했다. | 문서 형식 검증을 위해 Gradle 전체 테스트나 실기기 배포를 추가하지 않는다. 이 세션의 성공 범위는 스킬 설치와 정적 검사다. | 0.8 (1) | 20261110-1438/sol-07 |
| 규칙/지시문 텍스트를 계약 마커 보존하며 압축·정리하는 STAGED 패치 작업 | **devin** <br>devin | 읽기->계약 테스트 확인->자작 측정/검증 스크립트->temp copy 반복 검증까지 25스텝/18분에 완결, 빌드 불필요 | 인라인 sed식 편집 — 검증 재현이 안 되고 마커 손상을 못 잡음 | 0.8 (1) | 20261110-1438/devin-08 |
| 요약된 세션 보고를 근거로 모델·effort·오류 여부와 도구 선택 교훈을 분류할 때 사용한다. | **python-script** <br>python:json | 원본 JSONL의 turn_context와 도구 결과를 선택적으로 확인하면 medium effort와 복구된 validator 오류가 드러난다. digest의 무오류 요약과 입력의 ultra 표기를 그대로 신뢰할 수 없다. | digest의 UNKNOWN 또는 최종 PASS 한 줄만으로 무오류·ultra 실행·실기기 성공을 확정하지 않는다. | 0.8 (1) | 20261110-1438/sol-07 |
| 운영 안내에 기존 스크립트 명령을 넣기 전에 필수 인수와 기본값을 확인할 때 사용한다. | **python-script** <br>python:pathlib | 스크립트에서 LogPath·param·Last 관련 줄만 추출해 Mandatory=true인 -LogPath와 Last=3을 확인했고 문서에 실행 조건을 명시했다. | 실제 로그 경로 없이 명령을 실행해 필수 입력 대기에 빠지거나 reader·기기 성공을 추정하지 않는다. | 0.8 (1) | 20261110-1438/sol-07 |
| 게이트 실패가 pre-existing인지 신규인지 판정할 때 | **devin** <br>devin | 동일 게이트(agents_md_budget.py check, governance test)를 old/new 양쪽에 실행해 '동일 재현 + 신규 코드 0'으로 pre-existing을 증명하고 범위 밖 수정을 피함 | 기존 실패를 고쳐 DONE을 노리는 범위 확장 — 지시서가 'pre-existing은 고치지 말라'고 명시 | 0.8 (1) | 20261110-1438/devin-08 |
| demo-1 지시문에서 보존 대상 마커·거버넌스 문자열의 구/신 동일성 검증 | **codex-sol-ultra** <br>scripts/test_codex_instruction_governance.py | 게이트와 동일한 의미론의 함수를 temp copy에 그대로 재사용해 118+15 마커와 error_codes 동일성 확인 | 자체 정규식 재작성 — heading-scope/whitespace-normalize 의미론이 어긋남 | 0.8 (1) | 20261110-1438/devin-08 |
| Windows에서 $/따옴표가 섞인 문자열(채널 라인 등)을 파일에 써야 할 때 | **python-script** <br>script:python-helper | powershell -Command 인라인 인용 2회 실패 후, 작은 python 파일을 써서 실행·삭제하는 방식으로 1회에 성공 | powershell -Command 중첩 인용과 bash &&/드라이브 경로 혼용 재시도 | 0.8 (1) | 20261110-1438/devin-08 |
| 서로 독립적인 로컬 검증 명령 여러 개의 결과를 함께 수집할 때 사용한다. | **functions.exec** <br>functions.exec | Promise.allSettled로 validator·lint·구조 검사를 병렬 수집했다. fulfilled인 결과에도 exit_code=1이 있어 각 프로세스 상태 확인이 필요했다. | Promise fulfilled나 도구 호출 완료를 검사 PASS로 치환하지 않는다. 의존 관계가 있는 수정·재검증은 순서대로 수행한다. | 0.8 (1) | 20261110-1438/sol-07 |
| 산출물이 문서/텍스트 전용인 25분 devin-dispatch | **devin** <br>devin | Gradle은 configured-not-executed였고 필요 없었음 — 타임박스 전부를 측정·검증 루프에 사용 | gradle-focused — 텍스트-only deliverable에 빌드 시간을 쓰면 검증 루프가 줄어듦 | 0.75 (1) | 20261110-1438/devin-08 |

## dispatch-infra

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| 상한 1회로 제한된 PASTE 소비·세션 kick·다른 에이전트 기동이 필요할 때 | **codex-sol-ultra** <br>script:codex_dispatch.ps1 -Wait | 블로킹 대기+exit_code.txt 기록+산출물 회수가 한 명령으로 끝남; 수동 codex exec 단축 프로브는 과거 failed_agent를 유발(5초 pong 사례) | 수동 codex exec로 짧은 프로브를 쏘는 방식 — 세션이 조기 종료되어 후속 job이 함께 죽는다 | 0.8 (1) | 20261110-1438/devin-09 |
| 디스패치 브리프의 '수정 허용' 범위를 지정해 scope admission이 파일을 바인딩하게 할 때 | **python-script** <br>script:demo1-brief-scope-pinning (파일명 직접 열거) | 이 run의 admission.json은 허용 파일 2개(bench.md, test_bench.ps1)만 바인딩 — 디렉터리 경로만 쓰면 ledger/패치 파일이 바인딩에서 새는 문서화된 약점 | 수정 허용에 폴더 경로만 적는 브리프 | 0.8 (1) | 20261110-1438/devin-17 |
| 에이전트 상태 DB(jobs/retry)를 관측만 하고 쓰기는 금지된 환경에서 before/after 증거가 필요할 때 | **python-script** <br>script:sqlite mode=ro + mtime 비교 | 읽기 전용 쿼리와 파일 mtime만으로 상태 전이를 입증해 보호 파일 쓰기 0(A8 PASS) 유지 | DB 직접 UPDATE — 이번 범위 밖이며 승인 필요 | 0.8 (1) | 20261110-1438/devin-09 |
| 실행 모델이나 effort별 학습 표본을 분류할 때 적용한다. | **rg** <br>rg | 현재 분석에서 rollout의 turn_context를 겨냥한 검색으로 gpt-6.1-sol/medium을 확인해 ultra 라벨과의 불일치를 찾았다. rg는 현재 분석에 사용했으며 원본 세션 도구 목록에는 넣지 않았다. | 브리프 라벨이나 모델명만으로 effort를 추정하거나 전체 로그를 출력하지 않는다. | 0.8 (1) | 20261110-1438/sol-06 |
| 비동기 위임에서 요청 등록과 실제 실행 또는 결과 완료를 구분해야 할 때 적용한다. | **devin** <br>mcp:devin_sub_status | 등록 응답의 ok=true 뒤에도 조회 결과는 PENDING, pid=0, 결과 증거 0건이었다. state·reason·pid·증거를 함께 보면 관찰 범위를 정확히 제한할 수 있다. | 등록 성공이나 run ID만으로 완료를 선언하지 않는다. 이 훅 시험의 단회 조회를 일반 작업의 종료 정책으로 확대하지 않는다. | 0.8 (1) | 20261110-1438/sol-06 |
| 한 번뿐인 소비형 리소스(세션/PASTE/토큰 상한)를 발사하기 전 | **codex-sol-ultra** <br>script:codex_runs_status.ps1 + runs dir 목록 | 미소비 여부를 먼저 확인해 이중 소비를 막음; 본 세션도 'runs since 11-01 없음, lock 없음' 확인 후 발사 | dedupe 없는 즉시 발사 | 0.8 (1) | 20261110-1438/devin-09 |
| 위임 훅을 시험하거나 작은 읽기 작업을 명확한 계약으로 하위 에이전트에 전달해야 할 때 적용한다. | **devin** <br>mcp:devin_spec_template | 템플릿 조회 후 한 관심사의 goal·미확인 context·acceptance와 읽기 전용 범위를 담은 명세가 등록됐다. 실제 하위 결과의 품질까지 검증된 것은 아니다. | 원문 그대로 전달하거나 훅 시험에서 부모가 본작업을 대신 수행하면 위임 계약을 검증하기 어렵다. | 0.8 (1) | 20261110-1438/sol-06 |
| 무료 티어 swe-2-max one-shot 디스패치가 시작 수 분 내 'Reached free model rate limit'(retryable 수십 초)로 죽을 때 | **codex-sol-ultra** <br>dispatcher 재배치(리셋 후 동일 브리프) 또는 codex-sol-ultra 폴백 | 오류가 에이전트 프로세스 수준에서 fatal(exit 1)이라 run 내부 재시도가 불가능하고, 작업 자체 결함이 아닌 인프라 실패이므로 재실행이 최소 비용 | 같은 run 안에서의 재시도 로직 — 프로세스가 이미 죽어 적용 불가 | 0.8 (1) | 20261110-1438/devin-17 |
| 성공 조건이 세션 지속시간(예: >=10분 유지)에 달린 트리거 작업을 고를 때 | **devin** <br>devin | 투입할 PASTE/작업 자체가 요구 지속시간 이상으로 돌아가는지 사전 확인이 필요; 2분짜리 스킬설치는 >=10분 처방을 구조적으로 만족 불가 — PARTAL 확정 | 짧은 유틸 PASTE를 duration 처방에 충당용으로 투입 | 0.8 (1) | 20261110-1438/devin-09 |
| PowerShell 5.1 인라인 쿼리/파이프에서 quoting 충돌이 날 때 | **python-script** <br>python -B 인라인 스크립트 | quoting 디버깅에 시간을 쓰지 않고 즉시 우회; 세션에서 실제로 sqlite 필터를 python으로 바꿔 진행 | PS quoting과 장기 사투 | 0.75 (1) | 20261110-1438/devin-09 |
| devin_dispatch.ps1 같은 실행 중인 디스패처/오케스트레이터 스크립트의 성능 최적화를 '패치 제안' 형태로 할 때 | **devin** <br>rg + 파일 복사 + -DryRun 벤치 (devin read-only 정찰) | 복사본 패치 + -DryRun 비교는 부작용 없이 재현 가능; state.json을 작업 디렉터리에 복사해야 ranAll이 비지 않아 후보-스킵 로직이 의미 있게 측정된다는 점을 세션이 확인 | 실 tick 실행, 원본 스크립트 직접 수정(lease/scope 밖) | 0.75 (1) | 20261110-1438/devin-17 |
| 산출물 파일만 요구하는 staged-patch/분석 브리프(라이브 검증 없음)를 rate-limit·타임박스 위험 아래 실행할 때 | **devin** <br>devin (deliverable-first로 순서 조정된 브리프) | 이 run은 정찰에 첫 2분을 쓰다 산출물 0개로 사망; 첫 단계에서 결과 파일 뼈대를 쓰면 중도 사망 시에도 PARTIAL 증거가 남는다 | 스킬 로딩·광범위 정찰을 산출물 작성보다 앞세우는 순서 | 0.65 (1) | 20261110-1438/devin-17 |
| 단일 Markdown 파일의 제목만 필요하고 위임 훅 검증이 목적이 아닐 때 적용한다. | **rg** <br>rg | 원본은 작은 제목 요청을 처리하는 경로에서 exec 4회와 총 132748토큰을 기록하고 하위 실행은 대기 중이었다. 부모의 제한된 검색을 먼저 검토할 이유가 있으나 직접 방식과의 성능 비교는 NOT_RUN이다. 코드 펜스와 제목 단계는 원문 대조가 필요하다. | 한 세션의 대기 상태를 근거로 모든 위임이 비효율적이라고 단정하거나 rg의 직접 처리 성공을 관찰했다고 주장하지 않는다. | 0.65 (1) | 20261110-1438/sol-06 |

## debug-rootcause

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| 로그의 에러 reason/stage 라벨로 스크립트 실패의 근본원인을 추적할 때 | **rg** <br>rg | throw 리터럴('no-gpu-watchers-unproven')을 rg하면 throw 지점과 모든 호출 지점이 한 번에 나오고, 잔류 stage 라벨에 속지 않고 함수 본문으로 바로 들어갈 수 있다 | 로그 파일 위-아래 통독이나 stage 라벨 문자열을 그대로 원인으로 채택 | 0.8 (1) | 20261110-1438/devin-10 |
| 비동기 요청 교체 뒤 늦은 완료가 현재 요청의 상태를 지우는 오류는 타이머와 Promise 순서를 제어해 재현해야 한다. | **node-test** <br>node --test | G2 실패 재현은 1 PASS·4 FAIL이었고 수정 후 관련 4개 테스트 파일의 47건이 모두 통과했다. | 실기기나 외부 LLM부터 호출하면 요청 순서 경합의 재현 조건을 고정하기 어렵다. | 0.8 (1) | 20261110-1438/sol-03 |
| 계약 테스트가 리터럴 호출문을 pin한 함수를 감싸는 패치를 할 때 | **read** <br>read | 수정 전 pin 어서션(assertIn 리터럴)을 확인해야 리터럴을 지우지 않고 try/catch로 감싸는 최소 diff를 선택할 수 있다 | 호출문 rename/inline 또는 복사 헬퍼 생성 — 핀 테스트를 깬다 | 0.8 (1) | 20261110-1438/devin-10 |
| 정적 자산 수정이 실제 서비스에 반영됐는지 판단할 때는 해당 URL에서 받은 바이트를 직접 검사한다. | **python-script** <br>python-urllib | 18180의 G2 모듈을 내려받아 sourceSha256=servedSha256을 확인한 뒤 받은 파일로 회귀 12건을 통과시켰다. | 소스 테스트나 HTTP 200만으로 서비스 반영과 동작 성공을 동시에 추정하지 않는다. | 0.8 (1) | 20261110-1438/sol-03 |
| 대형 과거 세션의 도구 효율을 평가할 때는 digest로 후보를 좁힌 뒤 원본의 구조화 이벤트를 제한 검색한다. | **rg** <br>rg | digest는 204.1분·errors 0을 기록했지만 원본에는 testExit=1, 실패 테스트, 이후 502와 더 늦은 누적 토큰 이벤트가 있었다. | digest 집계나 바깥 셸 exit=0을 무실패·낮은 비용·완료의 증거로 취급하지 않는다. | 0.8 (1) | 20261110-1438/sol-03 |
| 빠른 종료를 성공이나 미실행으로 판정하기 전에 프로세스 영수증과 작업 판정을 대조한다. | **powershell** <br>powershell | 시작과 종료는 확인됐지만 failed이며 정상 종료 확인과 commandSucceeded=false가 공존했다. | 디렉터리 수정 시간이나 종료 확인만으로 성공 판정 | 0.8 (1) | 20261110-2246/sol-03 |
| 무료 모델 제한으로 에이전트가 중단되면 남은 판정은 로컬 증거 조회로 수행한다. | **rg** <br>rg | 실패 후에도 로컬 stdout과 영수증으로 중단 원인 및 실행 여부를 확인할 수 있었다. | 즉시 재위임 반복 또는 자동 유료 전환 | 0.8 (1) | 20261110-2246/sol-03 |
| PowerShell watcher의 재시도 예산·cooldown·호출자 영수증을 검증할 때는 실제 함수를 불러오는 집중 fixture를 쓴다. | **powershell** <br>powershell-focused | dev_reload_watch_tests.ps1 실행에서 58건, 보완 후 61건 PASS와 별도 종료 코드 0을 확인했다. | fixture 통과를 실행 중 watcher 교체나 실제 장치 재연결 성공으로 확대하지 않는다. | 0.8 (1) | 20261110-1438/sol-03 |
| 수정은 적용됐지만 라이브 종단검증이 구조적으로 불가능해 완료를 증명 못 할 때 | **devin** <br>devin | 가능한 검증(AST 파싱, HTTP 200, 모델 기본값)만 묶어 PARTIAL로 보고하는 정직한 판정이 DONE 강등보다 디스패처 신뢰를 지킨다 | 파싱 통과를 라이브 통과처럼 보고(DONE 주장) | 0.8 (1) | 20261110-1438/devin-10 |
| 단시간 종료 실행의 원인을 조사할 때 작은 오류 요약과 판정을 먼저 조회한다. | **rg** <br>rg | stdout의 무료 모델 제한 오류와 exit 1로 직접적인 실패 경계를 식별했다. | 대형 로그 전체 읽기 및 근거 없는 제품 코드 수정 | 0.8 (1) | 20261110-2246/sol-03 |
| writer 감사나 파일 복원 경계의 소유권·해시·경로 계약은 정상 경로와 고의 위반 사례를 함께 검사한다. | **python-script** <br>python-unittest | 감사 경계 3개 실패와 hardlink·동일 바이트 검사 2개 실패가 드러났고 보완 후 감사 회귀 24건이 통과했다. 복원 소유권 검사도 별도 RED 2건이 관측됐다. | 감사 스크립트의 존재나 정상 입력 PASS만으로 모든 writer가 보호됐다고 판정하지 않는다. | 0.8 (1) | 20261110-1438/sol-03 |
| Java를 건드리지 않는 .ps1 런처/운영 스크립트 수정을 검증할 때 | **powershell** <br>powershell-ast-parse-check | PowerShell Parser.ParseFile 0 에러가 문법 검증으로 충분하고 Gradle 빌드는 변경 표면과 무관해 시간만 쓴다 | 습관적 ./gradlew build — 이 세션은 25분 타임박스에서 9분 만에 끝낼 수 있었던 이유가 Gradle 생략 | 0.8 (1) | 20261110-1438/devin-10 |
| 다른 에이전트의 검토를 채택할 때는 주판정자가 실제 provider·fallback·delivery 영수증을 함께 확인한다. | **codex-sol-ultra** <br>codex-sol-ultra | GLM 반환의 provider는 vercel-glm이지만 fallbackUsed=true였고 부모 판정은 accepted=false로 남겨 성공 오인을 피했다. | status=SUCCESS나 delivery marker 하나만으로 지정 모델의 검토 완료를 인정하지 않는다. | 0.8 (1) | 20261110-1438/sol-03 |
| 다른 권한 수준(elevated)이 소유한 장기 프로세스/포트를 비상승 셸에서 재시작해야 할 때 | **powershell** <br>powershell-exec | whoami/IL과 소유 프로세스의 CommandLine 가독성을 먼저 확인하면 REFUSED-13이 설계상 결정론적임을 알 수 있고, 불가능한 kill을 재시도하는 대신 정확한 'still elevated' 판정으로 간다 | Stop-Process -Force 재시도, 임의 PID 대량 kill, 우회 권한 상승 시도 | 0.8 (1) | 20261110-1438/devin-10 |
| 브리프가 허용한 라이브 모델 호출이 1회뿐일 때 | **http-probe** <br>http-probe | 정보량이 가장 큰 엔드포인트(POST /api/chat/sync의 X-Model-Used)에 쓰면 모델 라우팅 이상(groq가 기본 라우트를 서빙)까지 잡아낸다 | 쿼터를 단순 GET/헬스 반복에 소비 | 0.75 (1) | 20261110-1438/devin-10 |
| 시간 필터가 목표 배치를 누락한 징후가 있으면 실행 ID와 명시된 시간 범위로 조회한다. | **powershell** <br>powershell | 작업자는 2시간 cutoff가 12시 배치를 제외했다고 밝혔다. 실제 조회 명령과 개선 효과는 미검증이다. | 같은 상대 시간 필터의 반복 및 작업자 진술을 실행 증거로 간주 | 0.65 (1) | 20261110-2246/sol-03 |

## other

| 상황 | 도구 후보 | 이유 | 피할 것 | 참고 점수 (보고 원본 수) | 근거를 보고한 분석 |
|---|---|---|---|---|---|
| 자동 실행 세션의 완료 보고를 판독할 때 | **log-targeted-search** <br>log-targeted-search | dispatcher DONE과 별개로 원본 실행 출력에서 GREEN_EXIT=0, 23 pass, rulecheck NOT_RUN을 각각 구분할 수 있었다. | exit 0 또는 DONE만으로 정적 검사와 배포 검증까지 통과했다고 결론내리지 않는다. | 0.8 (1) | 20261110-2246/sol-01 |
| 회귀 테스트의 첫 실패가 제품 결함인지 테스트 가정 오류인지 불분명할 때 | **node-test** <br>node-test | 초기 실행은 실제 201과 기대 200의 불일치도 포함했으며, 작성 오류를 수정한 뒤 별도의 RED를 기록했다. | 모든 RED를 제품 결함으로 집계하거나 의미 있는 동작 assert까지 약화하지 않는다. | 0.8 (1) | 20261110-2246/sol-01 |
| 등록된 구현과 HTTP 진입 경로의 연결을 검증해야 할 때 | **node-test** <br>node-test-http-fixture | 실제 Nest HTTP 경로와 stub TasksService를 사용한 회귀 테스트가 최종 23/23 통과했고 등록부 우회를 겨냥했다. | 실제 LLM 호출로 등록부 결함을 검증하면 외부 의존성과 비용이 섞인다. | 0.8 (1) | 20261110-2246/sol-01 |
| 범위가 정해진 TypeScript 연결부 수정과 로컬 회귀 테스트를 함께 수행할 때 | **devin** <br>devin | swe-2-max 세션이 약 13.5분에 구현과 3개 테스트 파일의 GREEN 증거를 남겼다. 한 세션 관찰이므로 다른 에이전트보다 우월하다는 비교는 할 수 없다. | 완료 보고를 독립 검수 또는 실제 공급자 호출 성공으로 대체하지 않는다. | 0.8 (1) | 20261110-2246/sol-01 |
| 허용 파일이 Git 미추적 디렉터리에 있어 변경 범위를 증명해야 할 때 | **file-preimage-manifest** <br>file-preimage-manifest | git diff가 비어 있어 범위 확인에 실패했다. 따라서 사전 파일 목록과 해시의 사후 대조를 권장하되 이 세션에서 완전한 대조 성공은 확인되지 않았다. | 빈 git diff를 무변경 또는 범위 준수 증거로 사용하지 않는다. | 0.76 (1) | 20261110-2246/sol-01 |

## 기저율 (digest INDEX 기반, 사용할수록 표본 증가)

| agent | task_type | 표본 | DONE+CHANNEL_DONE | 분포 |
|---|---|---|---|---|
| codex | other | 1693 | 2% | {"UNKNOWN": 1452, "DONE": 39, "PARTIAL": 120, "FAIL": 82} |
| devin | config-ops | 35 | 85% | {"DONE": 26, "CHANNEL_DONE": 4, "PARTIAL": 1, "UNKNOWN": 3, "TIMEOUT": 1} |
| devin | debug-rootcause | 43 | 90% | {"DONE": 34, "UNKNOWN": 1, "CHANNEL_DONE": 5, "PARTIAL": 2, "EXITED_UNVERIFIED": 1} |
| devin | dispatch-infra | 976 | 93% | {"DONE": 888, "HOLD": 1, "FAIL": 10, "UNKNOWN": 14, "PARTIAL": 4, "EXITED_UNVERIFIED": 10, "CHANNEL_DONE": 23, "TIMEOUT": 26} |
| devin | docs-rules | 284 | 82% | {"DONE": 202, "UNKNOWN": 16, "FAIL": 3, "CHANNEL_DONE": 32, "PARTIAL": 8, "EXITED_UNVERIFIED": 7, "TIMEOUT": 16} |
| devin | java-source-fix | 275 | 81% | {"DONE": 167, "PARTIAL": 5, "TIMEOUT": 22, "CHANNEL_DONE": 58, "FAIL": 4, "UNKNOWN": 14, "EXITED_UNVERIFIED": 5} |
| devin | other | 12416 | 87% | {"UNKNOWN": 506, "DONE": 9922, "FAIL": 76, "PARTIAL": 153, "EXITED_UNVERIFIED": 628, "HOLD": 3, "TIMEOUT": 175, "CHANNEL_DONE": 953} |
| devin | python-tooling | 96 | 73% | {"DONE": 60, "PARTIAL": 6, "CHANNEL_DONE": 11, "TIMEOUT": 5, "UNKNOWN": 10, "EXITED_UNVERIFIED": 4} |
| devin | refactor-cleanup | 95 | 68% | {"DONE": 56, "CHANNEL_DONE": 9, "TIMEOUT": 21, "UNKNOWN": 2, "EXITED_UNVERIFIED": 5, "PARTIAL": 2} |
| devin | research-readonly | 835 | 85% | {"DONE": 675, "TIMEOUT": 16, "PARTIAL": 13, "CHANNEL_DONE": 40, "UNKNOWN": 79, "EXITED_UNVERIFIED": 9, "FAIL": 3} |
| devin | test-writing | 249 | 81% | {"PARTIAL": 13, "DONE": 182, "FAIL": 4, "CHANNEL_DONE": 22, "TIMEOUT": 11, "UNKNOWN": 14, "EXITED_UNVERIFIED": 3} |
| devin | ui-js-css | 1125 | 83% | {"UNKNOWN": 110, "FAIL": 8, "DONE": 912, "EXITED_UNVERIFIED": 22, "HOLD": 1, "CHANNEL_DONE": 30, "TIMEOUT": 16, "PARTIAL": 26} |
| devin | verification-judge | 227 | 85% | {"DONE": 171, "FAIL": 6, "UNKNOWN": 13, "PARTIAL": 12, "CHANNEL_DONE": 22, "TIMEOUT": 2, "EXITED_UNVERIFIED": 1} |
