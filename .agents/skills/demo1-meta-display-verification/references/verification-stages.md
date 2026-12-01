# Display Actual Geometry, E3 Live Sync & E4 Official Simulator Details

Detail split from `SKILL.md` (`demo1-meta-display-verification`) to keep the entry skill under 8,192 UTF-8 bytes.

## 실제 렌즈 Geometry (600×600)

600×600은 실제 렌즈/iframe 내부 viewport의 CSS pixel 크기다. 요청 크기·CSS width 문자열·바깥 창 크기만으로 수용하지 않는다. 실제 `actualLensViewport`의 width/height, `devicePixelRatio`, 원본 `sourceScreenshot`의 실제 pixel 크기·캡처 범위/scale, padding을 제외한 `visibleContentRect`, `DOM Range` rect와 표시 영역 포함 여부를 관측해 함께 기록한다.

실제 렌즈 viewport가 정확히 600×600이고, 원본 screenshot과 좌표 관계가 확인되며 표시할 Range가 content 영역 안에 들어온 경우에만 geometry를 수용한다. 579×600·CSS shrink·측정/Range/screenshot 누락은 PASS가 아니다. resize/crop으로 600 이미지를 만들어 원본 증거를 대체하지 않는다. padding이 있는 content rect는 600보다 작을 수 있으며 viewport 크기와 혼동하지 않는다. 줄 수·글꼴·최신 질문 보존 및 가독성 결과는 geometry와 별도로 기록한다. 합성 metadata PASS는 실제 화면 관측이나 공식 Simulator 증거가 아니다.

## E3: 실제 앱과 Sync

1. 실제 Spring의 `/assets/display/index.html`을 열고 선언된 meta/manifest/icon과 첫 화면을 확인한다. 정적 파일 서버만 열렸다면 Spring 검증으로 기록하지 않는다. 기존 프로세스를 임의로 재시작하지 않는다.
2. 명시적 질문 전송으로 실제 `/api/chat/sync`의 status, 응답 shape, 요청 수, 오류 처리를 확인한다. 안전한 테스트 입력을 쓰며 원문 질문·답변은 관측 후 보고서에 복사하지 않는다. fixture 결과와 실제 교환을 구분한다.
3. 동일 브라우저 맥락의 다음 질문에서 서버 sessionId가 이어지는지 확인한다. cookie 값은 읽거나 출력하지 않는다. 403/409/429/503은 현재 원인으로 분류한다. admission 503을 숨기려고 API/security/Redis 설정을 바꾸지 않는다.
4. 실제 왕복 시간·sourceCount·httpStatus·requestId만 allowlist로 기록한다. server stage timing이 없으면 evidence_needed다. modelUsed/HTTP200/화면 답변만으로 provider attempt/response 계보를 주장하지 않는다.

## E4: 공식 Simulator

실제 사용 가능한 Browser와 공식 Simulator 확장으로 앱을 열고 방향키·Enter·Escape, focus, 답변 카드, 입력과 오류 상태를 관측한다. 확장 존재와 실제 사용을 구분한다. 원본 공식 toolkit/setup은 공유 [source-contract](../../demo1-meta-display-webapp/references/source-contract.md) 링크를 사용하며 변경 가능한 규격은 공식 자료로 다시 확인한다.

확장이 없거나 실행할 수 없으면 `simulator-unavailable`로 E4만 보류한다. custom 600×600 preview나 합성 테스트를 official-simulator kind로 기록하지 않는다. 실기기가 없으면 렌즈 가독성·Neural Band·계정/지역·firmware 조건은 미확인이다. 이 스킬 적용 자체는 앱/계정 설치나 외부 공개 요청이 아니다.
