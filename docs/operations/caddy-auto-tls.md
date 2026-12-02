# Caddy 자동 TLS 운영

공개 HTTPS는 Caddy가 인증서를 자동 발급·갱신하는 형식이 기본이다. 수동 인증서를 정기적으로 받을 필요가 없다. 확인 기준: 2026-10-11, 설치된 Caddy 2.11.4, Windows PowerShell 5.1.

```text
공개 HTTPS :443 → Caddy (ACME 자동 발급·갱신) → 127.0.0.1:18180 /chat
Start-RAG → HTTPS 옵트인 확인 → 기존 Caddy 재사용/기동 → 인증서 감시 1회
Status-RAG / Verify-RAG → 로컬 TLS + 도메인 SNI로 인증서 읽기 (저장소 경로에 독립적)
```

설정은 `%LOCALAPPDATA%\AbandonWareAI\optional-https\abandonwareai.kro.kr`, 인증서는 기본 `%APPDATA%\Caddy`에 있다. 키와 저장소를 삭제하거나 직접 교체하지 않는다. 일반 `install`은 자동 Caddyfile을 설치하고 기동하지 않는다. 자동 설치를 다시 실행해도 자동 형식이 유지된다. 수동 설정을 자동으로 바꿀 때는 `-ReplaceExisting`이 필요하다. Start-RAG는 `AWX_OPTIONAL_HTTPS_ENABLED`의 Process 값을 우선하며, 없으면 User 값을 따른다. 비활성 사용자는 기존 RAG만 실행한다.

**읽기 전용 확인 명령 3개** (프로젝트 루트에서):

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -Mode status
python -B scripts\tls_cert_watch.py --domain abandonwareai.kro.kr --json --read-only
python -B C:\Users\nninn\grokbot-tools\caddy-tls\tls_probe.py abandonwareai.kro.kr --json
```

출력: 발급처, 만료 UTC, 남은 일수, 자동 갱신 모드, 발급 시각, 마지막 **갱신 관측** 시각. 최초 관측에서는 마지막 갱신을 `unknown`으로 표시한다. 발급 시각을 갱신 성공으로 단정하지 않는다. Status/Verify의 headless 모드는 기존 stdout JSON 하나를 유지하고 TLS 한 줄을 stderr에 표시한다.

**갱신 감시(PLUS)**: 21일 미만 WARN, 7일 미만 FAIL. 감시 exit는 0 정상 / 1 경고 / 2 실패 / 3 관측 불가. 연결 실패·손상된 이력은 정상으로 처리하지 않는다. 기본 30일 갱신 창과 24시간 유예가 지난 뒤 저장된 지문과 같으면 `RENEWAL_STUCK`을 표시한다. 이 값은 운영상 의심 신호이며 Caddy/CA 로그로 원인을 확인한다. Caddy의 실제 갱신은 인증서 수명 비율과 CA ARI에 따라 달라질 수 있다. 다른 수명은 `--renewal-days`로 기준을 바꾼다.

Start-RAG는 부팅 시 `data/tls-watch/<domain>-<port>.json`에 공개 인증서 관측을 한 번 기록한다. Status/Verify는 이 이력을 읽기만 한다. 독립 감시는 `--state-file data/tls-watch/abandonwareai.kro.kr-443.json`을 지정해 실행한다. `--read-only`를 붙이면 기록하지 않는다. 시스템 작업 스케줄러는 새로 만들지 않는다. 감시를 끄려면 독립 감시 호출과 Start-RAG의 `-RecordTlsObservation` 상태 호출만 제거한다. Caddy 자동 갱신은 계속된다. Verify에서는 HTTPS를 켠 경우의 인증서 실패/관측 불가만 검증 실패에 반영한다.

**실패 시 복구 3단계** (`-Mode recovery`는 아래 순서와 사유 코드만 출력하고 아무것도 적용하지 않는다):

1. `ACME_LOG_REVIEW_REQUIRED`: Caddy stderr/로그에서 obtain/renew 원문 오류와 DNS·challenge·rate limit을 확인한다. 이 변경 후 새로 기동한 인스턴스는 설치 경로의 `logs/caddy.stderr.log`에 기록한다. 현재 실행 중 인스턴스에는 소급 적용하지 않는다. 반복 강제 발급은 하지 않는다.
2. `ACME_RATE_LIMITED_CHECK_ZEROSSL` / `ZEROSSL_FALLBACK_CHECK`: Let's Encrypt 실패 후 기본 ZeroSSL 대체 발급 시도와 결과를 로그에서 확인한다. ZeroSSL 문자열만으로 발급 성공을 단정하지 않고, 서빙 발급처를 다시 확인한다.
3. `MANUAL_BACKUP_TEMPORARY`: 유효한 기존 PEM 백업으로 임시 설치한다. 아래 명령은 fullchain.pem/private.key가 있는 백업 디렉터리를 사용하며 도메인·만료·키 짝을 검증한다. ZIP 백업은 `-ManualCert -BundlePath <기존 ZIP>`도 가능하다. 설치 후 적용을 위한 운영 재기동은 별도 권한이 필요하다. 이번 작업에서는 실행하지 않았다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -ManualCert -BackupPemDirectory <기존-백업-디렉터리> -ReplaceExisting
# 자동 형식으로 돌아오는 설치 명령 (실행 중 설정을 바꾸므로 이번 작업에서는 실행 금지)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\domain_optional_https.ps1 -ReplaceExisting
```

80번 포트의 외부 접근/리다이렉트는 별도 Devin 레인이다. 이 작업에서는 방화벽·공유기·Cloudflare를 변경하지 않는다. TLS-ALPN은 443을 사용한다. HTTP 리다이렉트의 실제 외부 도달성은 별도 검증이 필요하다.

공식 근거: [자동 HTTPS·발급처 폴백](https://caddyserver.com/docs/automatic-https), [갱신 비율과 ARI](https://caddyserver.com/docs/caddyfile/options#renewal-window-ratio), [저장소·XDG 경로](https://caddyserver.com/docs/conventions#data-directory). 설치 버전에 맞춰 확인했으며 실제 발급·재발급 없이 테스트는 임시 XDG 저장소와 합성 인증서를 사용한다.
