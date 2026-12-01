---
name: demo1-caddy-auto-tls
description: "Use when touching public HTTPS for abandonwareai.kro.kr (Caddy ACME) · 인증서 갱신"
# Use when touching public HTTPS for abandonwareai.kro.kr (Caddy ACME).
---

# demo1-caddy-auto-tls

Public HTTPS = local Caddy with automatic ACME (Let's Encrypt, ZeroSSL fallback). Manual pem is legacy, only via `-ManualCert`.

## Architecture
- Binary: `var\codex-tools\caddy\caddy.exe run --config <Caddyfile> --adapter caddyfile` (one live process; check pid, never restart casually)
- Caddyfile: `%LOCALAPPDATA%\AbandonWareAI\optional-https\abandonwareai.kro.kr\Caddyfile` = `{ email nninni69@gmail.com; admin off; persist_config off }` + `abandonwareai.kro.kr { reverse_proxy 127.0.0.1:18180 }`; state `install-state.json` (`automaticHttps=true`)
- Cert store (read-only, NEVER open *.key): `%APPDATA%\Caddy\certificates\acme-v02.api.letsencrypt.org-directory\abandonwareai.kro.kr\` (.crt only)
- Manager: `scripts\domain_optional_https.ps1 -Mode install|validate|status|start|stop|recovery` (`-AcmeEmail`, `-ManualCert -BundlePath` or `-BackupPemDirectory`, `-ReplaceExisting`); caller `scripts\start_rag_stack.ps1` when Process/User env opts in. Operations: `docs/operations/caddy-auto-tls.md`.
- Check 2026-10-11: the official Public Suffix List has no `kro.kr` entry (https://publicsuffix.org/list/public_suffix_list.dat); do not assume an isolated LE bucket. External port 80 reachability/cause belongs to the Devin http80-redirect lane; TLS-ALPN uses 443.

## Check (read-only)
- `python C:\Users\nninn\grokbot-tools\caddy-tls\tls_probe.py abandonwareai.kro.kr --json` -> issuer, notAfter, daysLeft, sha256, autoRenewDue(<30d), status OK/WARN(<21)/FAIL(<7); exit 0/1/2
- `python ...\tls_probe.py --crt <path\to\abandonwareai.kro.kr.crt> --json` (parses .crt only, no key)
- `powershell -NoProfile -File scripts\domain_optional_https.ps1 -Mode status`
- Baseline 2026-10-11: `C:\Users\nninn\grokbot-tools\caddy-tls\baseline.json` (LE YE1, notAfter 2027-01-08T21:48Z). Same sha256 after renewal window (~2026-12-09) = RENEWAL_STUCK.

## Recovery (in order, stop at first fix)
1. ACME error: read Caddy log/stderr for `obtain`/`renew` errors (rate limit, challenge failed, DNS). Fix cause; no forced re-issue.
2. ZeroSSL fallback: Caddy tries ZeroSSL automatically after LE fails; confirm issuer change via tls_probe.
3. Last resort: `domain_optional_https.ps1 -Mode install -ManualCert -BundlePath <backup bundle> -ReplaceExisting` with backup pem (Caddyfile.bak-20261011-devin). Temporary; switch back to auto after.

## Forbidden
- Reading/printing private keys, .env, .secrets; ACME re-issue/revoke; deleting cert store
- Restarting/stopping live Caddy or editing live Caddyfile without explicit user OK; router/firewall/Cloudflare changes
- Reintroducing `auto_https off` / pem as default; reviving cloudflared tunnel wording

## Pointers
- Trace table (W1): `C:\Users\nninn\grokbot-tools\caddy-tls\trace_inventory.md`
- Brief: `C:\Users\nninn\Downloads\PASTE_CODEX_caddy-auto-tls-system_20261011.txt`
