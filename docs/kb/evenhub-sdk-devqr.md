---
title: Even Hub SDK / evenhub-cli — dev QR(evenhub qr), Prototype mode 위치, 사이드로드 흐름
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [evenhub, evenhub-cli, even_hub_sdk, @evenrealities/evenhub-cli, evenhub qr, dev QR, QR sideload, 사이드로드, Prototype mode, 프로토타입 모드, Developer Mode, 개발자 모드, Dev Preview, Even Hub, G2 개발, ehpk]
sources:
  - url: https://hub.evenrealities.com/docs/cli/project
    note: 공식 문서 CLI>Project — evenhub init/qr 전체 옵션표·URL 조립·qr.yaml 캐시·exit 코드 (Last updated 2026-10-20, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/test/local-testing
    note: 공식 문서 Test>Local Testing — QR 사이드로드 일일 루프·HMR·실패 모드 표 (Last updated 2026-06-04, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/hardware
    note: 공식 문서 Quickstart>Hardware — Developer Mode 해금 절차·Even Hub 탭 dev 섹션·방화벽/AP isolation 진단 (Last updated 2026-06-04, 본문 확인 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/install-tools
    note: 공식 문서 Install Even Hub tooling — CLI/SDK/simulator 설치 역할 분리, 버전 명기 (검색 요약 기준, 접근 2026-11-03, T1)
  - url: https://hub.evenrealities.com/docs/learn/videos
    note: 공식 문서 Video Series — EP05 "finding Prototype Mode in your Even Hub profile", EP06 "scan it from Prototype Mode" (검색 요약 기준, 접근 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm 레지스트리 — v0.2.0, 최초 게시 2026-01-28, 최신 갱신 2026-10-20 (본문 확인 2026-11-03, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm 레지스트리 — v0.0.16, 최초 게시 2026-01-27, 최신 갱신 2026-09-24, Even App 2.2.10+ 요구 (본문 확인 2026-11-03, T1)
  - url: https://play.google.com/store/apps/details?id=com.even.sg
    note: Google Play Even Realities — Updated 2026-10-26, What's new = v2.4.0(Knowledge Base·Conversate Pro·Even AI 2.0, G2/R1 펌웨어 v2.4.0 필요) (요약 기준, 접근 2026-11-03, T2)
  - url: https://github.com/gpsnmeajp/g2_helloworld
    note: 커뮤니티 샘플 README — Prototype mode 메뉴 경로(Even Hub 앱 → 우상단 아이콘 → My plugin → 이름 탭 → Prototype mode) (게시일 미확인, 접근 2026-11-03, T3)
  - url: https://github.com/kishima/even_g2_picoruby
    note: 커뮤니티 샘플 README — "Hub tab → top-right account icon → developer/prototype mode → scan QR", Even 앱 v2.1.1+ 명기 (게시일 미확인, 접근 2026-11-03, T3)
  - url: .agents/skills/demo1-g2-real-device-bringup/SKILL.md
    note: 이 체크아웃 실기 브링업 SSOT (2026-11-03) — 도달성 3경로·방화벽 USER_STEP·geometry 576×288
---

# Even Hub SDK / evenhub-cli — dev QR·Prototype mode·사이드로드

Even Hub는 Even Realities 폰 앱 안의 플러그인 플랫폼이다. G2 앱 = 폰 WebView에서 도는 **웹앱**이고, 렌즈 렌더는 폰→BLE 경유다. 개발 루프: Vite dev 서버 → `evenhub qr`로 QR 생성 → 폰 앱 Prototype/Developer Mode의 Scan QR로 스캔 → 약 1초 후 안경에 렌더, HMR 라이브 [1][2].

## 구성 요소·버전 (2026-11-03 기준)

| 구성 | 패키지 | 설치 | 현재 버전 | 비고 |
|---|---|---|---|---|
| CLI | `@evenrealities/evenhub-cli` | `npm i -g` | **0.2.0** (2026-10-20) | `evenhub`/`eh` 동일 바이너리. init·qr·pack·login·앱/빌드/테스터 관리 |
| SDK | `@evenrealities/even_hub_sdk` | 프로젝트 dep (`npm i`, -g 아님) | **0.0.16** (2026-09-24) | Even App **2.2.10+** 요구. `app.json`의 `min_sdk_version`과 일치시킬 것 |
| Simulator | `@evenrealities/evenhub-simulator` | `npm i -g` | — | 하드웨어 없이 반복 (자동화 API :9898은 별도 스킬) |

- Node: 20.17+ / 22.13+ / 23.5+ (CLI), SDK는 `^20 || >=22` [6][7]
- 주의 — install-tools 문서 페이지는 아직 SDK "0.0.14(2026-08-20)·앱 floor 2.2.9"로 적혀 있으나 npm 최신은 0.0.16·floor 2.2.10. **npm 레지스트리를 SSOT로** [4][7]

## `evenhub qr` — dev QR 생성

로그인 없이 동작. 실행 중인 dev 서버를 가리키는 QR을 터미널에 출력하고 종료된다(HMR은 dev 서버가 살아있어야 함) [1].

```bash
evenhub qr --url http://192.168.1.100:5173      # 전체 URL 직접 지정
evenhub qr --ip 192.168.1.100 --port 5173 --path /my-app
evenhub qr --url http://192.168.1.100:5173 --external   # PNG 저장+뷰어 오픈
evenhub qr --clear                              # 캐시 삭제
```

| 옵션 | 설명 |
|---|---|
| `-u, --url <url>` | 전체 URL — 개별 옵션들을 override |
| `-i, --ip <host>` | IP/호스트명 |
| `-p, --port [port]` | 포트. 값 없이 `-p`만 주면 포트 생략 |
| `--path <path>` | URL path (앞에 `/` 자동 부여) |
| `--https` / `--http` | 스킴. 둘 다 주면 exit 1 |
| `-e, --external` | QR을 이미지로 저장 후 뷰어로 엶 |
| `-s, --scale <n>` | external 이미지 배율 (기본 4) |
| `--clear` | URL 캐시 삭제 후 종료 |

URL 조립 우선순위 [1]: scheme = `--https/--http` > 캐시 > `http`; host = `--ip` > 캐시 > LAN 자동탐지; port/path = 플래그 > 캐시 > 대화형 프롬프트. LAN 탐지 실패 시 **exit 9**. 캐시는 CLI config dir의 `qr.yaml`(scheme·host·port·path만; query/fragment 비캐시). 비대화형 셸에서 port/path 부족 시 **exit 1** — 스크립트에선 `--url` 또는 `--port`+`--path`를 다 줄 것.

## Developer Mode 해금 → Prototype mode 위치 (Even 앱 v2.4.x)

**현재 앱 버전 = v2.4.0** (Google Play updated 2026-10-26·APKPure 2.4.0(246) 2026-10-27; Knowledge Base·Conversate Pro·Even AI 2.0 추가, 새 Even AI는 G2+R1 펌웨어 v2.4.0 필요) [8].

1. **Developer Mode 해금(토글 없음)**: `hub.evenrealities.com/login`에 폰 앱과 **동일 계정**으로 로그인 → 계정이 developer로 전환 → 폰 앱 **force-quit 후 재기동** → **Even Hub 탭 우상단에 developer 섹션** 출현, 여기에 **Scan QR** 버튼 [3]. 계정은 앱에서만 생성(웹 hub에 sign-up 없음), developer mode는 **폰 인스톨 단위** [5].
2. **Prototype mode 위치**: 공식 문서/비디오는 "Even Hub **profile** 안의 Prototype Mode", 스캔도 Prototype Mode에서 수행이라고 기술 [5]. 커뮤니티 실측 경로: **Even Hub 탭 → 우상단 아이콘 → My plugin → 내 이름(developer profile) 탭 → Prototype mode 활성화** [9][10]. 이 안에서 Scan QR로 dev QR을 스캔.
   - v2.4.0에서 정확한 라벨/뎁스는 실기 미확인 — **NOT_RUN(실기)**. 2.3.2(2026-10-10)에서 Even Hub Discovery 페이지가 리디자인됐으므로 라벨이 다를 수 있음. 앱에서 못 찾으면: hub 웹 로그인 여부 → 앱 완전 종료 후 재기동 → Even Hub 탭 우상단 순으로 재확인 [3].
3. **Dev Preview known issue**: Dev Preview에서 수동 Link jump가 실패할 수 있음(무반응/잘못된 페이지/홈 복귀). 우회 = in-app Link 대신 **QR 재스캔** [3].

## 사이드로드 흐름 (dev QR)

```
# 터미널 1 — 프로젝트 dev 서버 (Vite; 0.0.0.0 바인딩 필요)
npm run dev
# 터미널 2 — LAN IP를 가리키는 QR
evenhub qr --url "http://<LAN-IP>:5173"
```

폰: Even Hub 탭 developer 섹션/Prototype mode → **Scan QR** → 터미널 QR 촬영 → ~1초 뒤 안경 렌더. `main.ts` 저장하면 재스캔 없이 HMR로 다시 그려짐 [2].

- WebView에 로드 → SDK bridge(`await waitForEvenAppBridge()`) → BLE로 안경 렌더. temple touch·R1 이벤트·MIC/IMU/배터리가 실기 값으로 옴 [2].
- QR 사이드로드는 **dev 미리보기** — `.ehpk` 패키징·manifest 검증·real permission·reviewer parity를 커버하지 않는다. 배포 경로는 `evenhub pack app.json dist -o out.ehpk` → Private/Beta Testing [2].
- 일부 권한(GPS/network/mic 프롬프트)은 QR 사이드로드에선 부여되지 않거나 생략 — 해당 페이지가 "no fix/failed"를 보이는 건 예상 동작 [10][2].
- **백그라운딩 = WebView suspend**: 폰 잠금/앱 전환/iOS Control Center 순간 dev WebSocket이 죽고 복귀 시 blank → QR 재스캔 [2].

## 실패 모드 (공식 표 요약) [2][3]

| 증상 | 원인 | 처치 |
|---|---|---|
| 스캔 후 "Couldn't connect" | 방화벽이 dev 포트 인바운드 차단 | 인바운드 TCP <port> 허용 (Windows: Private 프로파일 규칙 — USER_STEP) |
| 스캔은 되나 무응답 | Wi-Fi AP/client isolation | 폰 핫스팟·다른 네트워크·Tailscale 전환 |
| 페이지 로드되나 blank | `waitForEvenAppBridge()` 누락 | bridge await 추가 |
| 클릭 무반응 | container에 `isEventCapture: 1` 없음 | container 설정 |
| 한 번 되고 다음 변경에 blank | 백그라운드 복귀로 HMR WebSocket 사망 | QR 재스캔 |
| LAN 탐지 실패 exit 9 | CLI가 LAN 주소 못 찾음 | `--ip`/`--url` 명시 |

- 진단 순서: 폰 브라우저에서 `http://<LAN-IP>:<port>` 직접 오픈 → 안 열리면 reachability 문제(방화벽/isolation). Vite는 `server.host: true` + `hmr.host: <LAN-IP>` 필요 [2][3].
- `127.0.0.1`/`localhost`는 폰에서 절대 도달 불가 — QR payload 금지.

## repo 연결 (demo-1)

- 실기 브링업 SSOT·도달성 3경로(LAN/tailnet/public Caddy)·방화벽 USER_STEP 초안: `.agents/skills/demo1-g2-real-device-bringup/SKILL.md` [11]
- geometry **576×288 per-eye mono green 4bpp**, repo dev 포트 5173·G2 권장 18790, `npx evenhub qr --url <url>` 패턴 — 동 스킬 §절차A.
- 이 체크아웃 목표는 `assets/g2-display/`를 public `https://abandonwareai.kro.kr/...`로 서빙해 QR 사이드로드하는 경로(방화벽 추가 0) — dot apply 선행.

## 검증 상태

- 본문 확인(T1): docs/cli/project(2026-10-20)·docs/test/local-testing·docs/hardware(2026-06-04)·npm 양 패키지 — 2026-11-03 웹 페치.
- 요약 기준: install-tools·videos 문서 페이지, Google Play 목록.
- **NOT_RUN(실기)**: Even 앱 v2.4.0 실기에서 Prototype mode 메뉴 라벨/뎁스, QR 스캔→렌즈 렌더 자체, `--external` PNG·`qr.yaml` 캐시 동작.
- 모순 메모: 공식 문서의 "developer section top-right of Even Hub tab"과 커뮤니티의 "My plugin → 이름 → Prototype mode"는 같은 영역의 서로 다른 뎁스 기술로 읽힘(추정) — v2.4.0 실기 라벨 미확인이므로 양쪽 다 기재.

웹: W3_TECH · 검색 6회 · 본문확인 4(T1) · 출처 11(T1 7) · 모순 있음(문서 페이지 SDK버전 vs npm, 라벨 뎁스)
