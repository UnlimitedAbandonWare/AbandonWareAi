# pex redact — secret masking before process state hits git

## Public API (`redact/redact.py`)
- `redact_cmdline(argv) -> list[str]` — argv length preserved; secret values -> `***`
- `redact_text(s) -> str` — free-text masking (Bearer, sk-, key=val, URL creds, PEM, JWT, blobs)
- `cmd_hash(argv) -> str` — sha1[:12] of NUL-joined **redacted** argv (stable across secret values)

## What is masked
- `--key=val` / `--key val` / `-k val` / `KEY=val` when the key is secret-ish:
  token, api[-_]key, secret, password, passwd, pwd, pass, auth, authorization,
  authentication, credential(s), private-key, access-key, client-secret, session(-id),
  oauth(2), jwt, bearer, access/refresh/id/auth-token, signing/encryption-key,
  passphrase, jsessionid, csrftoken (case-insensitive, camelCase-aware).
- `-pPASSWORD` only when `argv[0]` contains `mysql` (mysql/mysqldump/mysqladmin).
- `scheme://user:***@host` URL credentials (password only, user kept).
- `Bearer x`, `sk-…`, `sk_live_…`/`rk_…`, `gh[pousr]_…`, `github_pat_…`,
  `xox[baprs]-…`, `xapp-…`, `AKIA/ASIA…`, `AIza…`, `SG.…`, `npm_…`,
  `dop_v1_…`, `shpat_…`, JWT `eyJ….…`, PEM private-key blocks,
  standalone base64/hex blobs >= 32 chars, and `key=<blob|token>` values.

## What is NOT masked (false-positive guards)
- Component-exact key match: `author`, `tokenize`, `passwordless`, `--no-auth`,
  `--port 8080`, `--server.port=18180`, `PATH=/…`, `-jar app.jar` stay untouched.
- `-p…` on non-mysql argv[0], `user@host`, URLs without `user:pass@`, scp paths.

## Properties
- Idempotent: `redact_cmdline(redact_cmdline(x)) == redact_cmdline(x)` (`***` never re-matched).
- `cmd_hash` redacts internally, so raw and pre-redacted argv hash identically.
- Never raises: None/non-str/weird elements degrade to `""`; fuzz-tested 500 random strings.

## CLI
`python -B redact/redact.py [--hash] [argv ...]` — redacted argv JSON (unknown options are argv).
`python -B redact/redact.py --text "..."` — redacted text. `--help` exits 0.

Tests: `python -B -m unittest discover -s redact/tests -t .` from `pex\` (19 tests).
