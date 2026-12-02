---
name: demo1-g2-real-device-bringup
description: "Use when getting real output on Even Realities G2 glasses (dev-mode QR sideload, LAN/tailnet/public reachability, Even Terminal Add Host) or the auth/login QR card on lens · G2 실기 브링업"
status: draft (New Bot/Devin 2026-11-03), dot ratifies
---

# Even Realities G2 실기 브링업 — real pixels + auth QR

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 작성 레인 `devin-g2g-realskill-261103g2g`. 목적: 폰 WebView → BLE 렌더 경로로 **실제 G2 렌즈에 픽셀**을 띄우고, 로그인/인증 화면을 **렌즈 QR 카드**로 보여주는 절차의 SSOT. 합성 카운트·node 테스트·시뮬레이터는 보조 증거일 뿐이다 — 완료 조건은 사용자가 렌즈에서 육안 확인하는 것뿐이다.

## 언제 쓰는가

- "G2에 실제로 띄워 / 안경에 출력 / 실기 확인" 요청.
- g2-hello 또는 recutv2 seam(`assets/g2-display/` 정식 경로 — 구 `assets/display/g2/` 폐기)을 실기로 올릴 때.
- 폰↔PC 도달성(Windows 인바운드 방화벽, tailnet, public HTTPS)을 열거나 진단할 때.
- 로그인/인증 화면을 G2 렌즈 QR로 보여달라는 요청(`g2-auth-qr.js` 경로).
- Meta Display 실기 절차(`demo1-meta-display-*`, `assets/display/meta/**`, 600×600)와는 완전 별개 — 파일·포트·geometry·스킬·BAT를 공유하지 않는다.

## 하드 SSOT (재확인 의무 — mutable-spec)

- Geometry: **576×288 px PER EYE, mono green 4bpp/16 levels**, SDK container composition. 640×400·컬러·Meta receiver 계약은 superseded/금지. 근거: `data/agent-handoff/devin-g2b-fix576-261103g2b/DESIGN.md`, `devin-g2c-sdkfacts-261103g2c/DESIGN.md`, `docs/superpowers/specs/2026-09-13-g2-conversate-output-design.md`.
- G2 포트 권장값 18790 (`devin-g2c-port-261103g2c`), run dir `var/g2-display` — 단, r2 런처는 `127.0.0.1` 바인딩이라 **폰에서 절대 도달 불가**(preview 전용). 폰 대상 URL은 아래 §도달성 중 하나여야 한다.
- 앱 로딩 계약(quickstart 재확인 2026-11-03, `devin-g2e-realout-261103g2e/DESIGN.md` §1): Even Hub 앱은 번들을 폰 WebView에 로드하고 렌즈 렌더는 BLE 경유. dev 사이드로드 = dev URL 서빙 → `npx evenhub qr --url <url>` → Even 앱 **Developer Mode → Scan QR**. 배포형 = `evenhub pack app.json dist -o <name>.ehpk` (≤10MB, 번들에 secret 금지).
- Developer Mode 해금 순서: `hub.evenrealities.com/login`에 Even 앱과 동일 계정 로그인 → 앱 force-quit 후 재기동 → Even Hub 탭에 dev 섹션 출현. "QR은 스캔되는데 로드가 안 됨" = 방화벽/AP isolation이 표준 원인.

## 절차 A — 오늘의 최단 실기 증명 (zero repo changes)

사전에 이미 끝난 PC 작업(반복 금지): `candidate-artifacts/g2-hello-261103/` 빌드 + vite dev `0.0.0.0:5173` 기동 + `qr.png`/`qr.txt` 생성.

1. **[USER-PC/방화벽]** 인바운드 TCP 5173 허용 — 에이전트는 적용하지 않고 USER_STEP으로 제안만 한다(§방화벽 초안). 검증 = 폰 브라우저에서 `http://<PC-IP>:5173`이 Vite 페이지를 여는 것.
2. **[USER-PHONE]** Even Realities 앱 설치 + 계정 등록.
3. **[USER-PHONE]** hub 로그인 → 앱 재시작 → Developer Mode 진입.
4. **[USER-GLASSES]** 양쪽 다리를 충전 케이스에 넣어 shipping mode 해제 → 앱 내 BLE 페어링 → 펌웨어 업데이트 수락.
5. **[USER-PHONE]** dev 섹션 → Scan QR → `candidate-artifacts/g2-hello-261103/qr.png`. URL이 바뀌면 `npx evenhub qr --url <새URL>`로 재생성.
6. **성공 기준**: 양쪽 렌즈에 "Hello from demo-1 G2!" (SDK는 눈당 별도 API 없이 한 페이지를 합성). tap=카운터, double-tap=종료 확인.
7. 실패 분류: QR 자체 인식 실패 → step 3. 스캔 후 무한 로드 → 도달성(step 1 / AP isolation) 또는 cleartext-HTTP 거부(확인 필요 → HTTPS 경로로 전환, §도달성).

## 절차 B — chat seam을 렌즈로 (dot apply 선행)

1. recutv2(`devin-g2e-recutv2-261103g2e/proposal.patch`, 37 NEW files → `assets/g2-display/` 계열) + bootstrap↔seam fusion을 dot이 apply/결정해야 `18180`이 g2 표면을 서빙한다 — 현재 `assets/g2-display/` 부재로 public URL 404.
2. `/api/chat/sync` 호출이 들어가는 번들은 `app.json`에 `network` permission + whitelist 필요(스키마 세부 = 확인 필요, sdkfacts F23). bridge-only는 permissions [].
3. 서빙 URL은 §도달성 표에서 하나만 고른다. public 경로가 방화벽·폰 위치 무관이라 최소 변경.
4. 인증 QR 카드는 §Auth QR을 따른다.

## 폰 도달성 3경로 — 상황에 맞게 하나만 고른다

| 경로 | URL 형태 | 전제 | 상태(2026-11-03 실측) |
|---|---|---|---|
| LAN 직결 | `http://182.228.190.57:5173` (vite가 이미 `0.0.0.0`) | 폰=같은 AP, AP isolation off, **인바운드 규칙 USER_STEP**, cleartext HTTP를 Even WebView가 허용(확인 필요) | 서버 LIVE·self-HTTP 200 확인; 인바운드 규칙 0건 → 폰 도달 차단 중 |
| Tailnet HTTPS (tsserve) | `https://desktop-m5nov6k.tail267b52.ts.net:8443` | ① tailnet admin console에서 serve enable (USER_STEP, `login.tailscale.com/f/serve`), ② 폰이 tailnet 소속(아직 미가입 — USER_STEP), ③ `tailscale serve --bg --https=8443 http://127.0.0.1:5173` | serve 미활성 상태에서 명령 거부 확인(serve 자체가 tailnet admin-gated — console 해금 없이는 CLI도 거부); 17:40 실측 `tailscale status`에 폰 미등재 → 가입 필수; QR 스테이징됨(`devin-g2g-tsserve-261103g2g/qr.png`); Caddy가 :443 점유라 :8443 사용; funnel은 건드리지 않음 |
| Public Caddy | `https://abandonwareai.kro.kr/assets/g2-display/index.html` | dot apply로 g2 dir 존재 | 방화벽 추가 0건·폰 위치 무관·유효 ACME TLS — **apply 후 최단**; Caddyfile 편집 불필요(기존 :443→18180 프록시 재사용) |

- 루프백/`127.0.0.1`/localhost 계열은 폰에서 절대 불가 — QR payload로 금지.
- tailscale 경로 대역은 CGNAT `100.64.0.0/10`; PC tailscale IP `100.121.237.121`, tailnet `tail267b52.ts.net`.
- 대안: `tailscale serve` 대신 폰→`http://100.121.237.121:5173` 직결도 가능하나 동일하게 인바운드 규칙 필요.

## Even Terminal (선택 — PC 제어 경로, 렌즈 출력 경로 아님)

- 설치됨: `@evenrealities/even-terminal` 0.10.5 global (`npm i -g`), shim `%APPDATA%\npm\even-terminal.ps1`. 첫 실행은 setup wizard → 최소 `~/.even-terminal/config.json`(provider=codex, network.mode=tailscale, port=3456) 수동 생성으로 우회 가능.
- tailscale 모드 기동 시 listen `127.0.0.1:3456` + `100.121.237.121:3456` — 공인 NIC에는 바인딩되지 않는다.
- **폰 Add Host 입력값 한 줄**: `100.121.237.121:3456` + pairing token(서버 콘솔 배너/QR 또는 `~/.even-terminal/config.json` — **토큰 값은 출력·기록 금지**, 경로만 남긴다).
- `even-terminal codex`는 서버 하위에 `codex app-server --listen ws://127.0.0.1:8765`를 lazy-spawn — 폰 인바운드와 무관.
- LAN 모드(`config network lan`)는 이 호스트에 사설 IPv4가 없어 비적합; 공인 `182.228.190.57` 노출은 비권장.

## 방화벽 USER_STEP 초안 (에이전트 적용 금지 — 관리자 PowerShell에서 사용자가 실행)

```powershell
New-NetFirewallRule -DisplayName "G2 vite dev 5173" -Direction Inbound -Protocol TCP -LocalPort 5173 -Action Allow -Profile Private
New-NetFirewallRule -DisplayName "Even Terminal 3456 (Tailscale)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 3456 -Profile Private -RemoteAddress 100.64.0.0/10
```

- 동일 서브넷 축소형: 첫 규칙에 `-RemoteAddress 182.228.190.0/24` 추가. 공인 전면 노출은 금지.
- 기존 판정(변하지 않는 사실): LocalPort 5173/18790·node.exe 인바운드 규칙 0건, 인바운드 기본=차단.

## Hangul 정책

- 기본 `hangulPolicy = romanize`(interim, worst-case safe): SDK text path의 Hangul은 drop-or-tofu 쪽에 무게(미실기 확인). `keep` 전환 게이트 = 실기 glyph probe PASS(`devin-g2e-hangulfont-261103g2e/DESIGN.md` §2).
- 비트맵 폴백: `g2-hangul-bitmap.js`(스테이징) — WebView canvas 래스터 → gray8 → `imageToGray4` → ≤288×144 image container 최대 4개(순차 ≥100ms) + 텍스트 이벤트 container 1개. 힌트는 상단 2타일(~500ms 추정), transcript는 romanize 유지.
- QR 카드 내장 폰트는 대문자+숫자+기호뿐 — 카드 텍스트에 Hangul 금지.

## Auth/로그인 QR 카드

- 렌더러: `g2-auth-qr.js`(스테이징, 순수 JS 의존성 0) — byte-mode QR(ECC L/M/Q/H, v1-10) + 576×288 4bpp 카드, module ≥3px·quiet 4·극성 `card`(밝은 카드+소등 모듈), 텍스트 1-2줄. 비트 레벨 역디코드 9/9 PASS.
- **실 URL 생산 엔드포인트는 아직 없음**(snapshot에 login URL 부재 — read-only 조립 프록시는 dot apply 스코프). OAuth 흐름 앵커: `ChatGptOAuthRecoveryController.java` `GET /api/chatgpt-oauth/recovery`·`POST /start`·`GET /operations/{id}`, 실행 `chatgpt_oauth_flow.py login --port 1455`.
- QR payload에는 로그인 **URL만** — 토큰·세션키·secret을 payload/로그/보고서에 절대 넣지 않는다. 호스트는 public `https://abandonwareai.kro.kr/...`(권장·추가 방화벽 0) 또는 LAN `http://182.228.190.57:18180/...`(18180 규칙 추가 필요); 127.0.0.1 금지.

## 렌즈에서 검증

- 완료 = 사용자 렌즈 육안 확인 한 줄("Hello"/QR 카드가 **실기기**에 보였다). 목격자=사용자.
- 폰 브라우저로 dev URL이 열림 + WebView 로드 성공 로그는 중간 증거이지 완료가 아니다. 시뮬레이터(9898)·합성 PNG·node 테스트는 NOT_RUN 취급으로 보고에 남긴다 — 실기 확인 없이 DONE 주장 금지.
- 실기 확인 전에도 기록할 것: QR payload URL, 사용한 도달 경로, 방화벽/tailnet 단계 중 사용자가 완료한 항목, 실패 분류(§절차 A.7).

## 롤백

- QR 사이드로드는 폰·안경에 잔존 상태를 남기지 않는다 — 앱에서 dev 항목 제거/앱 종료면 충분.
- `tailscale serve --https=8443 off`로 serve 해제(funnel은 원래 무접촉). 방화벽 규칙은 사용자가 `Remove-NetFirewallRule -DisplayName <이름>`으로 제거.
- vite dev server는 이 루트 소유 PID만 확인 후 종료(5173 LISTEN의 OwningProcess 재확인). **18180·Caddy는 절대 재시작/수정하지 않는다.**

## 경계 (위반 시 해당 단계 fail-closed)

- **18180 재시작 금지**, Meta 파일(`assets/display/meta/**`, `application-meta-display.yml`, `demo1-meta-display-*` 스킬·BAT·수명) 무수정 — 역방향도 동일.
- G2 네임스페이스만 사용: `assets/g2-display/`(구 `assets/display/g2/` 폐기 — recutv2 정식 경로), `g2.display.*`, `application-g2-display.yml`, profile `g2-display`, `awx.g2.*`, 채널 `g2*`, `com.example.lms.display.g2`.
- 방화벽·tailnet serve enable·폰 tailnet 가입·Even 앱 설치/페어링은 전부 **USER_STEP** — 에이전트는 초안·검증 명령까지만.
- secret/token 값 출력 금지(경로·존재·해시만). live model calls 기본 0 — 모델 호출이 필요하면 브리프에 명시된 경우만.
- 반증 사례: 640×400 가정, Meta 스킬·증거를 G2 실기 근거로 사용, `git apply` 직접 실행(apply는 dot), 시뮬레이터 PNG로 실기 완료 주장, 공인 IP 리스너를 대안 없이 제안.
