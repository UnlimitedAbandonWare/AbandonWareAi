# G2 server API and session contract

Evidence date: 2026-11-05 UTC. Owner: codex-g2-contract-task27.
Task: `g2-api-contract-20261105-task27`.

This document describes existing source, with synthetic client tests. It does not
claim the G2 homepage is deployed, a real model answered, or glasses are connected.
Only this new document and its own journal/checkpoint were written by this lane.
Meta pages, assets, storage, credentials and server configuration were not changed.

## Reuse the existing answer API

The active Gradle sources are `main/java`, `main/resources` and `src/test/java`
(`build.gradle.kts:830-842`). Reference app trees are not implementation inputs.

| Contract item | Current behavior and source |
| --- | --- |
| Endpoint | Same-origin `POST /api/chat/sync`; `ChatApiController.java:1472`, `g2-core.js:198,272`. |
| First request | JSON with `message`, `sessionId: null`, `inputType: "text"`; `g2-core.js:241`. |
| Next request | Use this G2 conversation's returned numeric `sessionId`; `g2-core.js:304`. |
| Transport | `Content-Type: application/json`, `credentials: same-origin`; `g2-core.js:273-276`. |
| Intake budget | `X-Budget-Ms: 20000`; existing G2 client deadline is 25000 ms; `g2-core.js:34-35,199-201,277`. This is not a guarantee that the model finishes within 20 seconds. |
| Duplicate admission | Each actual submission supplies `Idempotency-Key`; `g2-core.js:278`. Server admission applies existing semantic/body checks; `ChatGenerationAdmissionFilter.java:97`, `PublicRequestBudgetGuard.java:306`. Do not infer replay-safe resend from the header alone. |
| Request model | Current G2 core omits a model override. Server settings/routing choose it (`ChatRequestDto.java:67-74`). The development agents' Astra/SOL selection is independent of the product chat model. |
| Successful JSON | `content` is answer text; `sessionId` is the conversation identifier. `ChatResponseDto.java:20-30`. It is not an `{answer: ...}` wire DTO. |
| Projection | Existing `G2Core.projectResponse()` maps `content` to local `answer`, and allowlists evidence title/marker/source. It excludes arbitrary fields and trace HTML; `g2-core.js:89-105`. |
| Correlation | Client reads `X-Request-Id` if present; server sync adds session/model headers when available; `g2-core.js:305-307`, `ChatApiController.java:1509-1524`. |

Synthetic request shape, with no real user text:

```json
{"message":"SYNTHETIC CONTRACT QUESTION","sessionId":null,"inputType":"text"}
```

The G2 page should call this existing API through G2 modules. It does not need to
load the Meta page, read a Meta connection address, or add a duplicate chat route.
The sync client does not use the SSE protocol, run acknowledgement or cancellation
endpoints. Switching to those protocols needs their complete existing contract.

## Keep device state separate and preserve server ownership

The existing boot module uses only the `awx.g2.` storage prefix, including
`awx.g2.sessionId`; `g2-boot.js:8-20,34-36,61`. Do not populate it from Meta state.
A new G2 conversation starts with null and adopts only its own answer's identifier.

A conversation identifier is not an access grant. The sync controller authorizes
an existing conversation before generation (`ChatApiController.java:1483-1492`).
`ChatSessionAccessGuard.java:19-55` matches authenticated username for an
administrator-owned conversation, or the request's owner identity for an anonymous
one; a foreign conversation returns HTTP 403 with `session_forbidden`.

The existing owner bootstrap issues/reuses the `ownerKey` HttpOnly cookie, scoped
to `/`, SameSite Lax and Secure on HTTPS (`OwnerKeyBootstrapFilter.java:27,42-71`).
The resolver prefers its filter-issued request identity and then that cookie;
public `X-Owner-Key` headers are not trusted (`ClientOwnerKeyResolver.java:47-59`).
Leave this cookie and the existing authentication infrastructure server-controlled.
G2 application storage can be independent while reusing the same server identity.

Scanning a homepage URL on another phone/browser does not transfer the original
browser's cookies or existing conversation ownership. Do not copy an owner cookie,
credential or an existing chat ID into a QR to work around this boundary.

The public chat chain currently permits `/api/chat/**` and exempts it from that
chain's CSRF checks (`ChatOpenSecurityConfig.java:201-216`); controller ownership,
request budgets and admission still apply. This source fact is not evidence of
the running chain/configuration. Do not loosen authentication, CSRF or CORS to
make G2 work. Runtime PROTO_OPEN behavior was not changed or exercised here.

`newConversation()` clears local state and rejects late responses
(`g2-core.js:223-233,256`). It does not send a server cancellation request. A local
reset/deadline must not be labelled proof that backend generation was cancelled.

## Distinguish the G2 entry QR from OAuth login status

| Purpose | Existing source contract |
| --- | --- |
| G2 homepage/app entry | A device-specific entry URL belongs to the G2 homepage/app integration owner. The staging route manifest declares `/g2/` and `/assets/g2-display/index.html`, but the served route and physical launch were not verified in this lane. |
| OAuth login status | `GET /api/display/g2/auth` reads a G2 auth-card view; `G2AuthQrController.java:69-71`. This is not evidence of G2 device pairing or app installation. |
| Start login operation | `POST /api/display/g2/auth/operations` starts the existing recovery flow; `G2AuthQrController.java:73-77`. It can cause a real login flow and was not called. |
| Operation status | `GET /api/display/g2/auth/operations/{operationId}`; `G2AuthQrController.java:79-81`. The current view uses the shared OAuth-recovery status route in its operation URL (`:44,84-96`). |

The auth-card view schema is `awx.g2.auth-url.v1`, including phase/state/reason,
expiry and URL fields (`G2AuthQrController.java:40-42,95`). Do not record live view
payloads or QR payloads in traces, chats, public services or this document.

Important integration mismatch: the controller's default `surface-path` is
`/chat`, and its default QR target is `operation` (`G2AuthQrController.java:54-66`).
Reusing that QR as the G2 app entry can reopen the general chat/login status path.
Keep a G2 entry QR distinct; configure any required G2 auth return surface only
through the existing G2-specific setting and the integration owner's route proof.
This lane changed no setting and generated no live QR.

Auth-card reads require a nonanonymous authenticated caller and owner context
(`G2AuthQrController.java:100-108`). Mutation additionally requires same-origin
checks and a valid CSRF header (`:118-137`); empty/unsupported body rules apply.
Preserve these checks. A phone opening a status URL is not proof of an authorized
caller. Never retry 401/403/429 automatically.

## Existing client failure behavior

| Condition | Current client outcome |
| --- | --- |
| HTTP 400 / 403 / 409 | `invalid-input` / `session-forbidden` / `request-conflict`. |
| HTTP 413 / 422 | `input-too-large` / `request-mismatch`. |
| HTTP 429 | `rate-limited`, with numeric `Retry-After` when available. No automatic retry. |
| HTTP 503 | `admission-unavailable`. |
| HTTP 401 | Currently falls back to `request-failed`; authentication-specific UI messaging is not implemented in this core. |
| Network failure / client deadline | `outcome-unknown`; do not imply backend failure or resend automatically. |
| Invalid JSON or missing string `content` | `response-invalid`. |

Sources: `g2-core.js:176-179,265-320`. Empty input, repeated unchanged input and an
in-flight duplicate are suppressed. Late answers do not replace reset/timed-out
state. A 403 should be explained as this conversation's access failure, with an
explicit new-conversation action if appropriate, without bypassing the server.

Two additional limitations for the G2 integration owner:

- HTTP 200 plus `content` is not by itself a complete-generation receipt.
  `ChatResponseDto.java:34-60` can carry `generationTermination`, including partial
  output. Current `projectResponse()` drops that metadata. Do not present a
  definitive completion claim based only on the current local `RESULT` phase.
- `g2-boot.js:34` reads a stored endpoint override; core uses the supplied endpoint
  directly. The default is same-origin. A new homepage should keep its endpoint
  fixed to the known same-origin API rather than introduce arbitrary destinations.

These are source observations/handoff items, not fixes made by this lane.

## Verification and remaining evidence

Executed a PowerShell here-string piped to `node` from the canonical SRC root,
importing the existing `g2-core.js` and injecting fetch/timers only. Global fetch
was replaced with a throwing guard. All question/answer data were synthetic.
Command exit: **0**. **15 checks passed, 0 failed**:

1. Same-origin request shape, default headers and returned-session continuity.
2. HTTP 400, 401, 403, 409, 413, 422, 429 and 503: eight separate checks, with no retries.
3. Empty input and duplicate in-flight/unchanged submissions are suppressed.
4. Deadline, late response discard and duplicate-resend suppression.
5. Conversation reset discards the old response.
6. Non-JSON response rejection.
7. Wrong answer DTO rejection.
8. Allowlisted response projection and private source URL rejection.

Observed totals: live API requests **0**, model calls **0**, credential mutations
**0**. These are client contract checks, not Spring security integration tests.
No RED-to-GREEN source fix was needed: the tested behavior already existed.

| Layer | Evidence state |
| --- | --- |
| Existing source contract | SOURCE_INSPECTED, hashes below. |
| Injected-fetch client checks | PASS, 15/15, process exit 0. |
| New documentation | Dedicated journal/checkpoint; validated separately after write. |
| Java compile / server authentication integration | NOT_RUN. No Java/product file changed. |
| Live 18180 answer / public deployment / served G2 entry | NOT_RUN. |
| Phone QR scan / G2 installation / physical lens answer | NOT_RUN. |
| Full doc-tier scan | NOT_RUN: its default scan includes a previously denied AGENTS.md read. No retry attempted. |

Next evidence belongs to the integration lane: prove the G2-specific entry/QR
without a Meta address; exercise the new page with mock responses and fresh G2
state; preserve owner/access denials; then obtain separately authorized served,
phone and physical-device evidence. Do not promote this document's PASS to those
layers or to a claim that G2 pairing is complete.

## Source identity

SHA-256 of the inspected working-tree bytes. Hashes identify source, not the
served JVM. A later change makes the affected observation require reinspection.
Paths in the first table use the following canonical locations:

| Source | SHA-256 |
| --- | --- |
| `build.gradle.kts` | `88f747d8ea4d633d1e0ea9d6dc94cd23bcd0c7e0e1db177aaf6bb42eee3273ec` |
| `main/java/com/example/lms/api/ChatApiController.java` | `b307a9e440bd074972fb67159bd507e1350217bfaf92727f79f3cd6a4a8e9e1b` |
| `main/java/com/example/lms/api/ChatSessionAccessGuard.java` | `b57a668c38543b4a23adafb58392fd832a6b338228ee22f560c28799447b2dff` |
| `main/java/com/example/lms/api/ChatGenerationAdmissionFilter.java` | `5a5f8db75b812b9017186ec9e6404c0a429f94314e439c993b2d26af053022ea` |
| `main/java/com/example/lms/api/PublicRequestBudgetGuard.java` | `a11def5047b1f0e455ef42803fedb3c843ed4e407f79329fcc551f0a8b01063e` |
| `main/java/com/example/lms/dto/ChatRequestDto.java` | `f88d1cf7239d8ff48cd108bf4e456467bc3cd6c411e2badc44ea7ed3b2841d08` |
| `main/java/com/example/lms/dto/ChatResponseDto.java` | `1f78252f4bcf9f74798c7409d912260736e95ca24ff8827d8fc86c71d4f9f599` |
| `main/java/com/example/lms/web/OwnerKeyBootstrapFilter.java` | `a8667538ea284b29868c557cbd80639f806ec2cc469f8a428b24193dd94ee658` |
| `main/java/com/example/lms/web/ClientOwnerKeyResolver.java` | `a7ce949159014add0ca87c9797e8083057b022133d8a1a3eedd29d1f28a940e2` |
| `main/java/com/example/lms/security/ChatOpenSecurityConfig.java` | `82cd5b8d7fc94a6889654845e18391b1f56f2955005872f1560020f151ee5f10` |
| `main/java/com/example/lms/display/g2/G2AuthQrController.java` | `d8884fb2cafa95b506bfc61f82aa48272b6f4df341f3a828664deaa5c571a72e` |
| `main/resources/static/assets/g2-display/g2-core.js` | `9097ab8bf8e1da1082d758601398a38fcefc0106902774118c55b5342ca2cd95` |
| `main/resources/static/assets/g2-display/g2-boot.js` | `0e320c0a2e2feb477d2d6a5c1b4fb2175f185f4822bddbe0431404cab3366b1c` |
| `main/resources/static/assets/g2-display/g2-auth-qr.js` | `6487ea28d38413fe1f54d740211c21a381828a7aa184e9e4cf4b37cc3659c2a8` |
| `main/resources/static/assets/g2-display/g2-route.json` | `06fee5f36d50f15dc35ef40b80d11602ca3263f86aeb5404656ec910ad469110` |
