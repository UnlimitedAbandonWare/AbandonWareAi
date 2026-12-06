const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const chatSource = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const progressSource = fs.readFileSync('main/resources/static/js/chat-progress-view.js', 'utf8');

const TOP_LEVEL_BOUNDARY = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function extractChatFunction(name) {
  const decl = new RegExp('\\n(?:async\\s+)?function\\s+' + name + '\\s*\\(').exec(chatSource);
  if (!decl) throw new Error('chat.js is missing function ' + name + '()');
  const rest = chatSource.slice(decl.index + 1);
  const next = TOP_LEVEL_BOUNDARY.exec(rest);
  return (next ? rest.slice(0, next.index) : rest).trimEnd() + '\n';
}

function createMiniDom() {
  class MiniElement {
    constructor(tagName) {
      this.tagName = String(tagName || 'div').toUpperCase();
      this.className = '';
      this.id = '';
      this.hidden = false;
      this.open = false;
      this.disabled = false;
      this.type = '';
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
          if (add) set.add(cls); else set.delete(cls);
          this.className = Array.from(set).join(' ');
        },
        contains: cls => this.className.split(/\s+/).includes(cls)
      };
    }
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map(c => c.textContent).join('');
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
      return idx >= 0 ? (this.parentElement.children[idx + 1] || null) : null;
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
    click() { (this.listeners.get('click') || []).forEach(fn => fn({ target: this })); }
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
    prepend(...nodes) {
      for (const n of nodes.reverse()) {
        if (n.parentElement) {
          const idx = n.parentElement.children.indexOf(n);
          if (idx >= 0) n.parentElement.children.splice(idx, 1);
        }
        n.parentElement = this;
        this.children.unshift(n);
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
      return this.children.some(c => c.contains && c.contains(target));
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
      if (selector.startsWith('.')) {
        return this.className.split(/\s+/).includes(selector.slice(1));
      }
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
    createElement: tag => new MiniElement(tag),
    createTextNode: text => Object.assign(new MiniElement('#text'), { _text: String(text) }),
    addEventListener(type, fn) {
      const list = docListeners.get(type) || [];
      list.push(fn);
      docListeners.set(type, list);
    },
    dispatchEvent(ev) {
      (docListeners.get(ev.type) || []).forEach(fn => fn(ev));
    }
  };

  const window = { document };
  const context = vm.createContext({
    window,
    document,
    MutationObserver: class { observe() {} takeRecords() { return []; } },
    performance: { now: () => 250 },
    queueMicrotask
  });
  vm.runInContext(progressSource, context);
  return { window, document, chatWindow, MiniElement };
}

test('SSE parser tracks WHATWG id field, persists across frames, resets on empty id, and rejects NUL', () => {
  const ctx = vm.createContext({ TextDecoder, TextEncoder, MAX_SSE_EVENT_UTF8_BYTES: 65536 });
  for (const fn of ['sseFieldValue', 'createSseEventParser', 'isTerminalSseEventType', 'decodeSseEvent']) {
    vm.runInContext(extractChatFunction(fn), ctx);
  }
  const parser = ctx.createSseEventParser({});
  const wire = [
    'id: 1',
    'event: session',
    'data: {"type":"session","sessionId":42,"data":"tok-1"}',
    '',
    'event: token',
    'data: {"type":"token","data":"이어지는 프레임"}',
    '',
    'id: 3\u0000bad',
    'event: token',
    'data: {"type":"token","data":"NUL 무시"}',
    '',
    'id:',
    'event: final',
    'data: {"type":"final","data":"완료"}',
    '',
    ''
  ].join('\n');

  const events = parser.push(new TextEncoder().encode(wire));
  assert.equal(events.length, 4);
  assert.equal(events[0].id, '1');
  // Per WHATWG SSE §9.2, lastEventId persists until changed or reset by empty `id:`.
  assert.equal(events[1].id, '1');
  assert.equal(events[2].id, '1');
  assert.equal(Object.prototype.hasOwnProperty.call(events[3], 'id'), false);

  const decoded = ctx.decodeSseEvent(events[0]);
  assert.equal(decoded.effectiveType, 'session');
  assert.equal(decoded.lastEventId, '1');
});

test('chat-progress-view stays quiet on DIRECT_ANSWER and renders live commentary + cards on complex turns', () => {
  const { window, document, chatWindow, MiniElement } = createMiniDom();
  const progress = window.AwxChatProgressView;

  // 1) Trivial DIRECT_ANSWER turn: zero commentary or execution dock noise
  const directBubble = new MiniElement('div');
  directBubble.className = 'message assistant';
  directBubble.dataset.state = 'pending';
  directBubble.dataset.turnUiStartedAt = '100';
  const directWait = new MiniElement('div');
  directWait.className = 'chat-wait-progress';
  const directLabel = new MiniElement('span');
  directLabel.dataset.waitLabel = '';
  directWait.append(directLabel);
  directBubble.append(directWait);
  chatWindow.append(directBubble);

  progress.observeExecutionEvent(directBubble, {
    eventType: 'PLAN_UPDATED',
    seq: 2,
    taskIdHash: 'hash:direct111111',
    actorId: 'chat:planner',
    lifecycleState: 'PLANNED',
    verdict: 'DIRECT_ANSWER',
    narration: null
  });

  const directCommentary = directBubble.querySelector('[data-codex-commentary]');
  const directDock = directBubble.querySelector('[data-codex-execution-dock]');
  assert.equal(directCommentary.hidden, true);
  assert.equal(directDock.hidden, true);

  // 2) Complex GraphRAG + Multi-Agent + Tool + File Change + Validation turn
  const complexBubble = new MiniElement('div');
  complexBubble.className = 'message assistant';
  complexBubble.dataset.state = 'pending';
  complexBubble.dataset.turnUiStartedAt = '100';
  const complexWait = new MiniElement('div');
  complexWait.className = 'chat-wait-progress';
  const complexLabel = new MiniElement('span');
  complexLabel.dataset.waitLabel = '';
  complexWait.append(complexLabel);
  complexBubble.append(complexWait);
  chatWindow.append(complexBubble);

  const events = [
    {
      eventType: 'PLAN_UPDATED', seq: 2, taskIdHash: 'hash:complex22222',
      actorId: 'chat:planner', lifecycleState: 'PLANNED', verdict: 'GRAPH_RAG',
      narration: '질문 의도를 분석했습니다. 관련 자료 탐색과 관계 그래프 교차 확인을 계획했습니다.'
    },
    {
      eventType: 'TOOL_STARTED', seq: 4, taskIdHash: 'hash:complex22222',
      actorId: 'agent:alpha-research', lifecycleState: 'STARTED', opIdHash: 'hash:op1111111111',
      narration: 'alpha-research 에이전트가 하위 분석을 시작했습니다.'
    },
    // Duplicate seq=4 replay (e.g., reconnect overlap) must be deduplicated cleanly
    {
      eventType: 'TOOL_STARTED', seq: 4, taskIdHash: 'hash:complex22222',
      actorId: 'agent:alpha-research', lifecycleState: 'STARTED', opIdHash: 'hash:op1111111111',
      narration: 'alpha-research 에이전트가 하위 분석을 시작했습니다.'
    },
    {
      eventType: 'FILE_CHANGED', seq: 5, taskIdHash: 'hash:complex22222',
      actorId: 'tool:workspace.patch', lifecycleState: 'COMPLETED', opIdHash: 'hash:op2222222222',
      targetPath: 'main/resources/static/js/chat.js',
      preSha256: 'aaaa1111bbbb2222', postSha256: 'cccc3333dddd4444',
      narration: '관련 소스 수정을 반영했습니다: main/resources/static/js/chat.js'
    },
    {
      eventType: 'TOOL_COMPLETED', seq: 6, taskIdHash: 'hash:complex22222',
      actorId: 'agent:alpha-research', lifecycleState: 'COMPLETED', opIdHash: 'hash:op1111111111',
      evidenceCount: 3, durationMs: 185, verdict: 'OK',
      narration: 'alpha-research 에이전트 분석 결과를 확보했습니다.'
    },
    {
      eventType: 'VALIDATION_COMPLETED', seq: 7, taskIdHash: 'hash:complex22222',
      actorId: 'agent:nova-core', lifecycleState: 'COMPLETED', opIdHash: 'hash:verify999999',
      durationMs: 92, verdict: 'PASS',
      narration: '내부 근거 정합성 검증을 통과했습니다.'
    }
  ];

  for (const ev of events) progress.observeExecutionEvent(complexBubble, ev);

  const commentary = complexBubble.querySelector('[data-codex-commentary]');
  const dock = complexBubble.querySelector('[data-codex-execution-dock]');
  assert.equal(commentary.hidden, false);
  assert.equal(commentary.textContent, '내부 근거 정합성 검증을 통과했습니다.');
  assert.equal(dock.hidden, false);
  // Collapsible by default so logs never flood the main stream
  assert.equal(dock.open, false);
  assert.match(dock.firstElementChild.textContent, /도구·에이전트 1건/);
  assert.match(dock.firstElementChild.textContent, /변경 파일 1건/);
  assert.match(dock.firstElementChild.textContent, /검증 1건/);
  assert.match(dock.textContent, /main\/resources\/static\/js\/chat\.js \(aaaa1111 → cccc3333\)/);

  // Cycle-6 check (d08): repeated identical event delivery must cause ZERO DOM mutations!
  let domReplaces = 0;
  const origReplace = dock.children[1].replaceChildren.bind(dock.children[1]);
  dock.children[1].replaceChildren = (...args) => { domReplaces += 1; return origReplace(...args); };
  progress.observeExecutionEvent(complexBubble, events[4]);
  assert.equal(domReplaces, 0, 'duplicate seq delivery must not rewrite live DOM');

  // 3) Finalize turn with a simulated RAG lineage silent drop -> mechanism badge & lineage warning rendered
  complexBubble.dataset.state = 'ready';
  progress.capture(complexBubble, {
    observedModel: 'gpt-5.4',
    'prompt.citableEvidenceCount': '3',
    executionTrace: {
      facts: {
        'rag.lineage.retrievedCount': 3,
        'rag.lineage.graphRetrievedCount': 1,
        'rag.lineage.promptEvidenceCount': 3,
        'finalAnswer.publicEvidenceCount': 0,
        'rag.lineage.silentDrop': true,
        'rag.lineage.status': 'LINEAGE_INCOMPLETE',
        'rag.lineage.dropReason': 'retrieved_missing_from_final_answer'
      },
      executionEvents: events
    }
  });
  document.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });

  const mechanism = chatWindow.querySelector('[data-chat-mechanism]');
  assert.ok(mechanism, 'completed mechanism panel must mount');
  assert.equal(mechanism.open, true, 'lineage drop attention must auto-disclose mechanism warning');
  assert.match(mechanism.textContent, /근거 계보 누락 감지/);
  assert.match(mechanism.textContent, /탐색 3건 \(GraphRAG 1건\) → 프롬프트 3건 → 최종 출처 0건/);
});

test('held answers show an unmatched search start as history on completion and restore', () => {
  const { window, document, chatWindow, MiniElement } = createMiniDom();
  const progress = window.AwxChatProgressView;
  const summary = { executionTrace: {
    facts: {
      'finalAnswer.releaseStatus': 'HOLD',
      'finalAnswer.releaseReason': 'claim_source_binding_unresolved',
      'rag.lineage.status': 'WITHDRAWN_BY_POLICY'
    },
    executionEvents: [
      { eventType: 'SEARCH_STARTED', seq: 1, actorId: 'retrieval:rag', lifecycleState: 'STARTED',
        narration: '질문과 관련된 참고 자료를 탐색하고 있습니다.' },
      { eventType: 'TASK_COMPLETED', seq: 2, actorId: 'chat:turn', lifecycleState: 'COMPLETED' }
    ]
  } };

  const live = new MiniElement('div');
  live.className = 'message assistant';
  live.dataset.state = 'pending';
  live.dataset.turnUiStartedAt = '100';
  const wait = new MiniElement('div');
  wait.className = 'chat-wait-progress';
  const label = new MiniElement('span');
  label.dataset.waitLabel = '';
  wait.append(label);
  live.append(wait);
  chatWindow.append(live);
  progress.observeExecutionEvent(live, summary.executionTrace.executionEvents[0]);
  assert.match(live.textContent, /자료 검색 · 실행 중/);
  live.dataset.state = 'ready';
  progress.capture(live, summary);
  document.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });

  const restored = new MiniElement('div');
  restored.className = 'message assistant';
  restored.dataset.state = 'ready';
  chatWindow.append(restored);
  progress.restore(restored, summary);

  for (const bubble of [live, restored]) {
    const panel = bubble.nextElementSibling;
    assert.ok(panel?.matches('[data-chat-mechanism]'));
    assert.match(panel.textContent, /작업 당시 안내.*질문과 관련된 참고 자료를 탐색하고 있습니다\./);
    assert.match(panel.textContent, /자료 검색 · 시작 기록 \(종료 미관측\)/);
    assert.doesNotMatch(panel.textContent, /자료 검색 · (실행 중|완료)/);
    assert.match(panel.textContent, /claim_source_binding_unresolved/);
  }
});

test('search narration follows the current phase while original notices stay in progress history', () => {
  const { window, chatWindow, MiniElement } = createMiniDom();
  const progress = window.AwxChatProgressView;
  const bubble = new MiniElement('div');
  bubble.className = 'message assistant';
  bubble.dataset.state = 'pending';
  const wait = new MiniElement('div');
  wait.className = 'chat-wait-progress';
  const label = new MiniElement('span');
  label.dataset.waitLabel = '';
  wait.append(label);
  bubble.append(wait);
  chatWindow.append(bubble);
  const first = { eventType: 'SEARCH_STARTED', seq: 1, actorId: 'retrieval:rag', lifecycleState: 'STARTED', operationIdHash: 'older',
    verdict: 'source_search_started', narration: '초기 자료 탐색을 시작했습니다.' };
  progress.observeExecutionEvent(bubble, first);
  progress.observe(bubble, first.verdict);
  const commentary = bubble.querySelector('[data-codex-commentary]');
  const history = wait.querySelector('.chat-progress-details');
  assert.equal(commentary.hidden, false);
  for (const phase of ['answer_generation_started', 'search_verification_started']) {
    progress.observe(bubble, phase);
    assert.equal(commentary.hidden, true, phase);
    assert.match(history.textContent, /초기 자료 탐색을 시작했습니다/);
  }
  const expansion = { ...first, seq: 2, operationIdHash: 'expansion', verdict: 'search_expansion_started',
    narration: '추가 자료 탐색을 시작했습니다.' };
  progress.observeExecutionEvent(bubble, expansion);
  progress.observe(bubble, expansion.verdict);
  assert.equal(commentary.hidden, false);
  assert.equal(commentary.textContent, expansion.narration);
  assert.match(history.textContent, /초기 자료 탐색을 시작했습니다.*추가 자료 탐색을 시작했습니다/);
  progress.observeExecutionEvent(bubble, { eventType: 'EVIDENCE_FOUND', seq: 3, actorId: 'retrieval:rag',
    lifecycleState: 'COMPLETED', operationIdHash: 'older' });
  assert.equal(commentary.hidden, false, 'an older operation cannot close the active search');
  progress.observeExecutionEvent(bubble, { eventType: 'EVIDENCE_FOUND', seq: 4, actorId: 'retrieval:rag',
    lifecycleState: 'COMPLETED', operationIdHash: 'expansion' });
  assert.equal(commentary.hidden, true, 'matching terminal evidence removes the active notice');
  assert.match(history.textContent, /추가 자료 탐색을 시작했습니다/);
});

test('restored search state tracks the latest search operation and its own terminal evidence', () => {
  const { window, chatWindow, MiniElement } = createMiniDom();
  const progress = window.AwxChatProgressView;
  const run = 'test-run';
  const start = (seq, operationIdHash, narration) => ({ eventType: 'SEARCH_STARTED', seq, actorId: 'retrieval:rag',
    lifecycleState: 'STARTED', taskIdHash: run, operationIdHash, narration });
  const terminal = (seq, operationIdHash, lifecycleState) => ({
    eventType: lifecycleState === 'CANCELLED' ? 'TASK_CANCELLED' : 'TASK_COMPLETED', seq, actorId: 'retrieval:rag',
    lifecycleState, taskIdHash: run, operationIdHash });
  const events = [start(1, 'a', '초기 검색'), start(2, 'b', '확장 검색'), terminal(3, 'a', 'COMPLETED')];
  const turnCompleted = { eventType: 'TASK_COMPLETED', seq: 5, actorId: 'chat:turn', lifecycleState: 'COMPLETED', taskIdHash: run };
  for (const [state, expected] of [[null, '시작 기록 (종료 미관측)'], ['COMPLETED', '완료'],
    ['FAILED', '실패'], ['CANCELLED', '중단됨']]) {
    const bubble = new MiniElement('div');
    bubble.className = 'message assistant';
    bubble.dataset.state = 'ready';
    chatWindow.append(bubble);
    const rows = state ? [...events, terminal(4, 'b', state), turnCompleted] : [...events, turnCompleted];
    progress.restore(bubble, { executionTrace: { executionEvents: rows, facts: {} } });
    assert.ok(bubble.nextElementSibling.textContent.includes('자료 검색 · ' + expected), String(state));
    assert.match(bubble.nextElementSibling.textContent, /초기 검색.*확장 검색/);
  }
});

test('Wave 2: out-of-order replay, subtask aggregation, synthesis card, omitted count, and GraphRAG firstBrokenStage', () => {
  const { window, document, chatWindow, MiniElement } = createMiniDom();
  const progress = window.AwxChatProgressView;

  const bubble = new MiniElement('div');
  bubble.className = 'message assistant';
  bubble.dataset.state = 'pending';
  bubble.dataset.turnUiStartedAt = '100';
  const wait = new MiniElement('div');
  wait.className = 'chat-wait-progress';
  const label = new MiniElement('span');
  label.dataset.waitLabel = '';
  wait.append(label);
  bubble.append(wait);
  chatWindow.append(bubble);

  // 1) Out-of-order replay: seq=8 arrives BEFORE seq=2 -> commentary & route must stay anchored to seq=8!
  progress.observeExecutionEvent(bubble, {
    eventType: 'PLAN_UPDATED', seq: 8, taskIdHash: 'hash:w2turn999999',
    actorId: 'retrieval:graph_rag', lifecycleState: 'PLANNED', verdict: 'RELATION_GRAPH_REVISED',
    narration: '관계 그래프 후속 단서를 추가로 확보하여 응답 구성 계획을 보강했습니다.'
  });
  progress.observeExecutionEvent(bubble, {
    eventType: 'PLAN_UPDATED', seq: 2, taskIdHash: 'hash:w2turn999999',
    actorId: 'chat:planner', lifecycleState: 'PLANNED', verdict: 'HYBRID_AGENTIC_RAG',
    narration: '초기 질문 의도를 분석했습니다.'
  });

  const commentary = bubble.querySelector('[data-codex-commentary]');
  assert.equal(commentary.textContent, '관계 그래프 후속 단서를 추가로 확보하여 응답 구성 계획을 보강했습니다.');

  // 2) Subtask aggregation (completed + active + retried after failure) + Commander synthesis + omitted count
  const restoredEvents = [
    {
      eventType: 'TOOL_COMPLETED', seq: 10, taskIdHash: 'hash:w2turn999999',
      actorId: 'agent:alpha-research', lifecycleState: 'COMPLETED', opIdHash: 'hash:sub1',
      evidenceCount: 2, durationMs: 110, verdict: 'OK'
    },
    {
      eventType: 'TOOL_STARTED', seq: 11, taskIdHash: 'hash:w2turn999999',
      actorId: 'agent:beta-verifier', lifecycleState: 'STARTED', opIdHash: 'hash:sub2'
    },
    {
      eventType: 'TOOL_FAILED', seq: 12, taskIdHash: 'hash:w2turn999999',
      actorId: 'agent:gamma-recovery', lifecycleState: 'FAILED', opIdHash: 'hash:sub3a', verdict: 'timeout'
    },
    {
      eventType: 'TOOL_STARTED', seq: 13, taskIdHash: 'hash:w2turn999999',
      actorId: 'agent:gamma-recovery', lifecycleState: 'STARTED', opIdHash: 'hash:sub3b'
    },
    {
      eventType: 'TOOL_COMPLETED', seq: 14, taskIdHash: 'hash:w2turn999999',
      actorId: 'agent:synthesis', lifecycleState: 'COMPLETED', opIdHash: 'hash:synth1',
      durationMs: 65, verdict: 'MERGED'
    }
  ];
  progress.restoreExecutionEvents(bubble, restoredEvents, {
    omittedCount: 36,
    terminalCategory: 'TRANSPORT',
    terminalCause: 'DETACHED_GUARD_EXPIRED'
  });

  const dock = bubble.querySelector('[data-codex-execution-dock]');
  assert.match(dock.textContent, /완료 2 · 진행 중 2 · 보존 후 재처리 1/);
  assert.match(dock.textContent, /총괄 합성 요약/);
  assert.match(dock.textContent, /기록 압축으로 실행 이벤트 36건 생략/);

  // Idempotent restore with identical omittedCount + terminal metadata must cause 0 DOM writes!
  let restoreMutations = 0;
  const origReplace = dock.children[2].replaceChildren.bind(dock.children[2]);
  dock.children[2].replaceChildren = (...args) => { restoreMutations += 1; return origReplace(...args); };
  progress.restoreExecutionEvents(bubble, restoredEvents, {
    omittedExecutionEventCount: 36,
    terminalCategory: 'TRANSPORT',
    terminalCause: 'DETACHED_GUARD_EXPIRED'
  });
  assert.equal(restoreMutations, 0, 'identical restoreExecutionEvents must perform 0 DOM writes');

  // 3) Completed lineage display with PROMOTION firstBrokenStage vs WITHHELD_UNATTRIBUTED_SUBSET
  bubble.dataset.state = 'ready';
  progress.capture(bubble, {
    observedModel: 'gpt-5.4',
    executionTrace: {
      facts: {
        'rag.lineage.retrievedCount': 4,
        'rag.lineage.graphRetrievedCount': 2,
        'rag.lineage.graphDeliveredCount': 0,
        'rag.lineage.promptEvidenceCount': 3,
        'finalAnswer.publicEvidenceCount': 0,
        'rag.lineage.silentDrop': true,
        'rag.lineage.status': 'LINEAGE_INCOMPLETE',
        'rag.lineage.firstBrokenStage': 'PROMOTION',
        'execution.events.omittedCount': 36
      },
      executionEvents: restoredEvents
    }
  });
  document.dispatchEvent({ type: 'brain-state:answer', detail: { evidenceCount: 0 } });
  const mechanism = chatWindow.querySelector('[data-chat-mechanism]');
  assert.match(mechanism.textContent, /최초 단절 단계: PROMOTION/);
  assert.match(mechanism.textContent, /기록 압축으로 실행 이벤트 36건 생략/);

  // 4) SOL-05 Cycle-6 check: re-admitting a previously evicted row (>64) does NOT double-count localOmittedCount
  const burstBubble = new MiniElement('div');
  burstBubble.className = 'message assistant';
  burstBubble.dataset.state = 'pending';
  burstBubble.dataset.turnUiStartedAt = '100';
  const burstWait = new MiniElement('div');
  burstWait.className = 'chat-wait-progress';
  const burstLabel = new MiniElement('span');
  burstLabel.dataset.waitLabel = '';
  burstWait.append(burstLabel);
  burstBubble.append(burstWait);
  chatWindow.append(burstBubble);

  for (let i = 1; i <= 65; i++) {
    progress.observeExecutionEvent(burstBubble, {
      eventType: i === 1 ? 'TASK_STARTED' : 'TOOL_STARTED',
      seq: i,
      taskIdHash: 'hash:burst777777',
      actorId: `tool:item${i}`,
      lifecycleState: 'STARTED',
      opIdHash: `hash:b${i}`
    });
  }
  const burstDock = burstBubble.querySelector('[data-codex-execution-dock]');
  assert.match(burstDock.textContent, /기록 압축으로 실행 이벤트 1건 생략/);
  // Re-sending evicted seq=2 swaps with seq=3 without increasing local omitted count above 1!
  progress.observeExecutionEvent(burstBubble, {
    eventType: 'TOOL_STARTED',
    seq: 2,
    taskIdHash: 'hash:burst777777',
    actorId: 'tool:item2',
    lifecycleState: 'STARTED',
    opIdHash: 'hash:b2'
  });
  assert.match(burstDock.textContent, /기록 압축으로 실행 이벤트 1건 생략/);
});
