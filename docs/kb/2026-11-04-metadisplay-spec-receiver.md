---
title: Meta Ray-Ban Display 사양·웹/receiver 제약 (KB 6/8)
verified_at: 2026-11-04
review_by: 2027-02-02
device: Meta Display
sources:
  - https://www.meta.com/ai-glasses/retail-demo/BESTBUY_US_-_US/display/
  - https://www.ray-ban.com/usa/l/discover-meta-ray-ban-display
  - https://www.meta.com/blog/meta-ray-ban-display-ai-glasses-connect-2025/
  - https://www.uploadvr.com/meta-ray-ban-display-review/
  - https://github.com/facebookincubator/meta-wearables-webapp
  - https://github.com/facebookincubator/meta-wearables-webapp/blob/main/AGENTS.md
  - https://wearables.developer.meta.com/docs/develop/webapps/build/
  - https://developers.meta.com/wearables/faq/
---

# Meta Ray-Ban Display(MRBD) 사양 + 리포 receiver/웹 제약

G2 내용은 넣지 않는 별도 문서다. G2는 `docs/kb/g2-display-specs.md` 등 기존 KB 참조 — geometry·코드 경로를 섞지 않는다(사용자 확정 T0).

## 1. 하드웨어 디스플레이 사양 (공식, 2026-11-04 확인)

| 항목 | 값 | 출처 |
|---|---|---|
| 해상도 | 600×600 픽셀, 풀 컬러 | [1][2][3] |
| 형태 | 오른쪽 렌즈 단안(monocular), LCoS + 기하학적 반사 웨이브가이드 | [1][3][4] |
| FOV | 20° (공식 표기; UploadVR 실측 해석 14°H×14°V=20° 대각) | [1][4] |
| 각해상도 | 42 pixels per degree | [1][3] |
| 리프레시 | 최대 90Hz, 콘텐츠는 30Hz | [1] |
| 밝기 | 30–5000 nits 자동 조정(주변광 센서); 수동 조정도 가능 | [1][4] |
| 광 누출 | 전면 2% — 옆 사람에게 화면이 거의 보이지 않음 | [3][4] |
| additive 특성 | 검정(#000000)은 투명 — 실제 세계가 비쳐 보이는 HUD | [4][5][6] |

무게 69~70g, 배터리 mixed-use 최대 6h 등 나머지 사양은 [1] 참조 — 본 문서 범위는 디스플레이·웹이다.

## 2. 공식 Web App 제약 (Meta Wearables toolkit)

- Web App = 표준 HTML/CSS/JS. 기기가 여는 URL은 **공개 접근 가능한 HTTPS**여야 하며 등록은 Meta AI 앱의 Display 설정(Web apps → Add a web app)에서 한다 [5][8]. 로컬 페이지·600×600 미리보기는 개발 증거이지 실기 증거가 아니다.
- 필수 식별자: viewport `width=600, height=600`, `<meta name="mrbd-web-app-capable" content="yes">`, 앱별 description meta [5][6].
- 디자인 제약(공식 AGENTS.md): safe zone = 사방 8dp → 실효 584×584dp; header 상단 24dp·높이 64dp; 버튼 높이 88dp. 타이포 H1 28dp bold, H2 22dp bold, Body 16dp, Meta 12dp, **인터랙티브 요소 최소 14dp**, 대비 4.5:1 이상 [6].
- additive 특성상 페이지 배경은 검정(투명), 보이는 UI 면은 어두운 회색(#121417·#1C1E21·#24262B), 텍스트는 밝게 [5][6].
- 입력: 터치·커서 없음. Neural Band(EMG) 핀치 = Select, D-pad/화살표 = 포커스 이동, Enter = 활성화, Escape = 뒤로. 스크롤·텍스트 composer는 존재한다 — "스크롤 불가/입력 불가"로 절대화하지 않는다 [5][6].
- 품질 게이트 `ai-glasses-webapp-test`: 타입체크+빌드+헤드리스 600×600 렌더로 D-pad 포커스·접근성·예산 검사 [5].
- 공식 문서 MCP `https://mcp.developer.meta.com/wearables`의 `search_webapps_docs` 도구로 최신 제약 조회 가능 [5][7].

## 3. 이 리포의 receiver/index/settings 구조 (file:line, 2026-11-04 체크아웃)

렌즈 페이지 = `main/resources/static/assets/display/meta/`:

- `index.html:5` viewport `width=600,height=600,initial-scale=1.0,user-scalable=no`, `:6` `mrbd-web-app-capable`, `:13` html/body 600×600 고정·`overflow:hidden`·검정 배경.
- `index.html:15-26` `.stage` 3행 grid(cue/cap/status), `padding:10px 12px 18px` + body `padding:8px`.
- `index.html:27-40` `#hint` — `var(--hint-font,26px)` bold 700, `--hint-lines`(기본 11)줄까지 max-height.
- `index.html:41-63` `#transcript` — `var(--cap-font,26px)` 회색 `#a8adb3` 고정 소형, `--cap-lines`(기본 4)줄; hint 유무와 무관하게 스타일 고정.
- `index.html:64-71` `#status` — 16px `#8ab4f8`.
- `index.html:73-91` 오버레이: `#nova-focus`(Nova Focus), `#gesture-pick`(핀치 선택 바), `#luna-tp`(텔레프롬프터), `#luna-scripts`.
- `index.html:98` `<script src="receiver.js?v=sha8-…">` — receiver.js 변경 시 `?v=` 범프 필수(rules).
- `index.html:100` `<body data-meta-glasses data-lens="true" data-quiet-display="1">`.

`meta/receiver.js`(787줄):

- `:11` `DISPLAY_DEFAULTS` — font 26/26, transcriptMaxLines 4, hintPageLines 11, ttl 20000/20000, autoPage 5000, hintTargetChars 1000 (전송 기본값; 서버 echo가 이긴다).
- `:12` `LENS_HINT_CHARS_MAX=1180`, hintPages 계약 상한 128쪽×120자, conversation 절대 상한 1400자.
- `:13-26` `normDisplay` 클램프(전송 가드) — font 20–36, cap lines 3–8, hint lines 4–13, ttl/autoPage 1000–100000ms(autoPage 0=off), hintTargetChars 240–1100; autoVoiceTrigger 블록.
- `:28-49` `fitAtomicHint` — 숨은 probe로 실측 줄 수 맞춤, 넘치면 `힌트가 너무 길어요.` 폴백.
- `:61-73` `post()` — `/api/assist/display/relay/<route>` POST, 4s 타임아웃, fetch 없으면 XHR 폴백.
- `:74-93` `apply()` — serverId/eventId/generation/sentAt/enabled 계약 검증, 위반 시 `display_contract` throw; hint는 requestId(또는 expiresAt)를 키로 TTL 타이머.
- `:94` `poll()` — 실패 시 RECONNECTING + 지수 백오프 최대 30s.
- `:101-107` `createLensReceiver` — `#view` 토큰은 `^[a-f0-9]{64}$` 검증; 읽기 전용이라 relay 등록·ACK 없음.
- `:139` lens 텍스트 fetch → POST `/api/assist/display/lens/text` `{token}`.
- `:350` `mountLens(token,…)` — `formatCue`가 마크다운 lex로 큐 텍스트 정규화(URL 단독 본문은 `표시할 답변 본문이 없습니다.`).
- `:739-745` `mount()` — `?static=1`이면 종료; `#view` 있거나 `clientRole!=test` → `mountLens`; `clientRole=test`+`channel` → relay `createReceiver` 경로.
- `:769-784` 수명 — hidden이면 pause, pageshow(bfcache)면 reload, `pagehide`에 dispose.

서버 (`main/java/com/example/lms/assist/DisplayConversateController.java`):

- `:315` `/api/assist/display/lens/link`(토큰 발급), `:333` `/lens/text`, `:353` `/lens/gesture`.
- `:454` `/relay/poll` — `prefsFor(owner).renderSafe()` echo로 서버 설정이 렌즈에 실린다(`:460`), `:462` `/relay/ack`, `:468` `/relay/settings`, `:478` `/relay/lens-settings`(개발자 표시 설정 검증+echo).
- `LensDisplayPrefs.java:17` font 20–36, `:21` TTL 1000–100000ms, `:32` forceAfter 1000–600000ms — 서버가 범위 밖을 400 `invalid_lens_settings`로 거부. 저장된 180s force-hint를 조용히 클램프 금지.

설정 화면(Fold/휴대폰, `assets/display/index.html`+`app.js`):

- `app.js:85` `saveSetting(key,value)` → localStorage 영속.
- `app.js:520` `lensFieldIds` = ld-cap-font/hint-font/cap-lines/cap-ttl/hint-lines/hint-ttl/auto-page/quiet/cooldown/force/hint-chars.
- `app.js:523` `lensFieldSpec` 기본 echo값(26px, 4/11줄, 20s, 5s auto-page, 2.5s quiet, 10s cooldown, 180s force, 1000자).
- `app.js:568` 프리셋 표 — DEFAULT 26/26/4/11, READ_EASY 30/30/8/8, DENSE 22/22/8/13.
- `app.js:591` `ld-apply` → `client.lensSettings(patch,false)` → 응답 `testStatus.lensDisplay`를 `saveSetting('lensDisplay',…)`로 저장; `:593` ld-reset(null,true), `:594-600` ld-preset-apply, `:602-603` hc-apply(힌트 맥락 히스토리: window 5–300s/chars 200–8192/tokens 50–4096).

## 4. 폰↔안경 연결 경로 (리포 실측)

- 생산자(휴대폰/Fold) = `/assets/display/index.html`(app.js), 표시자(안경 브라우저) = `meta/index.html`.
- 페어링: `app.js:503` `client.pairingCode()` → `POST /api/assist/display/link/code`(controller:529)로 6자리 코드(최대 2분); `:505` `link/join`(:537), `:506` `link/approve`(:553), `:508` `link/unlink`(:559).
- 렌즈 링크: `app.js:125-128` — `client.lensLink()`(`/lens/link`, :315)로 받은 `link.token`을 `meta/index.html#view=<token>` 해시로 부여; `:480-486` preview 링크는 `&preview=1` 추가.
- 안경 쪽은 `#view` 토큰으로 `lens/text`를 폴링해 텍스트만 읽는다(ACK·등록 없음, receiver.js:101-107/139).
- 채널 분리: `X-Display-Test-Channel: test-[a-f0-9]{16,32}` 헤더, 없으면 `live`(controller:506; boot.js:31-32).
- relay 진단 이벤트는 `boot.js:29` → `POST /api/assist/display/relay/diagnostics`(controller:447), 분당 16회·중복 억제.
- Meta AI 앱 등록(공식): 휴대폰 Meta AI 앱 → Display 설정 → Web apps → Add a web app 에 최종 HTTPS URL 등록 [8]. 앱 등록 없이는 안경 브라우저가 URL을 열지 못한다 — docs/meta-display-integration.md §Meta Web App과 DAT 구성 참조.

## 5. 지원 웹 API 제약

- 표준 DOM/JS는 동작하나 **포인터·터치 이벤트 의존 UI 불가** — 포커스 가능 요소(`class="focusable"`/`tabindex`/`data-action`)와 D-pad·Enter 흐름으로 설계 [5][6].
- 스크롤은 존재하되 공식은 `overflow-y:auto`+`max-height` 패턴 권장; 이 리포 렌즈는 키 입력이 없어 `autoPageMs` 자동 넘김이 유일한 페이지 경로(0=off, receiver.js:22; 간격 단축 금지 — 규칙).
- `localStorage` 사용 가능 [5] — 리포 설정 저장(app.js:85), 단 서버 prefs echo가 최종 진실.
- 센서/미디어(`getUserMedia` 등)는 데모 폴백 필요 [5]; 이 리포의 수음은 안경이 아니라 휴대폰 측 `static/conversate/app.js` 경로.
- `Intl.Segmenter` 문장 분할(receiver.js:38), `crypto.randomUUID`(boot.js:7) 등 최신 API는 폴백과 함께 사용.
- 공식 요구 정리: 모든 인터랙션을 마우스·터치 없이 도달 가능하게, 어두운 additive UI, 600×600 뷰포트에 맞출 것 [6][7].

## 6. lens_visual_check 사용법 (tools/lens_visual_check)

- 목적: MRBD 600×600 렌즈 페이지 실렌더 검증. 규칙 SSOT `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md`; UI(meta/**, 줄/폰트 예산) 변경 없으면 실행 불필요.
- 실행: `node tools\lens_visual_check\lens_visual_check.cjs [--serve-source | --base URL | --url <실링크>] [--sizes 600x600[,WxH]] [--out DIR]` (README.md:5-10).
- 의존성: 기존 `var/input-verify/node_modules/playwright-core`(1.55.1) + `%LOCALAPPDATA%\ms-playwright\chromium-1187`(없으면 Chrome); 새 설치 없음. env `LVC_CHROME`, `LVC_PLAYWRIGHT_FROM` (cjs:12-18,26-28).
- 모드: `--serve-source` = 소스 정적서버(127.0.0.1:18190-18199, cjs:45-58); 기본 = live-stub(`--base` 대상, `/api/**`를 브라우저 안에서 가로채 worst-case `lens/text` 응답, 나머지 204 — 서버 쓰기·ACK 0, cjs:99-102); `--url` = 실제 링크(`preview=1` 강제, cjs:107).
- 픽스처: 한국어 hint 1090자 + transcript 270자 × 11개 표시 콤보(f20–36·cap 3–8·hp 4–13, cjs:30-40).
- 판정 항목: #hint/#transcript/#status 겹침·`.stage` 밖 이탈·scrollHeight>clientHeight 잘림·transcript 줄수>cap·stage/page overflow(cjs:60-78).
- 산출: `data/agent-handoff/lens-visual-check/<KST>-<mode>/` 에 `<size>-<combo>.png` + `results.json` + `SUMMARY.md` (cjs:114-131).
- `evidenceGate`: `LIVE_PASS` | `LIVE_STALE(served≠source)` | `SOURCE_ONLY_PASS(=PARTIAL)` | `FAIL` (cjs:122-126) — UI 변경 리포트는 LIVE_PASS 없이 DONE 불가.

## 7. 확인 필요 / 주의

- 공식 90Hz/30Hz 리프레시는 하드웨어 특성 — 이 리포의 텍스트 페이지 렌더 주기와 무관 [1].
- 안경 측 QR/웹앱 멈춤(q16, 2026-11-04): 원인 = 페이지에 SDK handshake 부재(`createStartUpPageContainer` 미호출) — `data/agent-handoff/devin-q16-*-261104q16/` 참조(GrokBot 확인).
- Meta AI 앱의 Web apps 등록 메뉴 경로는 공식 문서 기준이며 이 체크아웃/기기에서 미관측(확인 필요) [8].
- 공식은 "반응형으로 작성, 기기 크기 하드코드 금지"라 안내하나 이 리포 렌즈 페이지는 T0 계약으로 600×600 고정 — 신규 앱 설계 시 두 지침을 구분할 것 [5].
- Transitions 변색 렌즈·자동 밝기는 실기 인상에 영향 — 5000nit여도 "ghostly translucent" 체감(UploadVR 실측) [4].

## Codex/DOT가 결정할 것

- 본 KB는 2026-11-04 스냅샷 — 패치·배포 전 `docs/volatile-knobs.md` SSOT와 공식 문서를 재확인한다.
- UI 변경은 lens_visual_check `LIVE_PASS` 없이 최대 PARTIAL (DEMO1-LENS-VISUAL-VERIFY).
