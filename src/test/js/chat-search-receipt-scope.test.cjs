const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('main/resources/static/js/chat-progress-view.js', 'utf8');

class Element {
  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase();
    this.dataset = {};
    this.children = [];
    this.ownText = '';
    this.className = '';
    this.hidden = false;
    this.open = false;
    this.parentElement = null;
    this.attributes = new Map();
    this.classList = {
      toggle: (name, force) => {
        this.toggledClasses = this.toggledClasses || new Set();
        if (force === false) this.toggledClasses.delete(name);
        else this.toggledClasses.add(name);
      }
    };
  }

  append(...nodes) {
    for (const node of nodes) {
      if (!node) continue;
      node.parentElement = this;
      this.children.push(node);
    }
  }

  appendChild(node) { this.append(node); return node; }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  get childElementCount() { return this.children.length; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.at(-1) || null; }
  get nextElementSibling() {
    if (!this.parentElement) return null;
    const index = this.parentElement.children.indexOf(this);
    return this.parentElement.children[index + 1] || null;
  }

  after(node) {
    if (!this.parentElement) return;
    const index = this.parentElement.children.indexOf(this);
    node.parentElement = this.parentElement;
    this.parentElement.children.splice(index + 1, 0, node);
  }

  remove() {
    if (!this.parentElement) return;
    const index = this.parentElement.children.indexOf(this);
    if (index >= 0) this.parentElement.children.splice(index, 1);
    this.parentElement = null;
  }

  contains(node) {
    return this === node || this.children.some(child => child.contains(node));
  }

  matches(selector) {
    return selector === '.message.assistant' && this.isAssistant === true;
  }

  querySelector() { return null; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener() {}
  focus() {}

  get textContent() {
    const children = this.children.map(child => child.textContent).filter(Boolean).join('\n');
    return [this.ownText, children].filter(Boolean).join('\n');
  }

  set textContent(value) {
    this.ownText = value == null ? '' : String(value);
    this.children = [];
  }
}

function loadProgress() {
  const transcript = new Element('main');
  const listeners = {};
  const document = {
    getElementById: id => id === 'chatWindow' ? transcript : null,
    createElement: tag => new Element(tag),
    addEventListener(type, listener) { listeners[type] = listener; }
  };
  const window = {};
  const context = vm.createContext({
    window,
    document,
    MutationObserver: class { observe() {} },
    queueMicrotask,
    performance: { now: () => 0 }
  });
  vm.runInContext(source, context);
  return { window, transcript, listeners };
}

function assistant(transcript) {
  const node = new Element('article');
  node.isAssistant = true;
  node.dataset.state = 'ready';
  transcript.append(node);
  return node;
}

function renderLive(summary) {
  const harness = loadProgress();
  const node = assistant(harness.transcript);
  harness.window.AwxChatProgressView.capture(node, summary);
  harness.listeners['brain-state:answer']({ detail: { evidenceCount: 0 } });
  return harness.transcript.textContent;
}

function renderRestored(summary) {
  const harness = loadProgress();
  const node = assistant(harness.transcript);
  harness.window.AwxChatProgressView.restore(node, summary);
  return harness.transcript.textContent;
}

function scopedLines(text) {
  return text.split(/\n+/).map(line => line.trim()).filter(line =>
    /제공자 응답|제공자 필터|검색 메서드|검색 대기|캐시 결과|관측 범위 미확인/.test(line));
}

test('equal wire counts do not collapse distinct attempts or duplicate replays', () => {
  const wire = { ...receiptFixture().executionTrace.searches[0], providerAttemptId: 'hash:123456789abc',
    latencyMs: 83, queryHash: 'hash:0123456789ab' };
  const other = { ...wire, providerAttemptId: 'hash:fedcba987654' };
  const summary = { executionTrace: { searches: [wire, wire, other] } };
  for (const render of [renderLive, renderRestored]) {
    const text = render(summary);
    assert.equal((text.match(/Brave · 제공자 응답 · HTTP 200/g) || []).length, 2);
    assert.match(text, /83\s*ms/);
    assert.match(text, /0123456789ab/);
    assert.doesNotMatch(render({ executionTrace: { searches: [{ ...wire, queryHash: 'hash:017ad73325fc' }] } }),
      /017ad73325fc/);
  }
});

test('unbound responses cannot claim success in either receipt renderer', () => {
  for (const render of [renderLive, renderRestored]) {
    const trace = { searches: [{ provider: 'brave', receiptKind: 'provider_wire', receiptBinding: 'unknown',
      providerReceiptObserved: true, clientAttemptObserved: true, outcome: 'OK', httpStatus: 200, returnedCount: 4 }] };
    const text = render({ executionTrace: trace, mechanismProjection: { lanes: { web: { observationNote: '9건 생략' } } } });
    assert.doesNotMatch(text, /검색 완료|HTTP 200|제공자 반환 4건/);
    assert.match(text, /연결 확인 불가/);
    assert.match(text, /9건 생략/);
  }
});

function receiptFixture() {
  return {
    brave: 'OK (검색 완료) · 반환 8 · 필터 후 8',
    executionTrace: {
      facts: {
        'prompt.webCount': 8,
        'prompt.citableEvidenceCount': 0,
        'finalAnswer.publicEvidenceCount': 0,
        'finalAnswer.releaseStatus': 'UNVERIFIED',
        'finalAnswer.verificationStatus': 'insufficient'
      },
      searches: [
        { provider: 'brave', receiptKind: 'provider_wire', receiptBinding: 'search_execution',
          countScope: 'single_response_snippet_list', clientAttemptBoundary: 'resttemplate_exchange',
          httpStatus: 200, outcome: 'OK', failureClass: 'NONE', returnedCount: 8, afterFilterCount: 8,
          clientAttemptObserved: true, providerReceiptObserved: true },
        { provider: 'BRAVE', receiptKind: 'hybrid_provider_search_method', receiptBinding: 'search_execution',
          requestCount: 1, requestCountScope: 'provider_search_method', resultCount: 0,
          failureReason: 'PROVIDER_ERROR', fallbackReason: 'primary_unavailable_or_empty' },
        { provider: 'naver', receiptKind: 'provider_wire', receiptBinding: 'search_execution',
          countScope: 'single_response_items_array', clientAttemptBoundary: 'webclient_subscription',
          httpStatus: 200, outcome: 'TRUE_ZERO', failureClass: 'TRUE_ZERO', rawSize: 0, afterFilterCount: 0,
          clientAttemptObserved: true, providerReceiptObserved: true },
        { provider: 'exa', receiptKind: 'provider_wire', receiptBinding: 'search_execution',
          httpStatus: 200, outcome: 'OK', clientAttemptObserved: true, providerReceiptObserved: true }
      ]
    }
  };
}

test('provider wire, adapter method, true zero and missing counts keep separate scopes live and after restore', () => {
  const summary = receiptFixture();
  const live = renderLive(summary);
  const restored = renderRestored(summary);
  const liveScoped = scopedLines(live);
  const restoredScoped = scopedLines(restored);

  assert.ok(liveScoped.some(line => line.includes(
    'Brave · 제공자 응답 · HTTP 200 · 검색 완료 · 제공자 반환 8건 · 필터 후 8건')));
  const methodLine = liveScoped.find(line => line.includes('검색 메서드') && line.includes('PROVIDER_ERROR'));
  assert.ok(methodLine, 'adapter method failure line missing');
  assert.match(methodLine, /메서드 호출 1회/);
  assert.match(methodLine, /메서드 결과 0건/);
  assert.match(methodLine, /메서드 실패 · 제공자 어댑터 오류 PROVIDER_ERROR/);
  assert.doesNotMatch(methodLine, /HTTP/);
  assert.ok(liveScoped.some(line => line.includes(
    'Naver · 제공자 응답 · HTTP 200 · 제공자 결과 0건 · 제공자 반환 0건 · 필터 후 0건')));
  assert.ok(liveScoped.some(line => line.includes(
    'Exa · 제공자 응답 · HTTP 200 · 검색 완료 · 제공자 반환 미관측 · 필터 후 미관측')));
  assert.deepEqual(restoredScoped, liveScoped);
});

test('fallback summary labels provider counts without converting zero or absence', () => {
  const text = renderRestored({
    brave: 'OK (검색 완료) · 반환 0 · 필터 후 0',
    naver: 'UNKNOWN (결과 미확인)',
    executionTrace: { facts: {}, searches: [] }
  });
  assert.match(text, /Brave · 검색 완료 · 제공자 반환 0 · 필터 후 0/);
  assert.doesNotMatch(text, /Brave · 검색 완료 · 제공자 반환 미관측/);
});

test('Responses search keeps completed actions and provider-reported requests distinct on reload', () => {
  const search = {
    provider: 'openai', receiptKind: 'responses_web_search', httpStatus: 200, outcome: 'OK',
    clientAttemptObserved: true, providerReceiptObserved: true, nativeSearchCompleted: true,
    nativeSearchCalls: 1, nativeInputTokens: 100, nativeOutputTokens: 32, returnedCount: 1
  };
  for (const [receipt, expected] of [
    [{ ...search, nativeSearchRequests: 0 }, /공급자 보고 검색 요청 0회/],
    [{ ...search, nativeSearchRequests: 2 }, /공급자 보고 검색 요청 2회/],
    [search, /공급자 보고 검색 요청 미관측/]
  ]) {
    const summary = { executionTrace: { facts: {}, searches: [receipt] } };
    const live = renderLive(summary);
    const restored = renderRestored(summary);
    for (const text of [live, restored]) {
      assert.match(text, /완료 검색 1회/);
      assert.match(text, expected);
      assert.match(text, /입력 100토큰/);
    }
  }
});

test('summary badges distinguish retrieved-unverified evidence from a complete verified answer', () => {
  const incomplete = renderRestored(receiptFixture());
  assert.match(incomplete, /검색 자료 확보 · 답변 검증 미완료/);

  const complete = renderRestored({
    executionTrace: {
      facts: {
        'prompt.webCount': 3,
        'finalAnswer.publicEvidenceCount': 2,
        'finalAnswer.releaseStatus': 'APPROVE',
        'finalAnswer.verificationStatus': 'pass'
      },
      searches: receiptFixture().executionTrace.searches
    }
  });
  assert.match(complete, /검색 근거 검증 완료/);
  assert.doesNotMatch(complete, /검색 자료 확보 · 답변 검증 미완료/);
});
