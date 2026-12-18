# Even AI Add Agent 역할별 지침

확인일 2026-11-14 KST. 이 문서는 demo-1의 G2 Add Agent 응답, 검색, 실기기 검증을 맡은 작업자에게 전달한다.

> [2026-12-16 HISTORICAL/POST-CUTOFF CLARIFICATION] 이 문서의 `gpt-5.6-luna`, `FORCE_LIGHT`, SOL 6.1 역할 배정은 2026-11-14 당시 기록입니다. 현재 G2 local candidate는 `chatgpt-oauth:gpt-6-luna`, `AUTO`, CLI disabled를 `main/resources/config/g2-agent.properties`에서 확인하고, 현재 표준 역할 모델은 SOL 6.2입니다. 지연·완료 변환 재현 기준으로만 사용하세요.

## 공통 계약

- Even 기본 AI는 앱에서 Even Search 또는 Perplexity를 선택하며, 앱에서 대화 이력을 볼 수 있다. 앱의 10·20·30초 자동 종료는 사용자 조작이 없는 상태의 종료 설정이다. [Even AI 공식 안내](https://support.evenrealities.com/hc/ko-kr/articles/14274515708559-Even-AI)
- Add Agent는 앱에서 별도의 HTTP 엔드포인트를 지정한다. 확인한 공식 문서 범위에서는 커스텀 엔드포인트의 Even Search 호출 계약과 요청 대기 제한을 확인할 수 없다. [Add Agent 공식 안내](https://support.evenrealities.com/hc/en-us/articles/16280926743695-Tutorial-Bridging-G2-to-OpenClaw-Bring-Your-Own-Agent)
- demo-1 엔드포인트는 `/api/chat/sync`다. 메인 런타임 파일의 생성 모델은 `chatgpt-oauth:gpt-5.6-luna`, CLI 설정은 `false`, 검색은 `FORCE_LIGHT`다. 안경 응답의 한도는 600자·10줄이다. 요청 모델과 실제 공급자 모델을 따로 기록한다. [G2 설정](../../main/resources/config/g2-agent.properties) · [생성 요청](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L301)
- 역할 배정 시 기존 `auto_route` 역할 JSON의 `files`에 `docs/kb/2026-11-14-even-ai-add-agent-role-guide-ko.md`를 추가한다. `assignment`에는 맡은 역할, 검증 명령, 해당 결과의 합격 기준을 적는다. 작업자에게는 `--scope-only`로 역할에 필요한 참조만 전달한다. [역할 전달 예시](SESSION-CLI-QUICKSTART.md)

## 역할과 검증

| 역할 | 작업과 합격 증거 |
| --- | --- |
| 생성·응답 형식 | SOL 6.1은 운영 경로에서 정상 공급자 완료, 생성 시간 초과, 완료 영수증 누락, 길이 종료를 각각 재현한다. 실제 공급자·모델과 종료 상태를 확인한다. 시간 초과나 불완전 응답이 성공 완료로 포장되는지 확인하고, 호환 응답의 실패 형태는 Even 앱에서 검증한다. Devin 실행은 코드·운영 작업으로 배정한다. |
| 검색·근거 | 동일한 질문과 동결된 검색 결과로 기준 설정과 후보 설정을 비교한다. 공식 최신 사실, 한영 고유명사, 주제 전환, 직전 주제를 잇는 후속 질문, 근거 없음, 무관한 상위 결과를 포함한다. 검색 성공, 후보, 관련성 필터 통과, 프롬프트 전달, 답변의 주장과 근거 일치를 요청 하나로 연결한다. 확인할 수 없는 사실은 한 문장으로 표시한다. |
| 독립 검수·실기기 | 같은 질문을 동일 조건으로 반복해 발화 종료→첫 유효 답변, 백엔드 총시간, 생성 시간, p50·p95, 시간 초과 수, 근거 일치율을 집계한다. 짧은 응답, 대기 안내, 정상 완료를 구분하고 기준 대비 품질과 지연을 함께 판정한다. 운영에서 승인된 소유자 흐름을 사용하고 본문·토큰은 기록에 공개하지 않는다. |

## 확인된 실패와 재현 기준

1. 11월 14일 07:49~07:51 메인 백엔드 표본은 5건이다. 총 10.459~15.131초, 중앙값 14.981초였다. 모두 Brave 검색 성공 이벤트와 웹 후보 4개를 기록했다. 생성 시간 초과 3건은 `used=0`, 완료 미확인 2건은 `used=4`였다. `used`는 공급자가 증거를 읽는 콜백이 호출됐는지에 기반하므로 개별 주장에 대한 입증으로 세지 않는다. [검색 전달 및 완료 검사](../../main/java/com/example/lms/g2/agent/G2AgentAnswerPipeline.java#L249)
2. 배포 클래스를 `javap`로 확인했다. `G2AnswerBudget` 기본값은 전체 24초, 검색 7초, 생성 14초이며 남은 시간에 따라 줄어든다. `NativeSyncChatRepresentation.grounded`는 G2 결과의 실패 사유로 분기하지 않고 `COMPLETED`로 변환할 수 있다. `EvenAgentChatContract.toResponse`는 그 분기에서 `finish_reason: stop`을 기록한다. 지연 안내가 최종 답변처럼 보일 수 있는 경로다. [동기 HTTP 진입점](../../main/java/com/example/lms/api/ChatApiController.java#L1474)
3. 첫 회귀 재현에서는 같은 요청의 `providerCompletion`, 프롬프트에 전달된 관련 근거, 백엔드 및 앱 표시 결과를 묶는다. 공급자 응답과 발행 텍스트가 달라져 `released_text_changed`가 나오는 경우는 공급자 처리 결과와 앱 전달 변환을 함께 확인한다. 응답 품질 검수는 주장별로 근거를 대조한다. `scripts/g2_grounding_eval.py`는 문자 중첩을 측정하며 형식 판정이 320자·7줄로 고정되어 있으므로 현재 600자·10줄 계약의 합격 판정에는 현재 설정값을 사용한다. [검색 평가 스크립트](../../scripts/g2_grounding_eval.py#L219)

## 이번 분석의 검증 범위

현재 배포 설정, 메인 로그, 완료 변환 바이트코드와 로컬 평가·집계 단위 테스트 31건을 확인했다. 배포 클래스의 변환 함수에 서버의 지연 안내를 넣어 `finish_reason: stop`과 안내 본문이 함께 나오는 것을 로컬에서 재현했다. 개인 Even 앱의 답변 본문, 이 표본의 응답별 실제 모델, 앱의 HTTP 대기 시간, 발화부터 렌즈까지의 시간, 실제 답변의 출처 일치, Even Search 직접 연동은 추가 증거가 필요하다. 후보 모델의 배치 여부는 같은 조건의 소유자 요청과 실기기 표본으로 결정한다.
