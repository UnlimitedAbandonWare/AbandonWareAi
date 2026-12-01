<!-- moved-from: AGENTS.md L67-L72 sha256=2dadacd648d4feaf7a575f0366d8c7db565798adbfe6879ed313d51525c73662 movedAt=2026-10-04T02:47:32.936911+00:00 -->
<!-- BEGIN DEMO1-DB-AGENT-SSOT -->
## Local DB agent entry (lmsdb file H2)
- SSOT `scripts/db_agent.py` (run from root): `status|tables|schema|get-user|verify-admin|query|apply|upsert-admin`; `scripts/db-agent.ps1` is a thin wrapper with the same exits 0/2/3/4/5. Skill `$demo1-db-agent-cli`; cheatsheet `docs/DB_AGENT_CHEATSHEET.md`; py/ps1 entry table `docs/diagnostics/db-vibe-auto-dx-20260928/README.md`.
- exit 3 `locked` = the Start-RAG JVM holds `lmsdb.mv.db` — an answer, not a failure: never kill the server or delete the file; reads use `--via auto` live fallback, writes need `--dry-run` then `--i-mean-it`+`--allow-tables` or user approval.
- `MODE=MariaDB` is H2 compat, not a MariaDB server (`smoke_agent_mariadb_*` is a separate explicit lane). Secrets env-only (`LMS_LOCAL_ADMIN_PASSWORD`/`LMS_DB_*`); output masks hashes.
- DB 값 보기 = `python -B scripts/db_agent.py preset nova-focus|lens-settings|counts` 또는 `query --via auto --sql "SELECT ..."`; .env·수동 JSON 파싱 불필요, 비밀값은 스크립트 내부에서만 읽고 출력하지 않는다.
- 읽기 명령은 결과를 `var/db-agent/runs/<ts>-<cmd>.json`(UTF-8)에 자동 저장하고 stdout JSON에 `savedTo`를 넣는다(`--out`/`--no-save`/`--ascii` 지원); 파일이 잠겨도 live ok면 `status`는 `readable:true`·`readVia:live-http`를 보고한다(exit 3 계약 유지).
<!-- END DEMO1-DB-AGENT-SSOT -->
