'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8');

test('admin diagnostics require confirmed preference and inspector cannot grant access or override OFF', () => {
  const template = fs.readFileSync('main/resources/templates/chat-ui.html', 'utf8');
  const toggle = template.match(/<input[^>]*data-chat-trace-toggle[^>]*>/)?.[0];
  assert.ok(toggle);
  assert.doesNotMatch(toggle, /\bchecked\b/);
  assert.equal(harness({ enabled:false }).ui.withDebugQuery('/chat'), '/chat');
  assert.equal(harness({ enabled:false, inspector:true }).ui.withDebugQuery('/chat'), '/chat');
  assert.match(harness({ enabled:true, inspector:true }).ui.withDebugQuery('/chat'), /debug=true/);
  const ordinary = harness({ enabled:false, inspector:true, admin:false });
  assert.equal(ordinary.ui.withDebugQuery('/chat'), '/chat');
  assert.equal(ordinary.ui.upsert(ordinary.assistant(), {html:'<details>private</details>'}), null);
  assert.equal(ordinary.fetchCalls.length, 0);
});

test('an unchecked owner verification never emits debug or accepts raw trace', () => {
  const h = harness({ preference: 'checking' });
  const assistant = h.assistant();
  assert.equal(h.ui.withDebugQuery('/chat'), '/chat');
  assert.equal(h.ui.upsert(assistant, {html:'<details class="search-trace">private</details>'}), null);
  assert.equal(h.ui.restore(assistant, {snapshotId:'owned-only', fields:{sessionId:'42'}}), null);
  assert.equal(h.sanitizerCalls.length, 0);
  assert.equal(h.fetchCalls.length, 0);
});

test('operator sees a safe per-answer notice while checking or after failure, with expansion preserved', () => {
  const h = harness({enabled:false, preference:'checking'});
  const assistant = h.assistant();
  const panel = h.ui.upsertSummary(assistant, {observedModel:'private-while-checking'});
  assert.ok(panel);
  assert.equal(panel.hidden, false);
  assert.match(panel.firstElementChild.textContent, /표시 권한 확인 중/);
  assert.doesNotMatch(panel.querySelector('.awx-trace-overview').textContent, /private-while-checking/);
  panel.open = true;
  h.toggle.dataset.tracePreference = 'unavailable';
  h.setEnabled(false);
  assert.equal(panel.open, true);
  assert.match(panel.firstElementChild.textContent, /표시 권한 미확인/);
  assert.equal(h.fetchCalls.length, 0);
  h.toggle.dataset.tracePreference = 'verified';
  h.setEnabled(true);
  assert.equal(panel.open, true);
  assert.doesNotMatch(panel.firstElementChild.textContent, /권한/);
  h.setEnabled(false);
  assert.equal(panel.hidden, true);
  const ordinary = harness({admin:false, enabled:false, preference:'checking'});
  assert.equal(ordinary.ui.upsertSummary(ordinary.assistant(), {observedModel:'ordinary'}), null);
});

for (const trigger of ['retry', 'back-forward cache']) {
  test('same-owner ' + trigger + ' restores a live-only final and manually closed nested details', () => {
    const h = harness();
    const assistant = h.assistant();
    const html = '<details class="search-trace trace-final trace-open-suggested"><summary>Search Trace live only</summary></details>';
    const panel = h.ui.upsert(assistant, {html});
    const live = panel.querySelector('details.trace-final');
    assert.equal(live.open, true);
    panel.listeners.click({target:live.firstElementChild});
    live.open = false;
    if (trigger === 'back-forward cache') h.windowListeners.pagehide?.({persisted:true});
    h.toggle.dataset.tracePreference = 'checking';
    h.setEnabled(false);
    assert.equal(panel.isConnected, true);
    assert.equal(panel.querySelector('details.trace-final'), null);
    assert.doesNotMatch(panel.innerHTML, /live only/);
    assert.equal(h.ui.withDebugQuery('/chat'), '/chat');
    assert.equal(h.ui.upsert(assistant, {html}), null);
    assert.equal(h.fetchCalls.length, 0);
    h.toggle.dataset.tracePreference = 'verified';
    h.setEnabled(true);
    assert.equal(panel.querySelector('details.trace-final'), live);
    assert.equal(live.open, false);
    assert.equal(panel.open, true);
    assert.equal(h.ui.needsRecovery(assistant), false);
    h.ui.upsert(assistant, {html});
    assert.equal(panel.querySelector('details.trace-final').open, false);
    assert.equal(h.fetchCalls.length, 0);
  });
}

test('pending working detail is discarded for explicit OFF or a changed owner', () => {
  for (const ownerReset of [false, true]) {
    const h = harness();
    const assistant = h.assistant();
    const panel = h.ui.restore(assistant, {snapshotId:'suspended-owned', fields:{sessionId:'42', observedModel:'suspended-model'}});
    const html = '<details class="search-trace trace-final"><summary>Search Trace suspended</summary></details>';
    h.ui.upsert(assistant, {html});
    h.toggle.dataset.tracePreference = 'checking';
    h.setEnabled(false);
    assert.equal(panel.dataset.traceSnapshotId, undefined);
    assert.doesNotMatch(panel.innerHTML, /suspended/);
    h.toggle.dataset.tracePreference = 'verified';
    h.setEnabled(ownerReset, {traceOwnerReset:ownerReset});
    if (!ownerReset) h.setEnabled(true);
    assert.equal(panel.hidden, true);
    assert.equal(panel.dataset.traceSnapshotId, undefined);
    assert.doesNotMatch(panel.innerHTML, /suspended/);
    assert.equal(h.fetchCalls.length, 0);
  }
});

test('owner revalidation aborts an in-flight owned snapshot before reading a late response', async () => {
  let release;
  let bodyReads = 0;
  const h = harness({fetchImpl: url => new Promise(resolve => {
    release = () => resolve({url:new URL(url, 'http://localhost').href, ok:true, status:200,
      headers:{get: key => key === 'content-type' ? 'text/html' : null},
      text:async () => { bodyReads++; return '<details data-trace-redacted="1" class="search-trace">late</details>'; }});
  })});
  const panel = h.ui.restore(h.assistant(), {snapshotId:'in-flight', fields:{sessionId:'42'}});
  panel.open = true;
  panel.listeners.toggle();
  assert.equal(h.fetchCalls.length, 1);
  h.toggle.dataset.tracePreference = 'checking';
  h.setEnabled(false);
  assert.equal(h.fetchCalls[0].init.signal.aborted, true);
  assert.equal(panel.dataset.traceSnapshotId, undefined);
  release();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(bodyReads, 0);
  assert.equal(h.sanitizerCalls.length, 0);
  assert.equal(h.fetchCalls.length, 1);
  assert.match(panel.firstElementChild.textContent, /표시 권한 확인 중/);
});

test('non-persisted pagehide still disposes the working trace panel', () => {
  const h = harness();
  const panel = h.ui.upsert(h.assistant(), {html:'<details class="search-trace trace-final">live</details>'});
  h.windowListeners.pagehide({persisted:false});
  assert.equal(panel.isConnected, false);
  assert.equal(h.root.querySelector('[data-role="trace"]'), null);
});

class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.parentElement = null;
    this.dataset = {};
    this.className = '';
    this.textContent = '';
    this.listeners = {};
    this.open = false;
    this.style = {};
  }
  get nodeType() { return 1; }
  get classList() {
    const names = this.className.split(/\s+/).filter(Boolean);
    names.contains = name => names.includes(name);
    return names;
  }
  get childNodes() { return this.children; }
  get firstElementChild() { return this.children[0] || null; }
  get cells() { return this.children.filter(child => ['TD', 'TH'].includes(child.tagName)); }
  get innerHTML() { return this.textContent + this.children.map(child => child.outerHTML).join(''); }
  get outerHTML() { return '<' + this.tagName + '>' + this.innerHTML + '</' + this.tagName + '>'; }
  closest(tag) {
    for (let node = this; node; node = node.parentElement) {
      if (node.tagName === tag.toUpperCase()) return node;
    }
    return null;
  }
  contains(target) { return this === target || this.children.some(child => child.contains?.(target)); }
  matches(selector) {
    const match = /^(\w+)?(?:\.([\w-]+))?$/.exec(selector);
    return Boolean(match && (!match[1] || this.tagName === match[1].toUpperCase()) &&
      (!match[2] || this.classList.includes(match[2])));
  }
  get isConnected() { return Boolean(this.connected || this.parentElement?.isConnected); }
  append(...children) { children.forEach(child => this.appendChild(child)); }
  prepend(child) { this.insertBefore(child, this.firstElementChild); }
  appendChild(child) {
    if (child.nodeType === 11) {
      [...child.children].forEach(node => this.appendChild(node));
      return child;
    }
    if (child.parentElement) child.remove();
    child.parentElement = this;
    this.children.push(child);
    return child;
  }
  insertBefore(child, reference) {
    if (child.parentElement) child.remove();
    const index = this.children.indexOf(reference);
    this.children.splice(index < 0 ? this.children.length : index, 0, child);
    child.parentElement = this;
    return child;
  }
  replaceChildren(...children) {
    this.children.forEach(child => { child.parentElement = null; });
    this.children = [];
    this.append(...children);
  }
  after(next) {
    const siblings = this.parentElement.children;
    siblings.splice(siblings.indexOf(this) + 1, 0, next);
    next.parentElement = this.parentElement;
  }
  setAttribute() {}
  addEventListener(name, callback) { this.listeners[name] = callback; }
  querySelectorAll(selector) {
    const all = [];
    const walk = node => {
      for (const child of node.children || []) {
        const match = /^(\w+)?(?:\.([\w-]+))?$/.exec(selector);
        if ((selector === '[data-role="trace"]' && child.dataset?.role === 'trace') ||
            (selector === '[class]' && child.className) ||
            (match && (!match[1] || child.tagName === match[1].toUpperCase()) &&
              (!match[2] || child.classList.includes(match[2])))) all.push(child);
        walk(child);
      }
    };
    walk(this);
    return all;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  remove() {
    if (!this.parentElement) return;
    const siblings = this.parentElement.children;
    siblings.splice(siblings.indexOf(this), 1);
    this.parentElement = null;
  }
}

class Fragment extends Element {
  constructor() { super('fragment'); }
  get nodeType() { return 11; }
}

test('answer overview is populated in the collapsed diagnostic panel without fetching snapshots', () => {
  const h = harness();
  const panel = h.ui.restore(h.assistant(), { snapshotId: 'overview', fields: {
    observedModel: 'synthetic-model', 'prompt.citableEvidenceCount': '0', 'orch.mode': 'STRIKE'
  } });
  const overview = panel.parentElement.querySelector('.awx-trace-overview');
  assert.ok(overview);
  assert.equal(overview.parentElement, panel);
  assert.equal(panel.parentElement.hidden, false);
  assert.match(overview.textContent, /synthetic-model/);
  assert.doesNotMatch(overview.textContent, /Brave:/);
  assert.doesNotMatch(overview.textContent, /Naver:/);
  assert.match(overview.textContent, /프롬프트 인용 가능 출처: 0/);
  assert.match(overview.textContent, /STRIKE/);
  assert.equal(panel.open, false);
  assert.equal(h.fetchCalls.length, 0);
});

test('requested model, candidate totals and execution mode never become observations', () => {
  const h = harness();
  const panel = h.ui.restore(h.assistant(), { snapshotId: 'unknown', fields: {
    modelUsed: 'requested-model', finalContextCount: '12', executionMode: 'AUTO'
  } });
  const overview = panel.parentElement.querySelector('.awx-trace-overview');
  assert.ok(overview);
  for (const field of ['모델', '응답 제공자', '벡터 검색 실행', '웹 요청', '프롬프트 인용 가능 출처', '최종 공개 출처', '모드']) {
    assert.ok(overview.textContent.includes(field + ': 미관측'), field);
  }
  assert.doesNotMatch(overview.textContent, /모델: requested-model|출처: 12|모드: AUTO/);
  assert.equal(h.fetchCalls.length, 0);
});

test('OFF clears diagnostic data and ON accepts a fresh same-answer summary without fetching', () => {
  const h = harness();
  const assistant = h.assistant();
  const panel = h.ui.upsertSummary(assistant, { observedModel: 'synthetic-model' });
  const overview = panel.querySelector('.awx-trace-overview');
  assert.match(overview.textContent, /synthetic-model/);
  h.setEnabled(false);
  assert.equal(panel.parentElement.hidden, true);
  assert.equal(overview.textContent, '');
  h.setEnabled(true);
  assert.equal(panel.parentElement.hidden, true);
  assert.equal(overview.textContent, '');
  assert.equal(h.ui.upsertSummary(assistant, { observedModel: 'fresh-model' }), panel);
  assert.equal(panel.parentElement.hidden, false);
  assert.match(overview.textContent, /fresh-model/);
  assert.doesNotMatch(overview.textContent, /synthetic-model/);
  assert.equal(panel.open, false);
  assert.equal(h.fetchCalls.length, 0);
});

test('model-only final preserves the same answer evidence count and mode', () => {
  const h = harness();
  const assistant = h.assistant();
  const panel = h.ui.restore(assistant, { snapshotId: 'same-answer', fields: {
    'prompt.citableEvidenceCount': '0', 'orch.mode': 'STRIKE'
  } });
  h.ui.upsertSummary(assistant, { observedModel: 'synthetic-model' });
  const overview = panel.parentElement.querySelector('.awx-trace-overview');
  assert.match(overview.textContent, /synthetic-model/);
  assert.match(overview.textContent, /프롬프트 인용 가능 출처: 0/);
  assert.match(overview.textContent, /STRIKE/);
  assert.equal(h.fetchCalls.length, 0);
});

test('first restore preserves observations already received for that assistant', () => {
  const h = harness();
  const assistant = h.assistant();
  h.ui.upsertSummary(assistant, { observedModel: 'synthetic-model' });
  const panel = h.ui.restore(assistant, { snapshotId: 'same-answer', fields: {
    'prompt.citableEvidenceCount': '3', 'orch.mode': 'NORMAL'
  } });
  assert.match(panel.parentElement.querySelector('.awx-trace-overview').textContent, /synthetic-model/);
});

test('missing or invalid partial observations do not erase validated observations', () => {
  const h = harness();
  const assistant = h.assistant();
  const panel = h.ui.upsertSummary(assistant, {
    observedModel: 'synthetic-model', 'prompt.citableEvidenceCount': '0', 'orch.mode': 'NORMAL'
  });
  h.ui.upsertSummary(assistant, { observedModel: null, 'prompt.citableEvidenceCount': -1, 'orch.mode': 'AUTO' });
  assert.match(panel.parentElement.querySelector('.awx-trace-overview').textContent,
    /synthetic-model.*프롬프트 인용 가능 출처: 0.*NORMAL/);
});

test('another assistant or a changed session never inherits prior summary observations', () => {
  const h = harness();
  const first = h.assistant();
  h.ui.restore(first, { snapshotId: 'first', fields: {
    sessionId: '42', observedModel: 'first-model', 'prompt.citableEvidenceCount': '7', 'orch.mode': 'STRIKE'
  } });
  const second = h.ui.upsertSummary(h.assistant(), { observedModel: 'second-model' });
  assert.doesNotMatch(second.parentElement.querySelector('.awx-trace-overview').textContent, /first-model|STRIKE|프롬프트 인용 가능 출처: 7/);
  const rebound = h.ui.restore(first, { snapshotId: 'second', fields: {sessionId: '43', observedModel: 'second-model'} });
  assert.doesNotMatch(rebound.parentElement.querySelector('.awx-trace-overview').textContent, /first-model|STRIKE|프롬프트 인용 가능 출처: 7/);
});

test('session-only rebinding clears observations even when the snapshot id is unchanged', () => {
  const h = harness();
  const assistant = h.assistant();
  h.ui.restore(assistant, {snapshotId:'same-id', fields: {sessionId:'42', observedModel:'first-model',
    observedProvider:'first_provider', 'prompt.citableEvidenceCount':'7', 'orch.mode':'STRIKE'}});
  const panel = h.ui.restore(assistant, {snapshotId:'same-id', fields: {sessionId:'43', observedModel:'second-model'}});
  const overview = panel.parentElement.querySelector('.awx-trace-overview');
  assert.match(overview.textContent, /second-model/);
  assert.doesNotMatch(overview.textContent, /first-model|first_provider|STRIKE|프롬프트 인용 가능 출처: 7/);
  assert.equal(h.fetchCalls.length, 0);
});

test('partial final preserves a validated response provider until identity changes', () => {
  const h = harness();
  const assistant = h.assistant();
  const panel = h.ui.upsertSummary(assistant, {observedProvider:'chatgpt_oauth'});
  h.ui.upsertSummary(assistant, {observedModel:'synthetic-model', observedProvider:null});
  assert.match(panel.parentElement.querySelector('.awx-trace-overview').textContent,
    /응답 제공자: chatgpt_oauth/);
});

test('forbidden owned detail retains safe summary without reading the response body or falling back', async () => {
  let bodyReads = 0;
  const h = harness({fetchResponse:{ok:false, status:403, text:async()=>{bodyReads++; return 'PRIVATE_BODY';}}});
  const panel = h.ui.restore(h.assistant(), {snapshotId:'forbidden', fields:{sessionId:'42', observedProvider:'chatgpt_oauth'}});
  assert.equal(h.fetchCalls.length, 0);
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(panel.dataset.traceError, 'unauthorized');
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /권한 없음/);
  assert.match(panel.parentElement.querySelector('.awx-trace-overview').textContent, /응답 제공자: chatgpt_oauth/);
  assert.equal(bodyReads, 0);
  assert.equal(h.fetchCalls.length, 1);
  assert.equal(h.fetchCalls[0].url, '/api/chat/sessions/42/traces/forbidden/html');
});

test('restored validation accepts the four observed fields in addition to the existing bounded projection', () => {
  const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
  const ctx = vm.createContext({});
  vm.runInContext(chat.slice(chat.indexOf('const TURN_TRACE_SNAPSHOT_ID'),
    chat.indexOf('function sessionListRowMetadata(')), ctx);
  const fields = Object.fromEntries(Array.from({length:16}, (_, i) => ['field'+i, 'safe']));
  Object.assign(fields, {observedModel:'model-'+'x'.repeat(174), observedProvider:'chatgpt_oauth',
    'prompt.citableEvidenceCount':'0', 'orch.mode':'NORMAL'});
  assert.equal(ctx.validateTurnTraces([{turnId:1,snapshotId:'owned',fields}]).length,1);
  fields.extra = 'overflow';
  assert.equal(ctx.validateTurnTraces([{turnId:1,snapshotId:'owned',fields}]).length,0);
});

test('session restore drops foreign and ambiguous trace bindings but keeps the exact assistant', () => {
  const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
  const ctx = vm.createContext({});
  vm.runInContext(chat.slice(chat.indexOf('function strictBackendSessionId('), chat.indexOf('\n}', chat.indexOf('function strictBackendSessionId(')) + 2), ctx);
  vm.runInContext(chat.slice(chat.indexOf('const TURN_TRACE_SNAPSHOT_ID'), chat.indexOf('function sessionListRowMetadata(')), ctx);
  const trace = (turnId, snapshotId, sessionId = '42', assistantMessageId = String(turnId)) =>
    ({turnId, snapshotId, fields:{sessionId, assistantMessageId}});
  const detail = { id:42, messages:[{role:'assistant', content:'synthetic answer', id:7}], turnTraces:[
    trace(1,'belongs-elsewhere','43'), trace(2,'mismatched-owner','42','7'),
    trace(3,'duplicate-first'), trace(3,'duplicate-second'), trace(4,'shared'), trace(5,'shared'),
    trace(7,'exact')
  ]};
  const validated = ctx.validateSessionDetail(42, detail);
  const bound = ctx.turnTracesByTurnId(validated.turnTraces);
  assert.deepEqual([...bound.keys()], [7]);
  assert.equal(bound.get(7).snapshotId, 'exact');
});

test('chat forwards status-only trace frames without inventing HTML', () => {
  const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
  const captured = [];
  const ctx = vm.createContext({window:{AwxChatTraceUi:{upsert:(bubble, view) => captured.push({bubble, ...view})}},
    stripAssistantReasoningBlocks: value => value.replace('PRIVATE', '')});
  vm.runInContext(chat.slice(chat.indexOf('function replaceWithSanitizedHtml('), chat.indexOf('function selectionEntropySignal(')), ctx);
  const bubble = {};
  ctx.renderTraceHtml({traceSignal:{detailStatus:'summary_only', detailReason:'sse_utf8_limit'}}, bubble);
  ctx.renderTraceHtml({html:'PRIVATE<details>safe</details>'}, bubble);
  assert.deepEqual(captured, [
    {bubble, html:'', detailStatus:'summary_only', detailReason:'sse_utf8_limit'},
    {bubble, html:'<details>safe</details>', detailStatus:undefined, detailReason:undefined}
  ]);
});

test('observed response provider is shown without claiming a search provider outcome', () => {
  const h = harness();
  const panel = h.ui.restore(h.assistant(), {snapshotId:'provider', fields: {
    observedProvider: 'chatgpt_oauth', observedModel: 'synthetic-model'
  }});
  const overview = panel.parentElement.querySelector('.awx-trace-overview');
  assert.match(overview.textContent, /응답 제공자: chatgpt_oauth/);
  assert.doesNotMatch(overview.textContent, /Brave:|Naver:/);
  assert.doesNotMatch(overview.textContent, /서버 처리/);
  assert.equal(h.fetchCalls.length, 0);
});

test('final intake forwards observed provider aliases into the existing answer overview', () => {
  const chat = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
  const final = chat.indexOf('    const legacyReportedModel');
  const forward = chat.indexOf('window.AwxChatTraceUi?.upsertSummary?.(bubble, { observedModel', final);
  assert.ok(final >= 0 && forward > final);
  const publish = chat.slice(forward, chat.indexOf('});', forward) + 3);
  assert.match(publish, /\bobservedProvider\b/);
  const intake = chat.slice(chat.indexOf('    const legacyReportedModel', final),
    chat.indexOf('    const model = hasObservation', final));
  for (const key of ['observedProvider', 'observed_provider']) {
    const h = harness();
    const assistant = h.assistant();
    vm.runInNewContext(intake + publish, {pipeline:{}, bubble:assistant, payload:{[key]:'chatgpt_oauth', observedModel:'synthetic-model'},
      state:{}, dom:{}, assistant, window:{AwxChatTraceUi:h.ui}});
    assert.match(assistant.parentElement.querySelector('.awx-trace-overview').textContent,
      /응답 제공자: chatgpt_oauth/);
  }
});

test('invalid and requested providers are not promoted into response observations', () => {
  for (const fields of [{requestedProvider:'synthetic-requested'}, {observedProvider:'sk-synthetic'},
    {observedProvider:'<img>'}, {observedProvider:'eyJsynthetic'}, {observedProvider:'a'.repeat(81)}]) {
    const h = harness();
    const panel = h.ui.upsertSummary(h.assistant(), fields);
    assert.match(panel.parentElement.querySelector('.awx-trace-overview').textContent,
      /응답 제공자: 미관측/);
  }
});

function harness(options = {}) {
  const root = new Element('div');
  root.connected = true;
  const admin = new Element('div');
  const toggle = { checked: options.enabled !== false, dataset: { tracePreference: options.preference || 'verified' } };
  const sanitizerCalls = [];
  const fetchCalls = [];
  const documentListeners = {};
  const windowListeners = {};
  const document = {
    activeElement: null,
    createElement: tag => new Element(tag),
    querySelector: selector => selector === '[data-admin-diagnostics]' ? (options.admin === false ? null : admin)
      : selector === '[data-chat-trace-toggle]' ? toggle : null,
    querySelectorAll: selector => root.querySelectorAll(selector),
    addEventListener(name, listener) { documentListeners[name] = listener; }
  };
  const window = { location: { search: options.inspector ? '?inspector=1' : '', href: 'http://localhost/chat', origin: 'http://localhost' },
    addEventListener(name, listener) { windowListeners[name] = listener; },
    DOMPurify: options.noSanitizer ? null : { sanitize(html, config) {
    sanitizerCalls.push({ html, config });
    const fragment = new Fragment();
    if (options.pipelineRows) {
      const details = new Element('details');
      details.className = 'search-trace';
      const table = new Element('table');
      table.className = 'trace-pipeline-events-table';
      const body = new Element('tbody');
      for (const values of options.pipelineRows) {
        const row = new Element('tr');
        for (const value of values) {
          const cell = new Element('td');
          cell.textContent = value;
          row.appendChild(cell);
        }
        body.appendChild(row);
      }
      table.appendChild(body);
      details.appendChild(table);
      fragment.appendChild(details);
      return fragment;
    }
    if (options.stepRows) {
      const details = new Element('details');
      details.className = 'search-trace';
      const panel = new Element('details');
      panel.className = 'trace-steps-panel';
      const controls = new Element('div');
      controls.className = 'trace-steps-controls';
      const table = new Element('table');
      table.className = 'trace-steps-table';
      const body = new Element('tbody');
      for (const values of options.stepRows) {
        const row = new Element('tr');
        for (const value of values) {
          const cell = new Element('td');
          cell.textContent = value;
          row.appendChild(cell);
        }
        body.appendChild(row);
      }
      table.appendChild(body);
      panel.append(controls, table);
      details.appendChild(panel);
      fragment.appendChild(details);
      return fragment;
    }
    if (options.metadataHeading) {
      if (options.metadataWrapped) fragment.appendChild(new Element('table'));
      const section = new Element('section');
      const heading = new Element('h3');
      heading.textContent = options.metadataHeading;
      section.appendChild(heading);
      for (let index = 0; index < (options.metadataLists || 1); index++) {
        const list = new Element('dl');
        const term = new Element('dt');
        term.textContent = 'Reason';
        const value = new Element('dd');
        value.textContent = 'safe summary';
        list.append(term, value);
        section.appendChild(list);
      }
      fragment.appendChild(section);
      return fragment;
    }
    const details = new Element('details');
    details.className = html.match(/class="(search-trace[^\"]*)"/)?.[1] || 'search-trace';
    const heading = html.match(/<summary>([^<]+)<\/summary>/)?.[1];
    if (heading) {
      const summary = new Element('summary');
      summary.textContent = heading;
      details.appendChild(summary);
    } else details.textContent = 'sanitized body';
    fragment.appendChild(details);
    return fragment;
  } } };
  const context = vm.createContext({ document, window, AbortController, URL, URLSearchParams,
    setTimeout: options.setTimeout || setTimeout,
    clearTimeout: options.clearTimeout || clearTimeout,
    fetch: async (url, init) => {
      fetchCalls.push({ url, init });
      if (options.fetchImpl) return options.fetchImpl(url, init);
      return { url: new URL(url, window.location.href).href, redirected: false,
        headers: { get: name => name.toLowerCase() === 'content-type' ? 'text/html' : null },
        ...(options.fetchResponse || { ok: false, status: 404 }) };
    } });
  vm.runInContext(source, context);
  const assistant = () => {
    const node = new Element('div');
    root.appendChild(node);
    return node;
  };
  const setEnabled = (value, detail) => {
    toggle.checked = value;
    documentListeners.change?.({
      target: { matches: selector => selector === '[data-chat-trace-toggle]' }, detail
    });
  };
  return { root, assistant, ui: window.AwxChatTraceUi, sanitizerCalls, fetchCalls, toggle, setEnabled, windowListeners };
}

test('structured omissions and skips distinguish attempted search, generic unknown and policy OFF', () => {
  const h = harness();
  const entries = [
    ['not_observed', 'raw_search_detail_unavailable', /검색 상세 · 일부 기록 없음/],
    ['not_observed', 'raw_detail_unavailable', /이 답변 추적 · 일부 기록 없음/],
    ['not_requested', 'web_search_not_requested', /검색하지 않음/]
  ];
  for (const [detailStatus, detailReason, title] of entries) {
    const panel = h.ui.upsert(h.assistant(), { detailStatus, detailReason });
    assert.ok(panel);
    assert.match(panel.firstElementChild.textContent, title);
  }
  assert.equal(h.ui.upsert(h.assistant(), { detailStatus:'unknown', detailReason:'PRIVATE' }), null);
});

test('a provisional trace survives overflow until the exact final snapshot replaces it', async () => {
  const h = harness({ fetchResponse: {ok:true, status:200,
    text:async () => '<details data-trace-redacted="1" class="search-trace trace-final"><summary>Search Trace final</summary></details>'} });
  const assistant = h.assistant();
  const panel = h.ui.upsert(assistant, {html:'<details class="search-trace trace-preview"><summary>Search Trace preview</summary></details>'});
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /임시 상세/);
  assert.equal(h.ui.upsert(assistant, {detailStatus:'summary_only', detailReason:'sse_utf8_limit'}), panel);
  assert.match(panel.firstElementChild.textContent, /검색 상세 · 일부 기록 없음/);
  assert.ok(panel.querySelector('details.trace-preview'));
  panel.open = true;
  h.ui.restore(assistant, {turnId:17, snapshotId:'exact-final', fields:{sessionId:'42', traceTurnId:'17'}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.fetchCalls.length, 1);
  assert.equal(h.fetchCalls[0].url, '/api/chat/sessions/42/traces/exact-final/html');
  assert.equal(panel.querySelector('details.trace-preview'), null);
  assert.ok(panel.querySelector('details.trace-final'));
  assert.doesNotMatch(panel.firstElementChild.textContent, /일부 기록 없음/);
  assert.equal(panel.open, true);
});

test('same checked state with a changed owner purges the old binding', () => {
  const h = harness();
  const assistant = h.assistant();
  const panel = h.ui.restore(assistant, {snapshotId:'prior-owner', fields:{sessionId:'42', observedModel:'prior-model'}});
  h.setEnabled(true, {traceOwnerReset:true});
  assert.equal(panel.parentElement.hidden, true);
  assert.equal(panel.dataset.traceSnapshotId, undefined);
  assert.equal(panel.querySelector('.awx-trace-overview').textContent, '');
  assert.equal(h.ui.upsert(assistant, {html:'<details class="search-trace trace-final">late</details>'}), null);
  assert.equal(h.fetchCalls.length, 0);
});

test('59,999 and 60,000 UTF-16 units render; an oversized final recovers from the exact owned snapshot', async () => {
  const finalHtml = '<details data-trace-redacted="1" class="search-trace trace-final"><summary>Search Trace saved final</summary></details>';
  const h = harness({ fetchResponse: {ok:true, status:200, text:async () => finalHtml} });
  const assistant = h.assistant();
  const sizedHtml = (length, kind) => {
    const prefix = `<details class="search-trace trace-${kind}"><summary>Search Trace</summary>`;
    const suffix = '</details>';
    return prefix + '한'.repeat(length - prefix.length - suffix.length - 2) + '😀' + suffix;
  };
  let panel;
  for (const length of [59999, 60000]) {
    const html = sizedHtml(length, 'preview');
    assert.equal(html.length, length);
    panel = h.ui.upsert(assistant, {html});
    assert.ok(panel.querySelector('details.trace-preview'));
    assert.equal(h.sanitizerCalls.at(-1).html, html);
  }
  assert.equal(h.sanitizerCalls.length, 2);
  const oversized = sizedHtml(60001, 'final');
  assert.equal(oversized.length, 60001);
  assert.equal(h.ui.upsert(assistant, {html:oversized, detailStatus:'observed'}), panel);
  assert.ok(panel.querySelector('details.trace-preview'));
  assert.equal(panel.querySelector('details.trace-final'), null);
  assert.match(panel.firstElementChild.textContent, /일부 기록 없음/);
  assert.match(panel.querySelector('.awx-trace-status-update').textContent, /60,000자 초과/);
  assert.equal(h.sanitizerCalls.length, 2);
  assert.equal(h.ui.needsRecovery(assistant), true);

  assert.equal(h.ui.restore(assistant, {turnId:17, snapshotId:'capped-final', fields:{sessionId:'42', traceTurnId:'19'}}), panel);
  assert.equal(h.fetchCalls.length, 0);
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.fetchCalls.length, 1);
  assert.equal(h.fetchCalls[0].url, '/api/chat/sessions/42/traces/capped-final/html');
  assert.equal(h.sanitizerCalls.at(-1).html, finalHtml);
  assert.equal(panel.querySelector('details.trace-preview'), null);
  assert.equal(panel.querySelector('details.trace-final').firstElementChild.textContent, 'Search Trace saved final');
  assert.doesNotMatch(panel.firstElementChild.textContent, /일부 기록 없음/);
  assert.equal(h.ui.needsRecovery(assistant), false);
  assert.equal(panel.open, true);
});

for (const [name, code, truncation, projection, error, notice] of [
  ['expired snapshot', 404, false, false, 'missing_or_evicted', /현재 저장소에서 찾을 수 없음/],
  ['known truncated snapshot without fallback', 404, true, false, 'truncated', /저장 한도로 상세가 잘렸습니다/],
  ['truncated HTML response', 200, true, false, 'truncated', /저장 한도로 상세가 잘렸습니다/],
  ['truncated snapshot with a durable summary', 200, true, true, undefined, /저장된 진단 요약을 표시합니다/]
]) {
  test(name + ' keeps the answer summary and reports partial detail', async () => {
    const finalHtml = '<details data-trace-redacted="1" class="search-trace trace-final"><summary>Search Trace stored</summary></details>';
    const h = harness({ fetchResponse: {ok:code === 200, status:code, headers:{get: key => ({
      'content-type':'text/html', 'x-trace-truncated':String(truncation), 'x-trace-storage':projection ? 'durable_projection' : null
    })[key.toLowerCase()]}, text:async () => finalHtml + (projection ? '' : '<!-- truncated -->')} });
    const assistant = h.assistant();
    const panel = h.ui.upsert(assistant, {html:'<details class="search-trace trace-preview"><summary>Search Trace preview</summary></details>'});
    h.ui.restore(assistant, {turnId:17, snapshotId:'retained-trace', fields:{sessionId:'42', observedModel:'saved-summary'}});
    panel.open = true;
    panel.listeners.toggle();
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(h.fetchCalls.map(call => call.url), ['/api/chat/sessions/42/traces/retained-trace/html']);
    assert.equal(panel.dataset.traceError, error);
    assert.equal(panel.dataset.traceStorage, projection ? 'durable_projection' : undefined);
    assert.match(panel.firstElementChild.textContent, /일부 기록 없음/);
    assert.match(panel.querySelector('.awx-trace-overview').textContent, /saved-summary/);
    assert.ok(panel.querySelector('.awx-trace-body').children.some(child => notice.test(child.textContent)));
    assert.equal(Boolean(panel.querySelector('details.trace-preview')), !projection);
    assert.equal(Boolean(panel.querySelector('details.trace-final')), projection);
  });
}

test('one panel per assistant is updated in place and keeps its open state', () => {
  const h = harness();
  const first = h.assistant();
  const second = h.assistant();
  const panelA = h.ui.upsert(first, { html: '<details class="search-trace">prefetch</details>' });
  panelA.open = true;
  assert.equal(h.ui.upsert(first, { html: '<details class="search-trace">final</details>' }), panelA);
  const panelB = h.ui.upsert(second, { html: '<details class="search-trace">other</details>' });
  assert.notEqual(panelA, panelB);
  assert.equal(panelA.open, true);
  assert.equal(h.root.children[1].className, 'awx-trace-slot');
  assert.equal(h.root.children[1].children[0], panelA);
  assert.equal(h.root.children[3].children[0], panelB);
  assert.equal(h.sanitizerCalls.length, 3);
  assert.equal(h.sanitizerCalls[0].config.RETURN_DOM_FRAGMENT, true);
  assert.ok(!h.sanitizerCalls[0].config.ALLOWED_TAGS.includes('script'));
  assert.ok(!h.sanitizerCalls[0].config.ALLOWED_ATTR.includes('href'));
});

test('signal and score diagnostics stay with their assistant and dedupe replayed events', () => {
  const h = harness();
  const first = h.assistant();
  const second = h.assistant();
  const trace = new Element('div');
  const score = new Element('div');
  const replay = new Element('div');
  const other = new Element('div');
  h.ui.upsertDiagnostic(first, 'trace', trace);
  h.ui.upsertDiagnostic(first, 'score', score, 'event-1');
  h.ui.upsertDiagnostic(first, 'score', replay, 'event-1');
  h.ui.upsertDiagnostic(second, 'score', other, 'event-1');
  assert.deepEqual(h.root.children[1].querySelector('.awx-trace-signals').children,
    [trace, replay]);
  assert.deepEqual(h.root.children[3].querySelector('.awx-trace-signals').children,
    [other]);
  assert.equal(score.parentElement, null);
});

test('score history is bounded and OFF does not insert diagnostics', () => {
  const h = harness();
  const assistant = h.assistant();
  for (let i = 0; i < 35; i++) {
    h.ui.upsertDiagnostic(assistant, 'score', new Element('div'), 'event-' + i);
  }
  const panel = h.root.children[1].children[0];
  assert.equal(panel.querySelector('.awx-trace-signals').children.length, 32);
  const off = harness({ enabled: false });
  assert.equal(off.ui.upsertDiagnostic(off.assistant(), 'trace', new Element('div')), null);
  assert.equal(off.root.children.length, 1);
});

test('sanitized trace step controls filter and sort displayed cells without source scripts', () => {
  const h = harness({ stepRows: [
    ['1', 'redacted-a', '3', '0', '1,50s'],
    ['2', 'redacted-b', '2', '2', '50ms'],
    ['3', 'redacted-c', '1', '1', '?']
  ] });
  const panel = h.ui.upsert(h.assistant(), { html: '<details class="search-trace"></details>' });
  const steps = panel.querySelector('details.trace-steps-panel');
  const controls = steps.querySelector('.trace-steps-controls');
  const body = steps.querySelector('tbody');
  const [nonOk, slow, query, sort, direction] = controls.children;
  const original = [...body.children];
  assert.equal(controls.children.length, 5);
  nonOk.children[0].checked = true;
  nonOk.children[0].listeners.change();
  assert.deepEqual(body.children.map(row => row.hidden), [false, true, true]);
  nonOk.children[0].checked = false;
  slow.children[0].checked = true;
  slow.children[0].listeners.change();
  assert.deepEqual(body.children.map(row => row.hidden), [false, true, true]);
  slow.children[0].checked = false;
  query.value = 'redacted-b';
  query.listeners.input();
  assert.deepEqual(body.children.map(row => row.hidden), [true, false, true]);
  query.value = '';
  query.listeners.input();
  sort.value = 'took';
  direction.value = 'desc';
  sort.listeners.change();
  assert.deepEqual(body.children, [original[0], original[1], original[2]]);
  direction.value = 'asc';
  direction.listeners.change();
  assert.deepEqual(body.children, [original[1], original[0], original[2]]);
  assert.equal(h.sanitizerCalls[0].config.ALLOW_DATA_ATTR, false);
  assert.ok(!h.sanitizerCalls[0].config.ALLOWED_TAGS.includes('script'));
});

test('pipeline event stage, non-ok, slow filters and numeric sort use displayed cells', () => {
  const h = harness({ pipelineRows: [
    ['1', 'fetch', 'retrieve.web', 'query', 'success', 'returned=3 afterFilter=2 selected=2 ms=1500', '', ''],
    ['2', 'rerank', 'rerank.onnx', 'score', 'failed', 'returned=1 afterFilter=0 selected=0 ms=50', '', ''],
    ['3', 'fetch', 'retrieve.vector', 'query', 'success', 'returned=2 afterFilter=1 selected=1 ms=-', '', '']
  ] });
  const panel = h.ui.upsert(h.assistant(), { html: '<details class="search-trace"></details>' });
  const table = panel.querySelector('table.trace-pipeline-events-table');
  const controls = panel.querySelector('.trace-pipeline-controls');
  assert.ok(controls);
  const [nonOk, slow, stage, sort, direction] = controls.children;
  const body = table.querySelector('tbody');
  const original = [...body.children];
  nonOk.children[0].checked = true;
  nonOk.children[0].listeners.change();
  assert.deepEqual(body.children.map(row => row.hidden), [true, false, true]);
  nonOk.children[0].checked = false;
  slow.children[0].checked = true;
  slow.children[0].listeners.change();
  assert.deepEqual(body.children.map(row => row.hidden), [false, true, true]);
  slow.children[0].checked = false;
  stage.value = 'retrieve.vector';
  stage.listeners.change();
  assert.deepEqual(body.children.map(row => row.hidden), [true, true, false]);
  stage.value = '';
  stage.listeners.change();
  sort.value = 'returned';
  direction.value = 'desc';
  sort.listeners.change();
  assert.deepEqual(body.children, [original[0], original[2], original[1]]);
  assert.equal(h.sanitizerCalls[0].config.ALLOW_DATA_ATTR, false);
});

test('OFF sends no debug query and leaves no live detail panel', () => {
  const h = harness({ enabled: false });
  assert.equal(h.ui.withDebugQuery('/api/chat/stream?attach=true'), '/api/chat/stream?attach=true');
  assert.equal(h.ui.upsert(h.assistant(), { html: '<details>private</details>' }), null);
  assert.equal(h.root.querySelectorAll('[data-role="trace"]').length, 0);
  assert.equal(h.sanitizerCalls.length, 0);
});

test('diagnostics OFF ignores saved snapshots and ON permits an explicit restore', () => {
  const h = harness({ enabled: false });
  const assistant = h.assistant();
  const saved = { snapshotId: 'saved-while-off', fields: { observedModel: 'saved-model' } };
  assert.equal(h.ui.restore(assistant, saved), null);
  assert.equal(h.root.querySelectorAll('.awx-trace-slot').length, 0);
  h.setEnabled(true);
  assert.equal(h.root.querySelectorAll('.awx-trace-slot').length, 0);
  const panel = h.ui.restore(assistant, saved);
  assert.equal(panel.parentElement.hidden, false);
  assert.match(panel.querySelector('.awx-trace-overview').textContent, /saved-model/);
  assert.equal(h.fetchCalls.length, 0);
});

test('OFF removes the prior binding and ON waits for explicit snapshot restoration', () => {
  const h = harness();
  const assistant = h.assistant();
  const saved = { snapshotId: 'saved-before-off', fields: {observedModel:'saved-model'} };
  const panel = h.ui.restore(assistant, saved);
  assert.equal(panel.parentElement.hidden, false);
  assert.equal(panel.dataset.traceSnapshotId, saved.snapshotId);
  h.setEnabled(false);
  assert.equal(panel.parentElement.hidden, true);
  assert.equal(panel.dataset.traceSnapshotId, undefined);
  assert.equal(panel.querySelector('.awx-trace-overview').textContent, '');
  h.setEnabled(true);
  assert.equal(panel.parentElement.hidden, true);
  assert.equal(panel.dataset.traceSnapshotId, undefined);
  assert.equal(h.ui.restore(assistant, saved), panel);
  assert.equal(panel.parentElement.hidden, false);
  assert.equal(panel.dataset.traceSnapshotId, saved.snapshotId);
  assert.equal(h.fetchCalls.length, 0);
});

test('restore requests only the exact snapshot id on open and keeps summary on 404', async () => {
  const h = harness();
  const panel = h.ui.restore(h.assistant(), {
    turnId: 7, snapshotId: 'exact-snapshot-9', fields: { traceTurnId: '812' }
  });
  assert.ok(panel);
  assert.equal(h.fetchCalls.length, 0);
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.fetchCalls.length, 1);
  assert.equal(h.fetchCalls[0].url, '/api/diagnostics/trace/snapshots/exact-snapshot-9/html');
  assert.equal(h.fetchCalls[0].init.credentials, 'same-origin');
  assert.equal(panel.querySelector('.awx-trace-meta').children[0].children[1].textContent, '812');
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /찾을 수 없음/);
});

test('owned detail uses its session endpoint and never falls back globally on 404', async () => {
  const h = harness();
  const panel = h.ui.restore(h.assistant(), {
    turnId: 7, snapshotId: 'owned-snapshot', fields: { sessionId: '42' }
  });
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.fetchCalls.length, 1);
  assert.equal(h.fetchCalls[0].url, '/api/chat/sessions/42/traces/owned-snapshot/html');
  const download = panel.querySelector('.awx-trace-meta').children.find(child => child.className === 'awx-trace-download');
  assert.equal(download.href, '/api/chat/sessions/42/traces/owned-snapshot/html?format=bundle');
  assert.equal(download.download, 'answer-trace-bundle.zip');
  assert.equal(h.fetchCalls[0].init.cache, 'no-store');
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /찾을 수 없음/);
});

test('a redirected 200 login page is an unexpected response, not loaded trace', async () => {
  const h = harness({ fetchResponse: { ok: true, status: 200, redirected: true,
    url: 'http://localhost/login', text: async () => '<html><body>login</body></html>' } });
  const panel = h.ui.restore(h.assistant(), { snapshotId: 'owned', fields: { sessionId: '42' } });
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(panel.dataset.traceError, 'unexpected_response');
  assert.equal(h.sanitizerCalls.length, 0);
});

test('a 200 response with the wrong content type is not treated as trace HTML', async () => {
  const h = harness({ fetchResponse: { ok: true, status: 200,
    headers: { get: () => 'application/json' },
    text: async () => '<details data-trace-redacted="1" class="search-trace">safe</details>' } });
  const panel = h.ui.restore(h.assistant(), { snapshotId: 'owned', fields: { sessionId: '42' } });
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(panel.dataset.traceError, 'unexpected_response');
  assert.equal(h.sanitizerCalls.length, 0);
});

for (const storage of ['ring', 'durable_projection']) {
  test('owned trace identifies ' + storage + ' storage provenance', async () => {
    const h = harness({ fetchResponse: { ok: true, status: 200,
      headers: { get: name => name.toLowerCase() === 'content-type' ? 'text/html' : storage },
      text: async () => '<details data-trace-redacted="1" class="search-trace">safe</details>' } });
    const panel = h.ui.restore(h.assistant(), { snapshotId: 'owned', fields: { sessionId: '42' } });
    panel.open = true;
    panel.listeners.toggle();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(panel.dataset.traceStorage, storage);
    assert.match(panel.querySelector('.awx-trace-body').children[1].textContent,
      storage === 'ring' ? /메모리/ : /저장된 진단 요약/);
  });
}

test('invalid owned session bindings do not create a global snapshot request', () => {
  for (const sessionId of ['0', '-1', '../other', '01', '9007199254740992', 42, null]) {
    const h = harness();
    assert.equal(h.ui.restore(h.assistant(), { snapshotId: 'owned', fields: { sessionId } }), null);
    assert.equal(h.fetchCalls.length, 0);
  }
});

test('changing session ownership invalidates an in-flight request for the same snapshot', async () => {
  const h = harness();
  const assistant = h.assistant();
  const panel = h.ui.restore(assistant, { snapshotId: 'owned', fields: { sessionId: '42' } });
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  h.ui.restore(assistant, { snapshotId: 'owned', fields: { sessionId: '43' } });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.fetchCalls.length, 1);
  assert.equal(panel.open, false);
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.fetchCalls.length, 2);
  assert.equal(h.fetchCalls[1].url, '/api/chat/sessions/43/traces/owned/html');
});

test('missing DOMPurify fails closed without inserting the supplied HTML', () => {
  const h = harness({ noSanitizer: true });
  const panel = h.ui.upsert(h.assistant(), { html: '<img src=x onerror=alert(1)>' });
  assert.ok(panel);
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /표시 불가/);
});

for (const [kind, heading] of [
  ['trace-memory', 'Trace Memory Checkpoint'],
  ['chat-harmony', 'Chat Harmony Trace']
]) {
  test('stored ' + kind + ' metadata-only section renders as summary only', async () => {
    const html = '<section data-trace="' + kind +
      '" data-kind="metadata-only"><h3>' + heading + '</h3><dl><dt>Reason</dt><dd>safe summary</dd></dl></section>';
    const h = harness({ metadataHeading: heading,
      fetchResponse: { ok: true, status: 200, text: async () => html } });
    const panel = h.ui.restore(h.assistant(), { snapshotId: 'snap-' + kind, fields: {} });
    panel.open = true;
    panel.listeners.toggle();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(panel.querySelector('.awx-trace-body').children[0].tagName, 'DETAILS');
    assert.match(panel.querySelector('.awx-trace-body').children[0].children[0].textContent, /진단 요약만 저장됨/);
  });
}

test('unrecognized section snapshot still fails closed', async () => {
  const h = harness({ metadataHeading: 'Trace Memory Checkpoint',
    fetchResponse: { ok: true, status: 200,
      text: async () => '<section data-trace="unknown" data-kind="metadata-only"><h3>Trace Memory Checkpoint</h3></section>' } });
  const panel = h.ui.restore(h.assistant(), { snapshotId: 'unknown-section', fields: {} });
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /표시 불가/);
});

for (const [kind, heading, listCount] of [
  ['trace-memory', 'Trace Memory Checkpoint', 1],
  ['chat-harmony', 'Chat Harmony Trace', 3]
]) {
  test('producer-wrapped ' + kind + ' snapshot keeps only sanitized summary', async () => {
    const html = '<!doctype html><html><head><meta charset="utf-8"/>' +
      '<title>Trace Snapshot snap-1</title><style>body{display:block}</style></head><body>' +
      '<h2>Trace Snapshot</h2><table><tr><td>id</td><td>snap-1</td></tr></table>' +
      '<section data-trace="' + kind + '" data-kind="metadata-only"><h3>' +
      heading + '</h3>' + '<dl><dt>Reason</dt><dd>safe summary</dd></dl>'.repeat(listCount) +
      '</section></body></html>';
    const h = harness({ metadataHeading: heading, metadataWrapped: true, metadataLists: listCount,
      fetchResponse: { ok: true, status: 200, text: async () => html } });
    const panel = h.ui.restore(h.assistant(), { snapshotId: 'wrapped-' + kind, fields: {} });
    panel.open = true;
    panel.listeners.toggle();
    await new Promise(resolve => setImmediate(resolve));
    const shown = panel.querySelector('.awx-trace-body').children[0];
    assert.equal(shown.tagName, 'DETAILS');
    assert.equal(shown.children[1].tagName, 'SECTION');
    assert.equal(shown.children[1].children.filter(node => node.tagName === 'DL').length, listCount);
    assert.equal(h.sanitizerCalls.length, 1);
    assert.equal(h.sanitizerCalls[0].config.ALLOW_DATA_ATTR, false);
  });
}

test('unrecognized whole document containing a metadata marker is not projected', async () => {
  const html = '<html><body><section data-trace="trace-memory" data-kind="metadata-only">' +
    '<h3>Trace Memory Checkpoint</h3><dl><dt>Reason</dt><dd>safe</dd></dl></section></body></html>';
  const h = harness({ metadataHeading: 'Trace Memory Checkpoint',
    fetchResponse: { ok: true, status: 200, text: async () => html } });
  const panel = h.ui.restore(h.assistant(), { snapshotId: 'arbitrary-document', fields: {} });
  panel.open = true;
  panel.listeners.toggle();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(panel.querySelector('.awx-trace-body').children[0].textContent, /표시 불가/);
});

test('two stalled fetches time out, free both slots, and require an explicit retry', async () => {
  const timers = [];
  const h = harness({
    fetchImpl: () => new Promise(() => {}),
    setTimeout: callback => { timers.push(callback); return timers.length; },
    clearTimeout: () => {}
  });
  const panels = [1, 2, 3].map(id =>
    h.ui.restore(h.assistant(), { snapshotId: 'stalled-' + id, fields: {} }));
  panels.forEach(panel => { panel.open = true; panel.listeners.toggle(); });
  assert.equal(h.fetchCalls.length, 2);
  assert.match(panels[2].querySelector('.awx-trace-body').children[0].textContent, /진행 중/);
  timers[0]();
  timers[1]();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(panels[0].querySelector('.awx-trace-body').children[0].textContent, /시간 초과/);
  assert.match(panels[1].querySelector('.awx-trace-body').children[0].textContent, /시간 초과/);
  assert.equal(h.fetchCalls.length, 2);
  panels[2].listeners.toggle();
  assert.equal(h.fetchCalls.length, 3);
});

const vectorRow = (overrides = {}) => ({bindingVerified:true, executionId:'11111111-1111-1111-1111-111111111111', outcome:'OK', storeAttempts:1, storeResponses:1, rawMatchCount:3, keptCount:2, ...overrides});
function vectorOverview(fields) {
 const h=harness(); const panel=h.ui.upsertSummary(h.assistant(), fields);
 return panel.parentElement.querySelector('.awx-trace-overview').textContent;
}
test('C14 actual vector receipt reaches the overview, never a checkbox or aggregate', () => {
 assert.match(vectorOverview({vectorRetrievals:[vectorRow()]}), /벡터 검색 실행: OK.*반환 3.*필터 후 2/);
 for (const fields of [{ragRequested:true}, {ragRequested:false}, {vectorCount:0}, {vectorCount:8}])
  assert.match(vectorOverview(fields), /벡터 검색 실행: 미관측/);
});
test('C14 distinct vector outcomes and invalid receipts remain explicit', () => {
 for (const [row,label] of [
  [vectorRow({outcome:'ZERO',rawMatchCount:0,keptCount:0}), 'ZERO'],
  [vectorRow({outcome:'FILTER_ZERO',keptCount:0}), 'FILTER_ZERO'],
  [vectorRow({outcome:'ERROR',storeResponses:0,rawMatchCount:null,keptCount:null}), 'ERROR'],
  [vectorRow({outcome:'NOT_RUN',storeAttempts:0,storeResponses:0,rawMatchCount:null,keptCount:null}), 'NOT_RUN'],
  [vectorRow({outcome:'UNKNOWN',storeResponses:0}), 'UNKNOWN'],
  [vectorRow({outcome:'OK',storeAttempts:0,storeResponses:0}), 'UNKNOWN'],
  [vectorRow({executionId:'raw unsafe input'}), 'UNKNOWN'],
  [vectorRow({outcome:'ZERO'}), 'UNKNOWN'],
  [vectorRow({keptCount:9}), 'UNKNOWN']
 ]) assert.match(vectorOverview({vectorRetrievals:[row]}), new RegExp('벡터 검색 실행: '+label));
 assert.match(vectorOverview({vectorRetrievals:[vectorRow(),vectorRow({executionId:'22222222-2222-2222-2222-222222222222'})]}), /벡터 검색 실행: OK \(검색 완료\) · 반환 3 · 필터 후 2 \/ OK \(검색 완료\) · 반환 3 · 필터 후 2/);
 assert.doesNotMatch(vectorOverview({vectorRetrievals:[vectorRow({outcome:'raw private error'})]}), /raw private error/);
});
test('C14 vector observations clear on identity rebinding', () => {
 const h=harness(), a=h.assistant();
 h.ui.restore(a,{snapshotId:'one',fields:{sessionId:'42',observedModel:'m',vectorRetrievals:[vectorRow()]}});
 const p=h.ui.restore(a,{snapshotId:'two',fields:{sessionId:'43',observedModel:'m'}});
 assert.match(p.parentElement.querySelector('.awx-trace-overview').textContent,/벡터 검색 실행: 미관측/);
});

test('C14 R2 ERROR with a response is contradictory and stays UNKNOWN',()=>{
 assert.match(vectorOverview({vectorRetrievals:[vectorRow({outcome:'ERROR',storeResponses:1,rawMatchCount:null,keptCount:null})]}),/벡터 검색 실행: UNKNOWN/);
});
test('C14 R2 absent binding is UNKNOWN even with a valid execution UUID',()=>{
 assert.match(vectorOverview({vectorRetrievals:[vectorRow({bindingVerified:undefined})]}),/벡터 검색 실행: UNKNOWN/);
});

test('C14 R2 an explicitly rejected binding is UNKNOWN',()=>{
 assert.match(vectorOverview({vectorRetrievals:[vectorRow({bindingVerified:false})]}),/벡터 검색 실행: UNKNOWN/);
});
