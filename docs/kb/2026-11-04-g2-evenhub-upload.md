---
title: G2 Even Hub 업로드·제출 가이드 — pack/app.json/.ehpk/upload/review/versioning (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [evenhub upload, evenhub pack, app.json, .ehpk, min_app_version, --sdk-ver, Even Hub 제출, G2 앱 배포, promote beta, review rejection, fix-forward]
sources:
  - url: https://hub.evenrealities.com/docs/ship/packaging
    note: 공식 Packaging & Deployment — app.json 스키마·pack 플래그·min_app_version 자동유도·pack 에러표 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/app-submission
    note: 공식 App Submission & QA — 상태머신·리뷰어 루브릭·fix-forward (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/apps
    note: 공식 CLI Apps — create/update/ls·필드 한도·아이콘 규칙·exit 코드 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/builds
    note: 공식 CLI Builds — upload/promote/delist/download/rm·draft 캐시·exit 4/5 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — Beta 태그+Active tester 두 조건·5분 잠금 테스트 (본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/versioning
    note: 공식 Versioning Policy — semver 계약·min_sdk_version 마이그레이션·edition (본문 확인 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm — SDK latest 0.0.16 (실측 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm — CLI latest 0.2.0 (실측 2026-11-04, T1)
  - path: data/agent-handoff/evenhubcli-20261104/help.txt
    note: 로컬 evenhub 0.2.0 --help 전체 캡처 (T1-local)
  - path: candidate-artifacts/g2-app-261103g2h/app.json
    note: repo 실물 app.json 예시 (T1-local)
---

# G2 Even Hub 업로드·제출 가이드 (2026-11-04)

범위 = Even Realities G2 플러그인(web app)의 `.ehpk` 패킹→업로드→베타→리뷰→퍼블리시. Meta Display 무관.
로컬 허브 앱 후보: `candidate-artifacts/g2-app-261103g2h` (SDK 0.0.10 vendored, dist + .ehpk 존재).
실행 전 read-only 게이트: `scripts\g2\evenhub_preflight.ps1` (PASS/FAIL 표; 업로드/로그인/네트워크 없음).

## 1. app.json 필드 (공식 스키마)

근거: https://hub.evenrealities.com/docs/ship/packaging + `docs/ship/app-submission` 리뷰어 루브릭.

| 필드 | 필수 | 규칙 |
|---|---|---|
| `package_id` | Yes | reverse-domain, 세그먼트 ≥2, 각 세그먼트는 **소문자 시작 + 소문자/숫자만**. 하이픈·언더스코어·대문자·숫자시작 금지 |
| `edition` | Yes | 정확히 `"202601"` (현재 edition, 2026-04-22 기준) |
| `name` | Yes | ≤20자. **`"even"` 포함 시 자동리젝**(case-insensitive, 1st-party 사칭) — app-submission §Manifest |
| `version` | Yes | 3-part semver `x.y.z`. `v` 접두·pre-release suffix 금지 |
| `min_sdk_version` | Yes | x.y.z. 현재 SDK floor `"0.0.14"` (app-submission §Manifest). 설치한 SDK와 매치 권장(versioning §min_sdk_version) |
| `min_app_version` | No | 소스에 직접 쓰지 않음 — CLI 0.1.14+가 pack 시점에 SDK로부터 유도해 .ehpk에 스탬프. 더 높은 floor 고정할 때만 선언(packaging §field ref) |
| `entrypoint` | Yes | build 폴더 내부 실존 HTML (예 `index.html`). 없으면 `Entrypoint file not found` |
| `permissions` | Yes | **객체 배열**(key-value map 금지). 각 객체 `name`(network/location/g2-microphone/phone-microphone/album/camera) + `desc`(1–300자). `network`만 `whitelist`(도메인 배열, 기본 `[]`) |
| `supported_languages` | Yes | `en de fr es it zh ja ko` 중 선택 |

- 리뷰어는 **선언 권한 = 실제 사용** 여부를 대조: 미사용 권한 flag, 미선언 사용 리젝. 매핑: location→`getAppLocation`/`startAppLocationUpdates`, album→`pickImageFromAlbum`, camera→`captureImageFromCamera`, g2-mic→`audioControl(...,Glasses)`, phone-mic→`audioControl(...,Phone)` (app-submission §Manifest).
- `network` whitelist는 Even측 퍼미션이지 **CORS 우회가 아님** — 원격 API는 별도 `Access-Control-Allow-Origin` 필요 (app-submission §First-run; quickref §4 동일).
- 우리 실물: `candidate-artifacts/g2-app-261103g2h/app.json` — 위 스키마 충족(preflight PASS). 단 whitelist에 localhost/사설IP 8개 — dev 잔재, 제출 전 정리 검토 대상.

## 2. 패킹: `evenhub pack`

근거: `docs/ship/packaging` §Building and packing + `docs/cli/builds` §evenhub pack + 로컬 `evenhub pack --help` (vendored 0.1.12, g2h node_modules/.bin).

```bash
npm run build                                          # dist/ 산출
evenhub pack app.json dist -o myapp.ehpk               # 기본
evenhub pack app.json dist -o myapp.ehpk -c            # -c/--check: package_id 사용가능 확인(로그인 필요)
evenhub pack app.json dist --sdk-ver 0.0.16            # 빌드한 SDK 버전 명시 (권장)
```

| 옵션 | 의미 |
|---|---|
| `-o/--output` | 출력 파일명, 기본 `out.ehpk` |
| `--no-ignore` | dotfile 포함 (기본 제외) |
| `-c/--check` | package_id 점유 여부 서버 확인 — **인증 필요**, 실패 pack은 non-zero exit |
| `--sdk-ver <v>` | 이 SDK의 npm `minAppVersion`을 읽어 .ehpk의 `min_app_version` floor로 스탬프 |
| `--enforce-manual-version` | app.json 값 그대로 스탬프(SDK floor 미만도) — **로컬 전용, 제출 불가**, `min_app_version` 필수 |

### `min_app_version` 자동 유도 (CLI 0.1.14+) — 0.0.10 vs 0.0.16의 핵심

- SDK ≥0.0.13부터 npm metadata에 `minAppVersion` 게시 → pack 시 CLI가 읽어 floor 스탬프. 예: SDK 0.0.14 → floor 2.2.9 (packaging §Auto-deriving).
- **`--sdk-ver` 생략 = npm `latest` 태그 조회** → 설치한 SDK보다 새 버전 floor가 찍힐 수 있음. 재현성 위해 **설치 버전과 같은 `--sdk-ver` 명시 권장** (`npm list @evenrealities/even_hub_sdk`).
- app.json에도 값 있으면 **둘 중 높은 값** 스탬프(낮으면 WARNING 후 floor 적용). 소스 app.json은 절대 안 바뀜 — .ehpk에만 기록.
- **SDK ≤0.0.12(우리 vendored 0.0.10 해당)**: npm `minAppVersion` 필드 자체가 없음 → CLI가 번들 맵으로 폴백, 맵에 없으면 기본 floor 사용 + 경고. 실측: `candidate-artifacts/g2-app-261103g2h/node_modules/@evenrealities/even_hub_sdk/package.json`에 `minAppVersion` 키 없음(전문 확인 2026-11-04). npm 미달(오프라인/DNS/5xx)도 동일 폴백.
- 즉 우리 상태 = `min_sdk_version 0.0.10` + SDK 0.0.10 → pack하면 bundled-map floor가 들어감. 제출 목표면 **SDK 0.0.16으로 bump → 재빌드 → `pack --sdk-ver 0.0.16`**이 정석(quickref §1 버전표, npm latest 0.0.16).

## 3. 업로드·제출 단계 (상태머신)

근거: `docs/ship/app-submission` §state machine + `docs/cli/builds` + `docs/cli/apps`.

```
build → pack(.ehpk) → [첫 앱] create / [기존 앱] upload → Private 태그
      → promote --to beta  → Beta build (Active tester 설치 가능)
      → [portal] Submit for review → In Review → Approved/Rejected
      → [portal] Publish → Published (불변, 롤백 없음)
```

| 단계 | 명령/장소 | 비고 |
|---|---|---|
| 첫 앱 생성 | `evenhub create app.ehpk --name "…" --tagline "…" --icon icon.png` | `--name` 필수, `--tagline` 필수. 아이콘 없으면 placeholder → 제출 전 `evenhub update --icon` (cli/apps §create) |
| 새 버전 | `evenhub upload app.ehpk -m "changelog"` | `-m` changelog **필수 ≤500자**. 기존 버전과 동일 version이면 **exit 4**. 새 build는 항상 Private 시작 |
| 베타 승격 | `evenhub promote <version> --to beta` | beta 슬롯 앱당 1개 — 재승격은 교체. `--to public`은 로컬에서 거부(포털 전용) |
| 리뷰 제출 | **포털 전용** Builds 태그 → Public → Confirm | Confirm은 스토어 리스팅(개발자 정보·스크린샷·권한 설명·아이콘) 완비 전까지 비활성 |
| 베타/퍼블릭 회수 | `evenhub delist --from beta|public` | 채널 포인터만 해제, build 유지 |
| 버전 삭제 | `evenhub rm <version>` | 채널 배정된 버전은 **exit 5** — delist 먼저. `rm --app <id>` = 앱 전체 삭제(영구, `--yes`) |
| 조회 | `evenhub ls [<package_id>] [--channels] [--verbose]` | `--verbose`에 review·rejection 사유 포함 |
| 다운로드 | `evenhub download <version> -o f.ehpk` | fresh signed storage URL (cli/builds §download) |
| 리스팅 수정 | `evenhub update --name/--tagline/--description[--file]/--icon` | approved/published/심사 중이면 서버 거부 code **1022 → exit 7** (포털 리뷰 플로우로) |

- 중단된 업로드: draft(draft ID+hash)를 config dir `state.yaml`에 캐시, 30분·동일 identity면 재사용, `--new-draft`로 무시 가능 (cli/builds §Resuming).
- 아이콘 규칙: PNG ≤1MB, 정확히 **24×24**, 각 픽셀 투명 or `#F4F4F4`만, visible 픽셀은 완전한 2×2 블록 — 로컬 검증 실패 **exit 9**, 미전송 (cli/apps §Icon rules).
- 필드 한도(로컬 검증): name 1–20 / tagline 1–50 / description 1–2000 / changelog ≤500, 유니코드 코드포인트 기준 (cli/apps §Field limits).
- 알 수 없음: 리뷰 소요 SLA, 퍼블릭 스토어 노출 지연 — 공식 문서에 수치 없음 = **NOT_FOUND**.

## 4. 베타 설치 2조건 + 제출 전 테스트

근거: `docs/test/beta-testing` + `docs/ship/app-submission` §Final pre-submission.

- **"test version expired" = 두 조건 중 하나만 된 상태**: ① build가 `Beta` 태그(Builds 탭에서 Private 태그 클릭→Beta→Promote, 별도 distribute 버튼 없음) ② 테스터 행 `Status=Active`(초대 수락 완료; `Invited`는 설치 불가).
- Beta만이 퍼블리시와 동일 동작 + **글라스 메뉴 노출** + 잠금 생존. Local Testing(QR)은 WebView 백그라운드 사망, Private는 5분 못 버팀.
- 제출 전 5점 체크: ①`evenhub pack app.json dist -o x.ehpk -c` ②베타 설치 후 **폰 잠금 5분** 생존 ③루트 더블탭 → 시스템 종료 다이얼로그 + WebView 종료 ④Conversate 등 1st-party 앱 재기동 정상 ⑤프라이버시 정책이 선언 권한 전부 커버.
- 테스터 관리: `evenhub testers add a@b,c@d` / `testers rm`, CSV import(헤더 `email` 1열, ≤500행, 이미 Invited/Active는 재발송 없음, 10-초과 초대자는 배치 전체 거부) / portal Export CSV `{date}_{pkg}_beta.csv` (beta-testing §Moving a tester list).

## 5. 리뷰어 루브릭 = 리젝 원인 전체 목록

근거: `docs/ship/app-submission` §What reviewers check (전부 공식 명시).

**Manifest 리젝**: package_id 규격 위반 / edition≠202601 / name>20자 또는 "even" 포함(자동리젝) / version 비semver / min_sdk_version 누락 / entrypoint 미존재 / permissions key-value map / desc 범위 외 / **선언-미사용 권한** / **새 버전 changelog 비어 있음**.

**스토어 리스팅 리젝**: 아이콘 illegible(낙서·노이즈) / foreground·background 둘 중 하나라도 누락 / **아이콘·배경에 컬러**(mono/greyscale만) / 스크린샷이 실기 렌더와 불일치(시뮬레이터 캡처 사용) / 포털 표시명≠app.json name≠글라스 표시명 / 기존 앱 사칭·무허가 로고·키워드 스터핑.

**프라이버시**: 정책이 선언 권한 **전부** 커버 안 함 / 백엔드 도메인 불명.

**첫 실행(블랙스크린 금지)**: 설정 필요 시 안내 문구 없이 검은 화면 / 설정 미기억(`localStorage` 사용) / CORS 미설정을 Even 버그로 착각.

**잠금폰 동작**(리뷰어가 실제로 잠금 상태로 테스트): 잠금+앱 백그라운드 시 무한 스피너·블랙 / 코어 플로우가 글라스+링 입력만으로 완주 불가 / 롱태스크(타이머 등) 잠금 중 중단 / **2분 idle 후 프리즈·무한루프·크래시** / 언락→다른 앱→재잠금 시 세션 사망.

**종료/라이프사이클(자동리젝 다수)**: 루트 페이지 더블탭이 `bridge.shutDownPageContainer(1)` 호출 아님 — `0`(즉시종료) 불가, 커스텀 종료 UI 불가, 무응답 불가 / 유저 종료 확인 후 폰쪽 WebView 잔존 / 종료 후 다른 앱·1st-party(Conversate) 기동 불가.

**콘텐츠**: 의료 진단·금융 조언·긴급 라우팅(불가피하면 legal flag) / NSFW·혐오.

**릴리즈 노트**: locale별 1–3줄, 유저 관점 변경사항, 첫 버전은 "initial release" 대신 앱 설명, 핫픽스는 커밋명 대신 증상명.

**결정 통보**: `Approved`/`Rejected` 각각 이메일(`noreply@evenrealities.com`, 제목 고정 "You have an update on your Even Hub App Submission")+포털 inbox — 메일 본문엔 결과 없음, 포털에서 확인. 리젝 사유는 `evenhub ls <pkg> --verbose` 또는 포털.

## 6. 버저닝 (fix-forward)

근거: `docs/ship/app-submission` §Fix-forward + `docs/reference/versioning`.

- **Published 버전은 영구 불변**: manifest 수정·.ehpk 교체·롤백 전부 불가 → 더 높은 버전 퍼블리시만. 버그픽스=patch 범프, breaking=`min_sdk_version` 상향(구 펌웨어 유저는 이전 버전에 잔류), 실수 배포=no-op 상위 버전.
- `version`을 안 올리고 같은 번호 재업로드 → exit 4.
- SDK semver: 현재 0.x, 모든 릴리스가 `0.0.x` patch 범프(MINOR 미사용). deprecated API는 N+2에서 제거. production은 **exact pin**(`"0.0.16"`), tilde는 데모 전용, `latest`는 탐색 전용 (versioning §Pinning).
- `min_sdk_version` 상향은 **단방향** — 선제적 상향 금지(구 펌웨어 유저 이탈). `min_app_version`은 폰앱 floor이며 **플러그인 오픈 시점**에 로컬 체크(다운로드/업데이트 시점엔 체크 없음) (versioning §min_app_version).
- `edition` 범프 = 플랫폼 계약 변경(수년 단위), 자동 마이그레이션 없음.

## 7. 우리 repo 적용 메모 (local evidence)

- 대상 후보: `candidate-artifacts/g2-app-261103g2h` — app.json 스키마 PASS, `dist/`(index.html+assets) 존재, 기존 `.ehpk`(`g2-app-261103g2h.ehpk` 137,952B) 존재.
- preflight 실측(2026-11-04, `scripts/g2/evenhub_preflight.ps1 -ExpectSdkVer 0.0.16`): **PASS 13 / WARN 2 / FAIL 0 / INFO 8** — WARN = vendored SDK 0.0.10 minAppVersion 없음(§2), `--sdk-ver 0.0.16`과 설치 0.0.10 불일치. 로그: `data/agent-handoff/devin-g2k-evenhub-upload-guide-261104g2k/preflight.log`.
- 제출까지 남은 것(이 문서 범위 밖): SDK 0.0.16 bump+재벤더(quickref §6 dot 소유) → 빌드 → `pack --sdk-ver 0.0.16` → Codex 측 `evenhub create/upload`(로그인 필요, USER_LOGIN_NEEDED — `docs/kb/evenhub-cli-20261104.md`) → 베타 2조건 → 잠금 5분 → 포털 제출.
- whitelist의 localhost/사설IP(`127.0.0.1`, `localhost`, `182.228.190.57`)는 dev 전용 — 제출 리스팅 전 정리 여부는 dot 판단. network whitelist는 CORS 우회가 아니므로 abandonwareai.kro.kr 응답에 ACAO 필요(§1).

## 8. NOT_FOUND (공식 문서에 없음)

- 리뷰 소요 시간/SLA, 리젝 후 재제출 쿨다운, 퍼블릭 스토어 반영 지연 시간.
- `.ehpk` 내부 포맷 명세(압축 방식·서명) — 문서는 "번들" 수준만 기술.
- 베타 테스터 수 상한(app당), 동시 리뷰 중 버전 수.
- dev-portal URL 구조의 API 문서 — CLI/포털 UI 설명만 존재.
