---
title: G2 Even Hub 스토어 심사 요구사항 + 거절 사유 → 대응 표 — 우리 앱(G2 demo-1 App v0.2.0) 대조 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: G2
triggers: [even hub review, app submission, rejection, 거절, 심사, store listing, icon 24x24, screenshot, privacy policy, shutDownPageContainer, min_sdk_version 0.0.14, double-tap exit, g2-app-261103g2h, kr.abandonware.g2hub]
sources:
  - url: https://hub.evenrealities.com/docs/ship/app-submission
    note: 공식 App Submission & QA — 상태머신·Confirm 게이트·리뷰어 루브릭 전체·fix-forward (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/packaging
    note: 공식 Packaging & Deployment — app.json 필드 레퍼런스·min_app_version 자동유도 (Last updated 2026-08-29, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/apps
    note: 공식 CLI Apps — create/update 필드 한도·아이콘 24×24·#F4F4F4·2×2블록 규칙·exit 9 (자매 KB 2026-11-04-g2-evenhub-upload.md가 본문 확인, T1)
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — Beta 태그+Active tester 2조건·리뷰어가 베타로 설치 (자매 KB 확인, T1)
  - path: candidate-artifacts/g2-app-261103g2h/app.json
    note: 우리 실물 매니페스트 (T1-local)
  - path: candidate-artifacts/g2-app-261103g2h/src/main.ts
    note: 종료/입력 처리 실소스 (T1-local)
  - path: main/resources/static/assets/g2-hub/index.html
    note: 라이브 서빙 산출물 — title 표시명 (T1-local)
---

# G2 스토어 심사 요구사항 + 거절 사유 → 대응 표 (2026-11-04)

**TL;DR (Codex용, 한국어)**
1. 제출 Confirm은 스토어 리스팅(개발자 정보·스크린샷·권한 설명·아이콘) 완비 전까지 비활성 — 우리 앱은 **아이콘/배경 이미지·스크린샷·프라이버시 정책이 repo에 없음** = 현재 제출 불가 상태.
2. 리뷰어 루브릭은 매니페스트/리스팅/프라이버시/첫실행/잠금폰/종료/콘텐츠 7개 축 — 우리 소스는 더블탭→`shutDownPageContainer(1)`(main.ts:224-225)·localStorage 기억(main.ts:37)·name "G2 demo-1 App" ≤20자("Even" 미포함)으로 충족.
3. 최대 위험 = `min_sdk_version "0.0.10"` — 공식 floor는 `"0.0.14"`라 SDK bump(0.0.16) 없이 제출하면 매니페스트 단계 거절 위험; dot 소유 SDK bump 레인이 선행 필수.
4. 브리프가 주장한 package_id `kr.abandonware.g2hub`는 트리에 0건 — 실물 app.json은 `com.example.g2app261103g2h`(app.json:2); 포털 등록 ID와 소스가 다르면 표시명 불일치 리젝 → **확인 필요**.
5. 거절 사유 전체·업로드 절차는 `docs/kb/2026-11-04-g2-evenhub-upload.md` §3/§5 소유 — 이 문서는 "우리 앱 기준 통과/리스크 판정"만 담는다.

범위: `kr.abandonware.g2hub`/`com.example.g2app261103g2h` v0.2.0 "G2 demo-1 App"의 Even Hub **스토어 등록·심사** 기준. dev QR 사이드로드·시뮬레이터는 범위 밖(`g2-evenhub-local-testing-2026-11-04.md`).

## 1. 제출 전 필수 리스팅 (Confirm 게이트)

공식: 포털 Builds 태그 → Public → "Submit this build for review?"의 **Confirm이 리스팅 완비 전까지 비활성**. 필요 4종 [1]:

| 항목 | 규칙 | 우리 앱 상태 |
|---|---|---|
| 개발자 정보 | 포털 입력 | 확인 필요 (포털 계정 영역, repo 외) |
| 제품 스크린샷 | **실기 렌더와 일치** 필수 — 시뮬레이터 screenshot 함수로 캡처 권장 [1] | 자산 없음 → 준비 필요. 우리 576×288 캡처 경로: sim 9898 자동화(data/agent-handoff/devin-q16-render576-261104q16/glasses_sim.png 선례) |
| 권한 설명 | `desc` 1–300자, 선언=실사용 | app.json:12 `"desc": "Reach the demo-1 API for the auth QR card and chat sync answers"` — 충족 |
| 앱 아이콘 | PNG ≤1MB·정확히 **24×24**·각 픽셀 투명 or `#F4F4F4`만·visible 픽셀은 완전한 2×2 블록 — CLI 로컬 검증 실패 exit 9 [3] | **트리에 icon*.png 0건** → `evenhub create` 시 placeholder → 제출 전 `evenhub update --icon` 필수. foreground+background **둘 다** mono/greyscale [1] |

## 2. 거절 사유 → 우리 앱 판정 → 대응

| # | 거절 사유 (공식 루브릭 [1]) | 우리 앱 판정 | 증거 file:line | 대응 |
|---|---|---|---|---|
| R1 | package_id 형식 위반(소문자·숫자만, 세그먼트≥2, 소문자 시작, 하이픈·밑줄 금지) | **PASS(형식)** — 단 브리프의 `kr.abandonware.g2hub`와 실물 `com.example.g2app261103g2h` 불일치 | candidate-artifacts/g2-app-261103g2h/app.json:2 | 포털 등록 ID 확인 — 불일치면 소스 갱신 또는 재등록 (확인 필요) |
| R2 | name >20자 또는 "Even" 포함 → **자동 거절**(1st-party 사칭) | PASS — "G2 demo-1 App" 13자, Even 미포함 | app.json:4; 서빙 title 동일 main/resources/static/assets/g2-hub/index.html:6 | 없음 |
| R3 | 포털 표시명 ≠ app.json name ≠ 안경 표시명 | 부분 PASS — 소스/서빙 일치, 포털 측 미확인 | index.html:6 ↔ app.json:4 | 리스팅 표시명을 "G2 demo-1 App"로 통일 (확인 필요: 포털) |
| R4 | version 비semver / min_sdk_version 누락·floor 미달 — **공식 floor `"0.0.14"`** | **RISK** — `"0.0.10"` | app.json:5,7 | SDK 0.0.16 bump → 재빌드 → `pack --sdk-ver 0.0.16` (기존 dot 소유 레인, quickref §1) |
| R5 | edition ≠ "202601" | PASS | app.json:3 | 없음 |
| R6 | permissions가 key-value map / desc 범위 외 / 선언-미사용 | PASS — 객체 배열·desc 61자·network 실사용(auth QR+chat sync fetch) | app.json:9-24; src/auth-endpoint.js | 없음 |
| R7 | network whitelist에 리뷰어가 못 닿는 origin | **RISK** — `127.0.0.1`/`localhost`/사설IP `182.228.190.57` 8개 | app.json:15-22 | 제출 전 https://abandonwareai.kro.kr 만 남기고 정리 (기존 지적: upload KB §7, q16-manifest REPORT) |
| R8 | 아이콘 illegible/컬러/한쪽 누락 | **미비** — 자산 0건 | find: candidate-artifacts/g2-app-261103g2h/**/icon*.png 0 | 24×24 mono 아이콘+배경 제작 후 `evenhub update --icon` |
| R9 | 스크린샷이 실기 렌더와 불일치 | 미비 — 자산 0건 | (없음) | 시뮬레이터 screenshot으로 576×288 캡처 → 리스팅 첨부 |
| R10 | 프라이버시 정책이 선언 권한 전부 커버 안 함 / 백엔드 도메인 불명 | **미비** — repo에 프라이버시 정책 없음; 백엔드=abandonwareai.kro.kr | app.json:11-14 | network 권한+백엔드 도메인 명시한 정책 URL 준비 (호스팅 위치 확인 필요) |
| R11 | 첫 실행 블랙스크린 / 설정 미기억 | 소스상 PASS — auth QR 카드 안내, localStorage 설정 유지 | main.ts:37,212 `showAuthScreen(true)`; index.html:33 | 베타 실기 확인 NOT_RUN |
| R12 | whitelist를 CORS 우회로 오인 → 원격 ACAO 미설정 | 확인 필요 — API 응답에 `Access-Control-Allow-Origin` 필요 | app.json:14 + QR-05/06 (verified-facts) | 18180 응답 헤더 실측 후 부족하면 서버 ACAO 추가 |
| R13 | 잠금폰 백그라운드 사망·스피너·2분 idle 프리즈 | NOT_RUN — QR 사이드로드는 백그라운드 사망으로 검증 불가, **베타 빌드 필수** [1][4] | — | 베타 승격 후 폰 잠금 5분 생존 테스트 (업로드 KB §4 5점 체크) |
| R14 | 루트 더블탭이 `shutDownPageContainer(1)` 아님/커스텀 종료 UI/무응답 | 소스상 PASS — DOUBLE_CLICK → `shutDownPageContainer(1)`(시스템 확인 다이얼로그) | src/main.ts:220-226 | 베타 실기 확인 NOT_RUN |
| R15 | 종료 후 WebView 잔존·1st-party(Conversate) 기동 불가 | NOT_RUN | — | 베타에서 exit→Conversate 재기동 스모크 |
| R16 | 신규 버전 changelog 공백 / 릴리즈 노트 규격(로케일별 1–3줄, 사용자 관점) | 준비 필요 — supported_languages en+ko 2개 로케일 | app.json:26 | `evenhub upload -m`(≤500자) + 포털 노트 en/ko 각 1–3줄; 첫 버전은 "initial release" 대신 앱 설명 |
| R17 | 의료·금융·긴급 라우팅·NSFW 콘텐츠 | PASS — 채팅/QR 로그인 카드만 | dist 산출물 성격 | 없음 |
| R18 | .ehpk에 API 키 번들(공식 경고: published = 누구나 추출 가능) | 소스상 키 없음 — apiBase는 query/localStorage 해석 | src/g2/g2-app.js:19-20 | pack 전 dist grep 1회로 확정 권장 |

## 3. 심사 통보·재제출 규칙 [1]

- 결과 = 이메일 `noreply@evenrealities.com` (제목 고정 "You have an update on your Even Hub App Submission", 본문엔 결과 없음) + 포털 inbox. 리젝 노트는 포털/`evenhub ls <pkg> --verbose`.
- 리젝 → 수정 후 **더 높은 version**으로 재제출(fix-forward). Published는 manifest/.ehpk/롤백 전부 불가.
- 심사 중 `Cancel review`로 회수 가능; 리스팅 수정은 심사 중 서버 거부(1022/exit 7) [3].

## 4. 제출 순서 (우리 앱 기준 잔여 작업)

1. (선행, dot 소유) SDK 0.0.16 bump+재벤더 → `npm run build` → `evenhub pack app.json dist -o x.ehpk --sdk-ver 0.0.16 -c` — R4 해소.
2. app.json 정리: whitelist를 `https://abandonwareai.kro.kr`(+필요 LAN dev)로 축소 — R7 해소. package_id `kr.abandonware.g2hub` vs `com.example.g2app261103g2h` 확정 — R1 해소.
3. 아이콘(24×24 mono)+배경 제작 → `evenhub create <ehpk> --name "G2 demo-1 App" --tagline "…" --icon icon.png` — R8 해소.
4. 시뮬레이터 스크린샷 → 리스팅 첨부, 프라이버시 정책 URL 준비 — R9/R10 해소.
5. `promote --to beta` + Active tester → 폰 잠금 5분·더블탭 종료·Conversate 재기동 실기 확인 — R11/R13/R14/R15 해소.
6. 포털 리스팅 완비 → Submit for review (R16 노트 en/ko 준비).

## 5. NOT_RUN / 확인 필요

- 포털 실제 등록 package_id·리스팅 상태 — repo 외 정보, **확인 필요** (브리프의 `kr.abandonware.g2hub` 인-트리 근거 0건; app.json 실물은 com.example.g2app261103g2h).
- 심사 SLA·재제출 쿨다운·퍼블릭 반영 지연 — 공식 문서 수치 없음 (upload KB §8 동일 NOT_FOUND).
- 잠금폰 생존·종료 라이프사이클·스크린샷-실기 일치 — 전부 베타/실기 NOT_RUN.
- 백엔드 ACAO 헤더 실측 — 이번 런 미실시(라이브 API 상한 준수), R12 확인 필요.
- 프라이버시 정책 존재 여부 — repo 외(포털/호스팅), 확인 필요.

## 관련 KB (중복 기술 안 함 — 링크만)

- `docs/kb/2026-11-04-g2-evenhub-upload.md` — pack/upload/promote/상태머신·루브릭 원문·fix-forward 상세
- `docs/kb/2026-11-04-g2-appjson-manifest-versions.md` — 필드 레퍼런스·permissions 형식·whitelist 규칙·SDK 마이그레이션 표
- `docs/kb/g2-devmode-registration-checklist-2026-11-03.md` — 개발자 계정/CLI 로그인 REG-1..6 게이트 (스토어 등록의 계정 전제)
- `docs/kb/2026-11-04-g2-verified-facts.md` — SDK-04/05 whitelist·min_app_version 실측
- `docs/kb/g2-evenhub-local-testing-2026-11-04.md` — QR 사이드로드(리뷰와 무관, dev 전용)

웹: W1_AUTH · 검색 fetch 2회(공식 2 본문확인) + 자매KB본문확인 2 · 출처 6(T1 4, T1-local 3) · 모순 1건(브리프 package_id vs 실물 app.json → 확인 필요 표시)
