const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const mp = require('../main/resources/static/js/chat-mechanism-projection.js');
const progressSource = fs.readFileSync(
  path.resolve(__dirname, '..', 'main/resources/static/js/chat-progress-view.js'),
  'utf8'
);

const EXPECTED_NOTICES = {
  EVIDENCE_READY: '답변에 필요한 근거를 확보했습니다.',
  CHECKING_MORE_EVIDENCE: '추가 근거를 확인하고 있습니다.',
  PIVOTED_EFFICIENT_ROUTE: '더 효율적인 탐색 경로로 전환했습니다.',
  LOW_MARGINAL_GAIN_ANSWER: '추가 검색의 효과가 낮아 확보한 근거로 답변합니다.',
  BUDGET_REACHED_PARTIAL: '시간 예산에 도달하여 확인된 범위에서 답변합니다.',
};
assert.deepEqual(mp.LABELS.TIME_BUDGET_NOTICES, EXPECTED_NOTICES);

function createMiniDom() {
  class MiniElement {
    constructor(tagName) {
      this.tagName = String(tagName || 'div').toUpperCase();
      this.className = '';
      this.id = '';
      this.hidden = false;
      this.open = false;
      this.disabled = false;
      this.dataset = {};
      this.attributes = new Map();
      this.children = [];
      this.parentElement = null;
      this._text = '';
      this.listeners = new Map();
      this.classList = {
        toggle: (cls, force) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          const add = force === undefined ? !set.has(cls) : Boolean(force);
          if (add) set.add(cls);
          else set.delete(cls);
          this.className = Array.from(set).join(' ');
        },
        contains: (cls) => this.className.split(/\s+/).includes(cls),
      };
    }
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map((c) => c.textContent).join('');
    }
    set textContent(val) {
      this._text = String(val ?? '');
      this.children = [];
    }
    get firstElementChild() { return this.children[0] || null; }
    get lastElementChild() { return this.children[this.children.length - 1] || null; }
    get childElementCount() { return this.children.length; }
    get nextElementSibling() {
      if (!this.parentElement) return null;
      const idx = this.parentElement.children.indexOf(this);
      return idx >= 0 ? this.parentElement.children[idx + 1] || null : null;
    }
    get isConnected() { return Boolean(this.parentElement); }
    setAttribute(k, v) { this.attributes.set(k, String(v)); }
    getAttribute(k) { return this.attributes.get(k) ?? null; }
    removeAttribute(k) { this.attributes.delete(k); }
    addEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      list.push(fn);
      this.listeners.set(type, list);
    }
    focus() {}
    append(...nodes) {
      for (const n of nodes) {
        const el = typeof n === 'string' ? Object.assign(new MiniElement('#text'), { _text: n }) : n;
        if (!el) continue;
        if (el.parentElement) {
          const idx = el.parentElement.children.indexOf(el);
          if (idx >= 0) el.parentElement.children.splice(idx, 1);
        }
        el.parentElement = this;
        this.children.push(el);
      }
    }
    replaceChildren(...nodes) {
      for (const c of this.children) c.parentElement = null;
      this.children = [];
      this._text = '';
      this.append(...nodes);
    }
    after(node) {
      if (!this.parentElement || !node) return;
      if (node.parentElement) {
        const oldIdx = node.parentElement.children.indexOf(node);
        if (oldIdx >= 0) node.parentElement.children.splice(oldIdx, 1);
      }
      const idx = this.parentElement.children.indexOf(this);
      node.parentElement = this.parentElement;
      this.parentElement.children.splice(idx + 1, 0, node);
    }
    remove() {
      if (!this.parentElement) return;
      const idx = this.parentElement.children.indexOf(this);
      if (idx >= 0) this.parentElement.children.splice(idx, 1);
      this.parentElement = null;
    }
    contains(target) {
      if (this === target) return true;
      return this.children.some((c) => c.contains && c.contains(target));
    }
    matches(selector) {
      if (selector === '.message.assistant[data-state="pending"]') {
        return this.matches('.message.assistant') && this.dataset.state === 'pending';
      }
      if (selector === '.message.assistant') {
        const classes = this.className.split(/\s+/);
        return classes.includes('message') && classes.includes('assistant');
      }
      if (selector.startsWith('[data-') && selector.endsWith(']')) {
        const rawKey = selector.slice(6, -1).split('=')[0];
        const camel = rawKey.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        return Object.prototype.hasOwnProperty.call(this.dataset, camel);
      }
      if (selector.startsWith('.')) return this.className.split(/\s+/).includes(selector.slice(1));
      if (selector === 'summary') return this.tagName === 'SUMMARY';
      return false;
    }
    querySelector(selector) {
      for (const child of this.children) {
        if (child.matches?.(selector)) return child;
        const nested = child.querySelector?.(selector);
        if (nested) return nested;
      }
      return null;
    }
  }

  const chatWindow = new MiniElement('div');
  chatWindow.id = 'chatWindow';
  const root = new MiniElement('body');
  const turnStatus = new MiniElement('div');
  turnStatus.id = 'chatTurnStatus';
  const stopBtn = new MiniElement('button');
  stopBtn.id = 'stopBtn';
  root.append(chatWindow, turnStatus, stopBtn);

  const docListeners = new Map();
  const document = {
    getElementById(id) {
      if (id === 'chatWindow') return chatWindow;
      if (id === 'chatTurnStatus') return turnStatus;
      if (id === 'stopBtn') return stopBtn;
      return null;
    },
    createElement: (tag) => new MiniElement(tag),
    createTextNode: (text) => Object.assign(new MiniElement('#text'), { _text: String(text) }),
    addEventListener(type, fn) {
      const list = docListeners.get(type) || [];
      list.push(fn);
      docListeners.set(type, list);
    },
    dispatchEvent(ev) {
      (docListeners.get(ev.type) || []).forEach((fn) => fn(ev));
    },
  };

  const window = { document, ChatMechanismProjection: mp };
  const context = vm.createContext({
    window,
    document,
    MutationObserver: class { observe() {} takeRecords() { return []; } },
    performance: { now: () => 250 },
    queueMicrotask,
  });
  vm.runInContext(progressSource, context);
  return { window, document, chatWindow, MiniElement };
}

// 1) Verify all 5 server-owned Korean notices render in real DOM strictly from server userNoticeCode
for (const [code, text] of Object.entries(EXPECTED_NOTICES)) {
  const { window, document, chatWindow, MiniElement } = createMiniDom();
  const bubble = new MiniElement('div');
  bubble.className = 'message assistant';
  bubble.dataset.state = 'ready';
  chatWindow.append(bubble);

  window.AwxChatProgressView.capture(bubble, {
    observedModel: 'gpt-6.2-sol',
    executionTrace: {
      facts: {
        'timeBudget.policy.decision': code === 'CHECKING_MORE_EVIDENCE' ? 'DEEPEN' : 'STOP',
        'timeBudget.policy.causeClass': 'NONE',
        'timeBudget.policy.userNoticeCode': code,
        'timeBudget.policy.routePath': 'direct:self_ask',
        'timeBudget.policy.elapsedMs': 420,
        'timeBudget.policy.budgetMs': 5000,
        'timeBudget.policy.remainingMs': 4580,
      },
    },
  });
  document.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 1 } });
  const mech = chatWindow.querySelector('[data-chat-mechanism]');
  assert.ok(mech, `Mechanism panel must render for ${code}`);
  assert.ok(mech.textContent.includes(text), `Expected ${text} for ${code}, got: ${mech.textContent}`);
}

// 2) Unknown/missing/URL-injected notice codes NEVER fabricate client-side messages (Counterexample 9)
{
  const { window, document, chatWindow, MiniElement } = createMiniDom();
  const bubble = new MiniElement('div');
  bubble.className = 'message assistant';
  bubble.dataset.state = 'ready';
  chatWindow.append(bubble);

  window.AwxChatProgressView.capture(bubble, {
    observedModel: 'gpt-6.2-sol',
    executionTrace: {
      facts: {
        'timeBudget.policy.decision': 'STOP',
        'timeBudget.policy.causeClass': 'DIMINISHING_MARGINAL_UTILITY',
        'timeBudget.policy.userNoticeCode': 'INVENTED_CLIENT_NOTICE',
        'timeBudget.policy.routePath': 'https://evil.example/leak?token=abc',
      },
    },
  });
  document.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });
  const mech = chatWindow.querySelector('[data-chat-mechanism]');
  const txt = mech ? mech.textContent : '';
  for (const notice of Object.values(EXPECTED_NOTICES)) {
    assert.ok(!txt.includes(notice), `Client must never fabricate notice: ${notice}`);
  }
  assert.ok(!txt.includes('evil.example'), 'Must reject URL injection in routePath');
}

// 3) Coexistence with GraphRAG / DynamicRoute projection (Counterexample 11) + 429 vs Budget cause preservation (Counterexample 6)
const combined = mp.buildMechanismProjection(
  null,
  { observedModel: 'gpt-6.2-sol' },
  {
    executionTrace: {
      facts: {
        'rag.dynamic.route': 'HYBRID_AGENTIC_RAG',
        'rag.dynamic.routeReason': 'bounded_factual_lookup',
        'rag.dynamic.kgActivated': true,
        'rag.attribution.contributingLanes': 'CODEX_WEB',
        'timeBudget.policy.decision': 'PIVOT',
        'timeBudget.policy.causeClass': 'PROVIDER_RATE_LIMIT_429',
        'timeBudget.policy.pivotReason': 'provider_429_pivot_alternate',
        'timeBudget.policy.userNoticeCode': 'PIVOTED_EFFICIENT_ROUTE',
        'timeBudget.policy.elapsedMs': 310,
        'timeBudget.policy.budgetMs': 5000,
        'timeBudget.policy.remainingMs': 0,
        'timeBudget.policy.duplicateRewardSuppressed': true,
      },
    },
  }
);
assert.equal(combined.route.id, 'HYBRID_AGENTIC_RAG');
assert.equal(combined.lanes.graph.activated, true);
assert.ok(combined.timeBudgetPolicy, 'timeBudgetPolicy block must be projected alongside GraphRAG route');
assert.equal(combined.timeBudgetPolicy.causeClass, 'PROVIDER_RATE_LIMIT_429');
assert.notEqual(combined.timeBudgetPolicy.causeClass, 'PARENT_BUDGET_EXHAUSTED');
assert.equal(combined.timeBudgetPolicy.remainingMs, 0);
assert.equal(combined.timeBudgetPolicy.duplicateRewardSuppressed, true);
const projectedNotice = combined.timeBudgetPolicy.userNoticeText ?? combined.timeBudgetPolicy.noticeText;
assert.equal(projectedNotice, EXPECTED_NOTICES.PIVOTED_EFFICIENT_ROUTE);

// 4) Late event after answer completion cannot overwrite committed receipt or spawn new mechanism panel (Counterexample 10)
{
  const { window, document, chatWindow, MiniElement } = createMiniDom();
  const bubble = new MiniElement('div');
  bubble.className = 'message assistant';
  bubble.dataset.state = 'ready';
  chatWindow.append(bubble);

  window.AwxChatProgressView.capture(bubble, {
    observedModel: 'gpt-6.2-sol',
    executionTrace: {
      facts: {
        'timeBudget.policy.decision': 'STOP',
        'timeBudget.policy.causeClass': 'NONE',
        'timeBudget.policy.userNoticeCode': 'EVIDENCE_READY',
        'timeBudget.policy.routePath': 'direct',
      },
    },
  });
  document.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 1 } });
  const mechBefore = chatWindow.querySelector('[data-chat-mechanism]').textContent;
  assert.ok(mechBefore.includes(EXPECTED_NOTICES.EVIDENCE_READY));

  // Late post-deadline event arrives after ready state
  window.AwxChatProgressView.observeExecutionEvent(bubble, {
    eventType: 'PLAN_UPDATED',
    seq: 99,
    actorId: 'budget:policy',
    lifecycleState: 'COMPLETED',
    verdict: 'CHECKING_MORE_EVIDENCE',
    summaryText: EXPECTED_NOTICES.CHECKING_MORE_EVIDENCE,
  });
  const panels = chatWindow.children.filter((c) => c.dataset && Object.hasOwn(c.dataset, 'chatMechanism'));
  assert.equal(panels.length, 1, 'Late event must never create a second mechanism panel');
  assert.ok(panels[0].textContent.includes(EXPECTED_NOTICES.EVIDENCE_READY), 'Committed notice must remain intact');
}

console.log(JSON.stringify({ ok: true, noticesVerified: Object.keys(EXPECTED_NOTICES).length, testCount: 9, failures: 0 }));
