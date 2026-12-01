'use strict';
// g2-agent-prepare-lifecycle.test.cjs — g2-connect/app.js 의 even-agent-prepare
// 라이프사이클(IDLE→PREPARING→READY/PREPARE_FAILED)과 클립보드 복사 검증.
// 모의 META 의 endpointPath 를 '/v1/chat/completions' 로 둔 경우를 포함해
// '/api/chat/sync' 호환 값도 동일하게 READY 에 도달해야 한다.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const APP_SRC = path.join(ROOT, 'main/resources/static/assets/g2-connect/app.js');
const APP_JS = fs.readFileSync(APP_SRC, 'utf8');
const LAUNCH_URL = 'https://demo1.example/g2/launch';

function baseMeta(overrides) {
  return Object.assign({
    schemaVersion: 'awx.g2.even-agent-connection.v1',
    endpointPath: '/v1/chat/completions',
    settingsPath: '/assets/g2-agent/index.html',
    suggestedName: 'AbandonWare AI',
    groundingSources: ['brave', 'graph-rag'],
    answerBudgetMs: 24000,
  }, overrides || {});
}

class StubEl {
  constructor(id) {
    this.id = id;
    this.listeners = {};
    this.disabled = false;
    this.hidden = false;
    this.textContent = '';
    this.value = '';
    this.attrs = {};
  }
  addEventListener(type, fn) { (this.listeners[type] || (this.listeners[type] = [])).push(fn); }
  async dispatch(type, event) {
    const results = [];
    for (const fn of this.listeners[type] || []) {
      results.push(await fn.call(this, event || { preventDefault() {}, target: this }));
    }
    return results;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  focus() {}
}

function buildHost({ meta, fetchImpl, withClipboard = true } = {}) {
  const elements = new Map();
  const hostListeners = {};
  const clipboardCalls = [];
  const doc = {
    readyState: 'complete',
    hidden: false,
    listeners: {},
    body: new StubEl('body'),
    head: new StubEl('head'),
    activeElement: null,
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, new StubEl(id));
      return elements.get(id);
    },
    createElement(tag) { return new StubEl(tag); },
    addEventListener(type, fn) { (this.listeners[type] || (this.listeners[type] = [])).push(fn); },
  };
  doc.head.appendChild = () => {};
  const host = {
    document: doc,
    location: { origin: 'https://demo1.example' },
    navigator: withClipboard
      ? { clipboard: { writeText: async (v) => { clipboardCalls.push(v); } } }
      : {},
    AbortController,
    URL,
    fetch: fetchImpl || (async () => ({ ok: true, json: async () => meta })),
    G2Connect: {
      createPublicLaunchUrl: () => LAUNCH_URL,
      renderPublicQr: () => ({ ok: false }),
      createAuthChecker: () => ({
        state: () => ({ busy: false, phase: 'UNCHECKED' }),
        check: async () => {},
        dispose: () => {},
      }),
    },
    G2AuthQr: {},
    addEventListener(type, fn) { (hostListeners[type] || (hostListeners[type] = [])).push(fn); },
  };
  const sandbox = { window: host, console, AbortController, URL };
  vm.createContext(sandbox);
  vm.runInContext(APP_JS, sandbox, { filename: 'g2-connect/app.js' });
  return { host, doc, elements, clipboardCalls,
    dispatchHost: async (type, ev) => { for (const fn of hostListeners[type] || []) await fn(ev || {}); } };
}

async function runPrepareFlow(t, endpointPath, expectedUrl) {
  const { elements, clipboardCalls } = buildHost({ meta: baseMeta({ endpointPath }) });
  const prepare = elements.get('even-agent-prepare');
  const status = elements.get('even-agent-status');
  const endpoint = elements.get('even-agent-url');
  const name = elements.get('even-agent-name');
  const copyName = elements.get('even-agent-copy-name');
  const copyUrl = elements.get('even-agent-copy-url');
  const copyStatus = elements.get('even-agent-copy-status');
  endpoint.hidden = true;

  assert.equal(prepare.disabled, false, 'prepare starts enabled');
  assert.equal(copyName.disabled, true);
  assert.equal(copyUrl.disabled, true);

  await prepare.dispatch('click');

  assert.equal(status.getAttribute('data-phase'), 'READY');
  assert.equal(endpoint.textContent, expectedUrl);
  assert.equal(endpoint.hidden, false);
  assert.equal(name.value, 'AbandonWare AI');
  assert.equal(copyName.disabled, false);
  assert.equal(copyUrl.disabled, false);
  assert.equal(prepare.disabled, false, 'prepare re-enabled after completion');
  assert.equal(prepare.getAttribute('aria-busy'), 'false');

  await copyUrl.dispatch('click');
  assert.deepEqual(clipboardCalls, [expectedUrl]);
  assert.equal(copyStatus.textContent, '후보 URL을 복사했습니다.');

  await copyName.dispatch('click');
  assert.deepEqual(clipboardCalls, [expectedUrl, 'AbandonWare AI']);
  assert.equal(copyStatus.textContent, '에이전트 이름을 복사했습니다.');
}

test('prepare lifecycle reaches READY with /v1/chat/completions metadata and clipboard copy works', async (t) => {
  await runPrepareFlow(t, '/v1/chat/completions', 'https://demo1.example/v1/chat/completions');
});

test('prepare lifecycle accepts the /api/chat/sync compatibility endpointPath', async (t) => {
  await runPrepareFlow(t, '/api/chat/sync', 'https://demo1.example/api/chat/sync');
});

test('invalid metadata (non-spec endpointPath) fails as PREPARE_FAILED', async () => {
  const { elements } = buildHost({ meta: baseMeta({ endpointPath: '/api/legacy/endpoint' }) });
  await elements.get('even-agent-prepare').dispatch('click');
  assert.equal(elements.get('even-agent-status').getAttribute('data-phase'), 'PREPARE_FAILED');
  assert.equal(elements.get('even-agent-url').hidden, true);
  assert.equal(elements.get('even-agent-copy-url').disabled, true);
});

test('http error response fails as PREPARE_FAILED and re-enables the button', async () => {
  const { elements } = buildHost({ fetchImpl: async () => ({ ok: false, json: async () => ({}) }) });
  await elements.get('even-agent-prepare').dispatch('click');
  assert.equal(elements.get('even-agent-status').getAttribute('data-phase'), 'PREPARE_FAILED');
  assert.equal(elements.get('even-agent-prepare').disabled, false);
});

test('missing clipboard reports a copy failure message instead of throwing', async () => {
  const { elements, clipboardCalls } = buildHost({
    meta: baseMeta({ endpointPath: '/v1/chat/completions' }), withClipboard: false,
  });
  await elements.get('even-agent-prepare').dispatch('click');
  assert.equal(elements.get('even-agent-status').getAttribute('data-phase'), 'READY');
  await elements.get('even-agent-copy-url').dispatch('click');
  assert.deepEqual(clipboardCalls, []);
  assert.equal(elements.get('even-agent-copy-status').textContent,
    '복사하지 못했습니다. 화면의 값을 직접 선택해 주세요.');
});

test('pagehide during an in-flight prepare aborts and returns to IDLE', async () => {
  let resolveFetch;
  const pendingFetch = () => new Promise((resolve) => { resolveFetch = resolve; });
  const { elements, dispatchHost } = buildHost({
    meta: baseMeta(), fetchImpl: () => pendingFetch(),
  });
  const prepare = elements.get('even-agent-prepare');
  const clickPromise = prepare.dispatch('click');
  assert.equal(prepare.disabled, true);
  assert.equal(elements.get('even-agent-status').getAttribute('data-phase'), 'PREPARING');
  await dispatchHost('pagehide');
  assert.equal(elements.get('even-agent-status').getAttribute('data-phase'), 'IDLE');
  assert.equal(prepare.disabled, false);
  resolveFetch({ ok: true, json: async () => baseMeta() });
  await clickPromise;
  assert.equal(elements.get('even-agent-status').getAttribute('data-phase'), 'IDLE',
    'a stale in-flight response must not overwrite the IDLE phase after pagehide');
});
