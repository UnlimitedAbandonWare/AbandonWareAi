// Contract tests for js/chat-mobile-continuity.js (mobile session continuity).
// Run: node --test scripts/chat_mobile_continuity_tests.cjs
// Uses a minimal fake DOM; the module only touches the public chat.js contract.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const path = require('node:path');

const { createChatMobileContinuity } =
  require(path.join(__dirname, '..', 'main/resources/static/js/chat-mobile-continuity.js'));

const OWNED_KEY = 'chat.lastOwnedSession.v1';
const CURRENT_KEY = 'chat.currentSessionId';

function camel(name) {
  return name.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
}

function matchesSelector(el, selector) {
  if (!el || !selector) return false;
  const id = selector.match(/^#([\w-]+)$/)?.[1];
  if (id) return el.id === id;
  const attrParts = selector.match(/\[data-[\w-]+(?:="[^"]*")?\]/g);
  if (attrParts && attrParts.join('') === selector) {
    return attrParts.every(part => {
      const attr = part.match(/^\[data-([\w-]+)(?:="([^"]*)")?\]$/);
      const key = camel(attr[1]);
      if (!Object.hasOwn(el.dataset || {}, key)) return false;
      return attr[2] === undefined || String(el.dataset[key]) === attr[2];
    });
  }
  return el.tagName === selector.toUpperCase();
}

function fakeElement(tag = 'div', id = '') {
  const listeners = {};
  const el = {
    tagName: tag.toUpperCase(),
    id,
    dataset: {},
    attrs: {},
    children: [],
    parentElement: null,
    value: '',
    textContent: '',
    title: '',
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    removeEventListener(type, fn) {
      listeners[type] = (listeners[type] || []).filter(f => f !== fn);
    },
    dispatchEvent(type, event = {}) {
      event.type = type;
      if (!event.target) event.target = el;
      for (const fn of listeners[type] || []) fn(event);
      let node = el.parentElement;
      while (node) {
        for (const fn of node._listeners?.[type] || []) fn(event);
        node = node.parentElement;
      }
      if (el._document) el._document.dispatch(type, event);
    },
    click() { el.dispatchEvent('click'); },
    appendChild(child) { child.parentElement = el; el.children.push(child); return child; },
    setAttribute(name, value) { el.attrs[name] = String(value); },
    getAttribute(name) { return el.attrs[name] ?? null; },
    querySelector(selector) {
      for (const child of el.children) {
        if (matchesSelector(child, selector)) return child;
        const found = child.querySelector?.(selector);
        if (found) return found;
      }
      return null;
    },
    closest(selector) {
      let node = el;
      while (node) {
        if (matchesSelector(node, selector)) return node;
        node = node.parentElement;
      }
      return null;
    },
    _listeners: listeners
  };
  return el;
}

function fakeDocument() {
  const listeners = {};
  const byId = new Map();
  const root = fakeElement('html');
  const doc = {
    readyState: 'complete',
    visibilityState: 'visible',
    root,
    _listeners: listeners,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    removeEventListener(type, fn) {
      listeners[type] = (listeners[type] || []).filter(f => f !== fn);
    },
    dispatch(type, event = {}) {
      event.type = type;
      for (const fn of listeners[type] || []) fn(event);
    },
    getElementById(id) { return byId.get(id) || null; },
    register(el) { if (el.id) byId.set(el.id, el); el._document = doc; return el; },
    querySelector(selector) { return root.querySelector(selector); },
    createElement(tag) { return fakeElement(tag); }
  };
  root._document = doc;
  return doc;
}

function fakeStorage() {
  const map = new Map();
  return {
    getItem: k => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: k => map.delete(k),
    clear: () => map.clear()
  };
}

function fakeWindow() {
  const listeners = {};
  return {
    _listeners: listeners,
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    removeEventListener(type, fn) {
      listeners[type] = (listeners[type] || []).filter(f => f !== fn);
    },
    dispatch(type, event = {}) {
      event.type = type;
      for (const fn of listeners[type] || []) fn(event);
    },
    setTimeout: (fn) => { fn(); return 0; },
    setInterval: () => 0,
    clearInterval: () => {},
    queueMicrotask: fn => fn()
  };
}

function harness({ ownerScope = 'scope-1', sessionId = null, record = null } = {}) {
  const document = fakeDocument();
  const window = fakeWindow();
  const localStorage = fakeStorage();
  const sessionStorage = fakeStorage();

  const rescue = document.register(fakeElement('input', 'googleSearchRescueToggle'));
  if (ownerScope) rescue.dataset.rescueOwnerScopeId = ownerScope;
  const modelSelect = document.register(fakeElement('select', 'modelSelect'));
  modelSelect.value = 'chatgpt-oauth:gpt-6.2-sol';
  const badge = document.register(fakeElement('span', 'chatRequestedModel'));
  const status = document.register(fakeElement('span', 'modelStatus'));
  const newChat = document.register(fakeElement('button', 'newChatBtn'));
  document.root.appendChild(newChat);
  const list = fakeElement('div');
  list.dataset.sessionModeList = 'true';
  document.root.appendChild(list);

  const calls = { refresh: [], reconcile: [], select: [] };
  window.refreshSessionList = async (reason) => { calls.refresh.push(reason); return true; };
  window.scheduleRestoredSessionTranscriptReconcile = () => calls.reconcile.push('scheduled');
  window.selectSessionCandidate = async (id) => {
    calls.select.push(id);
    sessionStorage.setItem(CURRENT_KEY, String(id));
    return true;
  };

  if (sessionId) sessionStorage.setItem(CURRENT_KEY, String(sessionId));
  if (record) localStorage.setItem(OWNED_KEY, JSON.stringify(record));

  const instance = createChatMobileContinuity({
    window, document, localStorage, sessionStorage,
    setTimeout: window.setTimeout, setInterval: () => 0, queueMicrotask: window.queueMicrotask
  });
  return { instance, document, window, localStorage, sessionStorage, rescue, modelSelect, badge, status, newChat, list, calls };
}

test('persists the current session only for a verified owner scope', () => {
  const h = harness({ sessionId: 42 });
  assert.equal(h.instance.syncOwnedSession(), true);
  const stored = JSON.parse(h.localStorage.getItem(OWNED_KEY));
  assert.equal(stored.v, 1);
  assert.equal(stored.sessionId, '42');
  assert.equal(stored.ownerScopeId, 'scope-1');
  assert.ok(stored.savedAt > 0);
});

test('never writes a durable pointer without a verified ownerScopeId', () => {
  const h = harness({ ownerScope: null, sessionId: 42 });
  assert.equal(h.instance.syncOwnedSession(), false);
  assert.equal(h.localStorage.getItem(OWNED_KEY), null);
});

test('restores the owned session on a fresh tab via selectSessionCandidate', async () => {
  const record = { v: 1, sessionId: '42', ownerScopeId: 'scope-1', savedAt: 1 };
  const h = harness({ record });
  assert.equal(await h.instance.restoreOwnedSession(), true);
  assert.deepEqual(h.calls.select, [42]);
  assert.equal(h.sessionStorage.getItem(CURRENT_KEY), '42');
});

test('restore is refused and record dropped on owner mismatch', async () => {
  const record = { v: 1, sessionId: '42', ownerScopeId: 'scope-old', savedAt: 1 };
  const h = harness({ record });
  assert.equal(await h.instance.restoreOwnedSession(), false);
  assert.deepEqual(h.calls.select, []);
  assert.equal(h.localStorage.getItem(OWNED_KEY), null);
});

test('restore waits when the owner scope is not verified yet', async () => {
  const record = { v: 1, sessionId: '42', ownerScopeId: 'scope-1', savedAt: 1 };
  const h = harness({ ownerScope: null, record });
  assert.equal(await h.instance.restoreOwnedSession(), false);
  assert.deepEqual(h.calls.select, []);
  assert.ok(h.localStorage.getItem(OWNED_KEY), 'record must survive pending verification');
});

test('restore falls back to a session row click when chat.js selection is absent', async () => {
  const record = { v: 1, sessionId: '7', ownerScopeId: 'scope-1', savedAt: 1 };
  const h = harness({ record });
  delete h.window.selectSessionCandidate;
  const row = fakeElement('button');
  row.dataset.sessionListRow = 'true';
  row.dataset.sessionId = '7';
  let clicked = false;
  row.click = () => { clicked = true; };
  h.list.appendChild(row);
  assert.equal(await h.instance.restoreOwnedSession(), true);
  assert.equal(clicked, true);
});

test('restore seeds the pointer for chat.js hydration when no row exists', async () => {
  const record = { v: 1, sessionId: '9', ownerScopeId: 'scope-1', savedAt: 1 };
  const h = harness({ record });
  delete h.window.selectSessionCandidate;
  h.window.reconcileRestoredSessionTranscript = () => h.calls.reconcile.push('reconcile');
  assert.equal(await h.instance.restoreOwnedSession(), true);
  assert.equal(h.sessionStorage.getItem(CURRENT_KEY), '9');
  assert.deepEqual(h.calls.reconcile, ['reconcile']);
});

test('new chat click invalidates the durable pointer immediately', () => {
  const h = harness({ sessionId: 42 });
  h.instance.start();
  assert.ok(h.localStorage.getItem(OWNED_KEY));
  h.document.dispatch('click', { target: h.newChat });
  assert.equal(h.localStorage.getItem(OWNED_KEY), null);
});

test('a cleared session pointer invalidates the record on next sync', () => {
  const h = harness({ sessionId: 42 });
  h.instance.syncOwnedSession();
  h.sessionStorage.removeItem(CURRENT_KEY);
  h.instance.syncOwnedSession();
  assert.equal(h.localStorage.getItem(OWNED_KEY), null);
});

test('delete of the owned session invalidates after the recheck window', () => {
  const h = harness({ sessionId: 42 });
  h.instance.start();
  const record = JSON.parse(h.localStorage.getItem(OWNED_KEY));
  const entry = fakeElement('div');
  const row = fakeElement('button');
  row.dataset.sessionListRow = 'true';
  row.dataset.sessionId = record.sessionId;
  const remove = fakeElement('button');
  remove.dataset.sessionDelete = 'true';
  entry.appendChild(row);
  entry.appendChild(remove);
  h.list.appendChild(entry);
  h.sessionStorage.removeItem(CURRENT_KEY); // chat.js clears it when deleting current
  h.document.dispatch('click', { target: remove });
  assert.equal(h.localStorage.getItem(OWNED_KEY), null);
});

test('owner change invalidates a foreign record during sync', () => {
  const h = harness({ sessionId: 42 });
  h.instance.syncOwnedSession();
  h.rescue.dataset.rescueOwnerScopeId = 'scope-2';
  h.instance.syncOwnedSession();
  const stored = JSON.parse(h.localStorage.getItem(OWNED_KEY));
  assert.equal(stored.ownerScopeId, 'scope-2');
});

test('visibilitychange to visible resyncs the list and completed answers', async () => {
  const h = harness({ sessionId: 42 });
  h.instance.start();
  h.document.dispatch('visibilitychange');
  await h.instance.state.resyncInFlight;
  assert.deepEqual(h.calls.refresh, ['mobile-resume']);
  assert.deepEqual(h.calls.reconcile, ['scheduled']);
});

test('pageshow resyncs and is debounced with visibilitychange', async () => {
  const h = harness({ sessionId: 42 });
  h.instance.start();
  h.window.dispatch('pageshow', { persisted: true });
  h.document.dispatch('visibilitychange');
  await h.instance.state.resyncInFlight;
  assert.equal(h.calls.refresh.length, 1);
});

test('resume without a pointer restores the owned session instead', async () => {
  const record = { v: 1, sessionId: '42', ownerScopeId: 'scope-1', savedAt: 1 };
  const h = harness({ record });
  h.instance.start();
  h.document.dispatch('visibilitychange');
  await h.instance.state.resyncInFlight;
  assert.deepEqual(h.calls.select, [42]);
});

test('requested-model badge is restored when overwritten by the applied model', () => {
  const h = harness({ sessionId: 42 });
  h.badge.textContent = '적용 gemma4:26b';
  h.status.textContent = '적용 gemma4:26b';
  h.instance.start();
  assert.equal(h.badge.textContent, 'chatgpt-oauth:gpt-6.2-sol');
  assert.equal(h.badge.title, 'Current model: chatgpt-oauth:gpt-6.2-sol');
  assert.equal(h.status.textContent, '적용 gemma4:26b', 'applied status pill stays untouched');
});

test('badge follows the next requested model on modelSelect change', () => {
  const h = harness({ sessionId: 42 });
  h.instance.start();
  h.modelSelect.value = 'paid:gpt-x';
  h.document.dispatch('change', { target: h.modelSelect });
  assert.equal(h.badge.textContent, 'paid:gpt-x');
});

test('record parser rejects corrupt, wrong-version, and incomplete entries', () => {
  const h = harness();
  h.localStorage.setItem(OWNED_KEY, '{bad json');
  assert.equal(h.instance.readOwnedSession(), null);
  h.localStorage.setItem(OWNED_KEY, JSON.stringify({ v: 2, sessionId: '4', ownerScopeId: 's' }));
  assert.equal(h.instance.readOwnedSession(), null);
  h.localStorage.setItem(OWNED_KEY, JSON.stringify({ v: 1, sessionId: 'abc', ownerScopeId: 's' }));
  assert.equal(h.instance.readOwnedSession(), null);
  h.localStorage.setItem(OWNED_KEY, JSON.stringify({ v: 1, sessionId: '4' }));
  assert.equal(h.instance.readOwnedSession(), null);
});

test('module anchors match the frozen chat.js contract', () => {
  const fs = require('node:fs');
  const src = fs.readFileSync(
    path.join(__dirname, '..', 'main/resources/static/js/chat-mobile-continuity.js'), 'utf8');
  for (const anchor of [
    'chat.currentSessionId', 'chat.lastOwnedSession.v1', 'rescueOwnerScopeId',
    'data-session-list-row', 'data-session-mode-list', 'chatRequestedModel',
    'modelSelect', 'visibilitychange', 'pageshow', 'selectSessionCandidate',
    'refreshSessionList', 'newChatBtn', 'data-session-delete'
  ]) {
    assert.ok(src.includes(anchor), `missing contract anchor ${anchor}`);
  }
});
