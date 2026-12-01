'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const source = readFileSync(path.join(__dirname,
  '../main/resources/static/assets/g2-connect/even-agent-test.js'), 'utf8');
const deadlineMs = 25000;
const waitForHandlers = () => new Promise(resolve => setImmediate(resolve));
const completed = { choices: [{ finish_reason: 'stop', message: { content: 'fixture answer' } }] };

function harness(fetchImpl) {
  let click, expire;
  let sends = 0;
  const attrs = {};
  const nodes = {
    'even-agent-test': {
      addEventListener(event, handler) { if (event === 'click') click = handler; },
      setAttribute(key, value) { attrs[key] = value; }
    },
    'even-agent-test-status': { setAttribute(key, value) { attrs[key] = value; } },
    'g2-owner-token-value': { textContent: 'awxe_' + 'a'.repeat(42) + 'A' },
    'g2-owner-token-status': { textContent: '' }
  };
  vm.runInNewContext(source, { window: {
    document: { readyState: 'complete', getElementById: id => nodes[id] },
    location: { origin: 'https://abandonwareai.kro.kr' },
    AbortController,
    addEventListener() {},
    setTimeout(callback, ms) { assert.equal(ms, deadlineMs); expire = callback; return 1; },
    clearTimeout() {},
    fetch(endpoint, options) {
      assert.equal(endpoint, '/api/chat/sync');
      assert.equal(options.method, 'POST');
      sends++;
      return fetchImpl(options.signal);
    }
  } });
  click({ isTrusted: true });
  return {
    expire,
    result() {
      assert.equal(sends, 1);
      assert.equal(attrs['aria-busy'], 'false');
      return attrs['data-phase'];
    }
  };
}

const waitForAbort = signal => new Promise((_, reject) => {
  signal.addEventListener('abort', () => reject(new DOMException('cancelled', 'AbortError')), { once: true });
});

test('connection test reports timeout when reading the HTTP 200 body exceeds the deadline', async () => {
  const run = harness(async signal => ({ status: 200, json: () => waitForAbort(signal) }));
  await waitForHandlers();
  run.expire();
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_TIMEOUT');
});

test('connection test reports timeout when waiting for headers exceeds the deadline', async () => {
  const run = harness(waitForAbort);
  run.expire();
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_TIMEOUT');
});

test('connection test accepts a completed reply before the deadline', async () => {
  const run = harness(async () => ({ status: 200, json: async () => completed }));
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_OK');
});

test('connection test reports a malformed reply before the deadline as failure', async () => {
  const run = harness(async () => ({ status: 200, json: async () => { throw new SyntaxError(); } }));
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_FAILED');
});

test('connection test rejects an object in place of the native choices array', async () => {
  const body = { choices: { 0: completed.choices[0] } };
  const run = harness(async () => ({ status: 200, json: async () => body }));
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_FAILED');
});

test('connection test rejects text with only whitespace and invisible format controls', async () => {
  const body = { choices: [{ finish_reason: 'stop', message: { content: ' \u200b\u2060\n' } }] };
  const run = harness(async () => ({ status: 200, json: async () => body }));
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_FAILED');
});

test('connection test still accepts readable text mixed with Unicode format controls', async () => {
  const body = { choices: [{ finish_reason: 'stop', message: { content: '\u200fReadable reply' } }] };
  const run = harness(async () => ({ status: 200, json: async () => body }));
  await waitForHandlers();
  assert.equal(run.result(), 'TEST_OK');
});
