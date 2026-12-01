# ChatGPT OAuth credential path contract (SSOT)

Single source of truth for the demo-1 ChatGPT OAuth token file.
Paths and key/env NAMES only — values never appear here, in logs, or in commits.

## Canonical paths (project-root relative)

| Role | Path | Producer/consumer |
|---|---|---|
| Token store (SSOT) | `.secrets/chatgpt_oauth_credentials.json` | `scripts/chatgpt_oauth_flow.py` `secrets_dir(root)`/`cred_file(root)`; runtime `ChatGptOAuthRegistration` (`chatgpt.oauth.credentials-file`, default `.secrets/chatgpt_oauth_credentials.json`); `ChatGptOAuthCliLoginFlow.storeMatches` requires exactly `<root>/.secrets/chatgpt_oauth_credentials.json` |
| Host id | `.secrets/chatgpt_oauth_hostid.txt` | `hostid_file(root)` |
| Pending authorize state | `.secrets/chatgpt_oauth_pending.json` | `pending_file(root)`; single-use, deleted after consume |
| Refresh lock | `.secrets/chatgpt_oauth_refresh.lock` | `cred_file(root).with_name("chatgpt_oauth_refresh.lock")`; `ChatGptOAuthCliLoginFlow` lease |
| Evidence (non-secret) | `data/agent-handoff/chatgpt-oauth/` | `handoff_dir(root)`, `models.json`, `smoke_evidence.json` |

## Rules

1. Runtime, refresh, UI, and auth_check read ONLY the SSOT path above
   (env `CHATGPT_OAUTH_CREDENTIALS` may override the file path; its default and
   the runtime-pinned canonical path are both the SSOT path — a custom override
   path is refused by `refreshWithHarness`, never a second source).
2. `.secrets/` is gitignored (`/.secrets/`). Token values are never printed,
   logged, committed, or embedded in fixtures.
3. Stale copies (old snapshots, rollback residue, corpus-tree clones) are MOVED
   to `.secrets/bak-oauth-<yyyymmdd>/` — copy + hash-verify + remove origin.
   Permanent deletion is forbidden. Map lives in the owning task's
   `BACKUP_MAP.md` (see `data/agent-handoff/oauth-token-single-source-1109/`).
4. Official login: `python -B scripts/chatgpt_oauth_flow.py --root . login --sync-models`
   (also `scripts/chatgpt_oauth_refresh_limited.ps1` for the bounded refresh).
   Do not hand-roll alternate credential files.
5. Gates: `scripts/lint_chatgpt_oauth_contract.py`,
   `scripts/scan_chatgpt_oauth_secrets.py` (masked sha12 evidence only).

## Codex renewal from chat

Open **ChatGPT 연결 관리 → Codex 인증 갱신** on `/chat`. On the
server desktop, open the local settings link and sign in as the registered
operator. Return to settings, select **상태 확인**, then **ChatGPT 인증 페이지 열기**.
The approved login helper opens the official provider page. After consent,
return to settings to see the credential-store and model catalog status.

Web renewal is opt-in. The Desktop deployment supplies the registered operator
hash via `chatgpt.oauth.owner-hash` and the following reviewed properties. Spring
also accepts their uppercase underscore environment-variable equivalents.

| Property | Purpose |
|---|---|
| `chatgpt.oauth.recovery.enabled` | Set to `true` after review |
| `chatgpt.oauth.recovery.root` | Canonical app checkout, defaults to the working directory |
| `chatgpt.oauth.recovery.python` | Absolute path to the reviewed Python executable |
| `chatgpt.oauth.recovery.python-sha256` | SHA-256 of that executable |
| `chatgpt.oauth.recovery.cli-sha256` | SHA-256 of `scripts/chatgpt_oauth_flow.py` |
| `chatgpt.oauth.recovery.redaction-sha256` | SHA-256 of `scripts/log_redact.py` |

The registered operator can also use the existing Windows Desktop shortcut.
The `--sync-models` option refreshes the catalog for the signed-in account.
Sol 6.2 becomes eligible for the default OAuth route when that catalog lists it.
