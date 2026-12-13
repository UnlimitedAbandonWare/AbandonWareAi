import assert from "node:assert/strict";
import test from "node:test";

import {
  backendUrl,
  buildForwardHeaders,
  relayToBackend,
  responseRelayHeaders
} from "../src/lib/bff.js";
import { readJsonOrText } from "../src/lib/http-result.js";

test("backendUrl uses RAG_BACKEND_URL and preserves path plus search", () => {
  process.env.RAG_BACKEND_URL = "http://spring.local:8080///";

  const url = backendUrl("/api/chat/stream", "?debug=true&attach=false");

  assert.equal(url.toString(), "http://spring.local:8080/api/chat/stream?debug=true&attach=false");
});

test("buildForwardHeaders preserves correlation headers and strips browser Authorization", () => {
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
    method: "POST",
    headers: {
      "accept": "text/event-stream",
      "authorization": "Bearer should-not-forward",
      "content-type": "application/json",
      "cookie": "ownerKey=guest",
      "x-csrf-token": "csrf-token",
      "x-request-id": "req-123",
      "x-session-id": "42"
    },
    body: JSON.stringify({ message: "hello", sessionId: 42 })
  });

  const headers = buildForwardHeaders(request);

  assert.equal(headers.get("accept"), "text/event-stream");
  assert.equal(headers.get("content-type"), "application/json");
  assert.equal(headers.get("cookie"), "ownerKey=guest");
  assert.equal(headers.get("x-csrf-token"), "csrf-token");
  assert.equal(headers.get("x-request-id"), "req-123");
  assert.equal(headers.get("x-session-id"), "42");
  assert.equal(headers.has("authorization"), false);
});

test("buildForwardHeaders generates request id but does not fabricate a session id", () => {
  const request = new Request("http://127.0.0.1:3000/api/rag/query", {
    method: "POST",
    headers: {
      "content-type": "application/json"
    },
    body: JSON.stringify({ query: "ping" })
  });

  const headers = buildForwardHeaders(request);

  assert.match(headers.get("x-request-id"), /^[0-9a-f-]{36}$/i);
  assert.equal(headers.has("x-session-id"), false);
});

test("responseRelayHeaders exposes backend session and request identifiers", () => {
  const upstream = new Response("{}", {
    headers: {
      "content-type": "application/json",
      "x-request-id": "backend-req",
      "x-session-id": "77"
    }
  });
  const requestHeaders = new Headers({ "x-request-id": "client-req" });

  const headers = responseRelayHeaders(upstream, requestHeaders);

  assert.equal(headers.get("content-type"), "application/json");
  assert.equal(headers.get("cache-control"), "no-store");
  assert.equal(headers.get("x-request-id"), "backend-req");
  assert.equal(headers.get("x-session-id"), "77");
  assert.match(headers.get("access-control-expose-headers"), /x-session-id/i);
});

test("responseRelayHeaders preserves upstream redirect location", () => {
  const upstream = new Response("", {
    status: 302,
    headers: { location: "/login" }
  });

  const headers = responseRelayHeaders(upstream, new Headers());

  assert.equal(headers.get("location"), "/login");
});

test("responseRelayHeaders preserves upstream set-cookie headers for owner continuity", () => {
  const upstreamHeaders = new Headers({ "content-type": "application/json" });
  upstreamHeaders.append("set-cookie", "awx_owner=mobile-owner; Path=/; HttpOnly; SameSite=Lax");
  const upstream = new Response("{}", { headers: upstreamHeaders });

  const headers = responseRelayHeaders(upstream, new Headers());

  const relayedCookies = typeof headers.getSetCookie === "function"
    ? headers.getSetCookie()
    : [headers.get("set-cookie")].filter(Boolean);
  assert.deepEqual(relayedCookies, ["awx_owner=mobile-owner; Path=/; HttpOnly; SameSite=Lax"]);
});

test("relayToBackend returns redacted JSON when the backend is unavailable", async () => {
  const request = new Request("http://127.0.0.1:3000/api/rag/query", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-request-id": "req-down"
    },
    body: JSON.stringify({ query: "ping" })
  });

  const response = await relayToBackend(request, "/api/rag/query", {
    fetchImpl: async () => {
      throw new TypeError("connect ECONNREFUSED 127.0.0.1:8080");
    }
  });
  const body = await response.json();

  assert.equal(response.status, 503);
  assert.equal(response.headers.get("content-type"), "application/json");
  assert.equal(response.headers.get("x-request-id"), "req-down");
  assert.deepEqual(body, {
    error: "backend_unavailable",
    backendPath: "/api/rag/query",
    retryable: true
  });
});

test("relayToBackend converts upstream redirects into inspectable JSON", async () => {
  const request = new Request("http://127.0.0.1:3000/api/rag/probe", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-request-id": "req-redirect"
    },
    body: JSON.stringify({ q: "ping" })
  });

  const response = await relayToBackend(request, "/api/rag/probe", {
    fetchImpl: async () => new Response("", {
      status: 302,
      headers: { location: "http://127.0.0.1:8080/login" }
    })
  });
  const body = await response.json();

  assert.equal(response.status, 502);
  assert.equal(response.headers.get("content-type"), "application/json");
  assert.equal(response.headers.get("x-request-id"), "req-redirect");
  assert.deepEqual(body, {
    error: "upstream_redirect",
    backendPath: "/api/rag/probe",
    redirectLocation: "/login",
    retryable: false
  });
});

test("relayToBackend returns redacted timeout JSON for slow non-stream backends", async () => {
  const request = new Request("http://127.0.0.1:3000/api/rag/query", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-request-id": "req-timeout"
    },
    body: JSON.stringify({ query: "ping" })
  });

  const response = await relayToBackend(request, "/api/rag/query", {
    timeoutMs: 1,
    fetchImpl: async (_url, init) => {
      await new Promise((resolve, reject) => {
        init.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
        setTimeout(resolve, 50);
      });
      return Response.json({ ok: true });
    }
  });
  const body = await response.json();

  assert.equal(response.status, 504);
  assert.equal(response.headers.get("x-request-id"), "req-timeout");
  assert.deepEqual(body, {
    error: "transport_timeout",
    backendPath: "/api/rag/query",
    retryable: true
  });
});

test("user abort before admission never starts an upstream call", async () => {
  const stop = new AbortController(); stop.abort();
  const request = new Request("http://127.0.0.1:3000/api/chat/sync", {signal: stop.signal});
  let calls = 0;
  const response = await relayToBackend(request, "/api/chat/sync", {
    fetchImpl: async () => { calls++; return Response.json({fixture: true}); }
  });
  assert.equal(response.status, 499);
  assert.equal((await response.json()).error, "user_abort");
  assert.equal(calls, 0);
});

test("user abort while awaiting headers differs from the internal connection timer", async () => {
  const stop = new AbortController();
  const request = new Request("http://127.0.0.1:3000/api/chat/sync", {signal: stop.signal});
  const pending = relayToBackend(request, "/api/chat/sync", {
    timeoutMs: 1000,
    fetchImpl: async (_url, init) => new Promise((_resolve, reject) => {
      init.signal.addEventListener("abort", () => reject(new DOMException("fixture", "AbortError")), {once: true});
      stop.abort();
    })
  });
  const response = await pending;
  assert.equal(response.status, 499);
  assert.deepEqual(await response.json(), {error: "user_abort", backendPath: "/api/chat/sync", retryable: false});
});

for (const [reason, expectedStatus] of [["transport_timeout", 504], ["user_abort", 499]]) {
  test(`relayToBackend ends a stalled request body on ${reason}`, async () => {
    const stop = new AbortController();
    let incoming;
    let inboundCancelled = false;
    let fetchCalls = 0;
    let watchdog;
    const body = new ReadableStream({
      start(stream) {
        incoming = stream;
      },
      cancel() {
        inboundCancelled = true;
      }
    });
    const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
      method: "POST",
      body,
      duplex: "half",
      signal: stop.signal
    });
    const pending = relayToBackend(request, "/api/chat/stream", {
      timeoutMs: reason === "transport_timeout" ? 5 : 1_000,
      fetchImpl: async () => {
        fetchCalls++;
        return Response.json({fixture: true});
      }
    });
    try {
      if (reason === "user_abort") stop.abort();
      const response = await Promise.race([
        pending,
        new Promise(resolve => { watchdog = setTimeout(resolve, 500); })
      ]);
      assert.equal(response?.status, expectedStatus);
      assert.match(await response.text(), new RegExp(reason));
      assert.equal(inboundCancelled, true);
      assert.equal(fetchCalls, 0);
    } finally {
      clearTimeout(watchdog);
      if (!inboundCancelled) incoming.close();
      await pending;
    }
  });
}

test("relayToBackend does not forward an already partially read request body", async () => {
  const encoder = new TextEncoder();
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
    method: "POST",
    duplex: "half",
    body: new ReadableStream({
      start(stream) {
        stream.enqueue(encoder.encode("prefix"));
        stream.enqueue(encoder.encode("suffix"));
        stream.close();
      }
    })
  });
  const reader = request.body.getReader();
  await reader.read();
  reader.releaseLock();
  let fetchCalls = 0;
  const response = await relayToBackend(request, "/api/chat/stream", {
    fetchImpl: async () => {
      fetchCalls++;
      return Response.json({fixture: true});
    }
  });
  assert.equal(response.status, 503);
  assert.match(await response.text(), /backend_unavailable/);
  assert.equal(fetchCalls, 0);
});

test("header deadline does not terminate a progressing SSE body", async () => {
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {headers: {accept: "text/event-stream"}});
  let signal;
  const response = await relayToBackend(request, "/api/chat/stream", {
    timeoutMs: 5,
    fetchImpl: async (_url, init) => {
      signal = init.signal;
      return new Response(new ReadableStream({async start(out) {
        out.enqueue(new TextEncoder().encode(": heartbeat\n\n"));
        await new Promise(resolve => setTimeout(resolve, 30));
        out.enqueue(new TextEncoder().encode("event:final\ndata:fixture\n\n")); out.close();
      }}), {headers: {"content-type": "text/event-stream"}});
    }
  });
  assert.match(await response.text(), /event:final/);
  assert.equal(signal.aborted, false);
});

test("caller abort after SSE headers closes the upstream body", async () => {
  const stop = new AbortController();
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
    method: "POST",
    headers: {accept: "text/event-stream"},
    body: "{}",
    signal: stop.signal
  });
  let upstreamSignal;
  let cancelReason;
  const response = await relayToBackend(request, "/api/chat/stream", {
    fetchImpl: async (_url, init) => {
      upstreamSignal = init.signal;
      return new Response(new ReadableStream({
        start(out) {
          out.enqueue(new TextEncoder().encode(": heartbeat\n\n"));
        },
        cancel(reason) {
          cancelReason = reason;
        }
      }), {headers: {"content-type": "text/event-stream"}});
    }
  });
  const reader = response.body.getReader();
  try {
    assert.equal(response.status, 200);
    assert.equal(new TextDecoder().decode((await reader.read()).value), ": heartbeat\n\n");
    stop.abort();
    assert.equal(upstreamSignal.aborted, true);
    await assert.rejects(reader.read(), {name: "AbortError"});
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  assert.equal(cancelReason?.name, "AbortError");
});

test("downstream SSE cancellation releases the upstream body and caller listener", async () => {
  const stop = new AbortController();
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
    headers: {accept: "text/event-stream"},
    signal: stop.signal
  });
  let upstreamSignal;
  let cancelReason;
  const response = await relayToBackend(request, "/api/chat/stream", {
    fetchImpl: async (_url, init) => {
      upstreamSignal = init.signal;
      return new Response(new ReadableStream({
        cancel(reason) {
          cancelReason = reason;
        }
      }), {headers: {"content-type": "text/event-stream"}});
    }
  });
  await response.body.cancel("downstream closed");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(cancelReason, "downstream closed");
  stop.abort();
  assert.equal(upstreamSignal.aborted, false);
});

test("caller abort discards a buffered SSE chunk before the downstream starts reading", async () => {
  const stop = new AbortController();
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {signal: stop.signal});
  let cancelReason;
  const upstream = new ReadableStream({
    start(out) {
      out.enqueue(new TextEncoder().encode(": heartbeat\n\n"));
    },
    cancel(reason) {
      cancelReason = reason;
    }
  });
  const response = await relayToBackend(request, "/api/chat/stream", {
    fetchImpl: async () => new Response(upstream, {headers: {"content-type": "text/event-stream"}})
  });
  await new Promise(resolve => setImmediate(resolve));
  stop.abort();
  const reader = response.body.getReader();
  try {
    await assert.rejects(reader.read(), {name: "AbortError"});
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(upstream.locked, false);
  assert.equal(cancelReason?.name, "AbortError");
});

test("relayToBackend rejects an upstream body that already has a reader", async () => {
  const request = new Request("http://127.0.0.1:3000/api/chat/stream");
  const upstream = new Response(new ReadableStream());
  const reader = upstream.body.getReader();
  try {
    const response = await relayToBackend(request, "/api/chat/stream", {
      fetchImpl: async () => upstream
    });
    assert.equal(response.status, 503);
    assert.match(await response.text(), /backend_unavailable/);
  } finally {
    reader.releaseLock();
  }
});

test("relayToBackend returns an SSE error frame for unavailable stream backend", async () => {
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
    method: "POST",
    headers: {
      "accept": "text/event-stream",
      "content-type": "application/json",
      "x-request-id": "req-stream-down"
    },
    body: JSON.stringify({ message: "ping" })
  });

  const response = await relayToBackend(request, "/api/chat/stream", {
    fetchImpl: async () => {
      throw new TypeError("connect ECONNREFUSED 127.0.0.1:8080");
    }
  });
  const body = await response.text();

  assert.equal(response.status, 503);
  assert.equal(response.headers.get("content-type"), "text/event-stream");
  assert.equal(response.headers.get("x-request-id"), "req-stream-down");
  assert.match(body, /^event:error/m);
  assert.match(body, /"backend_unavailable"/);
});

test("readJsonOrText keeps non-JSON upstream responses inspectable", async () => {
  const response = new Response("<html>login</html>", {
    status: 200,
    headers: { "content-type": "text/html" }
  });

  const body = await readJsonOrText(response);

  assert.deepEqual(body, {
    kind: "text",
    contentType: "text/html",
    text: "<html>login</html>"
  });
});

test("buildForwardHeaders preserves exact-run attach and request budget headers", () => {
  const request = new Request("http://127.0.0.1:3000/api/chat/stream", {
    headers: {
      "authorization": "Bearer must-strip",
      "idempotency-key": "idem-123",
      "x-chat-run-token": "tok-abc",
      "x-chat-run-ack-required": "1",
      "x-budget-ms": "15000",
      "x-guard-level": "strict",
      "x-brave-mode": "light",
      "x-jammini-mode": "auto",
      "x-awx-chat-surface": "main",
      "x-awx-rag-inspector": "1",
      "x-awx-selection-replay": "replay-1"
    }
  });

  const headers = buildForwardHeaders(request);

  assert.equal(headers.has("authorization"), false);
  assert.equal(headers.get("idempotency-key"), "idem-123");
  assert.equal(headers.get("x-chat-run-token"), "tok-abc");
  assert.equal(headers.get("x-chat-run-ack-required"), "1");
  assert.equal(headers.get("x-budget-ms"), "15000");
  assert.equal(headers.get("x-guard-level"), "strict");
  assert.equal(headers.get("x-brave-mode"), "light");
  assert.equal(headers.get("x-jammini-mode"), "auto");
  assert.equal(headers.get("x-awx-chat-surface"), "main");
  assert.equal(headers.get("x-awx-rag-inspector"), "1");
  assert.equal(headers.get("x-awx-selection-replay"), "replay-1");
});

test("an exact-run attach relays both cursor forms for Spring to reconcile", async () => {
  const request = new Request("http://127.0.0.1:3000/api/chat/stream?attach=true&afterSeq=8", {
    method: "POST",
    headers: {
      "accept": "text/event-stream",
      "last-event-id": "7",
      "x-chat-run-token": "fixture-run",
      "x-session-id": "42"
    }
  });
  let forwarded;
  const response = await relayToBackend(request, "/api/chat/stream", {
    fetchImpl: async (url, { headers }) => {
      forwarded = [url.searchParams.get("attach"), url.searchParams.get("afterSeq"),
        headers.get("last-event-id"), headers.get("x-chat-run-token"), headers.get("x-session-id")];
      return new Response(null, { status: 400 });
    }
  });

  assert.deepEqual(forwarded, ["true", "8", "7", "fixture-run", "42"]);
  assert.equal(response.status, 400);
});
