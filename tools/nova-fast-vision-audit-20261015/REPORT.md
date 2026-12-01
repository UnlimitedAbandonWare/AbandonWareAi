R5 Fast Vision: 기존 코드의 늦은 attempt fold 누출을 RED 재현 후 최소 패치했습니다. focused 검증 PASS이며 실제 속도·디바이스·메인 반영은 검증하지 않았습니다.

계약: DEMO1-DISPLAY-R5-FAST-VISION-20261015
ProjectRoot: C:\AbandonWare\demo-1\demo-1\src
Task: fast-vision-r5-20261015-5a18dd4d
IDEA: attempt 종료 뒤 primary callback이 backup/완료 후 fold를 오염시키지 않도록 기존 once 경계에서 차단.
PLUS: 없음. 불필요한 partial 정책/줄바꿈 정책 변경 없음.

변경:
- main/java/com/example/lms/assist/FastVisionService.java:158 once, :164 accepting, :166 delta, :174 complete, :179 error, :207 finally. callback 직렬화와 terminal latch로 첫 terminal 이후 발행을 차단하고 timeout/direct exception/cancel 종료도 닫습니다. 기존 모델/timeout/fallback/auth 정책은 보존했습니다.
- src/test/java/com/example/lms/assist/FastVisionServiceTest.java:92 기존 timeout 검사 강화; :172 제어 CountDownLatch로 backup 시작 후 primary late callback; :212 완료 후 callback; :228 직접예외 후 callback. 기존 21 tests 및 assertion 원문 보존, 신규3=24.

| 검증 | runId | exit | tests/fail/errors/skip |
|---|---|---|---|
| 실제 RED | 976287c4-05a9-4c33-9f38-0105b2d7bca6 | 1 | 24/4/0/0 |
| 동일명령 GREEN | d45a281c-94bf-410c-910e-661112feeba9 | 0 | 24/0/0/0 |
| wiki refresh | be2b7a61-7299-4663-8987-10e88994ca61 | 0 | 테스트 아님; fast-vision.md 영향1 |
| global wiki lint | ef72207a-4bea-4238-8987-7deb8ded66a0 | 1 | STALE3; 공유 wiki writer에 전달 |

동일 명령:
gradlew.bat test --tests com.example.lms.assist.FastVisionServiceTest --offline --no-daemon '-Pawx.splitBuildOutputs=true' '-Pawx.buildHostId=desktop' --console=plain
Command SHA256: f11edfb772a1459187dbcc76e592b93a772f50fb1d924d4a9eba012ad2c520c0

RED의 4개 실패는 stale primary fold가 실제 fold queue에 포함되거나 completion 이후 queue가 변하는 assertion입니다. 성공 판정은 root FastVisionServiceTest XML 24건이며 app:NO-SOURCE는 제품 검증으로 세지 않았습니다. JUnit XML은 각 run 디렉터리에 보존됐습니다. 현재 두 source hash는 GREEN에 결속된 hash와 재대조했고 일치합니다(RESULT.json). checkpoint source/test secret scanner 2 files findings0.

정상 lease: source_edit_session + guarded_source_edit로 파일별 acquired/verify/end; 제품 패치 cycle-02 prepared→sealed→verified. 빌드는 reservePaths build + .gradle의 display-5h-gradle-shared-r5 normal native claim/verify로 직렬화하고 RED/GREEN 직후 각각 해제했습니다. 다른 lease/빌드/파일 강제조작0. coop writer도 RELEASED.

도구 예외를 숨기지 않음:
- AGENTS.md 직접 읽기 접근거절; 사용자 제공 AGENTS와 읽을 수 있는 상세규칙을 적용하고 재시도0.
- awx_device_bus start는 resource-operation-rejected; 우회0.
- red-01 8d79643e-2377-48b7-a200-73ce2c618a98 exit1/tests0는 native DLL 로딩 실패이며 RED 아님. 동일 focused 정상 require_escalated 자동검토 허용 후 native 초기화를 통과했습니다. 캐시/권한/launcher 변경0.
- red-02 40cf084c-3495-403d-8b57-70fd2c0a3ad5 exit1/tests0는 PowerShell -P 인자 인용 오류이며 RED 아님. 속성 인용만 교정했습니다.
- 최초 test-only 추가 때 checkpoint callback 기록을 놓쳤습니다. 현재 단일 추가 hunk를 제거해 복구한 원본이 사전 동결 SHA f4c10bd8fa830b081ad99e43a585c952bd801eecb2e4320c5c1f69cdf67b4515와 정확히 일치함을 검증하고 preimage/FastVisionServiceTest.java.bin으로 보존했습니다. cycle-01 후속 seal은 own lease 종료 뒤여서 source-lease-drift로 거절됐고 verified로 세지 않습니다. 실제 제품 패치는 cycle-02의 live lease 내 prepared/sealed 및 GREEN 후 finish verified로 검증했습니다.
- 부모 직접 send_message는 thread not found. 조정 세션 01a13d46-bdb4-71e4-9e49-92e2f04f000b에 결과 전달 성공; 플랫폼 최종 알림을 부모 수신 경로로 사용합니다.

HOLD/NOT_RUN:
- 실제 provider 및 터치패드/렌즈 착용 지연 measured ms=NOT_RUN. 이번 패치 성능 개선 수치 주장0. 기존 위키 20261013 라이브 수치를 이번 결과로 재사용하지 않았습니다.
- main18180 재시작/생성0, 배포0. 로컬 source/test만 반영, mainRuntime=NOT_APPLIED.
- 위키 STALE: docs/wiki/fast-vision.md FastVisionService sha12 e059f42c895f 및 위 앵커/검증 요약 갱신 요청; docs/wiki/meta-display-nova-focus.md의 다른 lane receiver/flow 2건도 조정 writer에 전달. 공유 wiki 직접쓰기0.
- PRODUCT 외 API·credential·guest·PROTO_OPEN·인증·Caddy·DB schema·Git 작업0, 새 세션0.

지시서: C:\Users\nninn\Downloads\PASTE_CODEX_display-fast-vision-r5_20261015.txt (초기 저장/readback SHA256 9010c432be4c5d93689dc62a1a8a32b5c920f245eeb3b2f3a07ff9ae3732ab45; 실제 앵커·결과 반영 후 최종 readback SHA256 81b0e00349c3f4c7bb3ebcb0f35e57110be0ed368ad6ca157afbf2ed3cf53330).
지원근거: data/agent-handoff/codex-autonomy/fast-vision-r5-20261015-5a18dd4d/{RESULT.json,red-03/run.json,green-01/run.json,cycle-02/checkpoint.json,cycle-02/change.diff,test-change.diff,TEST_PREIMAGE_RECEIPT.json}.

NEXT: 조정 세션이 공통 위키를 직렬 갱신한 뒤 wiki_lint.py PASS 확인. 이번 범위에 메인 배포는 포함하지 않습니다.
한 줄: late attempt fold 결함은 source에서 수정·24/24 focused PASS, 실제 지연은 미측정·메인은 미반영입니다.
