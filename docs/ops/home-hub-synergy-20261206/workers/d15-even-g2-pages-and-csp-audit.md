# Even Realities G2 웹 페이지·CSP 감사

## 결론

로컬·공개 서버의 네 페이지 모두 HTTP 200으로 현재 HTML과 일치했다. 두 서버 모두 CSP 응답 헤더가 0/4였고, HTML CSP는 연결 홈과 초안 페이지에 적용됐다.  
초안 페이지의 설치 문구와 링크는 예전 OpenClaw 안내를 따른다. 현행 Custom agent 절차에서 제품이 안내하는 `/api/chat/sync`의 앱 저장·연결 호환성은 `NOT_RUN`이다.  
로컬 Edge에서 네 화면과 초안 저장·재로딩을 확인했다. 실제 Even 앱 등록, 안경 표시, 인증된 생성 요청은 `NOT_RUN`이다.

## 현재 소스와 응답에서 확인

| 페이지 | 현재 역할 | HTML CSP |
| --- | --- | --- |
| `g2-connect` | Add Agent 연결 홈. 토큰 발급과 연결 테스트, 답변 길이 설정, 공개 QR, 가상 렌즈 링크가 있다. [연결 UI](../../../../main/resources/static/assets/g2-connect/index.html#L65), [토큰 UI](../../../../main/resources/static/assets/g2-connect/index.html#L105), [공개 QR](../../../../main/resources/static/assets/g2-connect/index.html#L144) | `default-src 'none'`, `connect-src 'self'`. [정책](../../../../main/resources/static/assets/g2-connect/index.html#L7) |
| `g2-hub` | 무로그인 질문 웹앱. SDK 상태와 질문·답변 화면을 제공하며 번들에 렌즈 SDK 호출 경로가 있다. [질문 화면](../../../../main/resources/static/assets/g2-hub/index.html#L23), [SDK 호출](../../../../main/resources/static/assets/g2-hub/assets/index-DAHcZcLl.js#L18) | 없음. 인라인 `<style>` 사용. [스타일](../../../../main/resources/static/assets/g2-hub/index.html#L9) |
| `g2-display` | `?mode=browser`에서 양안 576×288 가상 렌즈, 최근 답변과 대화 기록을 표시한다. [렌즈](../../../../main/resources/static/assets/g2-display/index.html#L51), [대화 기록](../../../../main/resources/static/assets/g2-display/index.html#L86), [모드 분기](../../../../main/resources/static/assets/g2-display/g2-boot.js#L30) | 없음. 인라인 `<style>` 사용. [스타일](../../../../main/resources/static/assets/g2-display/index.html#L10) |
| `g2-agent` | 이름·URL을 로컬에 저장하는 초안 도구다. 현재 오리진에 `/api/chat/sync`를 붙여 초안을 만들고, 실제 토큰 발급·테스트는 연결 홈에서 진행하도록 안내한다. [안내](../../../../main/resources/static/assets/g2-agent/index.html#L16), [저장](../../../../main/resources/static/assets/g2-agent/app.js#L26), [주소 생성](../../../../main/resources/static/assets/g2-agent/config.js#L47) | `connect-src 'none'`, `form-action 'none'`. [정책](../../../../main/resources/static/assets/g2-agent/index.html#L7) |

- **HTTP CSP** — `127.0.0.1:18180`과 `abandonwareai.kro.kr`의 HTML GET 8건 모두 `Content-Security-Policy`와 `Content-Security-Policy-Report-Only`가 없었다. 로컬 Edge에서 같은 오리진의 정적 GET은 연결 홈에서 200을 반환했고, 초안 페이지에서는 `connect-src` 위반으로 차단됐다.
- **오래된 설치 안내** — 초안 페이지 32행은 예전 OpenClaw 튜토리얼로 안내하고, 17·32행은 `/api/chat/sync`를 앱 입력값으로 안내한다. Even의 현행 안내는 2.5.0부터 일반 사용자도 `Custom agent`를 선택할 수 있고, 저장 시 같은 토큰으로 `GET /v1/models`를 확인하며 질문에는 `POST /v1/chat/completions`를 사용한다고 설명한다. 로컬·공개 AWX 연결 메타데이터는 HTTP 200과 `/api/chat/sync`를 반환했다. 이 차이는 문서와 현재 제품 안내에서 확인됐으며 최신 앱의 AWX URL 수락 여부는 `NOT_RUN`이다. [초안 문구](../../../../main/resources/static/assets/g2-agent/index.html#L32), [제품 메타데이터 소스](../../../../main/java/com/example/lms/device/DeviceSurfaceGatewayService.java#L134), [Even AI](https://support.evenrealities.com/hc/en-us/articles/14274515708559-Even-AI), [Custom Agent Setup Guide](https://support.evenrealities.com/hc/en-us/articles/18505639031055-Custom-Agent-Setup-Guide)
- **브라우저·테스트** — 로컬 Edge 화면 확인 4/4, 초안 생성·저장·새로고침 복원, Node 검사 20/20, 렌즈 대시보드 합성 픽스처 9개 항목 통과. 픽스처의 생성 응답은 합성 데이터다. 기본 Edge 탐색 실패 후 설치된 실행 파일을 지정해 재실행했다.
- **`NOT_RUN`** — 최신 Even 앱의 저장·활성화, 실토큰 발급·인증된 생성, QR 실기기 스캔, SDK/BLE 및 안경 표시, 공개 서버 브라우저 상호작용.
