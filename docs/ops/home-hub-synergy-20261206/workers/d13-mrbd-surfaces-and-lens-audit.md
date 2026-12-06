# D13 · Meta Ray-Ban Display 표면 및 광학 기준선 감사

Fold6 제어, Meta 수신 HUD, AWX Lens는 `18180`에서 HTTP 200을 반환했고 각 HTML 본문이 현재 작업 트리와 바이트 단위로 일치했다. 비인증 Conversate는 403, Nova 게스트 체험은 404였다.
독립 광학 기준선 `C:/AbandonWare/display-test-01`의 배포 자산 3개와 운영 문서 2개는 감사 전후 SHA-256이 일치했다.
공개 URL 접속, 600×600 브라우저 실렌더, 로그인 후 동작과 실안경 광학 판독은 `NOT_RUN`이다.

## 확인된 접속 경로

2026-12-06 19:04 KST경 루프백에서 비인증 GET으로 확인했다. 기준 HEAD는 `5480d61e96ed379128110bacc288002d1b5d8017`이며 파일 근거는 현재 작업 트리에서 읽었다.

| 표면 | 정확한 접속 URL | 관측 및 현재 파일 근거 |
| --- | --- | --- |
| Fold6 제어·수음 | [Fold6 제어 홈](http://127.0.0.1:18180/assets/display/index.html) | `200` · 수음 홈과 600×600 렌즈 미리보기 프레임. [제어 홈](../../../../main/resources/static/assets/display/index.html#L5), [미리보기 프레임](../../../../main/resources/static/assets/display/index.html#L32) |
| Meta 수신 HUD | [Meta 수신 HUD](http://127.0.0.1:18180/assets/display/meta/index.html) · [허브 미리보기](http://127.0.0.1:18180/assets/display/meta/index.html?preview=1) | 둘 다 `200` · 고정 600×600 뷰포트, 루나 텔레프롬프터와 수신기 로딩. [HUD](../../../../main/resources/static/assets/display/meta/index.html#L5), [텔레프롬프터](../../../../main/resources/static/assets/display/meta/index.html#L96), [허브 URL](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L77) |
| AWX Lens | [AWX Lens](http://127.0.0.1:18180/assets/display/lens.html) | `200` · 기기 뷰포트에 맞춘 자막·힌트 화면. 너비 상한 600px, 최대 높이 100dvh. [레이아웃](../../../../main/resources/static/assets/display/lens.html#L5), [렌즈 렌더러](../../../../main/resources/static/assets/display/lens.js#L10) |
| Conversate | [정적 경로](http://127.0.0.1:18180/conversate/index.html) · [허브 진입 경로](http://127.0.0.1:18180/conversate) | 둘 다 `403` · `/conversate` 컨트롤러의 소유자 확인과 정적 HTML 반환을 확인했다. [컨트롤러](../../../../main/java/com/example/lms/assist/ConversateController.java#L41), [허브 URL](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L80) |
| Nova 게스트 | [Nova 게스트](http://127.0.0.1:18180/demo/nova) · [후행 슬래시 경로](http://127.0.0.1:18180/demo/nova/) | 둘 다 `404` · 두 경로가 소스에 있으며 활성화 기본값은 `false`다. 비활성 필터는 404를 반환한다. [경로](../../../../main/java/com/example/lms/assist/GuestDemoController.java#L23), [기본값](../../../../main/resources/application-meta-display.yml#L161), [필터](../../../../main/java/com/example/lms/assist/GuestDemoFilter.java#L29) |
| 독립 광학 기준선 | [Display Test 01](https://display-test-01-awx-20260917.nninni69.chatgpt.site/) | 로컬 배포 지침에 기록된 등록 URL. 공개 접속은 `NOT_RUN`. [배포 지침](<C:/AbandonWare/display-test-01/delivery/TEST-INSTRUCTIONS.md:3>) |

## 광학 기준선 보존

- `dist/index.html`은 600×600 검은 바탕, 흰색 테두리와 `HELLO` / `DISPLAY TEST` 두 줄로 구성된다. 프로젝트 계약은 브라우저 자바스크립트·원격 글꼴·API·인증·마이크·저장소·서비스 워커 없이 이 정적 표면을 보존한다. [기준 화면](<C:/AbandonWare/display-test-01/dist/index.html:14>), [독립성 계약](<C:/AbandonWare/display-test-01/README.md:3>)
- 실안경 수락은 등록한 웹앱을 최대 30초 열어 두 문구를 모두 읽었는지 기록한다. 공개 HTTPS, 600×600 브라우저 실렌더, Fold6 마이크·페어링, 인증된 Conversate, 활성화된 Nova 및 MRBD 실안경 판독은 `NOT_RUN`이다. [광학 수락 조건](<C:/AbandonWare/display-test-01/README.md:18>), [MRBD 렌더 기준](../../../../docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md#L13)
