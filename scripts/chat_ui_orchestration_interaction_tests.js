// Contract tests for A06-A09 UI interaction, ownership, restore, focus, and zero-network guarantees.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const PROJ_PATH = path.join(__dirname, '../main/resources/static/js/chat-mechanism-projection.js');
const TRACE_PATH = path.join(__dirname, '../main/resources/static/js/chat-trace-ui.js');
const MAP_PATH = path.join(__dirname, '../main/resources/static/js/chat-mechanism-map.js');
const PV_PATH = path.join(__dirname, '../main/resources/static/js/chat-progress-view.js');

function makeNode(tag = 'div', ownerDoc = null) {
  const attrs = new Map();
  const listeners = new Map();
  const children = [];
  let hidden = false;
  let text = '';
  const el = {
    tagName: tag.toUpperCase(),
    className: '',
    id: '',
    type: '',
    disabled: false,
    open: false,
    isConnected: true,
    parentElement: null,
    ownerDocument: ownerDoc,
    dataset: {},
    style: {},
    get hidden() { return hidden; },
    set hidden(v) { hidden = Boolean(v); },
    get children() { return children; },
    get childElementCount() { return children.length; },
    get firstChild() { return children[0] || null; },
    get firstElementChild() { return children[0] || null; },
    get lastElementChild() { return children[children.length - 1] || null; },
    get nextElementSibling() {
      const p = el.parentElement;
      if (!p) return null;
      const idx = p.children.indexOf(el);
      return idx >= 0 ? p.children[idx + 1] || null : null;
    },
    get textContent() { return text || children.map((c) => c.textContent).join(''); },
    set textContent(v) { text = String(v ?? ''); children.length = 0; },
    classList: {
      toggle() {}, add() {}, remove() {}, contains: (c) => el.className.split(/\s+/).includes(c),
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    hasAttribute(k) { return attrs.has(k); },
    removeAttribute(k) { attrs.delete(k); },
    addEventListener(ev, fn) { (listeners.get(ev) || listeners.set(ev, []).get(ev)).push(fn); },
    dispatch(ev, detail = {}) { (listeners.get(ev) || []).forEach((fn) => fn({ target: el, detail, preventDefault() {} })); },
    click() { if (!el.disabled) el.dispatch('click'); },
    focus() { el.__focused = true; },
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        n.parentElement = el;
        n.isConnected = el.isConnected;
        children.push(n);
      }
    },
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        if (!n) continue;
        n.parentElement = el;
        n.isConnected = el.isConnected;
        children.unshift(n);
      }
    },
    after(...nodes) {
      const p = el.parentElement;
      if (!p) return;
      const idx = p.children.indexOf(el);
      nodes.forEach((n, off) => { n.parentElement = p; n.isConnected = p.isConnected; p.children.splice(idx + 1 + off, 0, n); });
    },
    remove() {
      const p = el.parentElement;
      if (!p) return;
      const idx = p.children.indexOf(el);
      if (idx >= 0) p.children.splice(idx, 1);
      el.parentElement = null;
      el.isConnected = false;
    },
    replaceChildren(...nodes) { children.length = 0; el.append(...nodes); },
    contains(target) {
      if (target === el) return true;
      return children.some((c) => c.contains(target));
    },
    matches(sel) {
      if (!sel) return false;
      return sel.split(',').some((part) => {
        const s = part.trim();
        if (s === '.message.assistant') return el.classList.contains('message') && el.classList.contains('assistant');
        if (s === '.answer-provenance') return el.classList.contains('answer-provenance');
        if (s === '.awx-trace-slot') return el.classList.contains('awx-trace-slot');
        if (s === '.chat-answer-body') return el.classList.contains('chat-answer-body');
        if (s.startsWith('.')) return el.classList.contains(s.slice(1));
        if (s === '[data-wait-cube]') return Object.hasOwn(el.dataset, 'waitCube');
        if (s === '[data-cube-step]') return Object.hasOwn(el.dataset, 'cubeStep');
        if (s === '[data-wait-label]') return Object.hasOwn(el.dataset, 'waitLabel');
        if (s === '[data-chat-mechanism-flow]') return Object.hasOwn(el.dataset, 'chatMechanismFlow');
        if (s === '[data-chat-Progress-Status]' || s === '[data-chat-progress-status]') return Object.hasOwn(el.dataset, 'chatProgressStatus');
        if (s === '[tabindex]:not([tabindex="-1"])') return attrs.has('tabindex') && attrs.get('tabindex') !== '-1';
        return el.tagName.toLowerCase() === s.toLowerCase();
      });
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        for (const c of n.children) {
          if (c.matches(sel)) out.push(c);
          walk(c);
        }
      };
      walk(el);
      return out;
    },
    querySelector(sel) { return el.querySelectorAll(sel)[0] || null; },
    scrollIntoView() { el.__scrolled = true; },
  };
  return el;
}

function loadUiHarness({ adminDiag = false, graphStatus = 'ready', sources = [{ source: 'https://example.com', title: 'Doc 1', marker: '1', cited: true }] } = {}) {
  const projectionApi = require(PROJ_PATH);
  const mapApi = require(MAP_PATH);
  let fetchCalls = 0;
  let activeEl = null;
  const docListeners = new Map();
  const graphViews = new WeakMap();
  const fakeWin = {
    AwxChatMechanismProjection: projectionApi,
    AwxChatMechanismMap: mapApi,
    ChatEvidenceGraph: { view: (a) => graphViews.get(a) || { status: graphStatus, sources }, sourceLabel: (s) => s?.title || '' },
    fetch: () => { fetchCalls += 1; return Promise.resolve(); },
    requestAnimationFrame: (cb) => { cb(); return 1; },
    cancelAnimationFrame: () => {},
  };
  const chatWindow = makeNode('div', null);
  chatWindow.id = 'chatWindow';
  const fakeDoc = {
    defaultView: fakeWin,
    get activeElement() { return activeEl; },
    getElementById: (id) => (id === 'chatWindow' ? chatWindow : null),
    querySelector: (s) => (s === '[data-admin-diagnostics]' && adminDiag ? makeNode('div', fakeDoc) : null),
    createElement: (tag) => {
      const node = makeNode(tag, fakeDoc);
      const origFocus = node.focus;
      node.focus = () => { activeEl = node; origFocus(); };
      return node;
    },
    createElementNS: (_ns, tag) => makeNode(tag, fakeDoc),
    addEventListener: (ev, fn) => (docListeners.get(ev) || docListeners.set(ev, []).get(ev)).push(fn),
    dispatchEvent: (ev) => (docListeners.get(ev.type) || []).forEach((fn) => fn(ev)),
  };
  chatWindow.ownerDocument = fakeDoc;
  fakeWin.document = fakeDoc;
  fakeWin.window = fakeWin;
  const ctx = vm.createContext({
    window: fakeWin, document: fakeDoc, WeakMap, WeakSet, Map, Set,
    Number, Object, Array, String, Boolean, Math, performance: { now: () => 100 },
    MutationObserver: class { observe() {} }, queueMicrotask: (fn) => fn(),
  });
  vm.runInContext(fs.readFileSync(TRACE_PATH, 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(PV_PATH, 'utf8'), ctx);
  return {
    traceUi: fakeWin.AwxChatTraceUi,
    pv: fakeWin.AwxChatProgressView,
    projApi: projectionApi,
    fakeDoc, chatWindow, graphViews,
    node: (tag) => makeNode(tag, fakeDoc),
    getFetchCalls: () => fetchCalls,
    getActive: () => activeEl,
  };
}

test('S03: live wait cube reflects observed SSE phases and skipped retrieval without timer bloat', () => {
  const h = loadUiHarness();
  const a = h.node('article'); a.className = 'message assistant'; a.dataset.state = 'pending';
  const wp = h.node('div'); wp.className = 'chat-wait-progress';
  const wl = h.node('span'); wl.dataset.waitLabel = '';
  wp.append(wl); a.append(wp); h.chatWindow.append(a);

  h.pv.observe(a, 'question_analysis_started');
  const cube = wp.querySelector('[data-wait-cube]');
  assert.ok(cube, '.chat-wait-cube must mount on wait progress');
  assert.equal(cube.dataset.activeLayer, 'top');
  h.pv.observe(a, 'web_search_running');
  assert.equal(cube.dataset.activeLayer, 'mid');
  h.pv.observe(a, 'retrieval_completed_skipped');
  assert.equal(cube.dataset.retrievalSkipped, 'true');
  h.pv.observe(a, 'answer_generation_started');
  assert.equal(cube.dataset.activeLayer, 'bot');
});

test('A06/A09: provenance placement, non-interactive summary flow, 7-node click, focus & isolation', () => {
  const h = loadUiHarness({ adminDiag: false });
  const a1 = h.node('article'); a1.className = 'message assistant'; a1.dataset.state = 'ready';
  const slot1 = h.node('div'); slot1.className = 'awx-trace-slot';
  const prov1 = h.node('section'); prov1.className = 'answer-provenance';
  const a2 = h.node('article'); a2.className = 'message assistant'; a2.dataset.state = 'ready';
  h.chatWindow.append(a1, slot1, prov1, a2);

  h.traceUi.upsertSummary(a1, { executionTrace: { facts: { 'rag.dynamic.route': 'WEB_SEARCH_RAG', observedModel: 'gpt-6.2-sol' } } });
  h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 1 } });
  const panel1 = prov1.nextElementSibling;
  assert.ok(Object.hasOwn(panel1.dataset, 'chatMechanism'), '[data-chat-mechanism] must sit after .answer-provenance');
  const summary = panel1.querySelector('summary');
  assert.equal(summary.querySelectorAll('button,a,details,[tabindex]:not([tabindex="-1"])').length, 0);
  assert.ok(summary.querySelector('[data-chat-mechanism-flow]').textContent.includes('웹 검색 RAG'));

  const nodes1 = panel1.querySelectorAll('.chat-mechanism-node');
  assert.equal(nodes1.length, 7);
  nodes1[2].focus();
  nodes1[2].click();
  assert.equal(nodes1[2].getAttribute('aria-pressed'), 'true');
  assert.equal(h.getActive(), nodes1[2]);
  assert.equal(h.getFetchCalls(), 0);

  // Separate assistant A2 keeps independent state
  h.traceUi.upsertSummary(a2, { executionTrace: { facts: { 'rag.dynamic.route': 'DIRECT_ANSWER' } } });
  h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });
  assert.ok(a2.nextElementSibling.textContent.includes('직접 답변'));
  assert.ok(panel1.textContent.includes('웹 검색 RAG'));
});

test('S03: provenance jump respects post-render hide/detach and prevents focus/scroll steal', () => {
  const h = loadUiHarness({ graphStatus: 'ready' });
  const a = h.node('article'); a.className = 'message assistant'; a.dataset.state = 'ready';
  const prov = h.node('section'); prov.className = 'answer-provenance';
  h.chatWindow.append(a, prov);

  const s = h.projApi.buildMechanismProjection(null, {}, { executionTrace: { facts: { 'finalAnswer.publicEvidenceCount': 1 } } });
  h.pv.restore(a, { mechanismProjection: s }, false);
  const panel = prov.nextElementSibling;
  const jumpBtn = panel.querySelector('.chat-mechanism-jump-sources');
  assert.equal(jumpBtn.hidden, false);
  assert.equal(jumpBtn.disabled, false);

  // Hide provenance AFTER button render and click: must NOT scroll or move focus
  prov.setAttribute('aria-hidden', 'true');
  const sentinelBtn = h.node('button');
  sentinelBtn.focus();
  jumpBtn.click();
  assert.equal(prov.__scrolled, undefined);
  assert.equal(h.getActive(), sentinelBtn);
  assert.equal(jumpBtn.disabled, true);
});

test('S03: legacy restore parity (admin OFF vs ON) & never overwrites structured summary; final-less stays pending', () => {
  for (const adminDiag of [false, true]) {
    const h = loadUiHarness({ adminDiag });
    const legacyNode = h.node('article'); legacyNode.className = 'message assistant'; legacyNode.dataset.state = 'ready';
    const pendingNode = h.node('article'); pendingNode.className = 'message assistant'; pendingNode.dataset.state = 'pending';
    h.chatWindow.append(legacyNode, pendingNode);

    h.pv.restore(legacyNode, { legacyUnobserved: true }, false);
    const legPanel = legacyNode.nextElementSibling;
    assert.ok(legPanel.textContent.includes('저장된 응답'));
    assert.ok(legPanel.textContent.includes('실행 세부 정보 미관측'));

    // Structured answer followed by accidental legacyUnobserved restore must keep structured projection
    const sNode = h.node('article'); sNode.className = 'message assistant'; sNode.dataset.state = 'ready';
    h.chatWindow.append(sNode);
    const s = h.projApi.buildMechanismProjection(null, {}, { executionTrace: { facts: { 'rag.dynamic.route': 'LITE_RAG' } } });
    h.pv.restore(sNode, { mechanismProjection: s }, false);
    h.pv.restore(sNode, { legacyUnobserved: true }, false);
    assert.ok(sNode.nextElementSibling.textContent.includes('경량 RAG'));

    // final-less pending node must never mount completed mechanism panel
    h.pv.capture(pendingNode, { mechanismProjection: s });
    h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });
    assert.equal(pendingNode.nextElementSibling, null);
  }
});
