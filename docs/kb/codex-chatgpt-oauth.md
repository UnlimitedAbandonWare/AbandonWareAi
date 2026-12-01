---
title: Codex CLI — ChatGPT OAuth 로그인, 토큰 갱신·만료 대처, 디바이스 코드(device auth) 흐름
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [codex login, codex oauth, chatgpt oauth, device auth, device code, 디바이스 코드, auth.json, refresh token, 리프레시 토큰, codex logout, codex login status, last_refresh, 401 refresh, 헤드리스 로그인, headless codex, CODEX_ACCESS_TOKEN, cli_auth_credentials_store]
sources:
  - url: https://learn.chatgpt.com/docs/auth
    note: OpenAI 공식 인증 문서 — 로그인 방식·자격증명 저장·헤드리스/디바이스 코드·SSH 폴백 (게시일 미표기, 본문 확인 2026-11-03)
  - url: https://learn.chatgpt.com/docs/auth/ci-cd-auth
    note: OpenAI 공식 CI/CD 인증 유지 가이드 — last_refresh ~8일 규칙, 401 refresh-and-retry, auth.json 시드/재시드 (게시일 미표기, 본문 확인 2026-11-03)
  - url: https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/manager.rs
    note: 오픈소스 클라이언트 소스 — refresh 엔드포인트(auth.openai.com/oauth/token), 만료/재사용/철회/계정불일치 오류 문자열 (본문 확인 2026-11-03)
  - url: https://github.com/openai/codex/issues/9253
    note: 공식 이슈 — 헤드리스에서 device code 강제 + 워크스페이스 admin 게이트 (2026-01-15 등록, closed/not-planned, 본문 확인 2026-11-03)
  - url: https://github.com/openai/codex/issues/2557
    note: 커뮤니티 이슈 — `codex logout`은 로컬 파일만 삭제, 서버측 토큰 무효화 아님; 디코딩된 JWT 수명 ~10일 관측 (T3, 2025-11 전후, 본문 확인 2026-11-03)
  - url: https://codex.danielvaughan.com/2026/04/01/codex-cli-authentication-flows-credential-management/
    note: 커뮤니티 정리 — device code 활성화 경로(개인 Settings→Security / 워크스페이스 Permissions) (T3, 2026-04-01 게시, 요약 기준)
  - url: https://openai-codex.mintlify.app/cli/login
    note: Codex CLI 문서 미러 — login 옵션 요약 (2026-11-03 접근 시 본문 fetch 404, 검색 스니펫만 확인 → 요약 기준)
---

# Codex CLI — ChatGPT OAuth

`codex login`은 두 축의 인증을 지원한다: **ChatGPT 계정 OAuth**(구독 플랜 크레딧 사용 — 이 프로젝트의 우선 경로, OAuth-first 정책과 일치)와 **API key / Codex access token**(종량제 또는 엔터프라이즈 자동화용). 로그인 결과는 `~/.codex/auth.json`(또는 OS 자격증명 저장소)에 캐시되고, CLI와 IDE 확장이 같은 캐시를 공유한다 — 한쪽에서 `codex logout`하면 다른 쪽도 다음 실행 때 재로그인이 필요하다 [learn.chatgpt.com/docs/auth].

## 로그인 방식

| 명령 | 방식 | 용도 |
|---|---|---|
| `codex login` | 브라우저 OAuth (localhost 콜백, 기본 `localhost:1455`) | 기본. GUI 있는 로컬 |
| `codex login --device-auth` | OAuth 디바이스 코드 (beta) | 헤드리스/SSH/컨테이너 — 사전 활성화 필요 |
| `codex login --with-api-key` | API key stdin 입력 | CI/프로그래매틱, 종량제 과금 |
| `codex login --with-access-token` | Codex access token stdin (env `CODEX_ACCESS_TOKEN`) | ChatGPT Enterprise 비대화형 자동화 |
| `codex login status` | 현재 인증 상태/방식 확인 | 점검 |
| `codex logout` | 로컬 캐시 삭제 | 서버측 무효화 아님(아래 참조) |

### 브라우저 흐름 (기본)

1. `codex login` 실행 → 로컬 로그인 서버가 임시/기본 포트(`localhost:1455`)에서 대기 → 브라우저가 ChatGPT 로그인 페이지로 열림.
2. 로그인 완료 후 브라우저가 localhost 콜백으로 자격증명을 CLI에 반환.
3. 토큰 번들(id/access/refresh)이 `auth.json` 또는 자격증명 저장소에 기록.

### 디바이스 코드 흐름 (`--device-auth`, beta)

- 헤드리스 환경에서 Codex는 디바이스 코드 흐름을 강제한다 — 별도 브라우저 옵션은 없다 [issue #9253].
- **사전 활성화 필수**: 개인 계정은 ChatGPT → Settings → Security → "Allow device code login"; 워크스페이스는 admin이 Workspace Settings → Permissions에서 활성화. 비활성 시 `Please contact your workspace admin to enable device code authentication`으로 실패 [learn.chatgpt.com/docs/auth, issue #9253].
- 흐름: CLI가 URL + 일회성 코드 출력(예: `chatgpt.com/activate` — 빌드에 따라 `auth.openai.com/device`로 보이는 사례도 보고됨, URL은 CLI 출력을 그대로 사용) → 아무 기기 브라우저에서 URL 열고 코드 입력·로그인 → CLI가 토큰 수령.
- 디바이스 코드가 막힌 헤드리스 폴백: ① 브라우저 가능한 머신에서 `codex login` 후 `~/.codex/auth.json`을 대상 머신 같은 경로로 복사, ② `ssh -L 1455:localhost:1455 user@remote`로 콜백 터널링 후 표준 브라우저 로그인.

## 자격증명 저장

- 기본 경로: `~/.codex/auth.json` (평문 — 액세스 토큰 포함, 비밀번호급 취급. 커밋·티켓·채팅 붙여넣기 금지).
- `cli_auth_credentials_store` = `file | keyring | auto | ephemeral`: keyring은 OS 자격증명 저장소, auto는 keyring 실패 시 file 폴백, ephemeral은 메모리 전용.
- `auth.json` 핵심 필드: `auth_mode` (`"chatgpt"`), `tokens.id_token/access_token/refresh_token`, `last_refresh`.
- 관리자 강제: `forced_login_method = "chatgpt"|"api"`, `forced_chatgpt_workspace_id` — 불일치 자격증명이면 Codex가 로그아웃 후 종료.

## 토큰 갱신(refresh) 메커니즘

- **자동 갱신**: ChatGPT 세션은 사용 중 만료 전 자동 갱신 — 활성 세션은 보통 재로그인 불필요 [auth 문서].
- **stale 규칙**: `last_refresh`가 약 **8일** 이상이면 실행 전 토큰 번들을 갱신하고 새 토큰+`last_refresh`를 `auth.json`에 다시 쓴다 [ci-cd-auth].
- **401 회복**: 요청이 `401`을 받으면 내장 refresh-and-retry 경로가 동작 [ci-cd-auth].
- **갱신 엔드포인트**: `https://auth.openai.com/oauth/token` (env `CODEX_REFRESH_TOKEN_URL_OVERRIDE`로 오버라이드 가능), revoke는 `https://auth.openai.com/oauth/revoke` [manager.rs].
- **리프레시 토큰 로테이션**: 갱신 시 refresh 토큰도 교체된다 — 같은 `auth.json` 사본을 **여러 머신/동시 잡에서 공유하면** 먼저 돌린 쪽이 토큰을 회전시켜 나머지가 `refresh token was already used`로 깨진다. 러너/직렬 잡당 파일 1개 원칙 [ci-cd-auth, issue #2557].

## 만료·무효화 대처

- 재로그인 필요 오류 문자열(manager.rs): `refresh token has expired` / `was already used` / `was revoked` / 계정 불일치(`logged out or signed in to another account`) → 모두 `codex logout` 후 `codex login` 재수행.
- `codex logout`은 **로컬 `auth.json`만 삭제** — 서버측 토큰 무효화가 아니다. 복사본이 남아 있으면 만료 전까지 계속 동작할 수 있음 [issue #2557].
- 커뮤니티 관측(T3): 발급 JWT 수명 ~10일; ChatGPT 웹 "Log out of all devices"가 refresh 토큰을 무효화하는 사례 보고 [issue #2557]. 공식 명문 문서에는 액세스 토큰 TTL이 없음 → 정확한 TTL은 **미확인(추정)**.
- CI/지속 러너: `auth.json`을 한 번 시드 → Codex 실행 시 자동 갱신 → **갱신된 파일을 그대로 보존**(매 실행 시드로 덮어쓰면 갱신분을 버림). refresh가 더 이상 안 되면 신뢰 머신에서 `codex login` 후 재시드 [ci-cd-auth].
- 키링 저장소면 file 모드로 전환해야 파일 복사 패턴이 통한다.

## 진단·예외

- `codex login` 직접 실행 시 `codex-login.log`가 로그 디렉터리에 생긴다 — 브라우저/디바이스 코드 실패 디버깅용.
- 회사 TLS 프록시/사설 CA: `CODEX_CA_CERTIFICATE`(미설정 시 `SSL_CERT_FILE` 폴백).
- workload identity가 선택된 프로세스 환경에서는 `codex login`/`logout`이 거부된다.

## demo-1 적용 메모

- 비용 정책상 OAuth(`chatgpt-oauth:*`) 경로가 paid API보다 우선 — ChatGPT 로그인 세션 건강이 곧 OAuth 레인 가용성이다.
- 이 체크아웃의 실측 검증(실제 `codex login`/갱신 동작 관찰): **NOT_RUN** — 본 문서는 웹 문서 조사 결과이며, HOLD 규칙상 `auth.json`/토큰 값은 읽지 않았다(경로·필드명만 기록).

## 출처 요약

- T1(공식): learn.chatgpt.com auth + ci-cd-auth, openai/codex 소스·이슈 트래커
- T3(커뮤니티): danielvaughan KB, issue #2557의 토큰 수명 관측 — "확인됨" 표시 없는 수치는 추정으로 간주

웹: W3_TECH · 검색 4회 · 본문확인 4 · 출처 7(T1 4) · 모순 있음(device-code URL 빌드별 상이, TTL 비공식)
