# 공개 HTTPS: Caddy 자동 인증서

- Primary skill: `.agents/skills/demo1-caddy-auto-tls/SKILL.md`; 운영 계약: `docs/operations/caddy-auto-tls.md`.
- `domain_optional_https.ps1`의 기본 설치는 ACME 자동 형식. 수동 PEM은 명시적인 `-ManualCert` 예외이며 자동→수동 임시 복구도 옵트인 설치만 한다.
- 상태/감시는 개인키 없이 서빙 인증서를 검사한다. 만료일·발급처·남은 일수·갱신 모드를 표시하고 관측 불가는 `unknown`으로 둔다. 실제 지문 변경을 관측하기 전에는 마지막 갱신 시각을 만들어내지 않는다.
- 21일 미만 WARN, 7일 미만 FAIL, 30일 운영 창 이후 같은 지문은 갱신 의심 신호. 인증서 수명/ARI에 따른 실제 시점은 Caddy 로그로 확인한다.
- 진단은 읽기 전용. 실행 중 Caddy·현재 Caddyfile·인증서/키를 작업 근거 없이 바꾸지 않는다. 강제 발급, 인증서 저장소 삭제, 개인키 출력 금지.
- 80번 포트/공유기/방화벽은 별도 범위. cloudflared 도구/문서는 MCP나 선택적 과거 터널 기능이며 공개 `/chat`의 현재 TLS 진입점은 Caddy다.
