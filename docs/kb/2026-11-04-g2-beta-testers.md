---
title: G2 베타 테스터 운영 — 초대(포털/CLI/CSV)·7일 초대 만료·"test version expired" 두 조건·kr.abandonware.g2hub v0.2.0 체크리스트 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
triggers: [g2 beta testers, 테스터 추가, testers add, beta 초대, test version expired, 베타 만료, invitation expired, Testing group tab, Import CSV, --reinvite, kr.abandonware.g2hub, g2hub.ehpk, Beta tester, promote --to beta, exit 8, exit 9]
sources:
  - url: https://hub.evenrealities.com/docs/test/beta-testing
    note: 공식 Beta Testing — 두 조건(Beta 태그+Active)·단일 beta 슬롯·CSV ≤500·10-초과 초대 배치 거부·설치 경로 Me→Beta tester·5분 잠금 테스트 (Last updated 2026-10-09, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/cli/testers
    note: 공식 CLI Testers — testers/add/rm/--from/--reinvite 문법·상태표 Invited/Active/Rejected/Expired·초대 7일 만료·한도 거부 exit 8·잘못된 주소 exit 9 (Last updated 2026-10-20, 본문 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs/ship/app-submission
    note: 공식 Submission — 태그 상태기계 Private/Beta/Public/In Review·제출 포털 전용 (본문 확인은 자매 KB 2026-11-04-g2-evenhub-upload.md §3 경유, T1)
  - url: docs/kb/2026-11-04-g2-evenhub-upload.md
    note: 자매 KB — promote/delist/testers 명령표·베타 2조건·5점 체크·리뷰 루브릭 (verified 2026-11-04, repo)
  - url: docs/kb/evenhub-cli-20261104.md
    note: 자매 KB — DESKTOP evenhub-cli 0.2.0 실측·login 미실행=USER_LOGIN_NEEDED (verified 2026-11-04, repo)
---

# G2 베타 테스터 — 초대·제한·만료·운영 체크리스트 (2026-11-04)

**TL;DR (Codex용, 한국어)**
1. 우리 앱 = `kr.abandonware.g2hub` v0.2.0, `g2hub.ehpk` 빌드 완료 — 업로드·베타 배포는 `evenhub login`부터 아직 NOT_RUN(사용자 자격 필요).
2. 베타 설치 조건 2개가 동시에 충족돼야 함: 빌드 `Beta` 태그 + 테스터 `Active`. 하나만 되면 폰이 **"test version expired"**를 띄운다 — 시간 만료가 아니다.
3. 실제 시간 만료는 **초대장 7일**(무응답 → `Expired`, 재초대 가능). Beta 빌드 자체 TTL은 공식 문서에 수치 없음 = 확인 필요.
4. 테스터 추가: 포털 Testing group 탭 Add user / `evenhub testers add <mail>` / CSV `--from`(≤500행, 헤더 `email`). 앱당 평탄한 테스터 목록 1개·beta 슬롯 1개.
5. 한도 초과 시 서버가 **exit 8**로 거부(code/hint로 한도 vs rate-limit 구분), 잘못된 주소는 **exit 9** — 재시도 금지, 원인부터.

## 1. "test version expired" = 시간 만료가 아니라 조건 미충족 [1]

폰 앱이 띄우는 **"test version expired"**는 베타 설치에 필요한 두 조건 중 하나만 충족됐을 때의 고정 메시지다 [1]:

1. **빌드가 `Beta` 태그** — Builds 탭에서 빌드 행의 회색 `Private` 태그를 클릭 → `Beta` 선택 → **Promote to Beta**. 별도 distribute 버튼은 없고 태그 자체가 컨트롤이다. Beta build 섹션은 승격 전까지 숨겨져 있다 [1].
2. **테스터 `Status=Active`** — Testing group 탭에서 초대 → 상대가 초대 메일 수락. `Invited` 상태는 설치 불가 [1].

둘 다 갖추면 폰 앱 **Me → Beta tester**에 빌드가 뜨고 글라스 메뉴에도 등재된다 [1]. Beta만이 퍼블리시와 동일 동작(수명주기·잠금·종료 다이얼로그) — Private는 5분 잠금을 못 버티고 Local Testing(QR)은 잠금 즉시 사망 [1].

- 실제 **시간 기반 만료는 초대장뿐**: 무응답 초대는 **7일 후 `Expired`** [2].
- Beta 빌드 자체의 배포 TTL(예: N일 뒤 설치 불가)은 공식 문서에 수치 없음 = **확인 필요**. 현행 문서상 Beta는 promote 해제(`delist --from beta`) 전까지 유지되는 포인터 모델이다 [1][2].

## 2. 테스터 초대 방법 [1][2]

### 포털 (hub.evenrealities.com → 프로젝트)

- **Testing group** 탭 → **Add user** → 계정 이메일 → **Send invite**. 상대가 메일 링크 수락 → `Invited`→`Active` [1].
- 테스터 목록은 **앱당 평탄한 1개** — 두 번째 목록·이름 붙인 코호트·분할은 없다. 전원이 같은 beta 빌드를 받는다 [1].
- 다수 추가는 **Import CSV**(아래 §3) — Add user 옆에 Import/Export CSV 버튼 [1].

### CLI (같은 작업을 터미널에서)

```bash
evenhub testers                              # 로스터+상태 조회(--search/--package-id/--json)
evenhub testers add qa@example.com           # 1명
evenhub testers add "a@x.com,b@x.com"        # 여러 명 — 쉼표·세미콜론·줄바꿈 구분
evenhub testers add --from ./testers.csv     # 파일에서
evenhub testers add a@x.com --reinvite       # Invited 행에 새 초대 링크(구 링크 무효화)
evenhub testers rm qa@example.com            # 멤버십 제거 → 신규 베타 설치 자격 상실
```

- 각 명령은 현재 디렉터리 `app.json`의 `package_id`를 읽는다 — 우리 경우 `kr.abandonware.g2hub`. 다른 디렉터리면 `--package-id kr.abandonware.g2hub` [2].
- 이메일 **대소문자 보존**, 정확 중복 문자열만 제거 — 대소문자 변형은 별개 행으로 제출된다 [2].
- 기존 멤버십 처리: `Invited`=기본 skip(초대 유지) / `--reinvite`면 새 링크 발송+구 링크 무효 · `Active`=항상 skip(재발송 없음) · **`Rejected`/`Expired`=플래그 없이 재초대 제출** [2].
- 초대 상태 4종: `Invited`(응답 대기) / `Active`(수락, 설치 가능) / `Rejected`(거절) / **`Expired`(7일 무응답)** [2].

## 3. 제한·만료·CSV 규격 [1][2]

| 항목 | 값 | 출처 |
|---|---|---|
| 초대 유효기간 | **7일** — 무응답 시 `Expired`, 재초대 가능(플래그 불요) | [2] |
| 초대 한도 | 계정/앱 한도 존재 — 초과 시 서버 거부 **exit 8**; `code`/`message`/`hint`로 한도 vs rate-limit 구분. 반복 초대(`--reinvite` 포함)도 한도 집계 | [2] |
| 테스터당 동시 초대 상한 | **10개 초대 중인 주소**가 파일에 있으면 배치 전체 거부 + 해당 주소 명시 | [1] |
| CSV 크기 | 파일당 **≤500 주소** — 초과 시 분할 | [1] |
| CSV 형식 | UTF-8 1열, 헤더 `email` + 행당 1주소. 포털 Import는 헤더가 `email` 아니면 전송 전 거부; CLI `--from`은 헤더 선택·plain 줄도 허용(따옴표 셀·BOM 지원). 잘못된 주소 1개라도 **exit 9**로 배치 전체 무효 | [1][2] |
| Import 결과 분류 | To invite(신규+Rejected/Expired 재초대) / Skipped(파일 내 중복·기존 Invited/Active — 재발송 0) / Rejected rows(비이메일 행, 최대 50개 표시) | [1] |
| Export CSV | `{date}_{pkg}_beta.csv` — 전체 로스터 알파벳순, status 열 없음 → 다른 앱에 그대로 import 가능 | [1] |
| beta 슬롯 | **앱당 1개** — 두 번째 버전 promote 시 기존 beta 교체 | [1] |
| 앱당 테스터 수 상한 | 공식 문서에 수치 없음 = **확인 필요** (자매 KB §8 NOT_FOUND 동일) | [1] |

## 4. 우리 앱(kr.abandonware.g2hub v0.2.0) 운영 체크리스트

현재 상태(repo 실측): `g2hub.ehpk` 139,601B 빌드 완료·preflight PASS 14/WARN 1 (`data/agent-handoff/devin-g2pkg-261104/FOR_GROK.md:3-7`), manifest `package_id=kr.abandonware.g2hub`·`version=0.2.0`·whitelist=`https://abandonwareai.kro.kr` 1개 (`data/agent-handoff/devin-g2pkg-261104/app/app.json:2,5,14`). DESKTOP evenhub-cli 0.2.0 설치됨, **`evenhub login` 미실행 → 인증 필요 명령 전체 NOT_RUN** (`docs/kb/evenhub-cli-20261104.md:59-63`).

| # | 단계 | 명령/장소 | 완료 기준 |
|---|---|---|---|
| 1 | 로그인(사용자 자격, 대화형) | `evenhub login` → `evenhub self-check` | role 표시; 자격 파일 존재만 확인(값 열람 금지) |
| 2 | 첫 업로드 | `evenhub create g2hub.ehpk --name "G2 demo-1 App" --tagline "…" --icon icon.png` — 이후 버전은 `evenhub upload g2hub.ehpk -m "changelog ≤500자"` | `evenhub ls kr.abandonware.g2hub`에 Private build |
| 3 | 테스터 초대 | `evenhub testers add <본인 Even 계정 메일>` → 메일 수락 → 추가 테스터 동일 | `evenhub testers`에서 본인 `Active` |
| 4 | 베타 승격 | `evenhub promote 0.2.0 --to beta`(또는 포털 태그 클릭) | `evenhub ls …`의 `CHANNEL`에 `beta` |
| 5 | 폰 설치 | 폰 Even 앱 **Me → Beta tester** → Install | 글라스 메뉴에 "G2 demo-1 App" 등재 |
| 6 | 리뷰급 자가검증 | ①폰 잠금 5분 생존 ②루트 더블탭 → 시스템 종료 다이얼로그(`shutDownPageContainer(1)`) ③권한 거부 경로 ④Conversate 등 1st-party 재기동 ⑤부팅 직후 콘솔 에러 0 | 5점 전부 통과 |
| 7 | 운영 유지 | 초대 7일 경과 시 재초대; 명단 이동은 Export/Import CSV; beta 회수 `evenhub delist --from beta`; 버전 삭제 전 delist 필수 | — |

주의:
- **console 로그가 폰 Developer Mode 콘솔에 그대로 보인다** — 베타 설치도 reviewer-visible 경로라 비밀값 로깅 금지 [1]. 크래시 자동 리포트 없음 → 사라지면 콘솔 버퍼 즉시 확인 [1].
- 베타 설치는 **실제 설치** — `localStorage`/IndexedDB가 최종 사용자와 동일하게 지속. 깨끗한 상태가 필요하면 재설치/리셋 [1].
- 빌드 업데이트가 테스터에게 전파 안 되면 테스터 펌웨어 < `min_sdk_version` 요구치 — 우리 ehpk는 `--sdk-ver 0.0.10` 스탬프; 제출 전 0.0.16 bump는 자매 KB §7 참조 [1].
- 인증 커맨드가 exit 2 → 자격 만료/거부 = `evenhub login` 재실행(401/403/429 재시도 금지 규칙과 별개로 CLI 재로그인 절차) [자매 KB].

## 5. NOT_FOUND / 확인 필요

- **앱당 테스터 수 상한**(CSV 500은 파일 크기지 로스터 상한 아님), 동시 In Review 버전 수 — 공식 문서 수치 없음 [1][2].
- **Beta 빌드 배포 TTL** — 문서에 "N일 뒤 베타 만료" 규정 없음; "test version expired"는 §1의 조건 메시지일 뿐. 포털에서 빌드 행의 만료 표기를 실기로 확인 필요.
- 초대 메일 발신 지연·재발송 쿨다운 — 수치 없음. exit 8의 `hint`가 실전 분류 기준 [2].
- CLI `--from`과 포털 Import의 헤더 요구가 미세하게 다름(포털=`email` 헤더 필수, CLI=선택/plain 허용) — 운영 시 `email` 헤더 1열로 통일하면 양쪽 모두 안전 [1][2].

## repo 연결 (demo-1)

- 앱 소스(읽기 전용): `data/agent-handoff/devin-g2pkg-261104/app/` — 실제 배포용 manifest·`g2hub.ehpk`. `candidate-artifacts/g2-app-261103g2h/`는 원본 보존 사본(package_id `com.example.g2app261103g2h`, 업로드용이 아님).
- 라이브 페이지: `main/resources/static/assets/g2-hub/index.html:6` title "G2 demo-1 App" — 공개 `https://abandonwareai.kro.kr/assets/g2-hub/index.html` (QR-09 VERIFIED, `docs/kb/2026-11-04-g2-verified-facts.md:68`).
- 업로드·제출 상태기계·리뷰 루브릭·SDK bump 잔여분: `docs/kb/2026-11-04-g2-evenhub-upload.md` §3·§5·§7.
- QR/dev 런북·실패 매트릭스: `docs/kb/2026-11-04-g2-qr-devserve-packaging.md` 단계5·실패표.
- CLI 설치 실측·로그인 상태: `docs/kb/evenhub-cli-20261104.md`.

## 검증 상태

- VERIFIED(문서 본문): beta-testing(2026-10-09판)·cli/testers(2026-10-20판) 전문 — 두 조건·7일 초대 만료·exit 8/9·CSV ≤500·10초대 상한·beta 슬롯 1·Me→Beta tester·`--reinvite` 동작표.
- VERIFIED(repo): 우리 manifest package_id/version/whitelist(file:line 상기)·ehpk 크기·로그인 미실행 상태.
- NOT_RUN: `evenhub login`·`create/upload/promote/testers` 실행·포털 Testing group 실조작·실기 Beta 설치 — 사용자 자격 필요(USER_LOGIN_NEEDED).
- 문서 간 미세 차이 1건(§5 CSV 헤더)과 수치 부재 항목은 '확인 필요'로 표기 — 추측으로 채우지 않음.

웹: W1_AUTH · 검색 0+fetch 2 · 본문확인 2(T1 2) · 출처 5(T1 3, repo 2) · 모순 1건(CSV 헤더, 표기)
