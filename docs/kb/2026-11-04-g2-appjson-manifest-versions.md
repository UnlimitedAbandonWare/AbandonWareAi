---
title: G2 Even Hub app.json 매니페스트 필드 레퍼런스 — 필수/선택·permissions·network whitelist·아이콘·pack 검증 + SDK 0.0.10(vendored)→0.0.16 마이그레이션 표
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [app.json, even hub manifest, package_id, edition 202601, min_app_version, min_sdk_version, entrypoint, permissions network whitelist, supported_languages, evenhub pack, ehpk, g2 app icon, tagline description changelog, sdk 0.0.10 0.0.16 migration, g2-app-261103g2h]
sources:
  - url: https://hub.evenrealities.com/docs/ship/packaging
    note: 공식 Packaging & Deployment — app.json 전체 필드 표·permissions 객체 형식·pack 인자·min_app_version 자동 유도·검증 에러 표 (Last updated 2026-08-29, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/app-submission
    note: 공식 App Submission & QA — 리뷰어 매니페스트 루브릭(name 'Even' 금지·권한 실사용·changelog), 아이콘/배경 mono 전용, Published 불변성 (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/build/networking
    note: 공식 Networking — whitelist는 origin 단위 전체 기술(bare hostname/와일드카드 불가), whitelist≠CORS, 서버 CORS 최소 헤더 (Last updated 2026-06-11, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/first-app
    note: 공식 Your First App — 최소 매니페스트 예시·필드 노트(min_sdk_version = 설치 SDK와 일치, min_app_version 생략 의도) (검색 요약 기준, 접근 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/reference/glossary
    note: 공식 Glossary — package_id 영구 불변·edition=플랫폼 계약 버전·.ehpk 포맷 정의 (검색 요약 기준, 접근 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/get-started/quickstart/templates
    note: 공식 Templates — app.json에 package_id/name/description/permissions 편집, `public/icon.png` 24x24 greyscale 앱 아이콘 (검색 요약 기준, 접근 2026-11-04, T1)
  - url: https://www.npmjs.com/package/@evenrealities/even_hub_sdk
    note: npm 레지스트리 — latest 0.0.16(2026-09-24), minAppVersion 2.2.10 (기존 KB 재확인값, T1)
---

# app.json 매니페스트 필드 레퍼런스 + SDK 0.0.10→0.0.16 마이그레이션

스코프: **app.json 매니페스트 스키마와 pack 검증만** 다룬다. SDK API 표면 델타
(textColor/zOrderIndex/long-press/shim)는 `docs/kb/g2-sdk-version-contract-2026-11-03.md`
소유 — 여기서는 링크만. QR 사이드로드 플로우는 `docs/kb/evenhub-sdk-devqr.md` +
`docs/kb/g2-evenhub-local-testing-2026-11-04.md`.

## 1. 필드 레퍼런스 (공식 `evenhub init` 템플릿 기준) [1]

| 필드 | 타입 | 필수 | 규칙 |
|---|---|---|---|
| `package_id` | string | **예** | reverse-domain, 세그먼트 ≥2, 각 세그먼트는 소문자로 시작 + 소문자/숫자만, 하이픈·밑줄·대문자 금지. 발행 후 영구 불변 [5] |
| `edition` | string | **예** | 현재 `"202601"` 고정 (플랫폼 계약 버전) [1][5] |
| `name` | string | **예** | ≤20자. 제출 루브릭: "Even" 문자열 포함 시 자동 거부(1st-party 사칭) [1][2] |
| `version` | string | **예** | 3분할 semver `x.y.z`, `v` 접두·프리릴리스 금지 [1][2] |
| `min_app_version` | string | 선택 | pack 시 SDK 버전에서 자동 유도(CLI 0.1.14+). 직접 선언 = 더 엄격한 floor 고정; CLI는 `max(선언값, SDK floor)` 스탬프, 소스 app.json은 안 고침 [1] |
| `min_sdk_version` | string | **예** | 설치한 SDK와 일치(`npm list @evenrealities/even_hub_sdk`) [1][4] |
| `entrypoint` | string | **예** | 빌드 폴더 기준 HTML 진입 파일 경로. `dist/index.html` 실존 필요 — 없으면 `Entrypoint file not found` [1] |
| `permissions` | array | **예** | 객체 배열, 빈 `[]` 허용. 문자열 배열·키-값 맵은 검증 실패 (§2) [1][2] |
| `supported_languages` | array | **예** | 허용 코드: `en, de, fr, es, it, zh, ja, ko` [1] |

문서에 보이는 비필수 키: `description`, `tagline`(name 20자 초과분은 여기로 — pack 에러 힌트에 등장) [1], `changelog`(신규 버전 제출 시 비어 있으면 안 됨 — 포털/제출 단계 값) [2].

## 2. permissions 형식 — 객체 배열, 맵/문자열 배열 아님 [1][2]

| 키 | 타입 | 필수 | 비고 |
|---|---|---|---|
| `name` | string | 예 | `network`·`location`·`g2-microphone`·`phone-microphone`·`album`·`camera` 중 하나 |
| `desc` | string | 예 | 사람이 읽는 사유, 1–300자 |
| `whitelist` | string[] | `network`만 | 허용 도메인(origin) 목록, 생략 시 `[]` |

- **실사용 매핑**(리뷰어가 코드와 대조, 미사용 권한 flag): `location`→`getAppLocation`/`startAppLocationUpdates`, `album`→`pickImageFromAlbum`, `camera`→`captureImageFromCamera`, `g2-microphone`→`audioControl(true, AudioInputSource.Glasses)`, `phone-microphone`→`audioControl(true, AudioInputSource.Phone)` [2].
- 권한 없으면 `[]`로 둔다 [1][4].

## 3. network whitelist 규칙 [3]

- 항목 = **origin 하나씩 전체 기술** (`https://api.example.com`). bare hostname·와일드카드 미지원. 포트 포함 origin(`http://127.0.0.1:18180`)도 문법상 origin 형식.
- `http://`는 LAN dev 서버용 — 프로덕션은 HTTPS.
- **whitelist ≠ CORS 면제** (2개 게이트): ① whitelist에 없는 도메인은 Even 앱이 요청 자체를 차단(트래픽 0) ② 브라우저 CORS는 별도 — 원격이 `Access-Control-Allow-Origin` 반환 필요. 빈 whitelist = 아웃바운드 전면 차단 [3].
- QR 사이드로드(dev 미리보기)는 권한 프롬프트·manifest 검증을 커버하지 않음 — pack/Beta에서만 실효 [기존 KB `evenhub-sdk-devqr.md`].

## 4. 아이콘·비주얼 에셋 — app.json 필드가 아님

- app.json에 아이콘 키 없음. 템플릿 규약: **`public/icon.png` = 24×24 greyscale** [6].
- 제출 루브릭: foreground+background 둘 다 제공, **monochrome/greyscale만** — 컬러 자산 거부, legible 필수 [2].
- 스토어 표시명은 app.json `name` 및 안경 표시명과 일치해야 함 [2].

## 5. pack 타임 동작 + 검증 에러 [1]

- `evenhub pack app.json dist -o app.ehpk`; `-c/--check`(package_id 가용성), `--no-ignore`, `--sdk-ver <ver>`, `--enforce-manual-version`(로컬 전용, 제출 불가).
- `min_app_version` 자동 유도: SDK **0.0.13부터** npm 메타에 `minAppVersion` 게시 → CLI가 조회해 .ehpk에 스탬프. 그 이전 SDK + 오프라인 = CLI 번들 fallback 맵(모르는 버전은 기본 floor). `--sdk-ver` 생략 시 npm `latest` 기준 → **번들 SDK와 불일치 가능 → 항상 `--sdk-ver` 명시 권장**.
- 선언 `min_app_version` < SDK floor → 경고 후 floor로 스탬프(빌드는 됨). > floor → 유지.
- 검증 에러 요약: `Invalid package id`(형식), `name: must be 20 characters or fewer`, `version: must be in x.y.z format`, `min_sdk_version: expected string, received undefined`(필수 누락), `SDK version not published on npm`(--sdk-ver 오기), `permissions: each permission must be an object`(§2), `supported_languages: invalid language`, `Entrypoint file not found`, `Project folder not found` [1].

## 6. 리포 실측 대조 (file:line)

| 파일 | 상태 | 메모 |
|---|---|---|
| `candidate-artifacts/g2-hello-261103/app.json:1-11` | **유효(최소형)** | 9필드 전부 선언 — `min_app_version: "2.0.0"`(line 6, 선택 필드라 유효하나 pack 시 CLI가 더 높은 SDK floor로 덮어씀), `permissions: []` (line 9) |
| `candidate-artifacts/g2-app-261103g2g/app.json:9` | **스키마 위반** | `"permissions": ["network"]` = 문자열 배열 → pack 시 `each permission must be an object` 실패 예상. sdkfacts F23("whitelist schema detail unverified") 해소: whitelist는 network permission **객체 내부 키** (§2) |
| `candidate-artifacts/g2-app-261103g2h/app.json:9-25` | 유효(객체 형태) | name+desc+whitelist 10개 origin (lines 13-22). 단 `127.0.0.1`/`localhost` origin 6개는 폰에서 도달 불가(제거 또는 dev 전용 표기 권장 — QR payload 규칙과 동일 논리); line 6 `min_app_version: 2.2.10`은 vendored 0.0.10 기준 stricter pin → CLI는 높은 쪽 유지 |

- vendored SDK 확인: `candidate-artifacts/g2-app-261103g2h/node_modules/@evenrealities/even_hub_sdk/package.json:3` = `"version": "0.0.10"`; dep 선언 `package.json` `"^0.0.10"`, CLI devDep `^0.1.12`, sim `^0.7.2`.
- 세 파일 모두 `edition: "202601"`, `entrypoint: "index.html"`, `min_sdk_version: "0.0.10"` — vendored와 일치.

## 7. SDK 0.0.10(vendored) → 0.0.16 마이그레이션 표 (매니페스트 관점)

| 항목 | 0.0.10 (현 vendored) | 0.0.16 (npm latest) | 마이그레이션 액션 |
|---|---|---|---|
| `min_sdk_version` | `"0.0.10"` | `"0.0.16"` | 설치 SDK와 일치시켜 갱신 [1][4] |
| `min_app_version` 유도 | npm `minAppVersion` 필드 이전(0.0.13부터 게시) → CLI 번들 맵 폴백 | npm floor **2.2.10** 자동 스탬프 | 선언값 유지 가능(≥floor이면 그대로) [1] |
| pack 명령 | `evenhub pack app.json dist` | `... --sdk-ver 0.0.16` | latest drift 방지용 명시 pin 권장 [1] |
| CLI 버전 | `^0.1.12` devDep | 0.2.0 current | 자동 유도는 0.1.14+ — g2h devDep 갱신 필요 [1][기존 KB] |
| permissions 형태 | g2g 문자열 배열 = pack 실패 | 객체 배열 필수 | g2g → g2h 형태로 변환 (§2) |
| API 표면 델타 | — | textColor/zOrderIndex/menu/long-press/타이머 수정 | `docs/kb/g2-sdk-version-contract-2026-11-03.md` §2 (중복 기술 안 함) |

## 8. NOT_RUN / 확인 필요

- `evenhub pack` 로컬 미실행 — g2g 실패·g2h 통과는 스키마 대조 추정(이번 세션 pack NOT_RUN).
- whitelist origin의 포트·path 포함 여부는 origin 정의상 유효로 읽으나 실기/ehpk 검증 미확인.
- `description`/`tagline`/`changelog`의 pack-시점 스키마 상태(필수 여부)는 제출 루브릭에서만 확인 — pack 검증 표에는 없음.
- 실기 제출·Beta 플로우 전체 NOT_RUN(리서치 문서 작업).

## Codex/DOT가 결정할 것

- g2g app.json permissions 객체 형태로 수정할지(다음 pack 전 필수).
- g2h whitelist의 loopback origin 정리(제거 vs dev 주석) 및 min_app_version 2.2.10 유지 여부.
- SDK 0.0.16 실제 bump+재벤더는 기존 결정대로 dot 소유 apply 레인.

웹: W3_TECH · 검색 1회+fetch 3 · 본문확인 3(T1) · 출처 7(T1) · 모순 없음(리포 g2g 위반 1건 발견)
