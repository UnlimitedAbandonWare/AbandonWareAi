---
title: G2 폰 앱 Private build 설치·실행·업데이트·재설치·캐시 — Even 앱 Me→Apps→Private builds (G2 demo-1 App 0.2.0, 2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [Private builds, Me→Apps→Private builds, G2 private build install, G2 앱 설치, G2 앱 업데이트, private build update, 재설치, reinstall, uninstall clears state, evenhub upload, version bump, exit 4, changelog, min_app_version open gate, localStorage update survive, G2 demo-1 App, kr.abandonware.g2hub, com.example.g2app261103g2h]
sources:
  - url: https://hub.evenrealities.com/docs/test/private-testing
    note: 공식 Private Testing — portal 업로드→Private builds 섹션→폰 Me→Apps→Private builds→Install·~10초/iter·커버/미커버·실패표 (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/builds
    note: 공식 CLI Builds — `upload <ehpk> -m <changelog>` 필수≤500자·동일 version exit 4·`--package-id` 오버라이드·`--new-draft`·새 build는 항상 Private·owner만 Me→Apps→Private builds 설치 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/faq
    note: 공식 FAQ — localStorage가 suspension/kill/update 생존·uninstall 시 삭제, package_id별 샌드박스, .ehpk 실질 상한 ~10MB, min_app_version 오픈 게이트 (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — Private→Beta 승격은 Builds 탭 Private 태그 클릭·Active 테스터 2조건·폰 설치 위치 Me→Beta tester (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/versioning
    note: 공식 Versioning — min_app_version은 폰앱 floor·오픈 시점 로컬 체크(다운로드/업데이트 시점 체크 없음)·글라스 실행도 동일 차단 (본문 확인 2026-11-04, T1)
  - path: candidate-artifacts/g2-app-261103g2h/app.json
    note: repo 실물 매니페스트 — package_id/name/version/min_app_version (T1-local)
  - path: main/resources/static/assets/g2-hub/index.html
    note: 라이브 서빙 엔트리 — https://abandonwareai.kro.kr/assets/g2-hub/index.html GET 200 실측 (2026-11-04, T1-local)
---

# G2 Private build — 폰 설치·실행·업데이트·재설치·캐시 (2026-11-04)

## TL;DR (Codex용, 한국어)

- 설치 = `.ehpk`를 포털/CLI로 업로드 → 폰 Even 앱 **Me → Apps → Private builds** → Install; 실행은 항상 폰 앱에서(안경 메뉴 등재는 Beta부터) [1].
- 업데이트 = `app.json` `version`을 semver로 올린 뒤 build→pack→`evenhub upload x.ehpk -m "changelog"`; 같은 버전 재업로드는 exit 4 [2].
- 캐시: `localStorage`는 업데이트를 살아남고 **uninstall 시에만 삭제** — 상태 초기화가 목적일 때만 재설치 [3].
- 갱신이 안 뜨면: `evenhub ls <pkg>`로 새 build가 Private로 올라갔는지 확인 → 폰 앱 force-quit 재기동 → 그래도 없으면 uninstall 후 재설치(저장 상태 소실).
- 폰 Even 앱 버전이 build의 `min_app_version`보다 낮으면 플러그인은 **오픈 시점에 차단** — 설치/다운로드 시점엔 체크 없음 [5].

## 1. 우리 앱 식별 (repo 실측)

| 항목 | 값 | 근거 (file:line) |
|---|---|---|
| 표시명 | `G2 demo-1 App` | `candidate-artifacts/g2-app-261103g2h/app.json:4`, `main/resources/static/assets/g2-hub/index.html:6` |
| version | `0.2.0` | `candidate-artifacts/g2-app-261103g2h/app.json:5` |
| package_id (repo) | `com.example.g2app261103g2h` | `candidate-artifacts/g2-app-261103g2h/app.json:2` |
| package_id (지시서 주장) | `kr.abandonware.g2hub` | repo 전체 grep 0건 — 포털에서 `upload --package-id` 오버라이드로 등록됐을 가능성(§4). **확인 필요** |
| min_app_version | `2.2.10` (선언 pin) | `candidate-artifacts/g2-app-261103g2h/app.json:6` |
| .ehpk 산출물 | `candidate-artifacts/g2-app-261103g2h/g2-app-261103g2h.ehpk` — 137,952B (실질 상한 ~10MB 대비 여유 [3]) | 디렉터리 실측 2026-11-04 |
| 라이브 번들 | `https://abandonwareai.kro.kr/assets/g2-hub/index.html` → GET 200 (본 런 실측) | `main/resources/static/assets/g2-hub/index.html:30` → `assets/index-sFCu3iSu.js` (553,231B) |
| dev QR 라이브 확인 | QR-09 `assets/g2-hub/index.html` 발행 + smoke 7/7 GREEN | `docs/kb/2026-11-04-g2-verified-facts.md:68` |

- Private build는 업로드한 **owner 계정 귀속** — 다른 폰/동료 설치는 Beta 경로 [1][4].
- `package_id`가 다른 앱은 별개 컨테이너·별개 상태로 side-by-side 설치 가능 [3].

## 2. 최초 설치 — 폰 화면 순서 (공식) [1][2]

| # | 장소 | 동작 |
|---|---|---|
| 1 | PC | `npm run build` → `evenhub pack app.json dist -o app.ehpk` |
| 2 | dev 포털 `hub.evenrealities.com/login` → Builds 탭 | `.ehpk` 업로드 → **Private builds** 섹션에 grey `Private` 태그로 착지. CLI 동등: 첫 앱 `evenhub create`, 이후 `evenhub upload app.ehpk -m "changelog"` |
| 3 | 폰: Even Realities App → Even Hub 탭 | Developer Mode 필요 — 포털과 동일 계정 로그인 후 앱 재기동하면 dev 섹션 출현 |
| 4 | 폰: **Me → Apps → Private builds** | 업로드한 build가 목록에 표시 → **Install** 탭 |
| 5 | 수 초 내 안경으로 전달 | 폰 앱에서 실행하면 실제 부트 시퀀스(설치 패키지 기반 첫 프레임·권한 프롬프트) |

- 스크립트화된 설치 경로는 아직 없음 — 매 반복이 UI 경유(upload, install, look), **1회 순환 약 10초** [1].
- 권한 프롬프트는 launch 시점이 아니라 **해당 API 첫 호출 시점**에 발생 — 프롬프트가 안 뜨면 그 권한 API 경로를 실행해야 한다 [1].

## 3. 실행(실사용) 규칙

- Private build는 **폰 앱에서만 실행** — 글라스 메뉴는 Beta·published만 등재. 안경에서 직접 켜려면 Beta 승격 필요 [1][4].
- 설치된 build는 dev-URL이 아닌 패키지에서 부팅 — 실제 install/uninstall·버전 업데이트 동작까지 그대로 검증됨 [1].
- 백그라운드 전환 시 WebView 정지는 정상 — Private는 **5분 잠금 테스트를 통과하지 못함**(Beta 전용 게이트) [1][4].
- 폰 앱 Developer Mode 콘솔에 로그가 보임 — **비밀값 로깅 금지**; `.ehpk`에 API 키 포함 금지(누구나 추출 가능, 서버 프록시 뒤로) [3].

## 4. 버전 올리기 (version bump) 규칙

| 규칙 | 내용 | 근거 |
|---|---|---|
| version 형식 | 3분할 semver `x.y.z`, `v` 접두·pre-release suffix 금지 | [2] + 자매 KB |
| 동일 버전 재업로드 | **exit 4** — 반드시 bump 후 upload | [2] |
| changelog | `upload -m` **필수, ≤500자** | [2] |
| 새 build 채널 | 항상 `Private`로 시작 — 이전 버전이 Beta여도 새 build는 Private | [2][4] |
| package_id | `app.json` 값이 기본, `upload --package-id`로 오버라이드 가능 — **다른 id면 업데이트가 아니라 별개 앱** | [2][3] |
| min_app_version | 소스에 쓰지 않고 CLI가 pack 시 SDK에서 유도; 선언은 stricter pin용. 폰앱이 floor 미달 → **오픈 시점 차단 + 앱 업데이트 프롬프트**(글라스 실행도 동일, 짧은 메시지) | [3][5] |
| 오픈 게이트 시점 | 다운로드/업데이트 시점엔 버전 체크 없음 — 체크는 플러그인 **오픈 시 로컬**에서만 | [5] |

- 업데이트 절차(공통): `app.json` version bump → `npm run build` → `evenhub pack app.json dist -o x.ehpk --sdk-ver <설치SDK>` → `evenhub upload x.ehpk -m "<changelog>"` → 폰 Me→Apps→Private builds에서 새 버전 설치.
- 폰 UI가 새 버전을 "Update" 배지로 보여주는지, 같은 항목 재-Install인지는 공식 문서에 명시 없음 → **확인 필요**(실기에서 검증).

## 5. 갱신이 안 뜰 때 — 재설치 절차 (단계별)

1. **서버측 먼저 확인**: `evenhub ls <package_id>` (또는 포털 Builds 탭) — 새 version이 Private 태그로 실제 올라갔는지. 업로드가 중단됐으면 draft 캐시(state.yaml, 30분·동일 identity 재사용) 때문에 재업로드가 draft로 돌아갈 수 있음 → `upload --new-draft`로 무시 후 재시도 [2].
2. **폰 앱 갱신**: Even Realities App을 force-quit 후 재기동 → Me→Apps→Private builds 재확인. (근거: Developer Mode 해금도 동일한 "앱 재기동 후 섹션 출현" 절차 — 리스트 갱신도 재기동으로 회복된다는 추정, **확인 필요**)
3. **재설치(상태 소실 주의)**: 해당 앱 uninstall → Private builds에서 재설치. `localStorage`·IndexedDB 등 **저장 상태 전부 삭제됨**(§6) — 설정·토큰·로컬 큐가 날아가도 되는 경우에만.
4. **여전히 없으면**: package_id 일치 여부(§1 불일치 주의 — repo `com.example.g2app261103g2h` vs 지시서 `kr.abandonware.g2hub`), 업로드 계정 = 폰 로그인 계정(owner 귀속), 폰 Even 앱 버전 ≥ `min_app_version` 여부 확인.
5. 설치는 되는데 검은 화면 → SDK handshake 누락(`await waitForEvenAppBridge()` + `createStartUpPageContainer`) — 본 checkout 확정 H1, 자매 KB `2026-11-04-g2-qr-devserve-packaging.md` §실패표.

## 6. 캐시·저장소 (공식 FAQ, T1) [3]

| 저장소/캐시 | 생존 범위 | 삭제 조건 |
|---|---|---|
| `localStorage` | suspension·앱 kill·**업데이트** 생존 | **uninstall 시 삭제** |
| IndexedDB / OPFS | 사용 가능, "best-effort persistent" — 쿼터 미문서 | 문서 미명시 |
| 앱 상태 전반 | 폰 WebView에만 존재 — 안경은 렌더 타깃, 상태 저장소 아님 | — |
| 앱 간 공유 | 불가 — `package_id`별 샌드박스 | — |
| CLI draft 캐시 | config dir `state.yaml`, 30분·동일 identity 재사용 | `--new-draft`로 무시 [2] |
| `qr.yaml` 캐시 | dev QR(`evenhub qr`) 전용 — Private build와 무관 | 자매 KB `evenhub-sdk-devqr.md` |

- 함의: **업데이트해도 사용자 상태는 유지**, **uninstall하면 초기화** — "캐시 때문에 옛 동작"이라 의심되면 WebView 자산 캐시가 아니라 (a) 서버측 구버전 build, (b) localStorage 잔존 데이터, (c) 폰앱 min_app_version 게이트 순으로 의심.
- WebView의 HTTP 자산 캐시 정책(설치 build 내부 에셋 갱신 방식)은 공식 문서 미명시 → **확인 필요**.

## 7. Private build 한계 (공식) [1]

- HMR 없음 — 코드 변경마다 build→upload→reinstall 전체 순환.
- 헤드리스 자동화 없음 — 수동 smoke 취급, 회귀 하니스 불가.
- 라이프사이클 부분 생존 — 5분 잠금 테스트 통과 불가(리뷰 게이트는 Beta).
- 배포 불가 — owner 계정만; 동료 폰엔 Beta 테스터 경로.
- 안경 메뉴 미등재 — 매번 폰에서 실행.

## 8. demo-1 적용 메모

- 라이브 dev URL `https://abandonwareai.kro.kr/assets/g2-hub/index.html` GET 200 + 번들 `index-sFCu3iSu.js` 존재 — QR dev 경로는 verified-facts QR-09로 실측 완료.
- `g2-app-261103g2h.ehpk`(137,952B)가 이미 존재 — pack NOT_RUN 상태의 산출물로, 동일 version 0.2.0 재업로드 시 exit 4 예상. 새 업로드엔 version bump 필수.
- whitelist에 loopback/사설 origin 6개 — dev 잔재, 제출 전 정리 검토(자매 KB §1).
- `kr.abandonware.g2hub`는 repo 어디에도 없음 — 포털 등록 package_id 확인은 `evenhub ls` 로그인 필요 → NOT_RUN.

## 9. NOT_RUN / 확인 필요

- 폰 실기 install·update·reinstall 전체 NOT_RUN (리서치 문서 작업, 실기 미보유).
- 폰 UI의 버전 갱신 표현(Update 배지 vs 재-Install), 자동 업데이트 존재 여부 — 공식 미명시.
- `evenhub ls`로 우리 앱 포털 등록 상태(package_id·version·채널) 확인 — 로그인 필요, NOT_RUN.
- WebView 에셋 HTTP 캐시 정책, IndexedDB/OPFS 쿼터 — 공식 미명시.

## 10. 자매 KB (중복 기술 금지 — 상세는 링크)

- `docs/kb/2026-11-04-g2-evenhub-upload.md` — pack/upload/promote/리뷰/exit 코드 전체 표, draft resume 캐시, 버저닝 fix-forward.
- `docs/kb/2026-11-04-g2-appjson-manifest-versions.md` — app.json 필드 스키마·permissions·whitelist·SDK 0.0.10→0.0.16.
- `docs/kb/2026-11-04-g2-qr-devserve-packaging.md` — dev QR 사이드로드 런북·실패→확인 명령 매트릭스.
- `docs/kb/g2-evenhub-local-testing-2026-11-04.md` — Local Testing 한계·whitelist≠CORS·컨테이너 한도.
- `.agents/skills/demo1-g2-real-device-bringup/SKILL.md` — 실기 브링업·도달성 3경로·방화벽 USER_STEP.

웹: W3_TECH · fetch 3 + 검색 1 · 본문확인 4(T1) · 출처 7(T1 5, repo 2) · 모순 1건(지시서 package_id vs repo app.json — 사실=repo, 확인 필요)
