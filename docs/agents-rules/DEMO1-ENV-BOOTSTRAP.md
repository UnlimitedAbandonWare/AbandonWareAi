# 환경 bootstrap doctor

확인일 2026-10-11. 현재 계약은 Python 3.9 이상, Java 17, Gradle 8.7,
Spring Boot 3.3.4, LangChain4j 1.0.1이다. 설치된 런타임과 소스 계약은
다른 증거이므로 제품 기동 성공으로 해석하지 않는다.

```powershell
python -B scripts/envboot/doctor.py check --fast
python -B scripts/envboot/doctor.py check --json
python -B scripts/envboot/doctor.py report
python -B scripts/envboot/doctor.py fix --only report-folder
python -B scripts/envboot/doctor.py check --network --only tls --json
```

필요 목록은 `configs/envboot.yaml`의 49개 항목이다. JSON은 YAML 1.2의
부분집합이며 bootstrap 시 PyYAML 설치가 필요 없다. 각 항목은 검사 종류,
중요도, 소스 file:line, 필요한 버전 하한, 수동 조치를 가진다.
기본 `check`와 `report`는 파일·서비스를 변경하지 않는다. 인간용 요약은 stderr,
마지막 stdout 줄은 UTF-8 JSON이다. exit 0=PASS, 1=FAIL, 2=WARN이다.
NOT_RUN은 PASS에 합산하지 않는다. 기본 전체 probe 예산은 30초,
`--fast`는 BLOCKER 9개에 4초 probe 예산을 사용한다.

`scripts/agent_preflight.py`는 기존 collect 결과에 `envboot` 필드를 붙인다.
doctor subprocess 제한은 5초이며 WARN 모드이므로 기존 preflight 종료
계약을 바꾸지 않는다. doctor가 없거나 실패해도 그 결과를 기록한다.
doctor 결과의 PASS는 build/runtime/browser/provider 성공을 뜻하지 않는다.

자동 수리는 `var/envboot` 폴더 생성과 명시적 `--install`의
`uv tool install pytest` / `uv tool install ruff`뿐이다. 설치는 각각 60초로
제한하며 설치 후 다시 검사한다. 다른 도구는 report의 수동 명령을 사용한다.
관리자 권한, 사용자 PATH 변경, 서비스 등록, 방화벽, Caddy 수정,
모델 다운로드, 제품 소스 수정, 서버 재시작을 자동으로 수행하지 않는다.
수리 경로가 링크로 다른 폴더를 가리키면 거부한다.

버전 명령은 코드 allowlist에 제한된다. 상대 경로와 해석된 최종 경로를
모두 검사하여 루트 탈출, `.env*`, `.secrets`, 로컬 비밀 설정과 키 파일을
읽지 않는다. 기본 실행은 환경변수의 이름 존재 여부만 확인한다. 활성 YAML의 기본값
없는 `${NAME}`에서 이름만 수집하고 `.env`는 파일 존재 여부만 본다.
기본 자격 증명 유효성은 `CREDENTIAL_VALIDITY_NOT_PROBED` / NOT_RUN이며,
provider 조회/재시도/비밀값 읽기는 0이다.

자격 증명 읽기가 명시적으로 허용된 경우에만 전체 `check`/`report`에
`--provider-credentials --only openai` 또는 `--only gemini`를 추가한다.
이 옵션은 기존 apikit credential 이름과 Process scope만 읽고, 기존 HTTP 전송과
오류 분류를 재사용하여 모델 목록 GET을 제공자당 한 번만 보낸다.
`--fast`/`fix`와 함께 쓰면 거부한다. 기본 검사와 공개 TLS 옵션은 이 경로를 열지 않는다.
401/403은 BLOCKER, 429와 네트워크/응답 형식 실패는 WARN이며 재시도하지 않는다.
누락·dummy·충돌은 NOT_RUN/미전송이고 실제 시도와 선택한 credential 값 읽기 횟수를 기록한다.
인증된 metadata PASS는 생성 성공이나 사용 가능한 잔액을 증명하지 않는다.

`--only gateway`는 credits GET 한 번에 제한되고 기존 Jev 기간/예산 게이트와
ledger를 보존한다. 게이트 거부는 NOT_RUN이며 기간을 자동 연장하지 않는다.
게이트를 통과한 실제 전송만 기존 ledger에 기록하므로 이 opt-in 경로는 기본 read-only
검사와 다르다. ledger 저장 실패는 별도 필드로 남겨 401/403 판정을 덮어쓰지 않는다.
Naver/Brave의 기존 check는 검색 쿼터를 사용하므로 이 옵션에서도 NOT_RUN/미전송이다.
공유 apikit transport의 proxy 설정은 유지하며, CLI의 전체 User/Machine 환경이나
`.secrets` 로더는 호출하지 않는다. 응답/headers/key 길이/hash/tail은 출력하지 않는다.

포트 연결은 서비스·인증 증거가 아니다. health는 리디렉션 없이 HTTP 200과
`status=UP`을 확인한다. Ollama 목록은 생성 성공을 증명하지 않는다.
TLS는 `--network`를 명시할 때만 기존 read-only 인증서 helper를 사용한다.
lease와 live-test 상태는 요약만 읽고 다른 세션의 lease나 런타임을 조작하지 않는다.
Git 위생 항목은 추적된 비밀 경로와 ignore 규칙만 검사한다. gitleaks의
staged/history 검사와 결과 판정은 별도이며 이름 검사 PASS로 대체하지 않는다.

회귀 검증은 저장소 toolbelt 가상환경을 사용한다.

```powershell
& tools/toolbelt/.venv/Scripts/python.exe -B -m unittest scripts.test_envboot_doctor scripts.test_agent_preflight scripts.test_tb_toolbelt scripts.test_tls_cert_watch scripts.test_live_test_window
ruff check scripts/envboot/doctor.py scripts/test_envboot_doctor.py scripts/test_agent_preflight.py
```

84개 관련 테스트, Java compile 관찰, 공식 제공자 규격과 미검증 경계는
[완료 감사 보고서](../codex/ENVBOOT_COMPLETION_AUDIT_20261011.md)에 있다.
처음 구현 단계의 74개 테스트와 브라우저 관찰은
[초기 작업 보고서](../../data/agent-handoff/codex-autonomy/codex-env-bootstrap-20261011/EVIDENCE.md)에 있다.
체크를 늘릴 때는 기존 probe를 사용하고, 임의 shell 명령이나 제품 서비스
계층을 추가하지 않는다. 소스·버전·소유권이 바뀌면 해당 근거를 다시 확인한다.
