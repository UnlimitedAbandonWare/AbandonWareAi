---
title: evenhub-cli 설치·버전·help 실측 (2026-11-04, DESKTOP npm global)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: medium
triggers: [evenhub-cli, evenhub, @evenrealities/evenhub-cli, npm i -g evenhub, evenhub --version, evenhub --help, evenhub login, USER_LOGIN_NEEDED, ehpk, G2 CLI]
sources:
  - url: https://www.npmjs.com/package/@evenrealities/evenhub-cli
    note: npm 레지스트리 — v0.2.0, publisher carson.zhu@evenrealities.com, UNLICENSED (registry 응답 확인 2026-11-04, T1)
  - url: https://hub.evenrealities.com/docs
    note: 공식 Even Hub 문서 홈 — CLI 문서 상세는 evenhub-sdk-devqr.md 참조 (T1)
---

# evenhub-cli — 로컬 설치 실측 (2026-11-04)

Devin dispatch lane B `evenhubcli` 검증 기록. 대상 호스트 = 이 체크아웃의
Windows 데스크톱 (Node v24.13.0, npm 11.6.2).

## 설치 (VERIFIED)

- `npm i -g evenhub-cli` → **E404**. 무스코프 이름은 레지스트리에 없음.
  정식 패키지는 스코프드: `@evenrealities/evenhub-cli`.
- `npm i -g @evenrealities/evenhub-cli` → **added 1 package in 1s** (exit 0).
- `npm ls -g` 확인: `@evenrealities/evenhub-cli@0.2.0`.
- shim: `C:\Users\nninn\AppData\Roaming\npm\evenhub.ps1` (cmd shim도 동일 dir).

## `evenhub --version` (VERIFIED)

```
0.2.0
```

## `evenhub --help` (VERIFIED, 출력 head)

```
Usage: evenhub [options] [command]

EvenHub CLI

Options:
  -V, --version                        output the version number
  --json                               Output one JSON object; prompts and
                                       diagnostics go to stderr
  --completion-fish|bash|zsh           completion scripts
  -h, --help                           display help for command
```

전체 명령 목록(help.txt 보존본 기준): `login`, `init`, `pack <manifest>
<project>`, `qr`, `self-check`, `create <file.ehpk>`, `upload <file.ehpk>`,
`update`, `ls [package_id]`, `promote <version>`, `delist`, `testers`,
`rm [version]`, `download <version>`, `logout`.

- `pack`은 app.json+빌드 폴더 → `.ehpk`; `create`는 신규 앱+초기 Draft,
  `upload`는 기존 앱 새 버전, `promote`는 beta 배정(공개 publishing은 portal).
- 전체 원문: `data/agent-handoff/evenhubcli-20261104/help.txt`.

## 로그인 상태

- `evenhub login` **미실행 → USER_LOGIN_NEEDED**. 사용자 자격(폰 앱 계정과
  동일한 Even Realities 계정) 필요, dispatch 규칙상 자격 입력 불가.
- `evenhub self-check`(계정/role/namespace 표시)도 로그인 선행 필요로
  NOT_RUN. 인증이 필요한 하위 명령(create/upload/promote/testers 등) 전체
  NOT_RUN — 로그인 후 별도 검증.

## 기존 KB와의 관계

- 기능 스펙(qr 옵션표·사이드로드·Prototype mode)은
  `docs/kb/evenhub-sdk-devqr.md`(verified 2026-11-03), SDK/캔버스 계약은
  `docs/kb/EVEN-G2-SDK-20261104.md`(verified 2026-11-04)가 SSOT. 이 문서는
  **로컬 설치·바이너리 동작의 실측 증거**만 담는다.
- npm registry SSOT 재확인: CLI latest = 0.2.0 (2026-10-20 게시).

## 검증 상태

- VERIFIED: scoped 패키지 설치, `--version`=0.2.0, `--help` 전체 캡처,
  npm-ls 등록, shim 경로.
- NOT_RUN: `evenhub login`·`self-check`·인증 필요 하위 명령(USER_LOGIN_NEEDED),
  `init`/`qr`/`pack` 실행(프로젝트·dev 서버 없음).
- FAILED 없음: 무스코프 `evenhub-cli` 404는 패키지명 착오 — scoped로 해결.

증거: `data/agent-handoff/evenhubcli-20261104/` (version.txt, help.txt,
npm-ls.txt, REPORT.md, FOR_GROK.md)
