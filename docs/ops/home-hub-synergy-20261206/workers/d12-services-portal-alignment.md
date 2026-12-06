# D12 서비스 포털 정렬 비교

## 결론 (3줄)

- `/chat`는 루트 리다이렉트·컨트롤러 매핑·장치 카탈로그가 모두 뒷받침하는 단일 primary hub로 확인됐다.
- `/assets/services`는 `/chat` 복귀 링크와 핵심 4개 서비스 카드를 갖췄지만 canonical 허브 링크 기준으로는 부분 정렬이다.
- Fold6 companion, Conversate, G2 draft가 빠져 있고 lens/preview/G2 hub는 query·fragment가 축약됐다.

## 확인된 사실

### 1. `/chat` primary hub — PASS

- `/`와 `/index.html`은 `redirect:/chat`로 연결된다. [PageController.java](../../../../main/java/com/example/lms/web/PageController.java#L327-L330)
- `/chat`, `/chat-ui`, `/chat-ui.html`은 같은 `chat-ui` 템플릿을 반환한다. [PageController.java](../../../../main/java/com/example/lms/web/PageController.java#L362-L378)
- 서버 장치 카탈로그는 `primarySurface=web-chat`, `primaryEndpoint=/chat`를 선언한다. [DeviceSurfaceGatewayService.java](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L51-L52)
- `/chat` 템플릿은 `deviceHubDialog`와 `deviceHubLinks`를 포함하고, canonical 링크 11개를 노출한다. [chat-ui.html](../../../../main/resources/templates/chat-ui.html#L83-L134)
- `node --test src/test/js/chat-device-hub.test.cjs` → exit 0, 3 pass / 0 fail. 이 테스트는 `/chat` 허브 링크와 `DeviceSurfaceGatewayService.hubLinks()`의 1:1 일치와 정적 asset 존재를 검사한다. [chat-device-hub.test.cjs](../../../../src/test/js/chat-device-hub.test.cjs#L13-L44)

### 2. `/assets/services` 포털 정렬 — PARTIAL

- 서비스 포털은 `/chat`를 primary entry로 제공한다. [services/index.html](../../../../main/resources/static/assets/services/index.html#L51-L61)
- exact local 일치는 3건이다: MRBD 메인(`/assets/display/index.html`), G2 가상 렌즈(`/assets/g2-display/index.html?mode=browser`), Dabark(`/assets/dabark/index.html`). [services/index.html](../../../../main/resources/static/assets/services/index.html#L73-L103)
- variant 4건:
  - lens settings: canonical `#lens-display` fragment가 services 링크에는 없다. [chat-ui.html](../../../../main/resources/templates/chat-ui.html#L105) / [services/index.html](../../../../main/resources/static/assets/services/index.html#L73)
  - receiver preview: canonical `?preview=1` query가 services 링크에는 없다. [chat-ui.html](../../../../main/resources/templates/chat-ui.html#L107) / [services/index.html](../../../../main/resources/static/assets/services/index.html#L74)
  - G2 connect: services는 로컬 경로가 아니라 `https://abandonwareai.kro.kr/...` 절대 URL을 사용한다. [chat-ui.html](../../../../main/resources/templates/chat-ui.html#L117) / [services/index.html](../../../../main/resources/static/assets/services/index.html#L89)
  - G2 hub: services는 `hangul=bitmap` query는 유지하지만 canonical `#source=g2` fragment가 없다. [chat-ui.html](../../../../main/resources/templates/chat-ui.html#L123) / [services/index.html](../../../../main/resources/static/assets/services/index.html#L87)
- missing 3건: Fold6 companion, `/conversate`, G2 draft는 `/chat`와 canonical catalog에 있지만 services 카드에는 없다. [chat-ui.html](../../../../main/resources/templates/chat-ui.html#L106-L124) / [services/index.html](../../../../main/resources/static/assets/services/index.html#L64-L105)
- `/conversate` 대상 자체는 `ConversateController`가 HTML로 제공한다. [ConversateController.java](../../../../main/java/com/example/lms/assist/ConversateController.java#L41-L42)

### 3. 포털 상태 점검 범위 — WARN

- `status.js`는 각 서비스 카드에서 `data-service-entry` 하나만 수집해 `fetch(entry.href)`로 확인한다. 따라서 secondary link들은 포털 내 접속 확인 대상이 아니다. [status.js](../../../../main/resources/static/assets/services/status.js#L8-L10) / [status.js](../../../../main/resources/static/assets/services/status.js#L45-L50)

## NOT_RUN

- 18180 라이브 HTTP 검증: `curl.exe --noproxy '*' -sS -o NUL -w "%{http_code}" --max-time 5 http://127.0.0.1:18180/chat` → exit 1, 출력 `000`, `curl: (7) Failed to connect`. 브리프의 포트 재시작 금지 조건 때문에 재기동하지 않았다.
- Gradle 빌드·Java 테스트·실브라우저 검증·물리 안경/휴대폰 연결 검증은 실행하지 않았다.

## 머신 요약

정규 링크 매트릭스와 분류값은 `var/home-hub-synergy-20261206/workers/d12-services-portal-alignment/summary.json`에 기록했다.
