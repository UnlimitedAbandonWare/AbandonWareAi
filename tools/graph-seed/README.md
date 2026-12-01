# Local Neo4j / existing GraphRAG path

Checked 2026-10-11: Java 17.0.13, Spring Boot 3.3.4, Neo4j Java driver 5.23.0,
LangChain4j 1.0.1. Neo4j Community 5.26 LTS supports Java 17/21; 5.26.32 was
listed by the official deployment center. The installer verifies the official
archive SHA-256 before extraction; an existing unowned installation is refused.

```powershell
.\scripts\neo4j_local.ps1 -Action install
# Explicit credential-generation authorization is required before this step.
.\scripts\neo4j_local.ps1 -Action init -GenerateCredential
.\scripts\neo4j_local.ps1 -Action status
```

The helper starts a hidden, owned console process, with Bolt/HTTP bound to
127.0.0.1 (7687/7474). It never registers a Windows service or changes the
firewall. New credentials are generated locally, passed to the initialization
driver via stdin and to cypher-shell via its child environment (not arguments),
and encrypted with Windows DPAPI
at the installation's `local-credential.xml`. No existing `.env` is read or
modified. Do not copy that device-local file into Git or a report.
The vendor password-change prompt does not read redirected stdin on Windows;
initialization uses the distribution's bundled public Java driver for one
parameterized `ALTER CURRENT USER` command. Its temporary Java source is removed.

Load environment into the current PowerShell process and use the existing app
launcher only after the normal runtime ownership/live-test/activity gates:

```powershell
& .\scripts\neo4j_local.ps1 -Action env
& .\scripts\start_rag_stack.ps1 -MetaDisplay -ForceRestart -DevWatch
python -B scripts\model_default_probe.py --ready
& .\scripts\neo4j_local.ps1 -Action seed -DocumentCount 200 -DocumentManifest C:\approved-corpus\documents.json
```

For a separately leased test instance, pass its loopback origin explicitly:
`-BaseUri http://127.0.0.1:18190`. Other hosts, credentials in URLs and URL paths
are refused. Use the existing `chat_ui_vibe_listener.ps1` with a distinct runtime
role/state/output, protected main ports and a unique in-memory `LMS_DB_URL`.
Stop it through the existing ownership-checking lifecycle and verify all its
ports close. The current task uses this route and does not recycle port 18180.

After a corpus has already been seeded, repeat only the existing evidence GET:

```powershell
& .\scripts\neo4j_local.ps1 -Action evidence -DocumentCount 200 -DocumentManifest C:\approved-corpus\documents.json -BaseUri http://127.0.0.1:18197
```

This validates the real manifest again and derives the same Java SHA12 session
hashes as file ingestion. It submits no documents and performs no model calls.
Both this action and the seed ending emit a sanitized `seed_read_evidence`
event before a failed read gate: returned candidates, distinct sessions,
current-batch matches, required matches and the unchanged gate verdict. The
zero POST counters are explicitly scoped to `read_evidence_operation`; they
are not totals for the preceding seed batch.

The existing endpoint returns a global window of at most 50 candidates. Ten
matching distinct sessions prove a bounded storage sample, not all 200 accepted
documents or `/chat` GraphRAG success. A missing batch in that window still
fails the gate; inspect the diagnostic and persisted graph counts before
considering another ingest. No candidate snippets or session identifiers are
printed. Dot-sourcing this helper loads its functions only; use `&` to execute
the `env` action in the caller's process.

The `neo4j-local` profile is appended to active and included profiles. Spring
Boot 3.3's include property survives the launcher's explicit active-profile
argument; the launcher itself is unchanged. The profile defaults to
Neo4j-only manual ingestion, so this lane does not enqueue embedding calls.
Boot's existing health Driver and the KG Driver use the same process credentials.
The existing named-entity extractor keeps its configured LLM setting; disabling
the vector queue does not establish zero extraction calls.
Real-file seeding uses the existing `/api/admin/graph/learn-file` endpoint.
Each fresh seed run first requests `/chat-ui`, keeps its CSRF cookie in one
in-memory HTTP client, and submits the decoded `X-XSRF-TOKEN` header with
uploads. A missing CSRF cookie stops before any write. Cookies and tokens are
disposed at the end of the run and never written to an artifact. This follows
the existing Spring Security cookie contract; it adds no authorization bypass.
The current task's first upload returned 403 and remains stopped without retry;
the client correction has no claim of successful ingestion for that batch.
The manifest has an absolute `sourceRoot` and exactly `DocumentCount` entries
in `documents`, each with absolute `path` and the file's full `sha256`.
Only nonempty TXT/Markdown/PDF/DOCX files up to 8 MiB inside that root are
accepted; reparse paths, secret paths, duplicate content and changed hashes
are refused before ingestion. Bytes are hashed again before each upload.
Local paths and original filenames are not sent or included in seed output.
An example inventory (replace both paths and the placeholder hash):

```json
{"sourceRoot":"C:\\approved-corpus","documents":[{"path":"C:\\approved-corpus\\source.md","sha256":"<64-hex-SHA256>"}]}
```

Without an authorized corpus, `seed` refuses to substitute synthetic content.
An explicit `-Synthetic -DocumentCount 1` uses `/learn-text` for a smoke check;
it never proves the actual 200-document acceptance. Neither a file upload nor
its supplied hash proves prior vector indexing. The current indexing scheduler
has no existing source-to-graph backfill endpoint, so availability of 200
previously indexed documents remains `evidence_needed` until established.
The helper refuses a disabled,
unready, or vector-enabled ingestion lane; any HTTP/write failure stops the
batch without retries. It does not upload private indexed documents or bypass
administrator authentication. A guarded deployment can supply an existing token
as `-AdminToken (Read-Host -AsSecureString)`; 401/403 stop with an auth reason.
The helper also checks the existing sanitized API-failure ledger after every
file: a new provider HTTP failure stops the batch even when the existing NER
extractor caught it and returned dictionary entities. Use a task-specific
`lms.api-failures.path` for an isolated instance. SDK retries must remain zero.
Seed success requires complete graph writes, relationships and read evidence
whose session hashes match this batch (up to ten distinct accepted documents).
Community has one user database; session hashes
provide seed provenance, not a separate database or retrieval exclusion.

Rollback: set `RETRIEVAL_KG_NEO4J_ENABLED=false` in the launching process and
restart through the existing lifecycle, or run `neo4j_local.ps1 -Action stop`.
Stopping retains the graph, password and installation for the next start.
Downloads are published only after the official checksum passes. A preexisting
corrupt ZIP stops with `neo4j-checksum-mismatch`: move that exact ZIP aside and
run `install` again. The helper never deletes a preexisting archive.

Sources: [requirements](https://neo4j.com/docs/operations-manual/5/installation/requirements/),
[distribution](https://neo4j.com/deployment-center/),
[Windows](https://neo4j.com/docs/operations-manual/5/installation/windows/),
[Cypher Shell](https://neo4j.com/docs/operations-manual/5/tools/cypher-shell/).
