# local_key_proxy — localhost-only key-injecting proxy (fixloop C4)

Agents call `http://127.0.0.1:18199/<route>/...`; the proxy injects the API
key from its own process env and forwards to the upstream. Key **values**
never appear in config, logs, responses, or this repo — only env var names.

## Run

```powershell
# keys must already be in the proxy process env (set before launch, never on cmdline logs)
python -B scripts\local_key_proxy\key_proxy.py --port 18199
# custom config:
python -B scripts\local_key_proxy\key_proxy.py --config scripts\local_key_proxy\proxy_config.json
```

Default config lookup: `proxy_config.json` next to the script, falling back
to `proxy_config.example.json`. Copy the example to `proxy_config.json` and
edit route entries — env var **names** only.

## Config shape

```json
{"routes": {"<name>": {"prefix": "/openai", "upstream": "https://api.openai.com",
  "key_env": "OPENAI_API_KEY", "key_header": "Authorization", "key_prefix": "Bearer "}}}
```

`GET /test/v1/...` → `https://<upstream-host>/<upstream-base>/v1/...` with
`<key_header>: <key_prefix><env value>` injected.

## Guarantees

- Binds 127.0.0.1 only; refuses non-loopback bind and non-loopback clients.
- Client-supplied `Authorization`/`x-api-key`/`x-goog-api-key` headers are
  dropped; only the proxy injects credentials.
- Logs only route name, method, path (no query), status, latency — never
  headers or key material. `GET /__health` reports `keyEnv`/`hasKey` only.
- Missing env var → `503 {"disabledReason":"missing-env","keyEnv":...}`.

## Self-test (loopback only, no real keys, no cost)

```powershell
python -B scripts\local_key_proxy\selftest_key_proxy.py   # exit 0 = GREEN
```
