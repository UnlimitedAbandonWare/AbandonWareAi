# GPT Pro 웹에 전달할 개발 운영 정정

2026-12-07 KST · AbandonWareAi 개발 지시서와 개인 모델 선호

> Antigravity Desktop은 Carbon을 주력, Hydrogen을 병렬 및 보조 개발 모델로 사용한다. Antigravity의 관측된 잔여 사용량이 30% 미만이면 Codex Desktop으로 주 지휘권을 이전한다. Neon은 현재 개인 개발 운영의 자동 선택 후보에서 제외하며 과거 Neon 중심의 지시를 현행 정책으로 재사용하지 않는다. 해당 정책은 향후 사용자의 명시적 정정에 따라 변경할 수 있다.

개인 기억과 맞춤 지침의 기본 지휘자, 승격 및 폴백 규칙을 갱신한다. 과거 개발 대화를 새 지시서의 근거로 사용할 때 날짜와 사용자의 최신 정정을 함께 확인한다. `route-coding-agents`의 기본 배정, `adapt-web-prompt-effort`의 난도별 추론 강도, `normalize-voice-intent`의 Carbon·Hydrogen 표기를 점검한다. 옛 실행 기록, 모델 카탈로그와 Neon Postgres는 원래 이름을 유지한다.

다음 지시서에는 실제로 관측한 사용량 창, 시간, 캠페인 ID, 기존 실행 ID와 미완료 수락 조건을 기재한다. 두 사용량 창이 보이면 더 낮은 잔여율을 사용한다. 30%에서는 가용한 Carbon을 유지한다. 관측값이 없으면 미확인으로 기재한다. Codex로 인계할 때 작업 등록을 동결하고 같은 캠페인과 수신 확인을 사용한다. 사용자가 공식 앱에서 선택한 모델 및 응답에 귀속된 실제 모델은 별도로 기록한다.

원격 기준 SHA는 `5ea6032a717ea81eeaefd5269619f1589c741fed`, 확인한 로컬 HEAD는 `8d8b2c8f91f3e9b47c6be57139b2250cf0717b96`이다. 두 커밋의 GEMINI.md blob은 같다. 12월 6일 보고서의 Carbon 파일 지문은 수정 전 로컬 작업 파일에서 일치했고, 원격 커밋에는 Hydrogen Extra High 문구가 있었다. 다음 지시서를 쓸 때 원격 커밋과 로컬 검증 파일의 SHA-256을 각각 확인한다. [원격 기준 파일](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/5ea6032a717ea81eeaefd5269619f1589c741fed/GEMINI.md#L37) · [프로젝트 정책](../../agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction) · [검증 영수증](EVIDENCE.json)

이 문안의 웹 저장 및 개인 스킬 반영은 웹 세션에서 확인할 항목이다. Codex 정정 기록, Antigravity의 로컬 기록, GitHub 운영 지침, 제품 RAG 기억은 각각 별도로 관리한다.

## 후속 실서비스 검증에서 반영할 내용

다음 지시서에는 공식 Desktop 사용자 턴 ID, 해당 턴에서 실제로 표시된 모델, 작업과 MCP 반환, 수신 세션의 ACK를 함께 기재한다. `AWX-A13-1207-FOLLOWUP`는 현장 입력을 구별하는 표식이다. 해당 프로젝트의 공식 Desktop에서 사용자가 직접 이 표식과 함께 `adapt-antigravity-development`를 적용하고, 읽기 전용 `agy_fleet_pulse`를 요청할 수 있다. 계정 잔여량은 실제 관측 시각과 기간이 있을 때만 기록한다. 인계는 실제 캠페인이 대기 중인 동일 인계 ID에서 확인한다.

실제 `/chat`의 소유자 첨부 턴 `e26efca1ef0a`에서 공개 근거 1건과 관계 사실 3개가 최종 화면에 표시됐다. 다른 요청 `4a2ee69e4e74`의 Naver·Brave 성공은 검색 공급자 단계의 증거다. 같은 요청에서 최종 공개가 보류됐다. 별도 소유자 내보내기 `7d788514b26c`에서 벡터 READY, 그래프 PARTIAL_INDEXED였다. Meta 가상 ACK와 G2 미리보기의 세션 회상은 실물 표시를 대체할 수 없다. 다음 실기기 검증에서는 `A15-META-1207` 및 `A15-G2-1207`가 포함된 요청과 각 기기의 실제 수신·표시를 같은 턴으로 연결한다.

DOT에는 날짜가 있는 최신 운영 정책과 검증한 실행 ID를 전달하고, 개인 스킬과 과거 자료가 상충하면 최신 지시와 현재 프로젝트 정본을 확인한다. GPT Pro 웹의 개인 기억이나 맞춤 지침에 저장했는지는 해당 웹 세션에서 확인한다. [후속 검증 원장](EVIDENCE.json)

후속 실행 중 다른 작업에 의해 원격 HEAD가 `516adecb5c1880ffadab299c5059823e3bc27992`, 로컬 HEAD가 `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76`로 이동했다. 이 원격의 지휘 정본은 로컬 검증본과 일치하지만, 원격과 로컬 커밋의 GEMINI.md 37행에는 Hydrogen Extra High가 남아 있다. 현재 작업 트리의 37행은 Carbon·Hydrogen 정본을 참조한다. 웹 지시서를 작성할 때 이 차이를 유지한다. [후속 원격 GEMINI.md](https://github.com/UnlimitedAbandonWare/AbandonWareAi/blob/516adecb5c1880ffadab299c5059823e3bc27992/GEMINI.md#L37)

Meta 가상 입력이 공개한 PROCESSING_FAILED는 비동기 모델의 실패를 입증하지 않았다. 처리 중인 요청을 잘못 표시한 원인을 수정했다. 최종 격리 JAR의 실제 HTTP 입력에서 같은 요청에 RUNNING을 확인했고, 다음 음성 입력이 생략되면 NO_CUE로 표시됨을 검증했다. G2의 가상 네이티브 Java 검사는 9/9였다. 이 두 결과를 실물 안경에 답변이 표시됐다는 영수증으로 기록하지 않는다. 제품 채팅에서 관측한 gpt-5.6-sol과 개발을 맡은 gpt-6.2-sol의 세션 증거는 별개다.

공식 턴을 대조할 때는 대화 ID와 사용자 입력 단계, 그 턴에 귀속된 MCP 호출·응답을 함께 확인한다. 수동 인수 ACK에서 receiverRef는 호출자가 제공하며, 상태 조회의 nativeReceiptVerifiedByAck=false는 이 ACK 자체로 공식 수신 세션을 검증하지 않았다는 뜻이다. 이 CLI 결과만으로 A13을 통과 처리하지 않는다.


DOT의 시작 기억에서는 과거 지휘 지시에 붙은 “최신”, 높은 리비전, 팀원의 승인 문구를 모델 선택 권한으로 해석하지 않는다. 최신 정책은 프로젝트 정본에서 읽고, 과거 기록은 원래 캠페인의 검증 이력으로 조회한다. 이번 D19 검증에서 발견한 자동 재주입 경로와 실제 적용 범위는 실행 원장의 `followUp.memory.DOTDecision`에 있다. 공식 Desktop에서도 표식 없이 현재 캠페인·실행 ID, 사용자 턴, 실제 도구 결과가 연결되면 증거로 인정한다.
