'use strict';
// chat-restored-reasoning-only.test.cjs — RED->GREEN for the superset staged patch.
// A restored assistant message whose content is ONLY reasoning markup
// (<think>/<reasoning>) strips to empty inside setMessageContent (chat.js:2979,
// stripAssistantReasoningBlocks) and used to map to 'pending' (chat.js:2971),
// i.e. an eternal wait spinner for a bubble no stream will ever resolve.
// It is terminal history: it must render 'stopped' instead.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.env.CHAT_SESSION_TEST_SOURCE || 'main/resources/static/js/chat.js', 'utf8');
const slice = (start, end) => {
  const i = source.indexOf(start), j = source.indexOf(end, i);
  assert.ok(i >= 0 && j > i, 'current source anchors must exist');
  return source.slice(i, j);
};
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b; }); return { promise, resolve, reject }; };
const response = body => ({ json: async () => body });
const matchesSelector = (node, selector) => {
  const m = /^\[data-([a-z-]+)\]$/.exec(selector);
  if (!m) return false;
  const key = m[1].replace(/-([a-z])/g, (x, c) => c.toUpperCase());
  return node.dataset[key] !== undefined;
};
const findIn = (node, selector) => {
  for (const child of node.children) {
    if (matchesSelector(child, selector)) return child;
    const hit = findIn(child, selector);
    if (hit) return hit;
  }
  return null;
};
const fakeElement = (tag = 'div') => {
  const node = {
    tag, children: [], dataset: {}, attrs: {}, style: {},
    className: '', title: '', textContent: '', parentElement: null, disabled: false,
    setAttribute(name, value) { node.attrs[name] = String(value); },
    appendChild(child) { child.parentElement = node; node.children.push(child); return child; },
    append(...kids) { for (const kid of kids) node.appendChild(kid); },
    querySelector(selector) { return findIn(node, selector); },
    querySelectorAll(selector) {
      const out = [];
      const walk = (n) => { for (const c of n.children) { if (matchesSelector(c, selector)) out.push(c); walk(c); } };
      walk(node);
      return out;
    },
    focus() { node.dataset.focused = 'true'; },
  };
  return node;
};
function setup() {
  const observed = { calls: [], notices: [], remembered: [] };
  const chatMessages = fakeElement();
  const documentStub = {
    createElement: tag => fakeElement(tag),
    activeElement: null, body: fakeElement('body'), documentElement: fakeElement('html')
  };
  const context = vm.createContext({
    sessionListRefreshGeneration: 0, sessionListRefreshInFlight: null, sessionListRefreshPendingReason: null,
    sessionSelectionGeneration: 0, restoredSessionHydrationGeneration: 0, restoredSessionHydrated: true,
    localControlOverrideActive: false, chatAccessState: 'checking', state: { currentSessionId: 41 }, busy: false,
    activeStreamHeartbeatTimer: null, STREAM_STALE_WAIT_MS: 30000,
    strictBackendSessionId: id => Number.isSafeInteger(Number(id)) && Number(id) > 0 ? Number(id) : null,
    normalizeSessionIdValue: id => id == null ? null : String(id),
    withChatCorrelationHeaders: headers => headers,
    renderSessionList: () => {}, syncSendButtonState() {}, scrollChatToBottom() {},
    apiCall: (url, options) => { const call = deferred(); observed.calls.push({ url, options, ...call }); return call.promise; },
    sessionSelectionBusy: () => context.busy,
    sessionListRowMetadata: () => ({}), chatTraceRequestUrl: url => url,
    validateSessionDetail: (id, detail) => detail?.found === true && detail?.id === id && Array.isArray(detail.messages) ? detail : null,
    setSessionNotice: () => {}, setSessionSelectionNotice: (message = '') => observed.notices.push(message),
    clearActiveRunIdentity() {}, rememberCurrentSessionId: id => { observed.remembered.push(id); context.state.currentSessionId = id; },
    clearSessionModeDiagnostics() {}, clearSelectionEntropyTrace() {},
    window: {}, document: documentStub, dom: { chatMessages },
    turnTracesByTurnId: () => new Map(), assistantReasoningStates: new Map(),
    renderExecutionModeReceipt() {}, applyRestoredSessionSettings() {}, restoreSessionModeBadge() {},
    syncSelectedSessionRow() {}, syncSessionSelectionCapability() {},
    dispatchBrainStateSignal: () => {}, historyPanel: { open: true }, narrowChat: { matches: false },
    isAssistantStreamStopped: node => Boolean(node?.dataset?.streamCancelState === 'stopped'
      || (node?.dataset?.speaker === 'assistant' && node?.dataset?.state === 'stopped')),
    renderAssistantAnswer: () => false,
    rememberMessageAriaSource: (node, text) => String(text ?? ''),
    messageAriaLabel: () => 'message',
    reflectAssistantModelFallback() {}, looksLikeMojibake: () => false, renderAnswerIntegrityWarning() {},
    assistantWaitLabel: () => 'Planning'
  });
  vm.runInContext(slice('function defaultMessageState(', 'function isAssistantStreamStopped('), context);
  vm.runInContext(slice('function stripAssistantReasoningBlocks(', 'function appendTextWithBreaks('), context);
  vm.runInContext(slice('function markAssistantClientWait(', 'function sessionIdFromPayload('), context);
  vm.runInContext(slice('async function selectSessionCandidate(', 'function currentControlSettings('), context);
  return { context, observed, chatMessages };
}
test('restored assistant message with only a <think> block is terminal, never pending', async () => {
  const s = setup();
  const selected = s.context.selectSessionCandidate(42);
  s.observed.calls[0].resolve(response({
    id: 42, found: true,
    messages: [
      { role: 'user', content: 'SYNTHETIC_QUESTION' },
      { role: 'assistant', content: '<think>internal chain only</think>' }
    ],
    turnTraces: [], settings: {}
  }));
  assert.equal(await selected, true);
  const assistant = s.chatMessages.children.at(-1);
  assert.equal(assistant.dataset.speaker, 'assistant');
  assert.equal(assistant.dataset.state, 'stopped', 'a reasoning-only restored answer is terminal history');
  assert.equal(assistant.querySelector('[data-wait-progress]'), null, 'restored history must not mount a wait-progress spinner');
});
test('restored <reasoning> variants, including unterminated, are terminal too', async () => {
  const s = setup();
  const selected = s.context.selectSessionCandidate(42);
  s.observed.calls[0].resolve(response({
    id: 42, found: true,
    messages: [
      { role: 'user', content: 'Q1' },
      { role: 'assistant', content: '<reasoning>hidden rationale</reasoning>' },
      { role: 'user', content: 'Q2' },
      { role: 'assistant', content: '<think>truncated reasoning tail' }
    ],
    turnTraces: [], settings: {}
  }));
  assert.equal(await selected, true);
  const assistants = s.chatMessages.children.filter(c => c.dataset.speaker === 'assistant');
  assert.equal(assistants.length, 2);
  for (const assistant of assistants) {
    assert.equal(assistant.dataset.state, 'stopped');
    assert.equal(assistant.querySelector('[data-wait-progress]'), null);
  }
});
test('reasoning blocks around a visible answer still render ready', async () => {
  const s = setup();
  const selected = s.context.selectSessionCandidate(42);
  s.observed.calls[0].resolve(response({
    id: 42, found: true,
    messages: [
      { role: 'user', content: 'Q' },
      { role: 'assistant', content: 'visible <think>draft</think>answer' }
    ],
    turnTraces: [], settings: {}
  }));
  assert.equal(await selected, true);
  const assistant = s.chatMessages.children.at(-1);
  assert.equal(assistant.dataset.state, 'ready');
  assert.equal(assistant.textContent, 'visible answer');
});
test('live-streamed empty assistant bubble keeps its pending wait indicator', () => {
  const s = setup();
  const node = s.context.appendMessage('assistant', '');
  assert.equal(node.dataset.state, 'pending');
  assert.ok(node.querySelector('[data-wait-progress]'), 'a live empty bubble is genuinely waiting for tokens');
});
