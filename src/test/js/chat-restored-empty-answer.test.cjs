'use strict';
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
    setSessionSelectionNotice: (message = '') => observed.notices.push(message),
    clearActiveRunIdentity() {}, rememberCurrentSessionId: id => { observed.remembered.push(id); context.state.currentSessionId = id; },
    clearSessionModeDiagnostics() {}, clearSelectionEntropyTrace() {},
    currentTurnHealthOverlay: {}, currentTurnRecoveryState: '', lastServerHealth: {},
    setStatusRailHealth() {}, setCoreStatus() {},
    presentObservedDecision: decision => decision, renderDecisionRibbon() {},
    selectPrimaryDiagnostic: diagnostic => diagnostic, renderPrimaryDiagnostic() {},
    chatScrollRafId: 0, chatScrollRestoringHistory: false, restoreChatScrollAnchor: () => false,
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
  vm.runInContext(slice('const executionModeReceipts =', ';') + ';', context);
  vm.runInContext(slice('function defaultSelectOption(', 'function resetControlSettingsToDefaults('), context);
  vm.runInContext(slice('function resetCurrentTurnHealthOverlay(', 'function syncCurrentTurnHealthOverlay('), context);
  vm.runInContext(slice('function enhanceAnswerPresentation(', 'function markAssistantAnswerReady('), context);
  vm.runInContext(slice('function projectExecutionTraceForEvidence(', 'function evidenceTraceFacts('), context);
  vm.runInContext(slice('function flushScheduledChatScroll(', 'function scrollChatToBottom('), context);
  vm.runInContext(slice('function appendRestoredTranscriptMessage(', 'async function restorePersistedRunAnswer('), context);
  vm.runInContext(slice('function appendRestoredTranscriptMessages(', 'function chatMessagesDistanceToBottom('), context);
  return { context, observed, chatMessages };
}
test('restored session with empty last assistant answer must not show an eternal pending spinner', async () => {
  const s = setup();
  const selected = s.context.selectSessionCandidate(42);
  s.observed.calls[0].resolve(response({
    id: 42, found: true,
    messages: [
      { role: 'user', content: 'SYNTHETIC_QUESTION' },
      { role: 'assistant', content: '' }
    ],
    turnTraces: [], settings: {}
  }));
  assert.equal(await selected, true);
  const assistant = s.chatMessages.children.at(-1);
  assert.equal(assistant.dataset.speaker, 'assistant');
  assert.notEqual(assistant.dataset.state, 'pending', 'a restored empty answer is terminal, never pending');
  assert.equal(assistant.querySelector('[data-wait-progress]'), null, 'restored history must not mount a wait-progress spinner');
});
test('restored non-empty assistant answer still renders ready', async () => {
  const s = setup();
  const selected = s.context.selectSessionCandidate(42);
  s.observed.calls[0].resolve(response({
    id: 42, found: true,
    messages: [{ role: 'user', content: 'Q' }, { role: 'assistant', content: 'SYNTHETIC_ANSWER' }],
    turnTraces: [], settings: {}
  }));
  assert.equal(await selected, true);
  const assistant = s.chatMessages.children.at(-1);
  assert.equal(assistant.dataset.state, 'ready');
  assert.equal(assistant.textContent, 'SYNTHETIC_ANSWER');
});
test('live-streamed empty assistant bubble keeps its pending wait indicator', () => {
  const s = setup();
  const node = s.context.appendMessage('assistant', '');
  assert.equal(node.dataset.state, 'pending');
  assert.ok(node.querySelector('[data-wait-progress]'), 'a live empty bubble is genuinely waiting for tokens');
});
