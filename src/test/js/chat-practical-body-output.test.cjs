const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function readRepoFile(relPath) {
  return fs.readFileSync(path.join(__dirname, '..', '..', '..', relPath), 'utf8');
}

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.className = '';
    this.dataset = {};
    this.children = [];
    this.parentElement = null;
    this.isConnected = true;
    this.hidden = false;
    this.open = false;
    this.checked = false;
    this._text = '';
    this._attrs = {};
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v ?? ''); }
  setAttribute(k, v) { this._attrs[k] = String(v); }
  getAttribute(k) { return this._attrs[k] ?? null; }
  appendChild(el) {
    if (el) { el.parentElement = this; this.children.push(el); }
    return el;
  }
  append(...els) { els.forEach(e => this.appendChild(e)); }
  insertBefore(el, ref) {
    if (el) { el.parentElement = this; this.children.push(el); }
    return el;
  }
  get nextSibling() { return null; }
  prepend(el) {
    if (el) { el.parentElement = this; this.children.unshift(el); }
  }
  replaceChildren(...els) {
    this.children = [];
    this.append(...els);
  }
  matches(selector) {
    if (selector === '.chat-answer-body') return this.className.includes('chat-answer-body');
    if (selector === '[data-role="trace"]') return this.dataset.role === 'trace';
    if (selector === '.awx-trace-overview') return this.className.includes('awx-trace-overview');
    if (selector === '.awx-trace-signals') return this.className.includes('awx-trace-signals');
    return false;
  }
  closest(selector) {
    let cur = this;
    while (cur) {
      if (cur.matches(selector)) return cur;
      cur = cur.parentElement;
    }
    return null;
  }
  querySelector(selector) {
    for (const c of this.children) {
      if (c && typeof c.matches === 'function') {
        if (c.matches(selector)) return c;
        const deep = c.querySelector(selector);
        if (deep) return deep;
      }
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    for (const c of this.children) {
      if (c && typeof c.matches === 'function') {
        if (c.matches(selector)) out.push(c);
        out.push(...c.querySelectorAll(selector));
      }
    }
    return out;
  }
  addEventListener() {}
  focus() {}
}

function loadTraceUi() {
  const source = readRepoFile('main/resources/static/js/chat-trace-ui.js');
  const toggleEl = { checked: true };
  const adminEl = {};
  const context = {
    window: {
      location: { search: '' },
      addEventListener() {}
    },
    document: {
      createElement(tag) { return new FakeElement(tag); },
      querySelector(sel) {
        if (sel === '[data-chat-trace-toggle]') return toggleEl;
        if (sel === '[data-admin-diagnostics]') return adminEl;
        return null;
      },
      querySelectorAll() { return []; },
      addEventListener() {}
    },
    URL,
    URLSearchParams,
    Array,
    Map,
    Set,
    WeakMap,
    Object,
    String,
    Number,
    Boolean,
    Math,
    queueMicrotask
  };
  vm.createContext(context);
  vm.runInContext(source, context);
  return context.window.AwxChatTraceUi;
}

test('AwxChatTraceUi.upsertSummary renders readable Korean outputPath label across all 6 paths', () => {
  const traceUi = loadTraceUi();
  assert.ok(traceUi && typeof traceUi.upsertSummary === 'function');

  const expected = {
    GROUNDED_FULL: '근거 기반 정상 답변',
    PARTIAL_GROUNDED_DISTINGUISHED: '부분 근거·추론 구분 답변',
    CONDITIONAL_LOW_CONFIDENCE: '신뢰도 부족 조건부 답변',
    REFERENCE_GENERAL_REASONING: '일반 지식 참고용 답변',
    DEGRADED_PROVIDER_FALLBACK: '공급자 장애 대체 답변',
    RESTRICTED_OR_ACTIONABLE_LIMIT: '제한·추가 정보 안내'
  };

  for (const [code, label] of Object.entries(expected)) {
    const row = new FakeElement('div');
    const assistant = new FakeElement('div');
    assistant.className = 'chat-answer-body';
    const traceSlot = new FakeElement('div');
    traceSlot.className = 'chat-answer-trace';
    row.append(assistant, traceSlot);
    assistant.closest = sel => (sel === '.msg, .message, article, .chat-row, .chat-turn, .assistant-row, div' ? row : row);
    row.querySelector = sel => (sel === '.chat-answer-trace, [data-role="trace-slot"]' ? traceSlot : null);

    const panel = traceUi.upsertSummary(assistant, {
      observedModel: 'gpt-6.2-sol',
      observedProvider: 'chatgpt_oauth',
      executionTrace: {
        facts: {
          'finalAnswer.outputPath': code,
          'finalAnswer.publicEvidenceCount': code === 'GROUNDED_FULL' ? 2 : 0
        }
      }
    });
    assert.ok(panel, `Panel must render for ${code}`);
    const overview = panel.querySelector('.awx-trace-overview');
    assert.ok(overview, 'Overview node should exist');
    assert.ok(overview.textContent.includes(`출력 경로: ${label}`),
      `Expected overview to contain '출력 경로: ${label}', got: ${overview.textContent}`);
  }
});

test('AwxChatTraceUi.upsertSummary omits outputPath label cleanly on legacy receipts', () => {
  const traceUi = loadTraceUi();
  const row = new FakeElement('div');
  const assistant = new FakeElement('div');
  assistant.className = 'chat-answer-body';
  const traceSlot = new FakeElement('div');
  row.append(assistant, traceSlot);
  assistant.closest = () => row;
  row.querySelector = sel => (sel === '.chat-answer-trace, [data-role="trace-slot"]' ? traceSlot : null);

  const panel = traceUi.upsertSummary(assistant, {
    observedModel: 'gpt-6.2-sol',
    observedProvider: 'chatgpt_oauth',
    executionTrace: { facts: { 'finalAnswer.publicEvidenceCount': 0 } }
  });
  const overview = panel.querySelector('.awx-trace-overview');
  assert.ok(!overview.textContent.includes('출력 경로:'));
});
