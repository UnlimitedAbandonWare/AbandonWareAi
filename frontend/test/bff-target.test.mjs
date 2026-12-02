import assert from "node:assert/strict";
import test from "node:test";

import { resolveSpringBackendTarget } from "../src/lib/bff-target.js";

function assertThrowsCode(fn, code) {
  assert.throws(fn, (error) => error instanceof TypeError && error.code === code);
}

test("resolveSpringBackendTarget maps dev to the isolated Spring dev port", () => {
  assert.equal(
    resolveSpringBackendTarget({ target: "dev", env: {} }),
    "http://127.0.0.1:18190"
  );
});

test("resolveSpringBackendTarget maps main to the Spring main port", () => {
  assert.equal(
    resolveSpringBackendTarget({ target: "main", env: {} }),
    "http://127.0.0.1:18180"
  );
});

test("resolveSpringBackendTarget honors a valid http RAG_BACKEND_URL override", () => {
  assert.equal(
    resolveSpringBackendTarget({
      target: "dev",
      env: { RAG_BACKEND_URL: " http://spring.local:8080/// " }
    }),
    "http://spring.local:8080"
  );
});

test("resolveSpringBackendTarget honors a valid https override with a base path", () => {
  assert.equal(
    resolveSpringBackendTarget({
      target: "main",
      env: { RAG_BACKEND_URL: "https://spring.example.com:8443/backend/" }
    }),
    "https://spring.example.com:8443/backend"
  );
});

test("strictLoopback false keeps a validated non-loopback http endpoint allowed", () => {
  assert.equal(
    resolveSpringBackendTarget({
      target: "dev",
      env: { RAG_BACKEND_URL: "http://192.0.2.10:8080" },
      strictLoopback: false
    }),
    "http://192.0.2.10:8080"
  );
});

test("strictLoopback accepts loopback host variants", () => {
  for (const [url, expected] of [
    ["http://localhost:18180", "http://localhost:18180"],
    ["http://127.0.0.2:18180", "http://127.0.0.2:18180"],
    ["http://[::1]:18180", "http://[::1]:18180"],
    ["http://[0:0:0:0:0:0:0:1]:18180", "http://[::1]:18180"],
    ["http://[::ffff:127.0.0.1]:18180", "http://[::ffff:7f00:1]:18180"]
  ]) {
    assert.equal(
      resolveSpringBackendTarget({
        target: "main",
        env: { RAG_BACKEND_URL: url },
        strictLoopback: true
      }),
      expected
    );
  }
});

test("strictLoopback rejects public and private non-loopback hosts", () => {
  for (const url of [
    "http://spring.example.com",
    "http://192.168.1.10:8080",
    "http://10.0.0.8:8080",
    "http://172.16.0.20:8080"
  ]) {
    assertThrowsCode(() => resolveSpringBackendTarget({
      target: "dev",
      env: { RAG_BACKEND_URL: url },
      strictLoopback: true
    }), "non_loopback_backend_url");
  }
});

test("malformed and non-http(s) overrides are rejected", () => {
  for (const url of ["not-a-url", "ftp://127.0.0.1:18180", "ws://127.0.0.1:18180"]) {
    assertThrowsCode(() => resolveSpringBackendTarget({
      target: "main",
      env: { RAG_BACKEND_URL: url }
    }), "invalid_backend_url");
  }
});

test("credential, query, and fragment-bearing backend URLs are rejected", () => {
  for (const url of [
    "http://user@127.0.0.1:18180",
    "http://127.0.0.1:18180?mode=fixture",
    "http://127.0.0.1:18180/#fragment"
  ]) {
    assertThrowsCode(() => resolveSpringBackendTarget({
      target: "main",
      env: { RAG_BACKEND_URL: url },
      strictLoopback: true
    }), "invalid_backend_url");
  }
});

test("unsupported targets fail closed", () => {
  assertThrowsCode(() => resolveSpringBackendTarget({
    target: "prod",
    env: {}
  }), "unsupported_backend_target");
});

test("an explicit empty env object isolates resolution from process.env", () => {
  const previous = process.env.RAG_BACKEND_URL;
  process.env.RAG_BACKEND_URL = "http://203.0.113.10:8080";
  try {
    assert.equal(
      resolveSpringBackendTarget({ target: "dev", env: {} }),
      "http://127.0.0.1:18190"
    );
  } finally {
    if (previous == null) delete process.env.RAG_BACKEND_URL;
    else process.env.RAG_BACKEND_URL = previous;
  }
});
