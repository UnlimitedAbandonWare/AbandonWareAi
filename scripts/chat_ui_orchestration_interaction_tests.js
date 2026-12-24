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

function detachFromParent(node) {
  const old = node?.parentElement;
  if (!old) return;
  const idx = old.children.indexOf(node);
  if (idx >= 0) old.children.splice(idx, 1);
  node.parentElement = null;
  old.ownerDocument?._recordRemoval(old, node);
}

function setConnectedTree(node, connected) {
  if (!node) return;
  node.isConnected = connected;
  for (const c of node.children || []) setConnectedTree(c, connected);
}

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
    isConnected: false,
    parentElement: null,
    get parentNode() { return el.parentElement; },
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
    focus() { el.__focused = true; ownerDoc?._setActive?.(el); },
    animate(keyframes, options) { return ownerDoc._animate(el, keyframes, options); },
    append(...nodes) {
      for (const n of nodes) {
        if (!n) continue;
        detachFromParent(n);
        n.parentElement = el;
        setConnectedTree(n, el.isConnected);
        children.push(n);
      }
    },
    prepend(...nodes) {
      for (let i = nodes.length - 1; i >= 0; i--) {
        const n = nodes[i];
        if (!n) continue;
        detachFromParent(n);
        n.parentElement = el;
        setConnectedTree(n, el.isConnected);
        children.unshift(n);
      }
    },
    after(...nodes) {
      const p = el.parentElement;
      if (!p) return;
      nodes.forEach((n) => {
        if (!n) return;
        detachFromParent(n);
        n.parentElement = p;
        setConnectedTree(n, p.isConnected);
      });
      const idx = p.children.indexOf(el);
      p.children.splice(idx + 1, 0, ...nodes.filter(Boolean));
    },
    remove() { detachFromParent(el); setConnectedTree(el, false); },
    replaceChildren(...nodes) {
      for (const child of [...children]) child.remove();
      el.append(...nodes);
    },
    contains(target) { return target === el || children.some((c) => c.contains(target)); },
    matches(sel) {
      if (!sel) return false;
      return sel.split(',').some((part) => {
        const s = part.trim();
        if (s === '.message.assistant') return el.classList.contains('message') && el.classList.contains('assistant');
        const dataSelector = /^([^\[]*)\[(data-[\w-]+)(?:="([^"]*)")?\]$/.exec(s);
        if (dataSelector) {
          const [, base, attr, expected] = dataSelector;
          const key = attr.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
          const value = el.dataset[key] ?? el.getAttribute(attr);
          return (!base || el.matches(base)) && (expected === undefined ? value != null : value === expected);
        }
        if (s.startsWith('.')) return el.classList.contains(s.slice(1));
        if (s === '[tabindex]:not([tabindex="-1"])') return attrs.has('tabindex') && attrs.get('tabindex') !== '-1';
        return el.tagName.toLowerCase() === s.toLowerCase();
      });
    },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => { for (const c of n.children) { if (c.matches(sel)) out.push(c); walk(c); } };
      walk(el);
      return out;
    },
    querySelector(sel) { return el.querySelectorAll(sel)[0] || null; },
    scrollIntoView() { el.__scrolled = true; },
  };
  return el;
}

function makeBrowserStubs(deferFrames) {
  const animations = new Set();
  const mediaListeners = new Set();
  const observers = new Map();
  const frames = new Map();
  let frameId = 0;
  let abortOnCancel = null;
  let abortErrors = 0;
  const media = {
    matches: false,
    addEventListener(type, fn) { if (type === 'change') mediaListeners.add(fn); },
    removeEventListener(type, fn) { if (type === 'change') mediaListeners.delete(fn); },
  };
  class MutationObserver {
    constructor(callback) { this.callback = callback; this.records = []; }
    observe(target, options) { observers.set(this, { target, options }); }
    takeRecords() { return this.records.splice(0); }
    disconnect() { observers.delete(this); this.takeRecords(); }
  }
  return {
    animations, mediaListeners, observers, frames, MutationObserver,
    get abortErrors() { return abortErrors; },
    throwOnCancel(animation) { abortOnCancel = animation; },
    animate(target, keyframes, options) {
      const animation = {
        target, keyframes, options, playState: 'running',
        pause() { this.playState = 'paused'; },
        play() { this.playState = 'running'; },
        cancel() {
          this.playState = 'idle';
          animations.delete(this);
          if (this !== abortOnCancel) return;
          abortOnCancel = null;
          abortErrors += 1;
          throw Object.assign(new Error('Aborted'), { name: 'AbortError', code: 20 });
        },
      };
      animations.add(animation);
      return animation;
    },
    matchMedia(query) { return query === '(prefers-reduced-motion: reduce)' ? media : null; },
    setReducedMotion(matches) {
      if (media.matches === matches) return;
      media.matches = matches;
      for (const fn of [...mediaListeners]) fn({ type: 'change', matches });
    },
    recordRemoval(parent, child) {
      for (const [observer, { target, options }] of observers) {
        if (options.childList && (target === parent || (options.subtree && target.contains(parent)))) {
          observer.records.push({ type: 'childList', target: parent, removedNodes: [child] });
        }
      }
    },
    flushMutations() {
      for (const observer of [...observers.keys()]) {
        const records = observer.takeRecords();
        if (records.length) observer.callback(records, observer);
      }
    },
    requestAnimationFrame(fn) {
      const id = ++frameId;
      if (deferFrames) frames.set(id, fn);
      else fn(100);
      return id;
    },
    cancelAnimationFrame(id) { frames.delete(id); },
  };
}

function loadUiHarness({ adminDiag = false, graphStatus = 'ready', deferFrames = false, sources = [{ source: 'https://example.com', title: 'Doc 1', marker: '1', cited: true }] } = {}) {
  const projectionApi = require(PROJ_PATH);
  const browser = makeBrowserStubs(deferFrames);
  let fetchCalls = 0;
  let activeEl = null;
  const docListeners = new Map();
  const graphViews = new WeakMap();
  const fakeWin = {
    AwxChatMechanismProjection: projectionApi,
    ChatEvidenceGraph: { view: (a) => graphViews.get(a) || { status: graphStatus, sources }, sourceLabel: (s) => s?.title || '' },
    fetch: () => { fetchCalls += 1; return Promise.resolve(); },
    requestAnimationFrame: browser.requestAnimationFrame,
    cancelAnimationFrame: browser.cancelAnimationFrame,
    matchMedia: browser.matchMedia,
    MutationObserver: browser.MutationObserver,
  };
  const chatWindow = makeNode('div', null);
  chatWindow.id = 'chatWindow';
  chatWindow.isConnected = true;
  const fakeDoc = {
    defaultView: fakeWin,
    hidden: false,
    _setActive: (node) => { activeEl = node; },
    _animate: browser.animate,
    _recordRemoval: browser.recordRemoval,
    get activeElement() { return activeEl; },
    getElementById: (id) => (id === 'chatWindow' ? chatWindow : null),
    querySelector: (s) => (s === '[data-admin-diagnostics]' && adminDiag ? makeNode('div', fakeDoc) : null),
    createElement: (tag) => makeNode(tag, fakeDoc),
    createElementNS: (_ns, tag) => makeNode(tag, fakeDoc),
    addEventListener: (ev, fn) => (docListeners.get(ev) || docListeners.set(ev, new Set()).get(ev)).add(fn),
    removeEventListener: (ev, fn) => docListeners.get(ev)?.delete(fn),
    dispatchEvent: (ev) => [...(docListeners.get(ev.type) || [])].forEach((fn) => fn(ev)),
  };
  chatWindow.ownerDocument = fakeDoc;
  fakeWin.document = fakeDoc;
  fakeWin.window = fakeWin;
  const ctx = vm.createContext({
    window: fakeWin, document: fakeDoc, WeakMap, WeakSet, Map, Set,
    Number, Object, Array, String, Boolean, Math, performance: { now: () => 100 },
    MutationObserver: browser.MutationObserver, queueMicrotask,
  });
  vm.runInContext(fs.readFileSync(MAP_PATH, 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(TRACE_PATH, 'utf8'), ctx);
  vm.runInContext(fs.readFileSync(PV_PATH, 'utf8'), ctx);
  return {
    traceUi: fakeWin.AwxChatTraceUi,
    pv: fakeWin.AwxChatProgressView,
    projApi: projectionApi,
    mapApi: fakeWin.AwxChatMechanismMap,
    fakeDoc, chatWindow, graphViews, browser,
    visibilityListenerCount: () => docListeners.get('visibilitychange')?.size ?? 0,
    node: (tag) => makeNode(tag, fakeDoc),
    getFetchCalls: () => fetchCalls,
    isActive: (el) => activeEl === el,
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

test('live and restored summaries distinguish request flags from observed search lanes', () => {
  for (const restored of [false, true]) {
    const h = loadUiHarness({ adminDiag: false });
    for (const observed of [false, true]) {
      const answer = h.node('article');
      answer.className = 'message assistant';
      answer.dataset.state = 'ready';
      h.chatWindow.append(answer);
      const facts = {
        ragUsed: true,
        'web.codex.searchCallObserved': true,
        'chat.subsystem.graphRagState': 'SKIPPED_BY_POLICY',
        'chat.subsystem.legacyReason': 'TIMEOUT_OR_BUDGET',
        ...(observed && restored ? { 'chat.request.useRag': false } : {})
      };
      const fields = { executionTrace: { facts }, ...(observed && !restored ? { ragRequested: false } : {}) };
      h.traceUi.upsertSummary(answer, fields, { restored });
      if (!restored) h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: {} });
      const text = answer.nextElementSibling.textContent;
      assert.ok(text.includes('내부 벡터 검색 요청 ' + (observed ? '꺼짐' : '미관측')));
      assert.match(text, /웹 검색 사용 관측/);
      assert.match(text, /그래프 탐색 정책상 생략/);
      assert.match(text, /대기 시간 또는 검색 예산 한도/);
      assert.doesNotMatch(text, /HTTP [45]\d{2}/);
    }
    assert.equal(h.getFetchCalls(), 0);
  }
});

test('search completion is bound to the recorded operation across live replay and restore', () => {
  const h = loadUiHarness({ adminDiag: false });
  const start = { eventType: 'SEARCH_STARTED', seq: 1, taskIdHash: 'task1',
    actorId: 'retrieval:rag', operationIdHash: 'query1', lifecycleState: 'STARTED' };
  for (const [state, label] of [['COMPLETED', '완료'], ['PARTIAL', '부분 완료'],
    ['FAILED', '실패'], ['CANCELLED', '중단됨'], [null, '시작 기록 (종료 미관측)']]) {
    for (const restored of [false, true]) {
      const answer = h.node('article');
      answer.className = 'message assistant';
      answer.dataset.state = 'ready';
      h.chatWindow.append(answer);
      const terminal = { ...start, eventType: 'SEARCH_COMPLETED', seq: 5, lifecycleState: state };
      const rows = [start, { ...terminal, seq: 2, taskIdHash: 'task2', lifecycleState: 'FAILED' },
        { ...terminal, seq: 3, operationIdHash: 'other', lifecycleState: 'FAILED' },
        { ...terminal, seq: 4, actorId: 'retrieval:public_evidence', eventType: 'EVIDENCE_FOUND', lifecycleState: 'COMPLETED' }];
      if (state) rows.push(terminal, { ...terminal, seq: 6, lifecycleState: 'FAILED' });
      if (!restored) rows.forEach(event => h.pv.observeExecutionEvent(answer, event));
      h.traceUi.upsertSummary(answer, { executionTrace: {
        executionEvents: rows, facts: { 'execution.events.omittedCount': 5 }
      } }, { restored });
      if (!restored) h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: {} });
      const text = answer.nextElementSibling.textContent;
      assert.ok(text.includes('자료 검색 · ' + label), state + ' ' + restored);
      assert.match(text, /출처 연결 · 완료/);
      assert.match(text, /실행 이벤트 5건 생략/);
    }
  }
});

test('stored budget values preserve omissions, exact zero, and the final release decision', () => {
  const h = loadUiHarness({ adminDiag: false });
  const base = { 'timeBudget.policy.elapsedMs': 63301, 'timeBudget.policy.userNoticeCode': 'EVIDENCE_READY',
    'finalAnswer.releaseStatus': 'UNVERIFIED', 'finalAnswer.verificationStatus': 'partial' };
  const render = facts => {
    const answer = h.node('article');
    answer.className = 'message assistant';
    answer.dataset.state = 'ready';
    h.chatWindow.append(answer);
    h.traceUi.upsertSummary(answer, { executionTrace: { facts } }, { restored: true });
    const panel = answer.nextElementSibling;
    assert.doesNotMatch(panel.textContent, /답변에 필요한 근거를 확보했습니다/);
    return panel;
  };
  const missing = render(base);
  assert.match(missing.textContent, /경과\(ms\) 63,301/);
  assert.doesNotMatch(missing.textContent, /(?:예산|잔여|누적작업|예약)\(ms\) \d/);
  const remaining = render({ ...base, 'timeBudget.policy.remainingMs': 10 });
  assert.match(remaining.textContent, /잔여\(ms\) 10/);
  for (const cause of ['NONE', 'PARENT_BUDGET_EXHAUSTED', 'PROVIDER_RATE_LIMIT_429', 'AUTH_OR_FORBIDDEN', 'USER_CANCELLED']) {
    const previous = render({ ...base, 'timeBudget.policy.remainingMs': 0,
      'timeBudget.policy.decision': 'STOP', 'timeBudget.policy.causeClass': cause });
    assert.match(previous.textContent, /잔여\(ms\) 0/);
    assert.ok(previous.textContent.includes('원인 ' + cause));
    assert.match(previous.querySelector('summary').textContent, /일부 내용만 확인했습니다/);
  }
  const held = render({ ...base, 'finalAnswer.releaseAllowed': false,
    'finalAnswer.releaseStatus': 'HOLD', 'finalAnswer.releaseReason': 'claim_source_binding_unresolved' });
  assert.match(held.querySelector('summary').textContent, /답변 보류/);
  assert.match(held.textContent, /claim_source_binding_unresolved/);
  assert.doesNotMatch(held.textContent, /일부 내용만 확인했습니다/);
});

test('search receipts agree in fresh open and restored closed panels for all providers', () => {
  for (const restored of [false, true]) {
    for (const provider of ['naver', 'brave', 'serpapi', 'tavily', 'exa']) {
      const h = loadUiHarness();
      const answer = h.node('article');
      answer.className = 'message assistant';
      answer.dataset.state = 'ready';
      h.chatWindow.append(answer);
      const row = { provider, outcome: 'OK', clientAttemptObserved: true, providerReceiptObserved: true,
        returnedCount: 3, afterFilterCount: 2, providerAttemptId: 'hash:111111111111' };
      h.traceUi.upsertSummary(answer, {
        searchProviders: [], executionTrace: { facts: {}, searches: [row] },
      }, { restored });
      h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });
      const panel = answer.nextElementSibling;
      assert.match(panel.querySelector('summary').textContent, /웹 검색 완료 · 반환 3건 · 필터 후 2건/, provider);
      assert.match(panel.textContent, /검색 처리/);
      assert.match(panel.textContent, /반환 3건 · 필터 후 2건/);
      assert.equal(Boolean(panel.open), !restored);
      if (!restored) {
        panel.querySelector('summary').click();
        panel.open = false; // Fake DOM does not implement the native details toggle.
        h.traceUi.upsertSummary(answer, { executionTrace: {
          facts: { 'finalAnswer.presentationHeld': true }, searches: [row]
        } });
        h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });
        assert.equal(answer.nextElementSibling, panel);
        assert.equal(panel.open, false, 'late warning or replay must respect a manual close');
        assert.match(panel.textContent, /반환 3건 · 필터 후 2건/);
      }
    }
  }
});

test('execution history distinguishes missing prompt evidence from an observed zero', () => {
  for (const [count, expected] of [[undefined, '미관측'], [0, '0건'], [3, '3건']]) {
    const h = loadUiHarness({ adminDiag: false });
    const answer = h.node('article');
    answer.className = 'message assistant';
    answer.dataset.state = 'ready';
    h.chatWindow.append(answer);
    const facts = { 'rag.lineage.status': 'OK', 'rag.lineage.retrievedCount': 8,
      'finalAnswer.publicEvidenceCount': 1 };
    if (count !== undefined) facts['rag.lineage.promptEvidenceCount'] = count;
    const executionEvents = [{ eventType: 'SEARCH_STARTED', seq: 1, taskIdHash: 'task1',
      actorId: 'retrieval:rag', operationIdHash: 'query1', lifecycleState: 'STARTED' }];
    h.traceUi.upsertSummary(answer, { executionTrace: { facts, executionEvents } });
    h.fakeDoc.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 1 } });
    assert.ok(answer.nextElementSibling.textContent.includes(
      '탐색 8건 → 프롬프트 ' + expected + ' → 최종 출처 1건'), expected);
  }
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
  assert.equal(Object.hasOwn(panel1.dataset, 'chatMechanism'), true, '[data-chat-mechanism] must sit after .answer-provenance');
  const summary = panel1.querySelector('summary');
  assert.equal(summary.querySelectorAll('button,a,details,[tabindex]:not([tabindex="-1"])').length, 0);
  assert.ok(summary.querySelector('[data-chat-mechanism-flow]').textContent.includes('웹 검색 RAG'));

  const nodes1 = panel1.querySelectorAll('.chat-mechanism-node');
  assert.equal(nodes1.length, 7);
  nodes1[2].focus();
  nodes1[2].click();
  assert.equal(nodes1[2].getAttribute('aria-pressed'), 'true');
  assert.equal(h.isActive(nodes1[2]), true);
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
  assert.equal(h.isActive(sentinelBtn), true);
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
    assert.equal(pendingNode.nextElementSibling?.matches?.('[data-chat-mechanism]') || false, false);
  }
});

test('S04: body citation count matches .answer-citation chips and jump stays hidden on ready empty sources', () => {
  const h = loadUiHarness({ graphStatus: 'ready', sources: [{ source: 'https://example.com', title: 'Doc 1', marker: '1', cited: true }] });
  const a = h.node('article'); a.className = 'message assistant'; a.dataset.state = 'ready';
  const body = h.node('div'); body.className = 'chat-answer-body';
  const c1 = h.node('span'); c1.className = 'answer-citation';
  const c2 = h.node('span'); c2.className = 'answer-citation';
  body.append(c1, c2); a.append(body);
  const prov = h.node('section'); prov.className = 'answer-provenance';
  h.chatWindow.append(a, prov);

  const s = h.projApi.buildMechanismProjection(null, {}, { executionTrace: { facts: { 'finalAnswer.publicEvidenceCount': 1 } } });
  h.pv.restore(a, { mechanismProjection: s }, false);
  const panel = prov.nextElementSibling;
  assert.ok(panel.textContent.includes('공개 1 · 본문 2'), 'must count .answer-citation chip occurrences (2)');

  // Empty readable sources on a visible .answer-provenance must NOT expose jump button
  const aEmpty = h.node('article'); aEmpty.className = 'message assistant'; aEmpty.dataset.state = 'ready';
  const provEmpty = h.node('section'); provEmpty.className = 'answer-provenance';
  h.chatWindow.append(aEmpty, provEmpty);
  h.graphViews.set(aEmpty, { status: 'ready', sources: [] });
  h.pv.restore(aEmpty, { mechanismProjection: s }, false);
  const emptyJump = provEmpty.nextElementSibling.querySelector('.chat-mechanism-jump-sources');
  assert.equal(emptyJump.hidden, true);
  assert.equal(emptyJump.disabled, true);
});

test('S05: two valid vector receipts avoid fake 0 counts, unactivated graph preserves unknown, and public=0 respects ready DOM chips', () => {
  const h = loadUiHarness({ graphStatus: 'ready', sources: [{ source: 'https://example.com', title: 'Doc 1', marker: '1', cited: true }] });
  const a = h.node('article'); a.className = 'message assistant'; a.dataset.state = 'ready';
  const body = h.node('div'); body.className = 'chat-answer-body';
  body.append(Object.assign(h.node('span'), { className: 'answer-citation' }));
  a.append(body);
  h.chatWindow.append(a);

  const s = h.projApi.buildMechanismProjection(null, {}, {
    executionTrace: { facts: { 'rag.dynamic.route': 'DIRECT_ANSWER', 'finalAnswer.publicEvidenceCount': 0 } },
    vectorRetrievals: [
      { executionId: '11111111-1111-1111-1111-111111111111', bindingVerified: true, outcome: 'OK', storeAttempts: 1, storeResponses: 1, rawMatchCount: 3, keptCount: 2 },
      { executionId: '22222222-2222-2222-2222-222222222222', bindingVerified: true, outcome: 'OK', storeAttempts: 1, storeResponses: 1, rawMatchCount: 4, keptCount: 1 },
    ],
  });
  h.pv.restore(a, { mechanismProjection: s }, false);
  const panel = a.nextElementSibling;
  const vecBtn = panel.querySelectorAll('.chat-mechanism-node').find((b) => b.dataset.nodeId === 'vector');
  assert.equal(vecBtn.textContent.includes('후보 0·채택 0'), false);
  assert.ok(vecBtn.textContent.includes('집계 미관측'));

  const graphBtn = panel.querySelectorAll('.chat-mechanism-node').find((b) => b.dataset.nodeId === 'graph');
  graphBtn.click();
  assert.equal(panel.textContent.includes('이 답변에서는 실행되지 않음'), false);
  assert.ok(panel.textContent.includes('실행 여부 미관측'));
  assert.ok(panel.textContent.includes('공개 0 · 본문 1'));

  // Excluded graph without subsystemState/start receipt must align summary and inspector
  const aEx = h.node('article'); aEx.className = 'message assistant'; aEx.dataset.state = 'ready';
  h.chatWindow.append(aEx);
  const sEx = h.projApi.buildMechanismProjection(null, {}, {
    executionTrace: { facts: { 'rag.dynamic.route': 'GRAPH_RAG', 'rag.dynamic.kgReason': 'excluded_by_plan' } },
  });
  h.pv.restore(aEx, { mechanismProjection: sEx }, false);
  const pEx = aEx.nextElementSibling;
  const gExBtn = pEx.querySelectorAll('.chat-mechanism-node').find((b) => b.dataset.nodeId === 'graph');
  assert.ok(gExBtn.textContent.includes('계획·요청 제외'));
  gExBtn.click();
  assert.ok(pEx.textContent.includes('계획 또는 요청으로 제외됨'));
});

function mountWaitRow(h) {
  const assistant = h.node('article');
  assistant.className = 'message assistant';
  assistant.dataset.state = 'pending';
  const row = h.node('div');
  row.className = 'chat-wait-progress';
  const label = h.node('span');
  label.dataset.waitLabel = '';
  row.append(label);
  assistant.append(row);
  h.chatWindow.append(assistant);
  return { assistant, row };
}

function mountAnswerMap(h) {
  const assistant = h.node('article');
  assistant.className = 'message assistant';
  assistant.dataset.state = 'ready';
  const panel = h.node('details');
  panel.open = true;
  panel.append(h.node('summary'));
  h.chatWindow.append(assistant, panel);
  const summary = { mechanismProjection: h.projApi.buildMechanismProjection(null, {}, {
    status: 'ready',
    executionTrace: { facts: { 'rag.dynamic.route': 'DIRECT_ANSWER' } },
  }) };
  h.mapApi.syncAnswerMap(assistant, { panel }, summary);
  return { assistant, panel, summary, svg: panel.querySelector('.chat-mechanism-cube-svg') };
}

function blockNodes(svg) {
  return new Map(svg.querySelectorAll('[data-block-id]').map(node => [node.dataset.blockId, node]));
}

function constellationLinks(svg, kind) {
  return svg.querySelector('[data-constellation-links]').querySelectorAll('path[data-link-kind="' + kind + '"]');
}

function animationsFor(h, svg) {
  return [...h.browser.animations].filter(animation => svg.contains(animation.target));
}

test('U03/S06: generation re-enters after verification and expansion until the body appears', () => {
  const h = loadUiHarness();
  const { assistant, row } = mountWaitRow(h);
  const phases = [
    ['answer_generation_started', 'answer', 'bot', '답변 작성 중'],
    ['search_verification_started', 'verify', 'mid', '검색 결과 교차검증 중'],
    ['search_expansion_started', 'search', 'mid', '추가 근거 검색 중'],
    ['answer_generation_started', 'answer', 'bot', '답변 작성 중'],
  ];
  for (const [event, step, layer, label] of phases) {
    h.pv.observe(assistant, event);
    assert.equal(row.querySelector('[data-chat-progress-status]').textContent, label, event);
    assert.equal(row.querySelector('[data-chat-progress-step="' + step + '"]').dataset.state, 'active', event);
    assert.equal(row.querySelector('[data-wait-cube]').dataset.activeLayer, layer, event);
  }
  const status = row.querySelector('[data-chat-progress-status]');
  const history = row.querySelector('.chat-progress-details').querySelector('ol');
  const recorded = () => history.children.map(node => node.textContent);
  const expectedHistory = ['요청을 준비하는 중', ...phases.map(([, , , label]) => label)];
  assert.deepEqual(recorded(), expectedHistory);
  h.pv.observe(assistant, 'question_analysis_started');
  assert.equal(status.textContent, '답변 작성 중');
  assert.deepEqual(recorded(), expectedHistory);

  h.pv.observe(assistant, 'search_verification_started');
  h.pv.observe(assistant, 'search_expansion_started');
  h.pv.observeDisplay(assistant, 'body');
  const historyAtBody = recorded();
  assert.equal(status.textContent, '추가 근거 검색 중');
  h.pv.observe(assistant, 'answer_generation_started');
  h.pv.observe(assistant, 'question_analysis_started');
  assert.equal(status.textContent, '추가 근거 검색 중');
  assert.equal(row.querySelector('[data-wait-cube]').dataset.activeLayer, 'mid');
  assert.deepEqual(recorded(), historyAtBody);
});

test('U04: WEB_SEARCH_RAG leaves unobserved providers idle and detaches only the failed provider during fallback', () => {
  const h = loadUiHarness();
  const { row } = mountWaitRow(h);
  const route = 'WEB_SEARCH_RAG';
  const sync = liveBlocks => h.mapApi.syncWaitCube(row, { liveBlocks }).querySelector('.chat-wait-cube__svg');
  const planned = sync({ pipelineSnapshot: { route } });
  assert.equal(planned.dataset.route, route);
  assert.equal(blockNodes(planned).get('web').dataset.blockState, 'unseen');
  const providerBlocks = planned.querySelectorAll('[data-provider]');
  assert.deepEqual(providerBlocks.map(block => block.dataset.provider), ['naver', 'brave', 'codex']);
  for (const block of providerBlocks) {
    assert.equal(block.dataset.blockState, 'unseen');
    assert.equal(block.dataset.active, 'false');
    assert.equal(block.dataset.motionMode, 'none');
  }
  assert.equal(h.browser.animations.size, 0);

  const svg = sync({
    blocks: [{ id: 'retrieve', status: 'done', reason: 'web:fail' }, { id: 'model', status: 'running' }],
    pipelineSnapshot: { route, agentWebSearch: { providers: [
      { provider: 'naver', outcome: 'FAIL_SOFT', maskedBy: 'brave' },
      { provider: 'brave', outcome: 'OK', returnedCount: 3, keptCount: 2 },
    ] } },
  });
  const blocks = blockNodes(svg);
  assert.deepEqual([...blocks.values()].filter(node => node.dataset.blockState === 'detached_failed')
    .map(node => node.dataset.blockId), ['naver']);
  assert.equal(blocks.get('naver').dataset.motionMode, 'detach');
  assert.equal(blocks.get('naver').dataset.active, 'false');
  assert.equal(blocks.get('codex').dataset.blockState, 'unseen');
  assert.equal(blocks.get('web').dataset.blockState, 'fallback_active');
  const brave = blocks.get('brave');
  assert.equal(brave.dataset.blockState, 'fallback_active');
  assert.equal(brave.dataset.active, 'true');
  assert.equal(brave.dataset.motionMode, 'dock');
  assert.ok(Number(brave.dataset.dockOrder) > Number(blocks.get('web').dataset.dockOrder));
  assert.ok(constellationLinks(svg, 'evidence').some(link => link.dataset.linkKey === 'answer~brave:evidence'));
  assert.ok(constellationLinks(svg, 'evidence').every(link => !link.dataset.linkKey.includes('naver')));
});

test('an unobserved route does not detach Plan, while a route failure still does', () => {
  const projection = require(PROJ_PATH);
  const cases = [
    { status: 'warn', reason: 'route_unobserved', state: 'unseen', motion: 'none' },
    { status: 'warn', reason: 'route_provider_warn', state: 'detached_failed', motion: 'detach' },
    { status: 'failed', reason: 'route_failed', state: 'detached_failed', motion: 'detach' },
  ];
  for (const { status, reason, state, motion } of cases) {
    const h = loadUiHarness();
    const { assistant, row } = mountWaitRow(h);
    h.pv.observe(assistant, 'retrieval_started');
    const signal = { blocks: [
      { id: 'intake', status: 'done' },
      { id: 'route', status, reason },
      { id: 'retrieve', status: 'done', reason: 'web:2-vector:0' },
    ] };
    const assembly = projection.projectBlockAssembly(null, signal);
    h.pv.observeBlocks(assistant, signal);
    const svg = row.querySelector('.chat-wait-cube__svg');
    const plan = blockNodes(svg).get('plan');
    assert.deepEqual([assembly.byId.plan.state, plan.dataset.blockState, plan.dataset.motionMode],
      [state, state, motion], reason);
  }
});

test('a weighted fusion receipt does not mark independent reranking as executed', () => {
  const h = loadUiHarness();
  const { assistant, row } = mountWaitRow(h);
  const fusion = { method: 'WEIGHTED_RRF', nonemptyInputs: 2, outputCount: 3 };
  const signal = { blocks: [{ id: 'rerank', status: 'done', reason: 'fusion:weighted_rrf:3' }] };
  const assembly = h.projApi.projectBlockAssembly({ fusion }, signal);
  assert.equal(assembly.byId.fusion.state, 'docked');
  h.pv.observeBlocks(assistant, signal);
  const svg = row.querySelector('.chat-wait-cube__svg');
  assert.equal(blockNodes(svg).get('fusion').dataset.blockState, 'docked');
  assert.equal(svg.dataset.strata, 'natural');
  const reranked = { blocks: [{ id: 'rerank', status: 'done', reason: 'ce:executed' }] };
  assert.equal(h.projApi.projectBlockAssembly({ fusion }, reranked).byId.fusion.state, 'reranked');
  h.pv.observeBlocks(assistant, reranked);
  assert.equal(svg.dataset.strata, 'reranked');
});

test('DIRECT_ANSWER marks search blocks skipped while answer generation stays active', () => {
  const h = loadUiHarness();
  const { assistant, row } = mountWaitRow(h);
  h.pv.observe(assistant, 'answer_generation_started');
  h.pv.observeBlocks(assistant, {
    pipelineSnapshot: { route: 'DIRECT_ANSWER' },
    blocks: [{ id: 'retrieve', status: 'running' }],
  });
  const svg = row.querySelector('.chat-wait-cube__svg');
  const blocks = blockNodes(svg);
  assert.equal(svg.dataset.route, 'DIRECT_ANSWER');
  for (const id of ['web', 'vector', 'graph']) {
    assert.equal(blocks.get(id).dataset.blockState, 'skipped', id);
    assert.equal(blocks.get(id).dataset.routeSkipped, 'true', id);
    assert.equal(blocks.get(id).dataset.active, 'false', id);
  }
  assert.ok(svg.querySelectorAll('[data-provider]').every(block => block.dataset.active === 'false'));
  assert.equal(blocks.get('answer').dataset.blockState, 'active');
  assert.equal(constellationLinks(svg, 'evidence').length, 0);
});

test('GRAPH_RAG draws graph constellation paths after observed KG retrieval', () => {
  const h = loadUiHarness();
  const { assistant, row } = mountWaitRow(h);
  h.pv.observe(assistant, 'answer_generation_started');
  h.pv.observeBlocks(assistant, { pipelineSnapshot: { route: 'GRAPH_RAG' } });
  const svg = row.querySelector('.chat-wait-cube__svg');
  assert.equal(svg.dataset.route, 'GRAPH_RAG');
  assert.equal(svg.dataset.graphLinked, 'false');
  assert.equal(blockNodes(svg).get('graph').dataset.blockState, 'unseen');
  assert.equal(constellationLinks(svg, 'graph').length, 0);

  h.pv.observeBlocks(assistant, { blocks: [{ id: 'retrieve', status: 'done', reason: 'kg:ok' }] });
  assert.equal(svg.dataset.graphLinked, 'true');
  assert.equal(blockNodes(svg).get('graph').dataset.blockState, 'graph_linked');
  const links = constellationLinks(svg, 'graph');
  assert.deepEqual(links.map(link => link.dataset.linkKey), ['answer~graph:graph']);
  assert.match(links[0].getAttribute('d'), /^M [\d.]+ [\d.]+ Q [\d.]+ [\d.]+ [\d.]+ [\d.]+$/);
});

test('skipped and failed compression keep the prism inactive', () => {
  const h = loadUiHarness();
  const { assistant, row } = mountWaitRow(h);
  h.pv.observe(assistant, 'answer_generation_started');
  for (const [status, state, density, opacity, linkCount] of [
    ['done', 'active', 'compressed', '0.42', 1],
    ['skipped', 'skipped', 'open', '0.1', 0],
    ['failed', 'detached_failed', 'open', '0.1', 0],
  ]) {
    h.pv.observeBlocks(assistant, { blocks: [{ id: 'compress', status }] });
    const svg = row.querySelector('.chat-wait-cube__svg');
    const prism = svg.querySelector('[data-inner-prism]');
    assert.equal(blockNodes(svg).get('compression').dataset.blockState, state, status);
    assert.equal(svg.dataset.density, density, status);
    assert.equal(prism.getAttribute('opacity'), opacity, status);
    assert.equal(constellationLinks(svg, 'compression').length, linkCount, status);
  }
});

test('requestIdHash replays seeded SVG coordinates with bounded variation and stable block states', () => {
  const h = loadUiHarness();
  function snapshot(requestIdHash) {
    const { assistant, row } = mountWaitRow(h);
    h.pv.observe(assistant, 'answer_generation_started');
    h.pv.observeBlocks(assistant, {
      traceSignal: { requestIdHash },
      pipelineSnapshot: { route: 'WEB_SEARCH_RAG' },
      blocks: [{ id: 'compress', status: 'done' }, { id: 'retrieve', status: 'done', reason: 'web:ok' }],
    });
    const svg = row.querySelector('.chat-wait-cube__svg');
    const blocks = [...blockNodes(svg)].map(([id, node]) => {
      const position = node.querySelector('[data-iso-position]').getAttribute('transform');
      const match = /^translate\(([\d.]+) ([\d.]+)\)$/.exec(position);
      assert.ok(match, 'SVG position for ' + id);
      const coordinates = match.slice(1).map(Number);
      const trajectory = node.dataset.trajectory.split(',').map(Number);
      return { id, state: node.dataset.blockState, coordinates, trajectory };
    });
    return { seed: svg.dataset.seedHash, density: svg.dataset.density, blocks };
  }

  const first = snapshot('hash:111111111111');
  const other = snapshot('hash:222222222222');
  assert.deepEqual(snapshot('hash:111111111111'), first);
  assert.notEqual(other.seed, first.seed);
  const states = frame => frame.blocks.map(({ id, state }) => [id, state]);
  assert.equal(first.density, 'compressed');
  assert.equal(other.density, first.density);
  assert.equal(new Map(states(first)).get('compression'), 'active');
  assert.deepEqual(states(other), states(first));
  assert.notDeepEqual(other.blocks.map(block => block.coordinates), first.blocks.map(block => block.coordinates));
  for (const { coordinates: [x, y], trajectory: [dx, dy] } of [...first.blocks, ...other.blocks]) {
    assert.ok(x >= 24 && x <= 296 && y >= 24 && y <= 124, 'block lies within the SVG layout bounds');
    assert.ok(Math.abs(dx) <= 34 && Math.abs(dy) <= 22, 'animation trajectory is bounded');
  }
});

test('U10/U11: reduced motion cancels WAAPI and visibility pauses and resumes the same handles', () => {
  const h = loadUiHarness();
  h.browser.setReducedMotion(true);
  const { assistant, row } = mountWaitRow(h);
  h.pv.observe(assistant, 'answer_generation_started');
  const waitSvg = row.querySelector('.chat-wait-cube__svg');
  const answer = mountAnswerMap(h);
  const stages = [waitSvg, answer.svg];
  for (const svg of stages) assert.equal(svg.dataset.motion, 'cancel');
  assert.equal(h.browser.animations.size, 0);

  h.browser.setReducedMotion(false);
  for (const svg of stages) {
    assert.equal(svg.dataset.motion, 'play');
    assert.ok(animationsFor(h, svg).length > 0);
  }
  const running = [...h.browser.animations];
  for (const [hidden, mode, state] of [[true, 'pause', 'paused'], [false, 'play', 'running']]) {
    h.fakeDoc.hidden = hidden;
    h.fakeDoc.dispatchEvent({ type: 'visibilitychange' });
    for (const svg of stages) assert.equal(svg.dataset.motion, mode);
    assert.deepEqual([...h.browser.animations], running);
    assert.ok(running.every(animation => animation.playState === state));
  }
  h.browser.setReducedMotion(true);
  for (const svg of stages) assert.equal(svg.dataset.motion, 'cancel');
  assert.equal(h.browser.animations.size, 0);
  assert.ok(running.every(animation => animation.playState === 'idle'));
  h.mapApi.cleanupWaitCube(row);
  h.mapApi.cleanupAnswerMap(answer.assistant);
});

test('U12: explicit cleanup and wait-row removal release every animation and lifecycle handle in 20 cycles', () => {
  const h = loadUiHarness({ deferFrames: true });
  const { browser, mapApi } = h;
  const baselineObservers = browser.observers.size;
  assert.equal(h.visibilityListenerCount(), 0);
  assert.equal(browser.mediaListeners.size, 0);

  for (let cycle = 1; cycle <= 20; cycle += 1) {
    const manual = mountWaitRow(h);
    h.pv.observe(manual.assistant, 'answer_generation_started');
    const waitMotions = animationsFor(h, manual.row.querySelector('.chat-wait-cube__svg'));
    const answer = mountAnswerMap(h);
    const answerMotions = animationsFor(h, answer.svg);
    assert.ok(waitMotions.length > 0 && answerMotions.length > 1, 'both stages must own live animations');
    assert.ok([...waitMotions, ...answerMotions].every(animation => animation.playState === 'running'));
    assert.equal(browser.observers.size, baselineObservers + 1);
    assert.equal(h.visibilityListenerCount(), 2);
    assert.equal(browser.mediaListeners.size, 2);

    if (cycle === 1) browser.throwOnCancel(waitMotions[0]);
    assert.doesNotThrow(() => mapApi.cleanupWaitCube(manual.row));
    assert.ok(waitMotions.every(animation => animation.playState === 'idle'));
    assert.deepEqual([...browser.animations], answerMotions);
    assert.equal(browser.observers.size, baselineObservers);
    manual.assistant.remove();

    const automatic = mountWaitRow(h);
    h.pv.observe(automatic.assistant, 'answer_generation_started');
    const removedMotions = animationsFor(h, automatic.row.querySelector('.chat-wait-cube__svg'));
    assert.ok(removedMotions.length > 0);
    assert.equal(browser.observers.size, baselineObservers + 1);
    automatic.row.remove();
    browser.flushMutations();
    assert.ok(removedMotions.every(animation => animation.playState === 'idle'));
    assert.deepEqual([...browser.animations], answerMotions);
    assert.equal(browser.observers.size, baselineObservers);
    assert.equal(h.visibilityListenerCount(), 1);
    assert.equal(browser.mediaListeners.size, 1);
    automatic.assistant.remove();

    mapApi.syncAnswerMap(answer.assistant, { panel: answer.panel }, answer.summary);
    assert.equal(browser.frames.size, 1);
    if (cycle === 1) browser.throwOnCancel(answerMotions[0]);
    assert.doesNotThrow(() => mapApi.cleanupAnswerMap(answer.assistant));
    assert.equal(browser.abortErrors, 2, 'the first cycle must exercise AbortError in both cleanup paths');
    assert.ok(answerMotions.every(animation => animation.playState === 'idle'), 'cleanup continues after AbortError');
    answer.assistant.remove();
    answer.panel.remove();
    browser.flushMutations();

    assert.deepEqual({
      animations: browser.animations.size,
      extraObservers: browser.observers.size - baselineObservers,
      frames: browser.frames.size,
      visibilityListeners: h.visibilityListenerCount(),
      mediaListeners: browser.mediaListeners.size,
    }, { animations: 0, extraObservers: 0, frames: 0, visibilityListeners: 0, mediaListeners: 0 }, 'cycle ' + cycle);
  }
});
