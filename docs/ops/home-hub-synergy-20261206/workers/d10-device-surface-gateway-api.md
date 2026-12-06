# D10 기기 표면 게이트웨이 API 검증

`GET /api/public/devices/surfaces`는 기존 v1 카탈로그 필드 6개와 기기별 공개 필드 15개를 유지하고, 최상위에 `hubLinks`만 추가한다.
루프백에서 HTTP 200, 표면 5종, 허브 링크 11개를 확인했다.

## 확인된 사실

- **소스 PASS** · 변경 전 `159c7bf1`과 현재 작업 트리의 대상 파일 3개를 비교했다. 컨트롤러는 카탈로그를 `publicCatalog()`에 위임한다. 개별 표면은 동일한 `toPublicMap()`을 사용하며, 미등록 ID 경로는 HTTP 404로 정의되어 있다. [컨트롤러](../../../../main/java/com/example/lms/device/DeviceSurfaceController.java#L29) · [서비스](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L122) · [공개 프로필](../../../../main/java/com/example/lms/device/DeviceSurfaceProfile.java#L40)
- **소스 PASS** · 기존 스키마 `awx.device-surfaces.v1`, `primarySurface: web-chat`, `primaryEndpoint: /chat`, `sharedCorePipeline`, `surfaceCount`, `surfaces`가 유지된다. `hubLinks`는 상대 URL을 쓰는 11개 항목이며, `implementationState`와 `hardwareRequiredForDeviceDisplay`를 각 링크의 정적 메타데이터로 제공한다. [카탈로그](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L45) · [링크 목록과 필드](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L64)
- **실행 PASS** · 로컬 `127.0.0.1:18180`에서 기존 키 6개와 `hubLinks`, 표면 수와 프로필 배열 길이 일치를 확인했다. `node --test src/test/js/chat-device-hub.test.cjs`는 3/3 통과했다. 링크 ID·URL과 템플릿이 일치하고 정적 경로의 파일이 존재한다.

## NOT_RUN

개별 표면 HTTP 응답, Java 테스트, 공개 배포·실브라우저, 외부 소비자의 엄격한 스키마 검증, 안경·휴대폰 연결은 이번 검증에서 실행하지 않았다.
