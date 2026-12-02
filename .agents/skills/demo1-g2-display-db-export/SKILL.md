---
name: demo1-g2-display-db-export
description: "Use for shared read-only G2 Display DB context (never live-JDBC H2) · G2 DB 익스포트"
status: "draft (New Bot/Devin 2026-11-03), dot ratifies"
---

# demo1-g2-display-db-export

status: draft (New Bot/Devin 2026-11-03), dot ratifies — 미러 원본 `demo1-meta-display-db-export`. Even Realities G2 전용이다: Meta의 store·포트·endpoint·env를 G2 근거로 쓰지 않고, G2 근거를 Meta 판정에 쓰지 않는다.

## Why
G2 Display durable store(계획 — **apply 시 확정, 추정**)는 Meta와 분리된 file H2다:
`var/g2-display-db/lmsdb.mv.db` (profile `g2-display`, `application-g2-display.yml`).
2026-11-03 기준 `application-g2-display.yml`·G2 DB 파일·export 스크립트·live endpoint는 **전부 미존재(사실 — ABSENT 확인)**. G2-Display full-stack product는 future brief다. 존재하지 않는 산출물을 PASS 근거로 기록하지 않는다 — 미생성 단계는 NOT_RUN이다.

Agents must **not** attach JDBC to the G2 H2 file while the G2 server holds the lock — and must never open Meta's `var/meta-display-db/lmsdb.mv.db` for G2 evidence.
Two safe read lanes exist once the G2 store lands; pick per server state:

- **Server down** → `snapshot` / `export` copies the file and converts to
  `export.sqlite` + `csv/` + `schema.sql` under
  `var/g2-display-db/export/<runId>/`.
- **Server up** → `live` lane hits read-only G2 admin endpoint
  `/api/internal/db/g2` (tables / columns / query) — the G2 counterpart any
  agent can call directly with the admin token header.

Shared agent context for Display state is a **read-only** surface, not live
mutators.

## Boundary (G2 전용 네임스페이스)
- Port: **18790** — G2 lane 단일 포트(port-lane SSOT `devin-g2c-port-261103g2c`, dot lease pending). Meta band 18180–18182·Meta BAT·`*-Meta-Display.bat`은 절대 사용 금지.
- Store vs run dir: `var/g2-display-db/`(DB+exports, 추정)와 `var/g2-display/`(런처 run dir — `.g2-runtime` 중첩, port-lane SSOT)는 다른 경로다. 런타임 lock/state를 DB export 안에 두지 않는다.
- Geometry context: 576×288 px per eye · mono green 4bpp/16 levels(`G2_576x288_MONO16` SSOT). `640x400`·`G2_640x400_MONO`·컬러 가정은 폐기값 — 관측하면 policy-conflict로 기록한다.
- 어디에도 `meta` 키·경로·`awx.meta.*`·`/api/internal/db/meta`·`META_DB_ADMIN_TOKEN`을 재사용하지 않는다. localStorage/설정 키는 `g2.display.*`·`awx.g2.*`(skills-a 네임스페이스 지도와 정렬).

## Do
1. Project root: `C:\AbandonWare\demo-1\demo-1\src`
2. Status / offline snapshot — script **planned**: `scripts/g2_display_db_export.py`(미생성, apply 시 확정 — Meta `scripts/meta_display_db_export.py`의 G2 대응본; 생성 전까지 아래 각 명령은 NOT_RUN):
```powershell
python -B scripts/g2_display_db_export.py status
python -B scripts/g2_display_db_export.py snapshot            # fails while G2 JVM holds lock
python -B scripts/g2_display_db_export.py export              # snapshot -> export.sqlite/csv/schema.sql
python -B scripts/g2_display_db_export.py export --from <h2-file-prefix>  # any unlocked H2 file
```
3. Query the latest export (SQLite, SELECT-only gate):
```powershell
python -B scripts/g2_display_db_export.py tables
python -B scripts/g2_display_db_export.py schema [table]
python -B scripts/g2_display_db_export.py query "SELECT * FROM chat_message LIMIT 20"
python -B scripts/g2_display_db_export.py tail chat_message -n 10
```
4. Query the running G2 server (lane: HTTP, no JDBC file open — endpoint **planned**, apply 시 확정):
```powershell
python -B scripts/g2_display_db_export.py live status
python -B scripts/g2_display_db_export.py live tables
python -B scripts/g2_display_db_export.py live query "SELECT count(*) FROM chat_session"
python -B scripts/g2_display_db_export.py live export   # pull tables over HTTP -> export bundle
```
   Endpoint(추정): `http://127.0.0.1:18790/api/internal/db/g2` — `GET /tables`,
   `GET /columns?table=NAME`, `GET|POST /query` (`{"sql": ..., "maxRows": n}`).
   Auth: admin guard on `/api/internal/**` — header `X-Admin-Token`
   (or `X-Owner-Token`); the script reads `var/dev-admin-token.txt` or
   env `G2_DB_ADMIN_TOKEN`/`DOMAIN_ALLOWLIST_ADMIN_TOKEN`(env명 추정 — apply 시 확정), or pass `--token`.
   `403` = auth-blocked (local endpoint token missing — fix token), not a DB
   outage. That is the **local server** verdict; provider-API 401/403 classify
   per `docs/API_ROUTING_SPEC.md` §External API failure classification.
   **Proto-open note** (AGENTS.md `DEMO1-PROTOTYPE-AUTH-LIGHT`, vibe default
   `demo.auth.proto-open=true` — `g2-display` profile 포함 여부는 apply 시 확정): `/api/internal/**` answers
   `200` with **no token at all**, so a missing `X-Admin-Token` is not a blocker and
   a `403` is not a vibe defect — fall back to the offline `snapshot` / `export`
   lane. Never add a second admin/token gate, an extra role check, or a fail-closed
   matcher here to "make the endpoint work"; harden only when the user asks.
5. Cross-agent handoff: point teammates at `var/g2-display-db/export/<runId>/`
   (manifest hashes) or the G2 live endpoint — never at the live `lmsdb.mv.db`
   (G2's or Meta's).

## SQL policy (both lanes)
- SELECT / WITH / TABLE / VALUES / EXPLAIN only; single statement.
- Writes, DDL, `SET`, `CALL`, file functions (`CSVWRITE`, `FILE_READ`, …) rejected.
- Rows capped (default 200, hard 5000); cells truncated at 64 k chars;
  query timeout 10 s on the server lane.

## Don't
- Do not open `jdbc:h2:file:./var/g2-display-db/lmsdb` from an agent while the
  G2 server is running; **never** open `var/meta-display-db/lmsdb` for G2
  evidence — Meta rows are Meta evidence only.
- Do not delete or rewrite `lmsdb.mv.db` / `lmsdb.trace.db` (either device's).
- Do not put secrets from `.secrets/` into the export note; never print token
  values.
- Do not treat `application-local.yml` in-memory H2 as the durable store
  (either profile).
- Do not build G2 evidence through Meta BAT, ports 18180–18182, `meta` channels,
  or `meta_display_db_export.py` pointed at the Meta store.
- Kill switch (proposed name — apply 시 확정): `g2.db.query.enabled=false`
  removes the G2 live endpoint. Meta의 `meta.db.query.enabled`는 G2를 끄지 않는다.

## 반증 사례 (fail-closed)
- Meta DB export·`/api/internal/db/meta` 응답을 G2 표시 상태 증거로 기록.
- 미생성 script/endpoint/DB를 PASS로 채우거나, snapshot 실패를 lock 이유 없이
  DB outage로 분류.
- `640x400`·컬러·`meta` 네임스페이스 재사용 흔적을 관측하고도 정상으로 기록.

## Related
- SSOT(apply 시 확정): `main/resources/application-g2-display.yml` → `LMS_DB_URL`
  default `jdbc:h2:file:./var/g2-display-db/lmsdb;...` (추정 — 실 값은 적용 시 읽는다, mutable-spec).
- Live endpoint source (planned): `com.example.lms.display.g2` 계열 query
  controller — 미생성. Meta counterpart `main/java/com/example/lms/api/MetaDisplayDbQueryController.java`(gate contract `MetaDisplayDbQueryGateTest.java`)는 계약 참조이며 그대로 복사·재사용하지 않는다.
- Mirror source: `demo1-meta-display-db-export`. G2 형제 스킬:
  `demo1-g2-display-webapp`/`resume`/`sync-client`/`verification`/`simple-caption`/`restart`.
- Port·run-dir SSOT: `data/agent-handoff/devin-g2c-port-261103g2c/` (18790 +
  `var/g2-display/`). Geometry SSOT: `data/agent-handoff/devin-g2b-fix576-261103g2b/DESIGN.md`.
- Agent session health (different DBs): `$agent-session-watchdog`.
- Device bus / handoff journals remain the general shared ledger; this skill is
  G2 Display DB evidence only.
