---
title: Tailscale Serve/Funnel — 폰에서 PC 앱 접근, serve 명령, HTTPS 인증서, Funnel 차이, Windows 주의점
verified_at: 2026-11-03
review_by: 2027-02-01
importance: high
triggers: [tailscale serve, tailscale funnel, 테일스케일, serve --bg, ts.net, MagicDNS, HTTPS 인증서, 폰에서 PC 접근, tailnet, funnel vs serve, unattended mode, tailscale cert, 100.x, tailscaled]
sources:
  - url: https://tailscale.com/docs/features/tailscale-serve
    note: 공식 Serve 기능 문서 — 동작·identity 헤더·제한 (Last validated 2026-01-20, 본문 확인 2026-11-03, T1)
  - url: https://tailscale.com/docs/reference/tailscale-cli/serve
    note: 공식 CLI 레퍼런스 — 플래그·서브커맨드·타겟 형식·off/reset (Last validated 2026-01-26, 본문 확인 2026-11-03, T1)
  - url: https://tailscale.com/docs/features/tailscale-funnel
    note: 공식 Funnel 기능 문서 — 요구사항·포트 제한·릴레이 구조 (Last validated 2026-01-20, 본문 확인 2026-11-03, T1)
  - url: https://tailscale.com/docs/how-to/set-up-https-certificates
    note: 공식 HTTPS 활성화 문서 — MagicDNS·Let's Encrypt·CT ledger·갱신 (Last validated 2025-12-10, 본문 확인 2026-11-03, T1)
  - url: https://tailscale.com/docs/reference/examples/serve
    note: 공식 Serve 예제 — Windows는 sudo 대신 관리자 터미널, --bg 지속 (검색 인용 기준, 접근 2026-11-03, T1)
  - url: https://tailscale.com/docs/reference/tailscaled
    note: 공식 tailscaled 문서 — Windows 서비스명·tailscaled-env.txt (검색 인용 기준, 접근 2026-11-03, T1)
  - url: https://tailscale.com/docs/how-to/run-unattended
    note: 공식 unattended mode 문서 — Windows 전용, 로그아웃 후에도 tailnet 유지 (검색 인용 기준, 접근 2026-11-03, T1)
  - url: https://tailscale.com/blog/reintroducing-serve-funnel
    note: 공식 블로그 — v1.52 CLI 재설계 배경, serve/funnel 한 줄 비교 (T2, 게시일 미확인, 접근 2026-11-03)
  - url: https://www.ssdnodes.com/learn/tailscale-serve-command-cheat-sheet
    note: T3 치트시트 — "--bg는 tailscaled 상태에 저장돼 재부팅·down/up 후에도 유지" (T3, 게시일 미확인, 접근 2026-11-03)
  - url: local://desktop-m5nov6k
    note: 이 PC 실측 2026-11-03 — tailscale 1.104.4, `tailscale serve status` 활성 설정, tailscale status 피어 목록
---

# Tailscale Serve / Funnel

`tailscale serve` = 로컬 서비스를 **tailnet 내부**에만 HTTPS로 노출(리버스 프록시). `tailscale funnel` = 같은 것을 **공인 인터넷**에 노출. 폰에서 PC 앱에 접근하는 용도라면 둘 다 같은 tailnet이므로 **Serve가 정답** — 공개 노출 없이 `https://<pc>.<tailnet>.ts.net`으로 접근한다 [1][3].

## 폰 → PC 앱 접근 (권장 절차)

```powershell
# PC (관리자 터미널 권장, sudo 없음) — 앱이 127.0.0.1:18180에서 돌고 있을 때
tailscale serve --bg 18180
# 출력: https://desktop-m5nov6k.tail267b52.ts.net  |-- / proxy http://127.0.0.1:18180
```

1. PC에서 `tailscale serve --bg <앱포트>` → tailnet 전용 HTTPS URL 발급
2. 폰에 Tailscale 앱 설치 → **같은 tailnet 계정**으로 로그인·연결(`tailscale status`에 폰이 보여야 함)
3. 폰 브라우저에서 `https://<pc이름>.<tailnet>.ts.net` 오픈 — 공인 CA 인증서라 경고 없음
4. 종료: `tailscale serve status`로 확인 후 `tailscale serve --https=443 off`

- 앱은 `127.0.0.1`에만 바인딩해도 된다 — 수신은 tailscaled가 tailnet 인터페이스에서 하고 localhost로 프록시. LAN/공인 NIC 노출이 없고, serve의 identity 헤더를 인증에 쓸 때도 localhost-only가 공식 권장이다 [1][2].
- **이 PC 실측(2026-11-03)**: Tailscale **1.104.4**, `tailscale serve status`에 `https://desktop-m5nov6k.tail267b52.ts.net:8443 (tailnet only) → http://127.0.0.1:18791` 활성. 폰 `a-z-fold6`(Android, 100.76.27.117)이 같은 tailnet에 등재 — 폰→PC 경로는 이미 존재. 폰 브라우저 실접속은 NOT_RUN.

## `tailscale serve` 명령

```
tailscale serve [flags] <target> [off]
```

- 기본 동작: `--https=443` 리버스 프록시 → `https://<machine>.<tailnet>.ts.net`. 프록시 대상은 **`http://127.0.0.1`만 지원** [2]
- **타겟 형식**: 포트(`3000`), 부분 URL(`localhost:3000`), 전체 URL(`https://localhost:8443` = 유효 인증서 백엔드, `https+insecure://localhost:8443` = 자가서명 무시, `tcp://localhost:22`), 절대경로 파일/디렉터리, `text:"Hello"` 정적 응답 [2]
- 서브커맨드: `status [--json]`, `reset`(설정 전체 삭제), `drain`/`advertise`/`get-config`/`set-config`(Services용) [2]

| 플래그 | 의미 |
|---|---|
| `--https=<port>` | HTTPS 리스너 포트(기본 443 — URL에 포트 생략 가능) |
| `--http=<port>` | HTTP 리스너 — `http://<machine>` 단축 MagicDNS 이름으로 접근 |
| `--set-path=<path>` | 마운트 경로(기본 `/`), 여러 경로 동시 서빙 가능 |
| `--tcp` / `--tls-terminated-tcp` | TCP 포워더(SSH·RDP 등 비-HTTP), 후자는 TLS 종료 후 전달 |
| `--bg` | 백그라운드 지속 — 없으면 포그라운드 세션(Ctrl+C/터미널 종료 시 해제) |
| `--yes` | 대화형 프롬프트 없이 적용 |
| `--service=<vip>` | Tailscale Service의 가상 IP로 서빙 |
| `--proxy-protocol=<1|2>` | PROXY 프로토콜로 원본 IP/포트 전달 |
| `--accept-app-caps` | 요청자의 app capability를 헤더로 전달(v1.92+) |

- **해제**: `off`는 켤 때 쓴 플래그를 그대로 반복(타겟은 생략 가능). `tailscale serve --https=8443 off` / 전체 초기화는 `tailscale serve reset`. `off` 전에 `status`로 포트·경로 확인 [2].
- **지속성**: `--bg`는 설정을 tailscaled 상태에 기록 — 세션 종료 후 유지되고, T3 가이드 2건은 재부팅·`tailscale down/up` 후에도 유지된다고 기술(공식 문서에는 "세션 종료 후에도 유지"까지만 명시 — 재부팅 지속은 T3 근거) [5][9].
- **identity 헤더**(Serve 전용, Funnel에는 없음): 백엔드에 `Tailscale-User-Login`/`Tailscale-User-Name`/`Tailscale-User-Profile-Pic` 자동 부여 — 요청자의 tailnet 로그인 식별. 스푸핑 방지로 유입 요청의 동명 헤더는 제거. tagged device 트래픽에는 미부여 [1].
- tailnet ACL이 그대로 적용 — 장비 공유(share) 받은 외부 사용자도 허용 시 identity 헤더가 채워진다 [1].
- CLI는 클라이언트 **v1.52**에서 재설계됨 — 구버전 예제(`tailscale serve https / ...`)와 문법이 다르다 [1][8].

## HTTPS 인증서

- 사전 조건: tailnet에 **MagicDNS + HTTPS Certificates 활성화**(admin console → DNS). 미설정 상태로 `tailscale serve`를 치면 동의 웹페이지로 안내해 자동 활성화 흐름을 띄운다 [1][4].
- 인증서는 **Let's Encrypt**가 `*.ts.net`에 대해 DNS-01 챌린지로 발급 — 개인키·ACME 계정키는 로컬에만 저장, Tailscale 서버는 못 본다. serve가 데몬 내부에서 자동 프로비저닝·종단하므로 사용자가 파일을 다룰 일이 없다 [4].
- 파일로 뽑는 `tailscale cert`는 90일 만료 + **수동 갱신 책임**. 데몬 관리(serve 등) 인증서는 자동 갱신 [4].
- **CT 공개 원장 주의**: 발급된 FQDN(`<machine>.<tailnet>.ts.net`)이 Certificate Transparency 공개 원장에 기록 — 머신 이름은 노출되므로 민감한 이름이면 먼저 rename. tailnet 이름은 랜덤형(`yak-bebop.ts.net`)으로 바꿔 조직명 노출을 피할 수 있다 [4].
- Let's Encrypt 레이트리밋 — 과도한 재발급 요청 시 최대 ~34시간 대기 [4].
- 인증서 상태 확인: admin console Machines → 장비 → TLS certificate(클라이언트 v1.56+) [4].

## Serve vs Funnel

| | `tailscale serve` | `tailscale funnel` |
|---|---|---|
| 도달 범위 | tailnet 내부만 | 공인 인터넷 전체(Tailscale 없는 상대도) |
| 인증서/HTTPS | 필요 | 필요 + tailnet policy에 `nodeAttrs: funnel` 필요(CLI가 자동 추가) |
| 리스닝 포트 | 임의(443 기본, 8443 등 자유) | **443/8443/10000만** |
| identity 헤더 | 부여됨 | 없음 |
| 구조 | 디바이스 직결 | Funnel relay 경유 TCP 프록시 — PC의 IP는 숨겨지고 릴레이는 복호화 못 함(TLS 종단은 내 디바이스) |
| 대역폭 | 제한 없음 | 설정 불가한 대역폭 제한 있음 |
| 상태 | 베타 표기 없음(기능 페이지) | **beta**, 전 플랜 |
| 용도 | 폰↔PC·팀 내부 공유 | 외부 공개 데모·웹훅 테스트 |

- 같은 포트에 serve와 funnel을 동시에 걸 수 없다 — 마지막으로 설정한 쪽이 이긴다(serve면 완전 private, funnel이면 완전 public) [1][3].
- 문서 모순 메모: Serve 페이지는 "Funnel is enabled by default", Funnel 페이지는 "disabled by default"로 표기가 엇갈림 — 실제 게이트는 tailnet policy의 `nodeAttrs: funnel` 존재 여부로 읽는 게 안전(추정) [1][3].
- v1.38.3+, CLI 구동 가능 플랫폼 필요. macOS는 오픈소스 변형만 파일/디렉터리 서빙 가능(Windows에는 해당 제한 없음) [3].

## Windows 주의점

- `sudo` 없음 — **관리자 터미널**(Win+X → Terminal (Admin))에서 `tailscale serve` 실행 [5].
- CLI = `tailscale.exe`. 이 PC 실측: `C:\Program Files\Tailscale\tailscale.exe`가 PATH에 등록돼 `tailscale`로 바로 호출됨(v1.104.4). PATH 없으면 전체 경로로 호출.
- 데몬 = Windows 서비스 **"Tailscale"**(`net stop/start Tailscale`). 데몬용 env는 `C:\ProgramData\Tailscale\tailscaled-env.txt`에 기록 후 서비스 재시작으로 적용 [6].
- **Unattended mode(Windows 전용, 로그아웃 대비 필수급)**: 기본적으로 Tailscale은 사용자 로그인 세션 안에서 돌아 로그아웃/재부팅 시 끊긴다. 잠금화면 상태의 PC에 폰에서 접속하려면 트레이 → Preferences → **Run unattended** 또는 `tailscale set --unattended=true` [7].
- 파일/디렉터리 서빙은 Windows 경로 그대로: `tailscale serve c:\tmp\public` [5].
- 앱을 `127.0.0.1`에만 바인딩하면 serve가 프록시하므로 앱 포트용 Windows 인바운드 방화벽 규칙이 필요 없는 구조(추정 — 이 PC는 :8443 serve가 활성이나 규칙 유무는 미점검).
- 폰 핫스팟/다른 Wi-Fi에서도 동작 — tailnet은 LAN 무관하게 도달(LAN 불필요가 tailscale 방식의 핵심).

## 검증 상태

- 본문 확인(T1): serve/funnel 기능 페이지·serve CLI 레퍼런스·HTTPS 설정 문서 — 2026-11-03 웹 페치.
- 로컬 실측: `tailscale version` 1.104.4, `tailscale serve status` 활성(:8443→18791), `tailscale status`에 Android 폰 피어 — 이 PC에서 실행(읽기 전용).
- NOT_RUN: 폰 브라우저에서의 실제 ts.net URL 접속, `tailscale cert` 수동 발급·갱신, funnel 실노출, unattended mode 토글, 재부팅 후 --bg 자동 복원.
- 모순 있음: Funnel 기본 활성/비활성 표기(위 표 메모).

웹: W3_TECH · 검색 4회 · 본문확인 4(T1) · 출처 10(T1 7 + 로컬 1) · 모순 있음
