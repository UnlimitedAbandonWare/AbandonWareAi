/**
 * BFF relay helpers for the Next.js frontend.
 *
 * `src/app/api/.../route.js` handlers stay thin and delegate here. Every call
 * is proxied to the Spring RAG backend whose base URL comes from the
 * `RAG_BACKEND_URL` env (default `http://127.0.0.1:8080`). The relay is
 * fail-soft: timeouts, user aborts, upstream redirects and transport errors
 * return redacted JSON - or an SSE `event:error` frame for stream requests -
 * instead of exposing backend internals to the browser.
 */

/** Backend origin used when `RAG_BACKEND_URL` is unset or invalid. */
const DEFAULT_BACKEND_URL = "http://127.0.0.1:8080";
/** Header-wait budget for ordinary upstream calls. */
const DEFAULT_NON_STREAM_TIMEOUT_MS = 15000;
/** Header-wait budget for chat/ask endpoints where LLM generation is slow. */
const DEFAULT_CHAT_RESPONSE_HEADERS_TIMEOUT_MS = 600000;
/** Upstream headers the browser may read (CORS expose list + relay copy). */
const EXPOSED_HEADERS = [
  "x-session-id",
  "x-request-id",
  "x-model-used",
  "x-rag-used",
  "x-trace-snapshot-id"
];

/** Inbound request headers allowlisted for forwarding upstream. */
const FORWARD_HEADERS = [
  "accept",
  "accept-language",
  "content-type",
  "cookie",
  "idempotency-key",
  "x-awx-chat-surface",
  "x-awx-rag-inspector",
  "x-awx-selection-replay",
  "x-brave-mode",
  "x-budget-ms",
  "x-chat-run-ack-required",
  "x-chat-run-token",
  "x-conversation-id",
  "x-csrf-token",
  "x-guard-level",
  "x-jammini-mode",
  "x-request-id",
  "x-session-id",
  "x-xsrf-token"
];

/**
 * Resolves an absolute URL from the configured base and caller-supplied path.
 * Malformed bases and non-http(s) schemes fall back to `DEFAULT_BACKEND_URL`.
 * Any valid http(s) base is accepted; configuration owns the trusted backend.
 * This is not a host allowlist or same-origin check: a path beginning with
 * `//` can replace the base origin under standard URL resolution.
 * @param {string} path backend route; callers should supply a fixed, single-slash path.
 * @param {string} [search] raw query string; a leading `?` is added when absent.
 * @returns {URL} absolute URL resolved from the base, path, and query.
 */
export function backendUrl(path, search = "") {
  const rawBase = (process.env.RAG_BACKEND_URL || DEFAULT_BACKEND_URL).trim();
  let base = rawBase.replace(/\/+$/, "");
  try {
    const parsed = new URL(base);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      base = DEFAULT_BACKEND_URL;
    }
  } catch {
    base = DEFAULT_BACKEND_URL;
  }

  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const normalizedSearch = search && !search.startsWith("?") ? `?${search}` : search;
  return new URL(`${normalizedPath}${normalizedSearch || ""}`, `${base}/`);
}

/**
 * Copies only the allowlisted headers (FORWARD_HEADERS) from the inbound
 * request into a new Headers object for the upstream call. Browser
 * `authorization` and other non-listed headers are deliberately dropped; a
 * fresh `x-request-id` is generated when the caller did not send one.
 * @param {Request} request incoming route request.
 * @returns {Headers} headers safe to send to the backend.
 */
export function buildForwardHeaders(request) {
  const headers = new Headers();
  for (const name of FORWARD_HEADERS) {
    const value = request.headers.get(name);
    if (value != null && value !== "") headers.set(name, value);
  }
  if (!headers.has("x-request-id")) {
    headers.set("x-request-id", makeRequestId());
  }
  return headers;
}

/**
 * Builds the browser-facing response headers for a relayed upstream response:
 * upstream content-type (JSON fallback), `cache-control: no-store`, a CORS
 * expose list for EXPOSED_HEADERS, each exposed header copied from upstream
 * (request headers as fallback), plus a preserved `location` when present.
 * @param {Response} upstream backend response being relayed.
 * @param {Headers} requestHeaders headers previously sent upstream.
 * @returns {Headers} response headers for the client.
 */
export function responseRelayHeaders(upstream, requestHeaders) {
  const headers = new Headers();
  headers.set("content-type", upstream.headers.get("content-type") || "application/json");
  headers.set("cache-control", "no-store");
  headers.set("access-control-expose-headers", EXPOSED_HEADERS.join(", "));
  const location = upstream.headers.get("location");
  if (location) headers.set("location", location);
  const setCookies = typeof upstream.headers.getSetCookie === "function"
    ? upstream.headers.getSetCookie()
    : (upstream.headers.get("set-cookie") ? [upstream.headers.get("set-cookie")] : []);
  for (const cookie of setCookies) {
    if (cookie) headers.append("set-cookie", cookie);
  }

  for (const name of EXPOSED_HEADERS) {
    const upstreamValue = upstream.headers.get(name);
    const requestValue = requestHeaders.get(name);
    const value = upstreamValue || requestValue;
    if (value) headers.set(name, value);
  }
  return headers;
}

/**
 * Relays one route request to the Spring backend and normalizes every
 * outcome into a same-origin Response. Success keeps the upstream status and
 * streams the body through untouched; failures become redacted payloads:
 * 502 `upstream_redirect`, 503 `backend_unavailable`, 504 `transport_timeout`,
 * 499 `user_abort` (each as an SSE `event:error` frame when the caller asked
 * for a stream).
 * @param {Request} request incoming route request (method/body/abort source).
 * @param {string} backendPath backend route, e.g. `/api/chat/stream`.
 * @param {object} [options] `method`/`search` overrides, `fetchImpl` test
 *   seam, `timeoutMs` override.
 * @returns {Promise<Response>} relayed or synthesized error Response.
 */
export async function relayToBackend(request, backendPath, options = {}) {
  const method = options.method || request.method;
  const search = options.search ?? new URL(request.url).search;
  const forwardHeaders = buildForwardHeaders(request);
  const fetchImpl = options.fetchImpl || fetch;
  const stream = wantsEventStream(request, backendPath);
  const timeoutMs = resolveTimeoutMs(options.timeoutMs, backendPath);
  const controller = new AbortController();
  let abortCode = "transport_timeout";
  let bodyController;
  const userAbort = () => {
    if (controller.signal.aborted) return;
    abortCode = "user_abort";
    const reason = new DOMException("Aborted", "AbortError");
    // Unblock a pending pipe write even when the downstream has not started reading.
    bodyController?.error(reason);
    controller.abort(reason);
  };
  if (request.signal.aborted) {
    return backendTimeoutResponse(backendPath, forwardHeaders, stream, "user_abort");
  }
  request.signal.addEventListener("abort", userAbort, { once: true });
  const detachCaller = () => request.signal.removeEventListener("abort", userAbort);
  const init = {
    method,
    headers: forwardHeaders,
    cache: "no-store",
    redirect: "manual"
  };
  init.signal = controller.signal;

  // fetch resolves at headers: this timer protects a connection, not the run or SSE body.
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    if (method !== "GET" && method !== "HEAD") {
      if (request.bodyUsed) return backendUnavailableResponse(backendPath, forwardHeaders, stream);
      // A stalled upload must stop on the same deadline or caller abort as the fetch.
      const inboundBody = request.body?.pipeThrough(new TransformStream(), { signal: controller.signal });
      init.body = inboundBody ? await new Response(inboundBody).text() : "";
    }
    controller.signal.throwIfAborted();
    const upstream = await fetchImpl(backendUrl(backendPath, search), init);
    controller.signal.throwIfAborted();
    if (isRedirect(upstream.status)) {
      return upstreamRedirectResponse(backendPath, upstream, forwardHeaders, stream);
    }
    const responseInit = {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseRelayHeaders(upstream, forwardHeaders)
    };
    if (!upstream.body) return new Response(null, responseInit);
    if (upstream.bodyUsed || upstream.body.locked) {
      return backendUnavailableResponse(backendPath, forwardHeaders, stream);
    }

    // Keep client cancellation linked through EOF, an upstream error, or a downstream cancel.
    let transformController;
    const { readable, writable } = new TransformStream({
      start(output) {
        transformController = output;
      }
    });
    const response = new Response(readable, responseInit);
    const bodyDone = upstream.body.pipeTo(writable);
    bodyController = transformController;
    void bodyDone.then(detachCaller, detachCaller);
    return response;
  } catch (error) {
    if (isAbortError(error)) {
      return backendTimeoutResponse(backendPath, forwardHeaders, stream, abortCode);
    }
    return backendUnavailableResponse(backendPath, forwardHeaders, stream);
  } finally {
    clearTimeout(timeoutId);
    if (!bodyController) detachCaller();
  }
}

/**
 * Picks the header-wait timeout: explicit option > `RAG_BACKEND_TIMEOUT_MS`
 * > chat/ask default (600s, LLM runs are slow) > generic 15s default.
 * The timer guards time-to-response-headers only, not the SSE body lifetime.
 */
function resolveTimeoutMs(value, backendPath) {
  if (value != null && Number.isFinite(Number(value)) && Number(value) > 0) return Number(value);
  const envValue = Number(process.env.RAG_BACKEND_TIMEOUT_MS);
  if (Number.isFinite(envValue) && envValue > 0) return envValue;
  const acceptedPath = /^\/api\/chat(?:\/sync|\/stream)?$/.test(backendPath)
    || /^\/v1\/tasks\/ask(?:\/async)?$/.test(backendPath);
  return acceptedPath ? DEFAULT_CHAT_RESPONSE_HEADERS_TIMEOUT_MS : DEFAULT_NON_STREAM_TIMEOUT_MS;
}

/** True for fetch/AbortController cancellations (any abort reason). */
function isAbortError(error) {
  return error?.name === "AbortError";
}

/** True for upstream 3xx, which the relay surfaces as a 502, never follows. */
function isRedirect(status) {
  return status >= 300 && status < 400;
}

/**
 * Converts an upstream 3xx into an inspectable 502 `upstream_redirect`;
 * the location is reduced to path+query so backend internals stay hidden.
 */
function upstreamRedirectResponse(backendPath, upstream, requestHeaders, stream) {
  const body = {
    error: "upstream_redirect",
    backendPath,
    redirectLocation: safeRedirectLocation(upstream.headers.get("location")),
    retryable: false
  };
  const headers = new Headers({
    "cache-control": "no-store",
    "x-request-id": requestHeaders.get("x-request-id") || makeRequestId()
  });

  if (stream) {
    headers.set("content-type", "text/event-stream");
    return new Response(`event:error\ndata:${JSON.stringify({ type: "error", data: body.error })}\n\n`, {
      status: 502,
      headers
    });
  }

  headers.set("content-type", "application/json");
  return Response.json(body, {
    status: 502,
    headers
  });
}

/** `crypto.randomUUID` with a Math.random UUIDv4 fallback for older runtimes. */
function makeRequestId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (part) => {
    const value = Math.floor(Math.random() * 16);
    const nibble = part === "x" ? value : (value & 0x3) | 0x8;
    return nibble.toString(16);
  });
}

/** Synthesizes the retryable 503 `backend_unavailable` JSON/SSE error body. */
function backendUnavailableResponse(backendPath, requestHeaders, stream) {
  const requestId = requestHeaders.get("x-request-id");
  const body = {
    error: "backend_unavailable",
    backendPath,
    retryable: true
  };
  const headers = new Headers({
    "cache-control": "no-store",
    "x-request-id": requestId || makeRequestId()
  });

  if (stream) {
    headers.set("content-type", "text/event-stream");
    return new Response(`event:error\ndata:${JSON.stringify({ type: "error", data: body.error })}\n\n`, {
      status: 503,
      headers
    });
  }

  headers.set("content-type", "application/json");
  return Response.json(body, {
    status: 503,
    headers
  });
}

/**
 * Synthesizes timeout-style failures: 504 `transport_timeout` (retryable) or
 * 499 `user_abort` (not retryable) depending on who aborted the controller.
 */
function backendTimeoutResponse(backendPath, requestHeaders, stream, reasonCode) {
  const body = {
    error: reasonCode,
    backendPath,
    retryable: reasonCode !== "user_abort"
  };
  const headers = new Headers({
    "cache-control": "no-store",
    "x-request-id": requestHeaders.get("x-request-id") || makeRequestId()
  });

  if (stream) {
    headers.set("content-type", "text/event-stream");
    return new Response(`event:error\ndata:${JSON.stringify({ type: "error", data: body.error })}\n\n`, {
      status: reasonCode === "user_abort" ? 499 : 504,
      headers
    });
  }

  headers.set("content-type", "application/json");
  return Response.json(body, {
    status: reasonCode === "user_abort" ? 499 : 504,
    headers
  });
}

/** True when the client asked for SSE or the backend path ends in `/stream`. */
function wantsEventStream(request, backendPath) {
  const accept = request.headers.get("accept") || "";
  return accept.includes("text/event-stream") || backendPath.endsWith("/stream");
}

/** Returns only path+query of an upstream Location (origin never leaks). */
function safeRedirectLocation(location) {
  if (!location) return "";
  try {
    const parsed = new URL(location, DEFAULT_BACKEND_URL);
    return `${parsed.pathname}${parsed.search}`;
  } catch {
    return "";
  }
}
