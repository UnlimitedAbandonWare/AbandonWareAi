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
