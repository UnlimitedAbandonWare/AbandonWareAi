'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const assets = path.join(__dirname, '../main/resources/static/js');
const readAsset = name => fs.readFileSync(path.join(assets, name), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));

// Every setter reports a mutation, even when its value matches the current value.
function observedDom() {
  const observers = [];
  let scheduled = false;
  let cycles = 0;
  let writes = 0;
  function record(target, type, attributeName) {
    writes++;
    for (const observer of observers) {
      const observed = [...observer.targets].some(([root, options]) =>
        (target === root || (options.subtree && root.contains(target))) && options[type]
        && (type !== 'attributes' || !options.attributeFilter || options.attributeFilter.includes(attributeName)));
      if (observed) observer.records.push({ target, type, attributeName });
    }
    if (scheduled || cycles > 5 || observers.every(observer => !observer.records.length)) return;
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      cycles++;
      const pending = observers.map(observer => [observer, observer.takeRecords()]);
      for (const [observer, records] of pending) if (records.length) observer.callback(records, observer);
    });
  }
  class Observer {
    constructor(callback) {
      this.callback = callback;
      this.targets = new Map();
      this.records = [];
      observers.push(this);
    }
    observe(root, options) {
      this.targets.set(root, options);
    }
    takeRecords() {
      return this.records.splice(0);
    }
  }
  const document = new EventTarget();
  class Element extends EventTarget {
    constructor(tag) {
      super();
      this.tagName = tag.toUpperCase();
      this.ownerDocument = document;
      this.attrs = new Map();
      this.children = [];
      this.style = {};
      this.className = '';
      this.dataset = new Proxy({}, {
        set: (data, key, value) => {
          data[key] = String(value);
          this.setAttribute('data-' + key.replace(/[A-Z]/g, c => '-' + c.toLowerCase()), value);
          return true;
        }
      });
    }
    contains(node) {
      return this === node || this.children.some(child => child.contains(node));
    }
    matches(selector) {
      const tag = selector.match(/^[a-z]+/i);
      const classes = [...selector.matchAll(/\.([\w-]+)/g)];
      const attr = selector.match(/\[([\w-]+)(?:="([^"]*)")?\]/);
      return (!tag || this.tagName === tag[0].toUpperCase())
        && classes.every(([, name]) => this.className.split(' ').includes(name))
        && (!attr || (this.attrs.has(attr[1].toLowerCase())
          && (attr[2] === undefined || this.getAttribute(attr[1]) === attr[2])));
    }
    querySelectorAll(selector) {
      const selectors = selector.split(',').map(part => part.trim());
      return this.children.flatMap(child => [
        ...(selectors.some(part => child.matches(part)) ? [child] : []),
        ...child.querySelectorAll(selector)
      ]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    get childElementCount() { return this.children.length; }
    get firstElementChild() { return this.children[0]; }
    get firstChild() { return this.firstElementChild; }
    get lastElementChild() { return this.children.at(-1); }
    get parentElement() { return this.parentNode; }
    get textContent() { return (this.text || '') + this.children.map(child => child.textContent).join(''); }
    set textContent(value) {
      this.text = String(value);
      this.children.forEach(child => { child.parentNode = null; });
      this.children = [];
      record(this, 'childList');
    }
    setAttribute(name, value) {
      name = name.toLowerCase();
      this.attrs.set(name, String(value));
      record(this, 'attributes', name);
    }
    getAttribute(name) { return this.attrs.get(name.toLowerCase()) ?? null; }
    removeAttribute(name) {
      this.attrs.delete(name);
      record(this, 'attributes', name);
    }
    insert(index, nodes) {
      for (const node of nodes) node.parentNode = this;
      this.children.splice(index, 0, ...nodes);
      record(this, 'childList');
    }
    append(...nodes) { this.insert(this.children.length, nodes); }
    prepend(...nodes) { this.insert(0, nodes); }
    after(node) { this.parentNode.insert(this.parentNode.children.indexOf(this) + 1, [node]); }
    replaceChildren(...nodes) {
      this.children.forEach(child => { child.parentNode = null; });
      this.children = [];
      this.text = '';
      this.append(...nodes);
    }
    get disabled() { return this.attrs.has('disabled'); }
    set disabled(value) { if (value) this.setAttribute('disabled', ''); else this.removeAttribute('disabled'); }
    get hidden() { return this.attrs.has('hidden'); }
    set hidden(value) { if (value) this.setAttribute('hidden', ''); else this.removeAttribute('hidden'); }
  }
  const root = new Element('body');
  const ids = new Map();
  document.getElementById = id => ids.get(id) || null;
  document.createElement = tag => new Element(tag);
  document.createElementNS = (_namespace, tag) => new Element(tag);
  function place(id, tag, parent = root) {
    const node = new Element(tag);
    node.id = id;
    ids.set(id, node);
    parent.append(node);
    return node;
  }
  return { document, Observer, place, get cycles() { return cycles; }, get writes() { return writes; } };
}

test('A: pending progress converges and identical wait/answer maps perform zero writes', async () => {
  const dom = observedDom();
  const transcript = dom.place('chatWindow', 'div');
  dom.place('stopBtn', 'button');
  const window = {};
  dom.document.defaultView = window;
  const context = vm.createContext({
    window, document: dom.document, MutationObserver: dom.Observer, performance, queueMicrotask
  });
  vm.runInContext(readAsset('chat-mechanism-map.js'), context);
  vm.runInContext(readAsset('chat-progress-view.js'), context);
  const bubble = dom.document.createElement('div');
  bubble.className = 'message assistant';
  bubble.dataset.state = 'pending';
  const row = dom.document.createElement('div');
  row.className = 'chat-wait-progress';
  const label = dom.document.createElement('span');
  label.dataset.waitLabel = '';
  row.append(label);
  bubble.append(row);
  transcript.append(bubble);
  await flush();
  assert.ok(dom.cycles >= 1 && dom.cycles <= 5, `mount produced ${dom.cycles} cycles`);
  const cube = row.querySelector('[data-wait-cube]');
  assert.ok(cube && bubble.getAttribute('aria-labelledby'));
  bubble.dataset.waitPhase = 'searching';
  await flush();
  assert.ok(dom.cycles <= 5, `phase mutation produced ${dom.cycles} cycles`);
  assert.equal(cube.dataset.activeLayer, 'mid');
  const items = new Map(row.querySelectorAll('[data-chat-progress-step]')
    .map(item => [item.dataset.chatProgressStep, item]));
  const writes = dom.writes;
  const cycles = dom.cycles;
  assert.equal(window.AwxChatMechanismMap.syncWaitCube(row, { step: 'search', items }), cube);
  await flush();
  assert.equal(dom.writes, writes);
  assert.equal(dom.cycles, cycles);

  const panel = dom.place('answer-panel', 'details', transcript);
  panel.append(dom.document.createElement('summary'));
  const summary = { mechanismProjection: { route: { label: 'Observed', reasonLabel: 'First' } } };
  window.AwxChatMechanismMap.syncAnswerMap(bubble, { panel }, summary);
  const answerWrites = dom.writes;
  window.AwxChatMechanismMap.syncAnswerMap(bubble, { panel }, structuredClone(summary));
  assert.equal(dom.writes, answerWrites, 'equal visible summary and inspector must not be rebuilt');
  summary.mechanismProjection.route.reasonLabel = 'Second';
  window.AwxChatMechanismMap.syncAnswerMap(bubble, { panel }, summary);
  assert.match(panel.querySelector('[data-inspector-observed]').textContent, /Second/);
});

// Reuse the stream-suite browser fixture without running its assertions.
function withChatFixture(scenario) {
  const suite = fs.readFileSync(path.join(__dirname, 'chat_ui_stream_contract_tests.js'), 'utf8');
  const end = suite.indexOf('const script = fs.readFileSync(');
  assert.ok(end > 0, 'stream fixture boundary missing');
  return vm.runInNewContext(suite.slice(0, end) + `
    (async () => {
      for (const id of ['attachmentGraphConsent', 'contextPreparationRequested', 'contextGauge',
        'contextUsageText', 'memoryCompressionText', 'contextPercent', 'contextEvidenceText']) {
        elements.set(id, fakeElement(id));
      }
      context.document.addEventListener = () => {};
      vm.runInContext(productSource, context, { filename: 'chat.js' });
      await flush();
      ${scenario}
    })()
  `, {
    require, process, console, Buffer, TextEncoder, TextDecoder, URL, URLSearchParams,
    AbortController, setTimeout, clearTimeout, setInterval, clearInterval, flush,
    productSource: readAsset('chat.js'), __dirname, strict: assert
  }, { filename: 'chat-send-vm-fixture.js' });
}

test('B: pre-send exceptions retain the draft and release controls, then one clean send succeeds', async () => {
  await withChatFixture(`
    const input = elements.get('messageInput');
    const send = elements.get('sendBtn');
    const stop = elements.get('stopBtn');
    const notice = elements.get('chatAccessNotice');
    const streamPosts = () => fetchCalls.filter(call => call.method === 'POST' && call.url === '/api/chat/stream');
    context.__streamMode = 'header-session-only';
    input.value = 'synthetic unsent draft';
    await vm.runInContext(\`
      globalThis.oldSnapshot = snapshotChatSubmission;
      snapshotChatSubmission = () => { throw new Error('fixture snapshot failure'); };
      sendMessage();
    \`, context);
    strict.equal(streamPosts().length, 0);
    strict.equal(input.value, 'synthetic unsent draft');
    strict.equal(notice.hidden, false);
    strict.ok(notice.textContent.trim());
    strict.equal(input.disabled, false);
    strict.equal(send.disabled, false);
    strict.equal(stop.disabled, true);
    strict.equal(stop.hidden, true);
    strict.equal(vm.runInContext('!sendMessageInFlight && !followUpComposerOpen && activeStreamAssistant === null', context), true);
    await vm.runInContext(\`
      snapshotChatSubmission = oldSnapshot;
      window.AwxChatProgressView = { announce() { throw new Error('fixture cosmetic failure'); } };
      sendMessage();
    \`, context);
    strict.equal(streamPosts().length, 1);
    strict.equal(notice.hidden, true);
    strict.match(elements.get('chatWindow').textContent, /header-only session answer/);
  `);
});

test('C: preferences GET has an 8000 ms timeout, retry, stale response guard and blocked state', async () => {
  const doc = new EventTarget();
  const controls = new Map();
  function control(id, values = []) {
    const node = Object.assign(new EventTarget(), {
      dataset: {}, options: values.map(value => ({ value })), value: values[0] || '', disabled: false
    });
    controls.set(id, node);
    return node;
  }
  doc.readyState = 'complete';
  doc.getElementById = id => controls.get(id) || null;
  const model = control('modelSelect', ['model-test']);
  model.dataset.awxModelCatalogHydrated = 'true';
  control('modelSelectionMode', ['strict']);
  control('executionModeSelect', ['AUTO']);
  control('useRagToggle');
  control('alwaysSearchNaverBraveToggle');
  control('modelBrowser');
  control('chatForm');
  const owner = control('googleSearchRescueToggle');
  owner.dataset.ownerScopeOnly = '';
  const statuses = [];
  doc.addEventListener('awx:settings-bridge-status', event => statuses.push(event.detail));
  const timers = new Map();
  let nextTimer = 0;
  let now = 0;
  function advance(ms) {
    now += ms;
    for (const [id, timer] of timers) {
      if (timer.at > now) continue;
      timers.delete(id);
      timer.callback();
    }
  }
  const calls = [];
  const window = Object.assign(new EventTarget(), {
    document: doc, Event, CustomEvent, AbortController,
    localStorage: { setItem() {} }, sessionStorage: { getItem: () => null },
    fetch(url, options) {
      assert.equal(url, '/api/settings/preferences');
      return new Promise((resolve, reject) => {
        calls.push({ ...options, method: options.method || 'GET', resolve });
        options.signal?.addEventListener('abort', () => reject(options.signal.reason), { once: true });
      });
    }
  });
  const context = vm.createContext({
    window, setTimeout(callback, ms) {
      timers.set(++nextTimer, { at: now + ms, callback });
      return nextTimer;
    },
    clearTimeout(id) { timers.delete(id); }
  });
  const reply = (call, value = 'model-test', scopeChar = 'a') => {
    const effective = { model: value, modelSelectionMode: 'strict', executionMode: 'AUTO', useRag: true };
    const snapshot = {
      revision: 2, hash: 'a'.repeat(64), defaultsVersion: 'test', overrides: {}, effective,
      factoryDefaults: effective, sources: { model: 'USER' }, ownerScopeId: scopeChar.repeat(64)
    };
    context.snapshotJson = JSON.stringify(snapshot);
    const body = vm.runInContext('JSON.parse(snapshotJson)', context);
    call.resolve({ ok: true, redirected: false, json: async () => body });
  };
  const retry = () => doc.dispatchEvent(new CustomEvent('awx:settings-retry'));
  vm.runInContext(readAsset('chat-settings-bridge.js'), context);
  assert.equal(model.dataset.awxSettingsReady, 'loading');
  assert.equal(statuses.at(-1).readyState, 'loading');
  assert.equal(calls[0].method, 'GET');
  advance(7999);
  assert.equal(calls[0].signal.aborted, false);
  advance(1);
  await flush();
  assert.equal(calls[0].signal.aborted, true);
  assert.equal(model.dataset.awxSettingsReady, 'error');
  assert.equal(model.dataset.awxSettingsStatus, 'server-unavailable');
  assert.equal(statuses.at(-1).readyState, 'error');
  retry();
  assert.equal(model.dataset.awxSettingsReady, 'loading');
  reply(calls[1]);
  await flush();
  assert.equal(model.dataset.awxSettingsReady, 'ready');
  assert.equal(statuses.at(-1).readyState, 'ready');
  assert.equal(timers.size, 0);

  retry();
  retry();
  reply(calls[3], 'model-test', 'b');
  await flush();
  reply(calls[2], 'unlisted-model', 'c');
  await flush();
  assert.equal(model.dataset.awxSettingsReady, 'ready');
  assert.equal(owner.dataset.rescueOwnerScopeId, 'b'.repeat(64));

  retry();
  reply(calls[4], 'unlisted-model');
  await flush();
  assert.equal(model.dataset.awxSettingsReady, 'blocked');
  assert.equal(model.dataset.awxSettingsStatus, 'pending-unavailable');
  assert.equal(statuses.at(-1).readyState, 'blocked');
  const save = vm.runInContext(`window.AwxSettingsCore.savePreferences(window,
    {revision:1, hash:'a'.repeat(64)}, {useRag:false})`, context);
  const patch = calls[5];
  assert.equal(patch.method, 'PATCH');
  assert.equal(patch.signal, undefined);
  assert.equal(JSON.parse(patch.body).expectedRevision, 1);
  advance(8000);
  assert.equal(calls.length, 6, 'PATCH should still be awaiting its response');
  assert.equal(timers.size, 0);
  reply(patch);
  await flush();
  assert.equal(calls[6].method, 'GET', 'CAS verification read still runs');
  reply(calls[6]);
  await save;
  assert.equal(timers.size, 0);
});

test('D: restoring an unanswered question shows four honest states and starts no generation', async () => {
  const states = [
    ['running', { running: true, currentRun: true }],
    ['cancelled', { runStatus: 'cancelled', terminal: true, currentRun: true }],
    ['error', { runStatus: 'done', terminal: true, generationOutcome: 'failed', currentRun: true }],
    ['unconfirmed', undefined]
  ];
  for (const [expected, latestRunState] of states) {
    await withChatFixture(`
      const restored = ${JSON.stringify({ id: 42, found: true, messages: [
        { role: 'user', content: 'synthetic restored question' }
      ], latestRunState })};
      fetchCalls.length = 0;
      context.window.fetch = async (url, options = {}) => {
        fetchCalls.push({ url: String(url), method: options.method || 'GET' });
        return { ok: true, status: 200, headers: { get: () => null }, json: async () => restored };
      };
      const result = await vm.runInContext(\`
        state.currentSessionId = 42;
        clearActiveRunIdentity();
        hydrateRestoredSessionTranscript();
      \`, context);
      strict.equal(result, true);
      const messages = elements.get('chatWindow').children;
      strict.equal(messages.length, 1);
      strict.equal(messages[0].dataset.speaker, 'user');
      const banner = messages[0].querySelector('[data-restored-run-status]');
      strict.ok(banner);
      strict.equal(banner.dataset.restoredRunStatus, ${JSON.stringify(expected)});
      strict.equal(banner.getAttribute('role'), 'status');
      strict.ok(banner.textContent.trim());
      strict.equal(fetchCalls.filter(call => call.url === '/api/chat/sessions/42?restoreProbe=true'
        && call.method === 'GET').length, 1);
      strict.equal(fetchCalls.filter(call => call.method === 'POST').length, 0);
    `);
  }
});

test('E: A4 recovery race re-hydrates aborted catalog when preferences retry succeeds with ownerScopeId', async () => {
  const pickerMod = require('../main/resources/static/js/chat-model-picker.js');
  const bridgeMod = require('../main/resources/static/js/chat-settings-bridge.js');
  const dom = observedDom();
  const ids = new Map();
  const baseCreate = dom.document.createElement.bind(dom.document);
  dom.document.createElement = tag => {
    const node = baseCreate(tag);
    node.appendChild = child => { node.append(child); return child; };
    return node;
  };
  const makeNode = (tag, id, attrs = {}) => {
    const node = dom.document.createElement(tag);
    if (id) {
      node.id = id;
      node.setAttribute('id', id);
      ids.set(id, node);
    }
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  dom.document.readyState = 'complete';
  dom.document.getElementById = id => ids.get(id) || null;
  const panel = makeNode('dialog', 'modelBrowser');
  const select = makeNode('select', 'modelSelect');
  Object.defineProperty(select, 'options', { get: () => select.querySelectorAll('option') });
  Object.defineProperty(select, 'value', {
    get() {
      const opts = select.querySelectorAll('option');
      const sel = opts.find(o => o.selected) || opts.find(o => !o.disabled);
      return sel ? sel.value : '';
    },
    set(v) {
      for (const o of select.querySelectorAll('option')) o.selected = o.value === v;
    }
  });
  const mode = makeNode('select', 'modelSelectionMode');
  Object.defineProperty(mode, 'options', { get: () => [{ value: 'strict' }, { value: 'auto' }] });
  mode.value = 'strict';
  makeNode('select', 'executionModeSelect').options = [{ value: 'AUTO' }];
  makeNode('input', 'useRagToggle');
  makeNode('input', 'alwaysSearchNaverBraveToggle');
  makeNode('form', 'chatForm');
  const rescue = makeNode('input', 'googleSearchRescueToggle');
  rescue.dataset.ownerScopeOnly = '';
  const search = makeNode('input', '', { 'data-model-search': '' }); search.value = '';
  const filter = makeNode('select', '', { 'data-model-filter': '' }); filter.value = 'available';
  const results = makeNode('div', '', { 'data-model-results': '' });
  const status = makeNode('p', '', { 'data-model-catalog-status': '' });
  const count = makeNode('p', '', { 'data-model-count': '' });
  const more = makeNode('button', '', { 'data-model-more': '' });
  const close = makeNode('button', '', { 'data-model-close': '' });
  const refreshBtn = makeNode('button', '', { 'data-model-refresh': '' });
  panel.append(search, filter, results, status, count, more, close, refreshBtn);

  let prefAttempts = 0;
  let modelAttempts = 0;
  let resolveFirstCatalog;
  const storage = new Map();
  const session = new Map();
  const memStore = map => ({ getItem: k => map.get(k) ?? null, setItem: (k, v) => map.set(k, String(v)) });
  const catalogRows = [{
    id: 'chatgpt-oauth:gpt-6.2-sol', modelId: 'gpt-6.2-sol', provider: 'chatgpt_oauth',
    endpointId: 'chatgpt-oauth', selectable: true, configured: true, runtimeVerified: true
  }];
  const prefSnapshot = {
    ownerScopeId: 'a'.repeat(64), revision: 1, hash: null, defaultsVersion: 'test', overrides: {},
    effective: { model: 'chatgpt-oauth:gpt-6.2-sol', modelSelectionMode: 'strict', executionMode: 'AUTO', useRag: true },
    factoryDefaults: { model: 'chatgpt-oauth:gpt-6.2-sol', modelSelectionMode: 'strict', executionMode: 'AUTO', useRag: true },
    sources: { model: 'USER' }
  };
  const jsonOk = data => ({
    ok: true, status: 200, redirected: false,
    headers: { get: n => String(n).toLowerCase() === 'content-type' ? 'application/json' : null },
    json: async () => structuredClone(data)
  });
  const fetchMock = (url) => {
    if (String(url).startsWith('/api/settings/preferences')) {
      prefAttempts++;
      if (prefAttempts === 1) return Promise.resolve({ ok: false, status: 503, redirected: false, json: async () => ({}) });
      return Promise.resolve(jsonOk(prefSnapshot));
    }
    if (String(url).startsWith('/api/chat/models')) {
      modelAttempts++;
      if (modelAttempts === 1) return new Promise(resolve => { resolveFirstCatalog = () => resolve(jsonOk(catalogRows)); });
      return Promise.resolve(jsonOk(catalogRows));
    }
    throw new Error('Unexpected fetch ' + url);
  };
  const catalogEvents = [];
  dom.document.addEventListener('chat:model-catalog', event => { catalogEvents.push(event.detail); });
  const picker = pickerMod.createPicker(dom.document, {
    fetch: fetchMock, storage: memStore(storage), sessionStorage: memStore(session), autostart: false
  });
  const firstRefresh = picker.refresh(false);
  bridgeMod.installBridge({
    document: dom.document, sessionStorage: memStore(session), localStorage: memStore(storage),
    Event, CustomEvent, AbortController, setTimeout, clearTimeout, addEventListener() {}, fetch: fetchMock
  });
  await flush();
  assert.equal(select.dataset.awxSettingsReady, 'error');
  resolveFirstCatalog();
  await firstRefresh;
  assert.equal(select.dataset.awxModelCatalogHydrated, 'false', 'in-flight catalog before preferences failure is invalidated');
  catalogEvents.length = 0;
  dom.document.dispatchEvent(new CustomEvent('awx:settings-retry'));
  await flush();
  await flush();
  await flush();
  assert.ok(modelAttempts >= 2, 'retry must trigger a fresh catalog fetch');
  assert.equal(select.dataset.awxModelCatalogHydrated, 'true');
  assert.equal(select.dataset.awxSettingsReady, 'ready');
  assert.ok(catalogEvents.some(d => d?.hydrated === true && d?.ready === false), 'retry must hydrate empty selection before defaults replay');
  assert.equal(catalogEvents.at(-1)?.ready, true, 'settings defaults replay must emit chat:model-catalog ready=true');
});

test('F: stale sendFailureNotice never hides settings-retry button when settings fail later', async () => {
  await withChatFixture(`
    const input = elements.get('messageInput');
    const select = elements.get('modelSelect');
    const notice = elements.get('chatAccessNotice');
    input.value = 'preserved question';
    await vm.runInContext(\`
      showSendFailureNotice('질문을 전송하지 못했습니다.');
      dom.modelSelect.dataset.awxSettingsReady = 'error';
      dom.modelSelect.dataset.awxSettingsStatus = 'server-unavailable';
      syncSendButtonState();
    \`, context);
    strict.equal(notice.hidden, false);
    const retryBtn = notice.querySelector('[data-action="settings-retry"]');
    strict.ok(retryBtn, 'settings-retry button must remain visible ahead of stale sendFailureNotice');
  `);
});

test('G: changing or clearing verified owner clears prior owner catalog and re-hydrates for new owner', async () => {
  const pickerMod = require('../main/resources/static/js/chat-model-picker.js');
  const dom = observedDom();
  const ids = new Map();
  const baseCreate = dom.document.createElement.bind(dom.document);
  dom.document.createElement = tag => {
    const node = baseCreate(tag);
    node.appendChild = child => { node.append(child); return child; };
    return node;
  };
  const makeNode = (tag, id, attrs = {}) => {
    const node = dom.document.createElement(tag);
    if (id) { node.id = id; node.setAttribute('id', id); ids.set(id, node); }
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  dom.document.getElementById = id => ids.get(id) || null;
  const panel = makeNode('dialog', 'modelBrowser');
  const select = makeNode('select', 'modelSelect');
  Object.defineProperty(select, 'options', { get: () => select.querySelectorAll('option') });
  Object.defineProperty(select, 'value', {
    get() {
      const opts = select.querySelectorAll('option');
      const sel = opts.find(o => o.selected) || opts.find(o => !o.disabled);
      return sel ? sel.value : '';
    },
    set(v) { for (const o of select.querySelectorAll('option')) o.selected = o.value === v; }
  });
  const rescue = makeNode('input', 'googleSearchRescueToggle');
  rescue.dataset.rescueOwnerScopeId = 'a'.repeat(64);
  const search = makeNode('input', '', { 'data-model-search': '' }); search.value = '';
  const filter = makeNode('select', '', { 'data-model-filter': '' }); filter.value = 'available';
  const results = makeNode('div', '', { 'data-model-results': '' });
  const status = makeNode('p', '', { 'data-model-catalog-status': '' });
  const count = makeNode('p', '', { 'data-model-count': '' });
  const more = makeNode('button', '', { 'data-model-more': '' });
  const close = makeNode('button', '', { 'data-model-close': '' });
  const refreshBtn = makeNode('button', '', { 'data-model-refresh': '' });
  panel.append(search, filter, results, status, count, more, close, refreshBtn);

  let currentOwner = 'a';
  const picker = pickerMod.createPicker(dom.document, {
    fetch: async () => ({
      ok: true, status: 200, redirected: false,
      headers: { get: n => String(n).toLowerCase() === 'content-type' ? 'application/json' : null },
      json: async () => [{
        id: `owner-${currentOwner}:model`, modelId: `model-${currentOwner}`,
        provider: 'chatgpt_oauth', selectable: true, defaultChoice: true
      }]
    }),
    storage: { getItem: () => null, setItem() {} },
    sessionStorage: { getItem: () => null, setItem() {} },
    autostart: false
  });
  await picker.refresh(false);
  assert.equal(select.value, 'owner-a:model');
  assert.equal(select.dataset.awxModelCatalogHydrated, 'true');

  currentOwner = 'b';
  rescue.dataset.rescueOwnerScopeId = 'b'.repeat(64);
  dom.document.dispatchEvent(new CustomEvent('awx:rescue-owner-verified'));
  await flush();
  await flush();
  assert.equal(select.value, 'owner-b:model', 'new owner must replace prior owner catalog');
  assert.equal(results.querySelectorAll('[data-model-id="owner-a:model"]').length, 0);
  assert.equal(select.querySelectorAll('option').filter(o => o.value === 'owner-a:model').length, 0);

  delete rescue.dataset.rescueOwnerScopeId;
  dom.document.dispatchEvent(new CustomEvent('awx:rescue-owner-verified'));
  await flush();
  assert.equal(select.dataset.awxModelCatalogHydrated, 'false', 'unverified owner transition must clear prior catalog');
  assert.equal(results.querySelectorAll('.model-choice-select').length, 0);
  assert.equal(select.value, '');
  assert.equal(select.querySelectorAll('option').filter(o => o.value === 'owner-b:model').length, 0);

  // Hydrate while unverified (null), then verify owner c: must discard unverified catalog and fetch c.
  currentOwner = 'unverified';
  await picker.refresh(false);
  assert.equal(select.value, 'owner-unverified:model');
  currentOwner = 'c';
  rescue.dataset.rescueOwnerScopeId = 'c'.repeat(64);
  dom.document.dispatchEvent(new CustomEvent('awx:rescue-owner-verified'));
  await flush();
  await flush();
  assert.equal(select.value, 'owner-c:model', 'null->verified must discard catalog hydrated while unverified');
  assert.equal(select.querySelectorAll('option').filter(o => o.value === 'owner-unverified:model').length, 0);
});

test('H: unconfirmed send keeps lock on failed lookup/stale bubble/session switch and safely handles retry keys', async () => {
  await withChatFixture(`
    const input = elements.get('messageInput');
    const send = elements.get('sendBtn');
    const notice = elements.get('chatAccessNotice');
    const keys = [];
    let mode = 'http-502';
    let sessionListStatus = 503;
    let sessionLookups = 0;
    context.window.fetch = async (url, options = {}) => {
      if (String(url) === '/api/chat/stream' && options.method === 'POST') {
        const body = JSON.parse(options.body || '{}');
        keys.push({ key: options.headers?.['Idempotency-Key'] || null, sessionId: body.sessionId ?? null });
        if (mode === 'http-502') return { ok: false, status: 502, redirected: false, headers: { get: () => 'text/html' }, text: async () => '<p>gateway</p>' };
        if (mode === 'http-500') return { ok: false, status: 500, redirected: false, headers: { get: () => 'text/plain' }, text: async () => 'err' };
        if (mode === 'http-400') return { ok: false, status: 400, redirected: false, headers: { get: () => 'text/plain' }, text: async () => '' };
        if (mode === 'eof-after-session') {
          let step = 0;
          return {
            ok: true, status: 200, redirected: false, headers: { get: () => 'text/event-stream' },
            body: {
              getReader() {
                return {
                  async read() {
                    if (step++ === 0) return { done: false, value: new TextEncoder().encode('event: session\\ndata: {"type":"session","sessionId":77,"data":"r77"}\\n\\n') };
                    return { done: true };
                  },
                  async cancel() {},
                  releaseLock() {}
                };
              }
            }
          };
        }
        const okSid = body.sessionId ?? 88;
        let okStep = 0;
        return {
          ok: true, status: 200, redirected: false, headers: { get: () => 'text/event-stream' },
          body: {
            getReader() {
              return {
                async read() {
                  if (okStep++ === 0) {
                    return {
                      done: false,
                      value: new TextEncoder().encode('event: session\\ndata: {"type":"session","sessionId":' + okSid + ',"data":"r"}\\n\\nevent: final\\ndata: {"type":"final","sessionId":' + okSid + ',"data":"ok"}\\n\\n')
                    };
                  }
                  return { done: true };
                },
                async cancel() {},
                releaseLock() {}
              };
            }
          }
        };
      }
      if (String(url) === '/api/chat/sessions/77') {
        sessionLookups++;
        return { ok: true, status: 200, headers: { get: () => 'application/json' },
          json: async () => ({ id: 77, title: 'orig', messages: [{ role: 'user', content: 'idempotent draft' }], settings: { model: 'chatgpt-oauth:gpt-6.2-sol' } }) };
      }
      if (String(url) === '/api/chat/sessions/321') {
        sessionLookups++;
        return { ok: true, status: 200, headers: { get: () => 'application/json' },
          json: async () => ({ id: 321, title: 'other', messages: [{ role: 'user', content: 'q' }, { role: 'assistant', content: 'a' }], settings: { model: 'gemma3:4b' } }) };
      }
      if (String(url).startsWith('/api/chat/sessions')) {
        sessionLookups++;
        if (sessionListStatus !== 200) return { ok: false, status: sessionListStatus, headers: { get: () => 'application/json' }, json: async () => ({}) };
        return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => [] };
      }
      return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => ({ acknowledged: true }) };
    };
    input.value = 'idempotent draft';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 1);
    strict.ok(keys[0].key);
    strict.equal(send.disabled, true, 'ambiguous 502 must block blind composer resend');
    const checkBtn = notice.querySelector('[data-action="check-unconfirmed-run"]');
    strict.ok(checkBtn);

    // Failed history lookup must keep Send locked.
    await checkBtn.click();
    await flush();
    strict.equal(send.disabled, true, 'failed history lookup must not unlock resend');

    // Succeeding lookup unlocks and keeps exact Idempotency-Key for same pre-session payload.
    sessionListStatus = 200;
    await checkBtn.click();
    await flush();
    strict.equal(send.disabled, false, 'successful history lookup unlocks manual retry');

    mode = 'http-500';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 2);
    strict.equal(keys[1].key, keys[0].key, 'manual retry after 502 must reuse the exact Idempotency-Key');
    strict.equal(send.disabled, false, 'definitive HTTP 500 keeps manual retry enabled');

    // First-turn EOF with SSE session assignment (77) assigns sessionId without reusing pre-session key (avoids 409 mismatch).
    mode = 'eof-after-session';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 3);
    strict.equal(send.disabled, true, 'first-turn EOF must block blind resend');
    await vm.runInContext('clearUnconfirmedSubmissionReview()', context);
    strict.equal(send.disabled, true, 'undefined fenceId must never clear active review lock');
    await notice.querySelector('[data-action="check-unconfirmed-run"]').click();
    await flush();
    strict.equal(send.disabled, false);

    // Finding #1 & #2: stale failure card with no fenceId cannot unlock a newer fence, and
    // sending in another session (321) preserves session 77 fence until explicitly cleared/completed on 77.
    mode = 'http-400';
    input.value = 'bad draft before 502';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 4);
    strict.notEqual(keys[3].key, keys[0].key, 'retry with assigned sessionId=77 must not reuse null-session pre-session key');
    strict.equal(keys[3].sessionId, 77);
    const findBtns = node => [
      ...((String(node?.tagName || node?.id || '').toUpperCase() === 'BUTTON' && node?.type === 'button'
        && typeof node?.listeners?.click === 'function' && node?.textContent === '기존 실행 확인') ? [node] : []),
      ...(node?.children || []).flatMap(findBtns)
    ];
    const stale400Btn = findBtns(elements.get('chatWindow')).at(-1);
    strict.ok(stale400Btn && stale400Btn.type === 'button' && typeof stale400Btn.listeners?.click === 'function', 'must locate the real button on the HTTP 400 failure card');

    mode = 'http-502';
    input.value = 'idempotent draft';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 5);
    strict.equal(send.disabled, true, 'session 77 must be locked after HTTP 502');
    const activeFenceId = vm.runInContext('currentUnconfirmedFence(77)?.id', context);
    strict.ok(Number.isInteger(activeFenceId));

    // Clicking the earlier HTTP 400 button (no fenceId) must run lookup and not unlock the newer session 77 fence.
    const lookupsBeforeStale = sessionLookups;
    await stale400Btn.click();
    await flush();
    strict.ok(sessionLookups > lookupsBeforeStale, 'clicking stale HTTP 400 card button must actually execute its lookup handler');
    strict.equal(vm.runInContext('currentUnconfirmedFence(77)?.requireCheckFirst', context), true, 'stale no-fence button click must not unlock newer fence');
    strict.equal(send.disabled, true);

    // Switching to session 321 and completing a successful send must preserve session 77 fence.
    await vm.runInContext('selectSessionCandidate(321)', context);
    strict.equal(vm.runInContext('currentUnconfirmedFence(77)?.id', context), activeFenceId);
    input.value = 'other session draft';
    mode = 'ok';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 6);

    // Returning to session 77 and restoring its locked draft must remain blocked until verified on 77.
    await vm.runInContext('selectSessionCandidate(77)', context);
    input.value = 'idempotent draft';
    vm.runInContext('syncSendButtonState()', context);
    strict.equal(vm.runInContext('currentUnconfirmedFence(77)?.requireCheckFirst', context), true, 'success in session 321 must preserve session 77 fence');
    strict.equal(send.disabled, true, 'returning to session 77 with unresolved draft must stay locked');

    // Checking session 77 unlocks it, manual retry hits 500 preserving session-77 key, then ok clears 77 fence.
    await notice.querySelector('[data-action="check-unconfirmed-run"]').click();
    await flush();
    strict.equal(send.disabled, false);
    mode = 'http-500';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 7);
    strict.equal(keys[6].key, keys[4].key, 'manual retry within same session=77 reuses session-scoped key');
    mode = 'ok';
    await vm.runInContext('sendMessage()', context);
    strict.equal(keys.length, 8);
    strict.equal(keys[7].key, keys[4].key, 'successful session=77 retry reuses same key and clears 77 fence');
    strict.equal(vm.runInContext('currentUnconfirmedFence(77)', context), null);
  `);
});

test('I: bare newline draft clears cleanly, resume lock disables send, and final diagnostic throw still sends ack', async () => {
  await withChatFixture(`
    const input = elements.get('messageInput');
    const send = elements.get('sendBtn');
    const acks = [];
    context.window.fetch = async (url, options = {}) => {
      if (String(url) === '/api/chat/ack' && options.method === 'POST') {
        acks.push(JSON.parse(options.body || '{}'));
        return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => ({ acknowledged: true }) };
      }
      if (String(url) === '/api/chat/stream' && options.method === 'POST') {
        let step = 0;
        return {
          ok: true, status: 200, redirected: false, headers: { get: () => 'text/event-stream' },
          body: {
            getReader() {
              return {
                async read() {
                  if (step++ === 0) {
                    return {
                      done: false,
                      value: new TextEncoder().encode(
                        'event: session\\ndata: {"type":"session","sessionId":91,"data":"run-91"}\\n\\n'
                        + 'event: final\\ndata: {"type":"final","sessionId":91,"data":"안녕하세요! 반갑습니다.","model":"gpt-6.2-sol"}\\n\\n'
                      )
                    };
                  }
                  return { done: true };
                },
                async cancel() {},
                releaseLock() {}
              };
            }
          }
        };
      }
      return { ok: true, status: 200, headers: { get: () => 'application/json' }, json: async () => [] };
    };

    input.value = '\\n';
    vm.runInContext('syncComposerDraftState()', context);
    strict.equal(input.value, '', 'bare newline must be cleared so placeholder remains visible');

    input.value = '안녕\\n반가워';
    vm.runInContext('syncComposerDraftState()', context);
    strict.equal(input.value, '안녕\\n반가워', 'multiline user draft must stay intact');

    vm.runInContext('restoredRunResumeInFlight = Promise.resolve(); syncSendButtonState();', context);
    strict.equal(send.disabled, true, 'restoredRunResumeInFlight must disable send button');
    vm.runInContext('restoredRunResumeInFlight = null; syncSendButtonState();', context);
    strict.equal(send.disabled, false, 'clearing restoredRunResumeInFlight must re-enable send button');

    await vm.runInContext(\`
      upsertAnswerModeBadge = () => { throw new Error('synthetic diagnostic failure'); };
      sendMessage();
    \`, context);
    await flush();
    await flush();
    strict.equal(input.value, '');
    const finalAcks = acks.filter(a => a.phase === 'final');
    strict.equal(finalAcks.length, 1, 'final ack must still be sent even if post-body diagnostic helper throws');
    strict.equal(finalAcks[0].sessionId, 91);
    strict.equal(finalAcks[0].runToken, 'run-91');
    strict.equal(elements.get('coreStatusRail').dataset.coreStatus, 'done');
  `);
});
