---
name: agy-db-and-triage
description: >-
  Use for demo-1 local DB reads/writes (lmsdb file H2, db_agent.py) plus one
  bounded triage CLI for repo search/slice, test-command sieving, port
  inspection, and non-interactive .bat runs (codex_triage_cli.py).
  Port of demo1-db-agent-cli + demo1-safe-search-triage · DB 조회/트리아지
---

# DB + 안전 트리아지 (Grok 포트)

## A. DB — `scripts/db_agent.py` (SSOT)

`scripts/db-agent.ps1`은 같은 명령면·exit 계약의 thin wrapper. 전체 명령 목록은 `docs/DB_AGENT_CHEATSHEET.md`. Project Root에서 실행:

```
python -B scripts/db_agent.py status | tables | schema | get-user | verify-admin | query | apply | upsert-admin
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/db-agent.ps1 -Action LockProbe|VerifyAdmin|UpsertAdmin|Query|TableExists|Count
```

모든 명령은 stdout에 정확히 하나의 JSON 문서 — grep이 아니라 파싱한다. Exit codes: `0` ok | `2` usage/denied | `3` locked | `4` missing tools/db file | `5` verify or row missing.

### Presets (SELECT only, .env 불필요)

```
python -B scripts/db_agent.py preset nova-focus|lens-settings|counts [--include-test] [--out F | --no-save | --ascii]
```

`nova-focus`는 `nova_focus_profile.settings_json`의 `answerSelection.mode/modelId/executionTarget/fallbackAllowed`를 행별 파싱하고 `GET /api/chat/models`와 대조(`pinned_model_not_in_catalog` warning). 결과는 UTF-8 JSON으로 `var/db-agent/runs/`에 자동 저장 + `savedTo` 출력.

### 두 DB 레인 — 혼동 금지

- (A) 기본: file H2 `var/meta-display-db/lmsdb`. JDBC URL의 `MODE=MariaDB`는 H2 호환 플래그이며 MariaDB 서버가 아니다. 모든 vibe DB 작업은 레인 A.
- (B) `scripts/smoke_agent_mariadb_*`는 별도 실제 MariaDB — 작업이 그 프로필을 명시할 때만. 레인 B 도구를 레인 A 파일에 향하게 하지 않는다.

### Lock playbook (exit 3 / `"reason":"locked"`)

Locked = 실행 중 Start-RAG JVM이 `lmsdb.mv.db`를 잡고 있다는 **답**이며 실패가 아니다:

- 서버를 kill/restart하거나 `lmsdb.mv.db`를 삭제해 잠금을 풀지 않는다.
- 읽기: Start-RAG 유지; `--via auto`(기본)가 live HTTP 레인으로 폴백. `--via file`은 의도된 오프라인 작업용 JDBC-only.
- 쓰기: `apply --dry-run` 먼저; 실제 쓰기는 `--i-mean-it`(`--allow-tables a,b` 범위 지정) 또는 명시적 사용자 승인. 잠금 상태에서 `upsert-admin --via auto`는 guarded live upsert 엔드포인트로 라우팅 — 의도된 경로다.
- DB status probe를 추가해도 non-blocking: exit 3은 soft warning JSON, 게이트 아님.

### Write & secret guards

- 기본은 SELECT(`query`); DDL/DML은 `apply --dry-run` → `--i-mean-it` + `--allow-tables`.
- Admin 계정은 `upsert-admin`만(내부적으로 `create-local-admin.ps1` 래핑); 평행 JDBC 스크립트 금지.
- Secrets는 env로만(`LMS_LOCAL_ADMIN_PASSWORD`, `LMS_DB_USER`, `LMS_DB_PASSWORD`, admin token envs) — argv 금지. 출력은 password/hash 컬럼을 prefix로 마스킹; plaintext password나 full hash 출력 금지.

### Headless calls

- PowerShell 엔트리는 `-NoProfile -ExecutionPolicy Bypass` 필요.
- `Verify-RAG.bat` / `Status-RAG.bat` / `Debug-RAG.bat`는 `AWX_AGENT=1`이면 pause 없이 JSON 하나 출력.
- `python -B scripts/search_decision_query.py decision|runtime-status`는 provider 호출 없는 search dry-run.

## B. 트리아지 — `scripts/codex_triage_cli.py`

Raw `rg`/PowerShell/`.bat`는 cp949 파싱 오류·`pause` 행·100KB+ stdout 폭발을 만든다. 이 CLI 하나가 기존 가드 도구 4개를 감싸 출력 상한·시크릿 차단·타임아웃을 강제한다.

```powershell
python -B scripts/codex_triage_cli.py search --pattern <re> --path docs --max-lines 40
python -B scripts/codex_triage_cli.py slice --file scripts/codex_triage_cli.py --start 1 --end 40
python -B scripts/codex_triage_cli.py sieve --log-dir var/vibe-runs -- <test/build command>
python -B scripts/codex_triage_cli.py sieve --dry-run -- <command>   # 계획만
python -B scripts/codex_triage_cli.py ports                          # LISTEN 포트
python -B scripts/codex_triage_cli.py ports who-owns 18180           # 포트 소유주
python -B scripts/codex_triage_cli.py bat verify --dry-run           # BAT 계획만
python -B scripts/codex_triage_cli.py bat <alias|file.bat> --json    # non-interactive
```

- `search`/`slice` → `codex_safe_search.py`(build·var·`.env*`·auth.json 자동 제외, rg exit 1 = exit 0, `--json` 지원).
- `sieve` → `vibe_test_sieve.py`(첫 에러 라인 우선, 전체 로그 `var/vibe-runs/`, exit code 보존, timeout=124).
- `ports` → `agent_proc_inspect.py` 자식(액션 생략 시 `ports`; `who-owns|tree|doctor|loops|deadpid` 통과).
- `bat` → `dot_bat_run.py` 자식(anti-pause env, alias recipe, per-bat timeout).
- triage 소유 플래그: `--max-lines`(stdout 상한, 기본 200, 하드 2000), `--outer-timeout`(기본 120/900). `bat`의 `--timeout`·`--dry-run`·`--json`은 delegate 그대로 전달.

## Do not

- `.env*`·auth.json·`.secrets`·`*.pem`·`*.key`·`id_*` 내용은 slice/search가 자체 차단한다 — 우회 시도 금지.
- `bat`로 Start-RAG/Close-RAG 계열 실행은 상위 브리프 권한 있을 때만; 읽기 전용 작업은 `--dry-run`까지만.
- 무제한 출력 금지: 하드 상한 lines=2000 / bytes=256KB.
- 401/403/429는 재시도 없이 그 호출 중단. exit code를 임의로 0으로 바꾸지 않는다.
