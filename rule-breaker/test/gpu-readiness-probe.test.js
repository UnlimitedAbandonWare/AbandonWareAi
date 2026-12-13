const test = require('node:test');
const assert = require('node:assert/strict');
const {
  GPU_READINESS_PROBE_TIMEOUT_MS,
  GPU_READINESS_PROBE_TTL_MS,
  LocalGpuReadinessProbe,
  resolveSafeOllamaCtx,
} = require('../dist/reasoning/gpu-readiness-probe');

const positiveUrl = 'http://127.0.0.1:11437';
const neutralUrl = 'http://127.0.0.1:11438';
const ok = (data) => ({ ok: true, status: 200, json: async () => data });
const resident = (overrides = {}) => ({
  name: 'fixture:latest', size: 1000, size_vram: 1000, context_length: 8192, ...overrides,
});

test('probes loopback /api/ps with redirect error and classifies cold then warm deterministically', async () => {
  let now = 1000;
  let payload = { models: [] };
  const calls = [];
  const probe = new LocalGpuReadinessProbe({
    clock: () => now,
    fetchFn: async (url, init) => {
      calls.push({ url, redirect: init.redirect, signal: init.signal });
      now += 17;
      return ok(payload);
    },
  });

  const cold = await probe.probeEndpoint(positiveUrl);
  assert.equal(cold.state, 'cold_unloaded');
  assert.equal(cold.url, positiveUrl + '/api/ps');
  assert.equal(cold.latencyMs, 17);
  assert.equal(cold.inFlight, 0);
  assert.equal(cold.residentModelCount, 0);
  assert.equal(cold.fromCache, false);
  assert.deepEqual(calls.map((call) => [call.url, call.redirect]), [[positiveUrl + '/api/ps', 'error']]);
  assert.equal(calls[0].signal instanceof AbortSignal, true);
  assert.equal(GPU_READINESS_PROBE_TIMEOUT_MS, 120);
  assert.equal(GPU_READINESS_PROBE_TTL_MS, 500);

  const beforeGuarded = calls.length;
  for (const blocked of [
    'http://example.com:11437',
    'https://127.0.0.1:11437',
    'http://user@127.0.0.1:11437',
    'not-a-url',
  ]) {
    const guarded = await probe.probeEndpoint(blocked);
    assert.equal(guarded.state, 'unreachable');
    assert.match(guarded.reason, /loopback_only|invalid_url/);
  }
  assert.equal(calls.length, beforeGuarded);

  const cachedAlias = await probe.probeEndpoint('http://localhost:11437/');
  assert.equal(cachedAlias.state, 'cold_unloaded');
  assert.equal(cachedAlias.fromCache, true);
  assert.equal(calls.length, beforeGuarded);

  payload = { models: [resident()] };
  now += 500;
  const warm = await probe.probeEndpoint(positiveUrl);
  assert.equal(warm.state, 'warm_ready');
  assert.equal(warm.residentCtx, 8192);
  assert.equal(warm.residentModelCount, 1);
  assert.equal(warm.vramConstrained, false);
  assert.equal(warm.totalSizeVramBytes, 1000);
});

test('coalesces concurrent probes and expires each endpoint cache after 500ms', async () => {
  let now = 10000;
  const calls = [];
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const probe = new LocalGpuReadinessProbe({
    clock: () => now,
    fetchFn: async (url) => {
      calls.push(url);
      await gate;
      now += 20;
      return ok({ models: [] });
    },
  });

  const first = probe.probeEndpoint(positiveUrl);
  const second = probe.probeEndpoint(positiveUrl);
  assert.equal(calls.length, 1);
  release();
  const [fresh, coalesced] = await Promise.all([first, second]);
  assert.equal(fresh.fromCache, false);
  assert.equal(coalesced.fromCache, true);
  assert.equal(coalesced.state, fresh.state);

  now = 10519;
  const ttlHit = await probe.probeEndpoint(positiveUrl);
  assert.equal(ttlHit.fromCache, true);
  assert.equal(calls.length, 1);

  now = 10520;
  const expired = await probe.probeEndpoint(positiveUrl);
  assert.equal(expired.fromCache, false);
  assert.equal(calls.length, 2);

  await probe.probeEndpoint(neutralUrl);
  assert.equal(calls.length, 3);
  assert.equal(calls.filter((url) => url === positiveUrl + '/api/ps').length, 2);
  assert.equal(calls.filter((url) => url === neutralUrl + '/api/ps').length, 1);
});

test('classifies busy_inflight from explicit inFlight evidence and terminal HTTP 429 without retrying', async () => {
  for (const payload of [
    { models: [resident()], inFlight: 2 },
    { models: [], runtime: { inflight: 1 } },
  ]) {
    let calls = 0;
    const probe = new LocalGpuReadinessProbe({
      fetchFn: async () => { calls++; return ok(payload); },
    });
    const result = await probe.probeEndpoint(neutralUrl);
    assert.equal(result.state, 'busy_inflight');
    assert.equal(result.inFlight > 0, true);
    assert.equal(calls, 1);
  }

  let calls = 0;
  const limited = new LocalGpuReadinessProbe({
    fetchFn: async () => { calls++; return { ok: false, status: 429, json: async () => ({}) }; },
  });
  const rateLimited = await limited.probeEndpoint(neutralUrl);
  assert.equal(rateLimited.state, 'busy_inflight');
  assert.equal(rateLimited.reason, 'ollama_no_retry:HTTP 429');
  assert.equal(calls, 1);
});

test('classifies vram_constrained for partial offload, CPU-only residency, or explicit zero headroom', async () => {
  for (const payload of [
    { models: [resident({ size: 2000, size_vram: 1000 })] },
    { models: [resident({ size: 2000, size_vram: 0 })] },
    { models: [resident()], vramHeadroomMiB: 0 },
    { models: [resident()], vram_headroom_blocked: true },
  ]) {
    const probe = new LocalGpuReadinessProbe({ fetchFn: async () => ok(payload) });
    const result = await probe.probeEndpoint(neutralUrl);
    assert.equal(result.state, 'vram_constrained');
    assert.equal(result.vramConstrained, true);
  }
});

test('probe timeout is capped at 120ms, fails closed unreachable, and sends no retry', async () => {
  let calls = 0;
  const probe = new LocalGpuReadinessProbe({
    timeoutMs: 5,
    fetchFn: (_url, init) => {
      calls++;
      return new Promise((_resolve, reject) => {
        init.signal.addEventListener('abort', () => {
          const error = new Error('aborted');
          error.name = 'AbortError';
          reject(error);
        }, { once: true });
      });
    },
  });
  const started = Date.now();
  const result = await probe.probeEndpoint(positiveUrl);
  assert.equal(result.state, 'unreachable');
  assert.equal(result.reason, 'probe_timeout_5ms');
  assert.equal(calls, 1);
  assert.ok(Date.now() - started < 100);
  assert.equal(new LocalGpuReadinessProbe({ timeoutMs: 1000 }).timeoutMs, 120);
});

test('fails closed unreachable for transport, malformed, error, and terminal auth responses', async () => {
  const cases = [
    [async () => { throw new Error('socket reset'); }, 'unreachable', /^probe_error:/],
    [async () => ({ ok: false, status: 500, json: async () => ({}) }), 'unreachable', 'http_500'],
    [async () => ok({}), 'unreachable', 'invalid_response'],
    [async () => ok({ models: 'bad' }), 'unreachable', 'invalid_response'],
    [async () => ok({ models: [], error: '' }), 'unreachable', 'ollama_error'],
    [async () => ok({ models: [null] }), 'unreachable', 'invalid_model'],
    [async () => ok(null), 'unreachable', 'invalid_response'],
  ];
  for (const [fetchFn, state, reason] of cases) {
    let calls = 0;
    const probe = new LocalGpuReadinessProbe({
      fetchFn: async (...args) => { calls++; return fetchFn(...args); },
    });
    const result = await probe.probeEndpoint(positiveUrl);
    assert.equal(result.state, state);
    if (reason instanceof RegExp) assert.match(result.reason, reason);
    else assert.equal(result.reason, reason);
    assert.equal(calls, 1);
  }

  for (const status of [401, 403]) {
    let calls = 0;
    const probe = new LocalGpuReadinessProbe({
      fetchFn: async () => { calls++; return { ok: false, status, json: async () => ({}) }; },
    });
    const result = await probe.probeEndpoint(positiveUrl);
    assert.equal(result.state, 'unreachable');
    assert.equal(result.reason, `ollama_no_retry:HTTP ${status}`);
    assert.equal(calls, 1);
  }
});

test('probeAll probes both default loopback endpoints', async () => {
  const calls = [];
  const probe = new LocalGpuReadinessProbe({
    fetchFn: async (url) => {
      calls.push(url);
      return ok({ models: [] });
    },
  });
  const results = await probe.probeAll();
  assert.deepEqual(results.map((result) => result.state), ['cold_unloaded', 'cold_unloaded']);
  assert.deepEqual(calls.sort(), [positiveUrl + '/api/ps', neutralUrl + '/api/ps'].sort());
});

test('resolveSafeOllamaCtx enforces the 8192 cap on :11438 and conservative resident ceilings', () => {
  assert.equal(resolveSafeOllamaCtx(neutralUrl, 32768), 8192);
  assert.equal(resolveSafeOllamaCtx(neutralUrl, 4096), 4096);
  assert.equal(resolveSafeOllamaCtx(neutralUrl, 16384, 32768), 8192);
  assert.equal(resolveSafeOllamaCtx(positiveUrl, 65536), 32768);
  assert.equal(resolveSafeOllamaCtx(positiveUrl, 16384, 8192), 8192);
  assert.equal(resolveSafeOllamaCtx(positiveUrl, 4096, 8192), 4096);
  assert.throws(() => resolveSafeOllamaCtx(positiveUrl, 0), /invalid_requested_ctx/);
  assert.throws(() => resolveSafeOllamaCtx(positiveUrl, 8192.5), /invalid_requested_ctx/);
});
