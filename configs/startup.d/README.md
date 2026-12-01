# Startup Drop-In Directory (`configs/startup.d/`)

Drop modular `*.json` service specs here (schema: `configs/startup.schema.json`, `$schema` / `"schema": "post-boot-startup-dropin/v1"`).

- Validated together with `configs/startup.json` by `python -B scripts/startup_manifest.py --compact`.
- Duplicate `id` or duplicate exclusive `ports` across `configs/startup.json` and `configs/startup.d/*.json` fail validation.
- Enabled `tier1_critical` and `tier2_high` services with `ports` + `command` and `conditions.windowless: true` are automatically picked up by `scripts/post_boot_recover.py` (`AWX-PostBootRecovery`) at boot/logon.
- Subsystem policy configs referenced directly by standalone launchers live under `configs/post-boot.d/` (`hubs.json`, `oauth.json`, `ollama.json`, `desktop-helpers.json`, `hermes.json`, `openclaw.json`, `awx-mcp.json`).
