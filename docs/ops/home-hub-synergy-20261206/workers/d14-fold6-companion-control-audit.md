# Galaxy Z Fold6 수음·페어링·제어 감사

## 결론

`index.html`은 Fold6 단독 수음, Nova Fold, Meta 렌즈 등록, 기존 답변용 G2 QR을 제공한다. `companion.html`은 6자리 페어링과 연결 후 수음을 제공한다.  
루프백에서 두 HTML 모두 HTTP 200으로 제공됐으며 응답 본문은 현재 작업 트리와 바이트 단위로 일치했다. 기존 Fold6 테스트는 37건 중 9건 실패했다.  
Fold6 실수음과 한국어 전사, 실제 기기 간 페어링, Nova 답변 표시, Meta AI 등록, Even 스캔과 G2 표시 검증은 `NOT_RUN`이다.

## 현재 파일에서 확인한 동작

| 기능 | 확인 결과 |
| --- | --- |
| 마이크·제어 | `index.html`의 기본 진입은 단독 수음이다. `companion.html` 기본 진입에서 휴대폰 수음은 연결 승인 후 활성화된다. 두 페이지가 공유하는 수음 코드는 보안 컨텍스트, 브라우저 오디오 지원과 서버 수음 가용성을 요구한다. 입력 장치 선택, 마지막 전사 후 중지, 재연결·해제 조작이 있다. 단독 경로에서는 최근 수음 의도, 같은 세션과 이미 허용된 마이크 권한이 충족되면 새로고침 후 자동 재개할 수 있다. [단독 진입](../../../../main/resources/static/assets/display/index.html#L45), [컴패니언 조작](../../../../main/resources/static/assets/display/companion.html#L18), [수음 조건](../../../../main/resources/static/assets/display/app.js#L171), [권한·오디오 지원](../../../../main/resources/static/assets/display/display-voice.js#L19), [새로고침 재개](../../../../main/resources/static/assets/display/app.js#L22) |
| Nova Fold | `index.html`에는 현재 전사, 질문, 답변을 표시하는 집중창과 출력 대상 선택이 있다. 열기 동작은 준비된 세션의 생산자 권한을 확인하거나 가져온 뒤 `focus/open`을 호출한다. [집중창](../../../../main/resources/static/assets/display/index.html#L99), [출력 선택](../../../../main/resources/static/assets/display/index.html#L170), [열기 핸들러](../../../../main/resources/static/assets/display/display-focus-controls.js#L467), [서버 라우트](../../../../main/java/com/example/lms/assist/DisplayConversateController.java#L154) |
| 6자리 페어링 | 두 HTML에 폼이 있다. 기본 `index.html`은 단독 모드에서 페어링 진입 버튼을 숨긴다. `companion.html`의 수신 측이 발급한 6자리 코드는 2분간 유효하다. 휴대폰이 제출하면 4자리 확인 번호가 표시되고 수신 측이 승인한다. 서버는 만료 코드와 동일 브라우저 소유자의 연결을 거부한다. [입력 폼](../../../../main/resources/static/assets/display/companion.html#L16), [버튼 노출 조건](../../../../main/resources/static/assets/display/app.js#L288), [발급·제출·승인](../../../../main/resources/static/assets/display/app.js#L515), [서버 유효성 검사](../../../../main/java/com/example/lms/assist/DisplayConversateController.java#L529) |
| Meta 렌즈 URL | `index.html`에서 세션에 묶인 URL을 생성하거나 유효한 저장 주소를 재사용한다. 주소 복사와 Meta AI 딥링크는 별도 `meta/index.html` 수신 화면을 가리킨다. [등록 UI](../../../../main/resources/static/assets/display/index.html#L67), [수신 URL·딥링크](../../../../main/resources/static/assets/display/app.js#L126), [세션 확인·재사용](../../../../main/resources/static/assets/display/display-conversate.js#L349) |
| G2 QR 브리지 | `index.html`에서 공식 오리진과 준비된 현재 세션의 유효한 저장 주소를 확인한 뒤 요청 시 QR을 그린다. QR은 G2 Hub에서 해당 세션의 기존 답변을 읽는 경로를 연다. 화면 숨김, 세션 변경 또는 만료 시 QR을 지운다. 새 질문용 G2 전용 홈페이지 링크가 따로 있다. [G2 UI](../../../../main/resources/static/assets/display/index.html#L76), [QR 조건과 그리기](../../../../main/resources/static/assets/display/display-g2-qr.js#L23), [화면 숨김 처리](../../../../main/resources/static/assets/display/display-g2-qr.js#L64), [G2 Hub의 수신 경로](../../../../main/resources/static/assets/g2-hub/assets/index-DAHcZcLl.js#L17) |

## 검증 범위

- `PASS` · 로컬 18180의 두 정적 HTML 응답이 HTTP 200이며 현재 파일과 일치했다. G2 QR은 실제 인코더와 합성 DOM으로 요청 시 생성, 목적지, 오리진 거부, 세션 변경·만료·화면 숨김 시 삭제를 확인했다.
- `FAIL` · `node --test scripts/fold6_display_capture_tests.cjs`는 28/37 통과했다. 실패는 수음 갱신·중지, 장치 종료 진단, 공급자 오류 복구 및 전사 갱신 테스트에서 관측됐다. 같은 실행에서 페어링 `join` 요청 형식은 통과했다. `node --test scripts/meta_display_conversate_client_tests.cjs`는 30/30 통과했다. [Fold6 테스트](../../../../scripts/fold6_display_capture_tests.cjs#L98), [페어링 요청 형식](../../../../scripts/fold6_display_capture_tests.cjs#L187)
- `NOT_RUN` · 브라우저에서 실제 권한·전사·페어링·Nova 흐름을 실행하거나, Meta AI에 주소를 등록하거나, Even 앱으로 QR을 스캔해 안경 표시를 확인하는 검증은 실행하지 않았다.
