# R4 답변 선택 — 소스 GREEN / 공통 Wiki 반영 대기

명시된 Display 길이 계약에서 불필요한 일반 최소 단어 수 확장 호출을 제거했습니다. 실제 지연 개선량은 측정하지 않았습니다.

- ProjectRoot: `C:\AbandonWare\demo-1\demo-1\src`
- task: `display-answer-resume-20261015-cf73f264`; checkedAtUtc: `2026-10-15T06:33:53.788855+00:00`.
- 변경: `main/java/com/example/lms/assist/NovaFocusAnswerService.java:119` 주석과 `:120` 조건 한 줄. `answerLengthChars != null`인 명시적 Display 계약에서만 기존 `polish(false)` 제어를 설정합니다. Fold FACT 조건과 legacy/null 경로는 유지됩니다.
- 회귀: `src/test/java/com/example/lms/assist/NovaFocusAnswerServiceTest.java:814`, `:817`, helper `:820`. 실제 adapter→ChatService→ChatWorkflow→AnswerExpander를 실행하고 가짜 ChatModel 호출/실제 primary SystemMessage를 관측합니다. 기존 assertion은 변경하지 않았습니다.

## 확인된 원인과 RED/GREEN

`StandardPromptBuilder.java:658`~`:659`는 명시된 Focus 길이를 사용하며 질문을 해결하면 더 짧아도 되고 길이 맞춤 padding을 금지합니다. 그러나 `ChatWorkflow.java:4561`~`:4575`의 일반 최소 단어 수 검사가 보조 모델 호출을 시작했습니다. 이 두 공유 소스는 수정하지 않았습니다.

- RED `618e88c0-05b6-4dde-80fd-c6a8a1086469` / exit1 / tests44, 실패1, 오류0, skip0. bounded80 테스트의 모델 호출 기대1 실제2. 두 번째 호출 stack은 `AnswerExpanderService.java:149`. 길이 미설정 대조군은 PASS.
- GREEN `01da98e3-6978-40a8-9ba5-02062bbde365` / exit0 / tests44, 실패0, 오류0, skip0. bounded 모델1/expander0, legacy unset 모델2/expander1 유지.
- 동일 명령: `gradlew.bat test --tests com.example.lms.assist.NovaFocusAnswerServiceTest --offline --console=plain --no-daemon` (runner의 cmd.exe /d /c 실행). Root `:test`가 실제44건을 실행했고 app 하위 `NO-SOURCE`는 증거로 세지 않았습니다.
- main18180/실제 provider/API/배포/secret/Git/fullsuite 작업0. `measured ms = NOT_RUN`. 가짜 호출 횟수를 실속도 개선율로 환산하지 않습니다. 10월13일 보존 로그의 최장 턴 원인으로 이 분기를 확정하지 않습니다.

## 현재 소스와 실행 범위

source와 focused build는 PASS. running/onGlasses/served production 반영은 NOT_RUN/미반영입니다. `results.json`의 five-source hash가 GREEN 시작 증거 및 보고 직전 현재 파일과 일치합니다. 정상 helper의 현재 owner/manifest/보호설정 검사와 checkpoint를 사용했고, 테스트 추가 후 preimage 변경은 원래 소유 lease를 정상 종료한 뒤 새 phase lease로 다시 확보했습니다. build/.gradle lease는 검증 종료 후 이미 해제했습니다. 다른 lane의 lease/hunk는 건드리지 않았습니다.

## coordinator 공통 Wiki 요청 — 이 lane은 공유 페이지 수정하지 않음

`wiki_refresh.py --changed <service> --changed <test>` PASS, 쓰기0, 영향3페이지. `wiki_lint.py` FAIL7 STALE: R4 service3개 + 별도 R6 source/test4개. 모든 체크가 PASS라는 주장은 하지 않습니다.

아래 페이지에서 R4 service의 현재 의미를 다시 읽고 hash를 `4abe42bcb70d`로 갱신해 주세요. 단순 hash 세탁이 아니라 `:119`~`:120` 명시 길이 계약에 대한 generic minWords 확장 억제와 실제44건 결과, runtime NOT_RUN을 함께 기록해야 합니다.

- `docs/wiki/config-map.md`: 명시된 `answerLengthChars`는 bounded prompt와 `polish(false)`를 함께 소비합니다. 새로운 설정 키는 없습니다.
- `docs/wiki/fast-vision.md`: fast 단일사진 조기 반환은 그대로이며 이번 수정은 adapter 경로의 bounded 요청에 해당합니다. FastVision source를 변경하지 않았습니다.
- `docs/wiki/meta-display-nova-focus.md`: 위 원인/두 대조군/RED·GREEN과 미배포 상태를 한 번만 추가해 주세요. 독립 R6 hash 갱신은 R6 증거로 판단해야 합니다.

## 제외한 실행과 장애 기록

runner red-01/red-02는 계약 인자 오류로 실행 전 실패했습니다. native DLL 환경 실패(run4ae596fd) tests0을 제품 RED로 세지 않았습니다. 정상 승인 실행 후 routeMain fixture 누락(runfd134e43)으로 새 테스트2개가 실패했으며 자기 test-only 추가를 checkpoint로 복구하고 현재 경계로 고쳤습니다. source 후보 따옴표 오류 뒤 실행된 runed0e8ef0은 원본 소스의 반복 실패이므로 GREEN에서 제외했습니다. 새 manifest를 넣은 native verify도 정상 거절되어 guard를 바꾸지 않고 새 소유 phase로 재획득했습니다. 상세 식별자는 `results.json`에 있습니다.

## 남은 항목

공통 Wiki 갱신 및 lint PASS는 coordinator 대기입니다. 실제 기기/오늘 provider 지연/첫 유용 답변/메인 served 반영은 NOT_RUN입니다. 모름 재시도 진단 필드 소실 가설은 이번 단일 원인 패치에 섞지 않았습니다.

한 줄: 명시적 Display 길이 계약의 불필요한 추가 모델 호출은 RED→44/44 GREEN으로 수정했고, 실지연·배포는 미측정/미반영이며 공통 Wiki만 조정 대기입니다.
