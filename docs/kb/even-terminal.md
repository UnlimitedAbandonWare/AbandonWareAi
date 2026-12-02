---
title: Even Terminal — 설치/설정, 안경 사용법, 토큰 보안·교체
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [even-terminal, even terminal, 이븐 터미널, @evenrealities/even-terminal, G2 터미널, Terminal Mode, port 3456, tailscale, pairing token, 페어링 토큰]
sources:
  - url: https://www.npmjs.com/package/@evenrealities/even-terminal
    note: npm 패키지 페이지/README. 최초 게시 2026-04-25, 최신 0.10.5 게시 2026-09-24 (npm registry 메타 기준, 확인 2026-11-03)
  - url: https://www.evenrealities.com/terminal
    note: 공식 Terminal Mode 제품 페이지 (게시일 미표기, 접근 2026-11-03)
  - url: https://zenn.dev/ai_daigakusei/articles/even-g2-claude-code-permanent-terminal
    note: G2+Claude Code 상시 터미널 구축기 — --tailscale 고정 IP 경험담 (T3, 게시일 미확인, 접근 2026-11-03)
  - url: https://github.com/killmashinator/even-toggle
    note: 커뮤니티 EvenToggle 앱 README — Add host/토큰/포트 설명 (T3, 게시일 미확인, 접근 2026-11-03)
  - url: file:///C:/Users/nninn/AppData/Roaming/npm/node_modules/@evenrealities/even-terminal/README.md
    note: 이 PC에 전역 설치된 0.10.5 패키지의 README (본문 확인 2026-11-03) — npm README와 동일 버전
  - url: .agents/skills/demo1-g2-real-device-bringup/SKILL.md
    note: 이 체크아웃 실측 노트 (2026-11-03) — 설치 버전·바인딩 주소·Add Host 입력값
---

# Even Terminal

`@evenrealities/even-terminal` — 노트북/PC의 AI 코딩 에이전트(Claude Code, Codex) 세션을 Even Realities G2 안경 + R1 링으로 미러/제어하는 로컬 브리지. 로컬 HTTP 서버(:3456)가 에이전트를 자식 프로세스로 spawn하고, 출력을 G2의 576×288 캔버스에 렌더, 링 제스처를 키보드 이벤트로 역변환한다. 에이전트는 PC에서 실행되고 even-terminal은 렌더러+입력 브리지다 [npm README].

## 요구사항

- Node.js 18+ (`node --version`), Windows/macOS/Linux 지원
- Even Realities G2 + R1 ring — Even 앱(iOS/Android)으로 페어링
- Tailscale 계정(권장): PC와 폰 양쪽 로그인 → 고정 사설 IP. 공인 터널(pinggy/bore/ngrok)은 임시용

## 설치/업데이트

```powershell
npm install -g @evenrealities/even-terminal
even-terminal --version                      # 설치 확인 (이 PC 실측 0.10.5)
npm install -g @evenrealities/even-terminal@latest   # 업데이트
```

Windows 전역 설치 shim: `%APPDATA%\npm\even-terminal.ps1`.

## 첫 실행 설정

`even-terminal` 첫 실행 → 4단계 마법사(기본 에이트, 프로젝트 디렉터리, 폰 연결 방식, 영구 페어링 토큰 생성) → `~/.even-terminal/config.json`에 저장 → 포그라운드 서버 기동. 이후 실행은 저장 설정 재사용. 기본 포트 **3456**.

```powershell
even-terminal --cwd <프로젝트> --provider codex --tailscale
even-terminal config            # 대화형 설정 메뉴
even-terminal config --reset    # 마법사 재실행 (기존 토큰 유지)
# 스크립트식 단일 값 변경:
even-terminal config provider codex
even-terminal config network tailscale        # lan | tailscale | interface:<이름> | expose:<provider>
even-terminal config port 4567
```

적용 우선순위: `CLI flag > 환경변수 > config 파일 > 기본값`. flag/env는 현재 프로세스에만 적용(파일 미기록). 마법사는 백그라운드 서비스를 설치하지 않음 — `even-terminal`로 포그라운드 기동, `Ctrl+C`로 종료.

## 네트워크 모드 (하나만 선택)

| 모드 | 명령 | 동작 |
|---|---|---|
| LAN(기본) | `--lan` | 모든 인터페이스 listen, 감지된 LAN IPv4를 폰에 광고(같은 Wi-Fi 필요) |
| Tailscale | `--tailscale` | 외부 바인딩을 Tailscale IPv4(100.x)로 제한 — 고정 주소, WireGuard E2E. loopback은 유지 |
| 지정 인터페이스 | `-i <if명>` | 해당 NIC의 IPv4에만 외부 바인딩 |
| 공인 터널 | `--expose pinggy|bore|ngrok` | 임시 공개 URL. pinggy 무료는 ~60분 제한, bore/ngrok은 별도 설치 — 장기 운용 비추 |

Tailscale 모드는 PC·폰이 같은 tailnet이어야 도달. `tailscale status`로 폰 등재 확인. 이 PC 실측(2026-11-03): tailscale 모드 기동 시 `127.0.0.1:3456` + `100.121.237.121:3456`(tailnet IP)에만 listen — 공인 NIC에는 바인딩되지 않는다.

## 안경(G2)에서 사용법

1. 서버 기동(`even-terminal`) → 콘솔에 접속 URL + 토큰 + QR 출력
2. 폰 Even 앱 → **Settings → Terminal Mode 활성화 → Add host → QR 스캔** (또는 URL+토큰 수동 입력). tailscale 모드면 호스트 주소 = `<tailscale IP>:3456` (이 PC: `100.121.237.121:3456`)
3. G2 + R1 ring이 Even 앱 경유 BLE로 연결 → 세션이 렌즈에 스트림
4. 제스처: **tap** = 단순 승인, **tap-and-hold** = 음성 지시 녹음 → 에이전트로 전달
5. 종료: 앱에서 호스트 연결 해제 또는 서버 `Ctrl+C`

> 안경 렌더/제스처는 문서+공식 페이지 기준이며 이 세션에서 실기 검증은 하지 않음 — NOT_RUN(실기).

## 토큰 보안·교체

- 페어링 토큰은 폰↔서버 인증 비밀번호. `~/.even-terminal/config.json`에 저장(macOS/Linux는 `0600`). **토큰 값을 출력·기록·QR payload 외 노출 금지 — 경로만 인용**
- 조회: 서버 기동 시 콘솔 배너/QR, 또는 config 파일(값 출력 금지)
- **교체(로테이션)**: `even-terminal config token '<새토큰>'` → 다음 서버 기동이 새 QR을 출력 → 폰 Add host에서 새 QR로 **재페어링**. 구 토큰은 폰에 남아 인증 실패하므로 재스캔 필수
- 임시 재정의: `even-terminal -t <토큰>` — config 파일을 바꾸지 않고 해당 실행에만 적용
- `--config <경로>`로 프로필 분리 가능(예: work용 `~/.even-terminal/work.json`)
- CORS는 기본 차단 — 다른 브라우저 origin에서 호출할 때만 `--allow-cors`

## Providers

| Provider | 용도 | 상태 |
|---|---|---|
| `claude` | Claude Agent SDK 세션(기본값, Claude Sync 내장) | Stable |
| `claude-sync` | CLI↔앱 공유 세션 | Experimental |
| `codex` | Codex app-server 프로토콜 실시간 세션 — 동기화 품질이 더 좋음 | Stable |

- `even-terminal codex` / `even-terminal claude`: 이미 기동 중인 서버를 자동 발견해 시스템 CLI를 같은 세션에 연결(`--resume` 지원)
- Codex app-server는 로컬에서 lazy-spawn — 기본 포트 **8765**, 변경은 `CODEX_APP_SERVER_PORT`. 이 PC 실측: `codex app-server --listen ws://127.0.0.1:8765`
- Codex 멀티클라이언트 공유 세션: 양쪽 입력/스트림이 실시간 동기화

## 이 호스트 실측 (2026-11-03, repo 증거)

- 설치: 0.10.5 전역(npm i -g). `even-terminal --help` 실행 확인
- 설정: `~/.even-terminal/config.json` — provider=codex, network.mode=tailscale, port=3456 (마법사 생략 수동 생성으로 우회 가능)
- 폰 Add Host 입력: `100.121.237.121:3456` + 페어링 토큰(경로만 기록)
- LAN 모드는 이 호스트에 사설 IPv4가 없어 비적합; 공인 `182.228.190.57` 직접 노출 비권장
- 인바운드 방화벽 규칙(사용자 실행 단계 — 에이전트 적용 금지): `New-NetFirewallRule -DisplayName "Even Terminal 3456 (Tailscale)" -Direction Inbound -Protocol TCP -LocalPort 3456 -Profile Private -RemoteAddress 100.64.0.0/10`

## 문제 해결 (README 발췌)

| 증상 | 원인 | 처치 |
|---|---|---|
| 폰 "Server unreachable" | PC↔폰 transport 불일치 | 둘 다 tailscale(`--tailscale`)이거나 같은 Wi-Fi로 통일 |
| `EADDRINUSE :3456` | 이전 서버 생존 | `netstat -ano | findstr :3456` → 해당 PID 종료, 또는 `--port` 변경 |
| 토큰 변경 후 폰 인증 실패 | 앱에 구 토큰 | 새 QR 재스캔 또는 `even-terminal config token <구값>`으로 복원 |
| `--expose pinggy` hang/끊김 | pinggy edge 타임아웃/60분 제한 | bore·ngrok 또는 Tailscale로 전환 |
| 출력 중간 절단 | 576×288 레이아웃이 못 그리는 출력 | `--verbose --log-file ./debug.log`로 재현 → software@evenrealities.com |

## 검증 상태

- 본문 확인: 로컬 설치 README 0.10.5 + `even-terminal --help` 출력(이 PC)
- NOT_RUN: 실기 페어링/렌즈 렌더/제스처, `--expose` 각 provider 동작, config --reset 플로우

웹: W3_TECH · 검색 2회 · 본문확인 1(npm README 로컬본) + 공식페이지 요약 · 출처 6(T1 2) · 모순 없음
