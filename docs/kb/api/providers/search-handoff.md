# Search handoff

Gemini Flash stays the search augmentation for a healthy `/chat` answer. Grok is not mixed into that answer.

| This answer | Next step |
| --- | --- |
| Healthy Gemini grounding | Use Gemini evidence. Grok calls = 0. |
| `rate_limited` or `quota_exceeded` | Stop Gemini and Gemini CLI. One Grok call only when `grok.search.handoff.enabled=true` and `usableAdapter()` is true. Otherwise the independent tier, with reason `grok_public_disabled` and attempts 0. |
| `provider_unauthorized` or `provider_not_configured` | Independent tier. Grok calls = 0. |
| Grok entitlement, auth, 429, timeout, or empty | Independent tier in the same answer. Do not call Grok again. Do not call Gemini again. |
| `gemini_grounding_missing` | Isolate that material before any Grok check. Grok calls = 0. |

The independent tier is the existing Brave stage, then hybrid Naver, plus RAG where the chat workflow already retrieves it. Exa runs only inside the existing `HybridWebSearchProvider` branch (`search/provider/HybridWebSearchProvider.java`). This handoff does not add an Exa client or a product-enum entry. DuckDuckGo stays retired. JEV evaluate stays off.

## Public flag

`grok.search.handoff.enabled` defaults to false. `GrokCliSearchBridge.usableAdapter()` returns false. The official xAI Responses API documents `web_search` with API-key auth (`https://docs.x.ai/developers/tools/web-search`). That page does not prove the deployed `18180` JVM calls that adapter. Until that proof exists, the real bridge returns `grok_public_disabled`, starts no process, and opens no HTTP client. Isolated tests use a fake card that overrides `usableAdapter()`.

Trace keys for a handoff row are only `stage`, `reasonCode`, `handoffFrom`, `handoffTo`, `groundingIsolated`, and `provider`.
