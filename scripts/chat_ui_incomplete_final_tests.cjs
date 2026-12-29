'use strict';

// Execute the active final renderer and failure view with synthetic DOM/events.
// No provider, network, credential, or model calls are made.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../main/resources/static/js/chat.js'), 'utf8');
function activeFunction(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, 'm').exec(source);
  assert.ok(match, `missing active function: ${name}`);
  const end = source.indexOf('\n}', match.index);
  assert.ok(end > match.index, `missing function boundary: ${name}`);
  return source.slice(match.index, end + 2);
}
function node() {
  let text = '';
  return {
    dataset: {}, children: [], attributes: {},
    get textContent() { return text + this.children.map(child => child.textContent).join(''); },
    set textContent(value) { text = String(value); this.children = []; },
    appendChild(child) { this.children.push(child); return child; },
    replaceChildren() { text = ''; this.children = []; },
    setAttribute(key, value) { this.attributes[key] = String(value); },
    querySelector() { return null; }, addEventListener() {},
  };
}
function harness() {
  const assistant = node(), signals = [], statuses = [];
  assistant.dataset.state = 'pending';
  const context = vm.createContext({
    window: {}, document: { createElement: node, createTextNode: text => ({ textContent: text }) },
    assistantStreamTextBuffers: new WeakMap(), pendingStreamRenderFrames: new WeakMap(),
    assistantStreamRenderState: new WeakMap(), nowMs: () => 0,
    state: {}, dom: { streamStatus: node() }, assistantReasoningStates: new WeakMap(),
    visibleFinalRuns: new WeakMap(), renderedAnswerBodies: new WeakMap(), finalizedAnswerUnderstanding: new WeakSet(),
    answerUnderstanding: new WeakMap(), requestedAnswerUnderstanding: new WeakSet(),
    isAssistantStreamStopped: bubble => bubble?.dataset?.streamCancelState === 'stopped',
    clearAssistantPendingPlaceholder(bubble) { delete bubble.dataset.pendingPlaceholder; },
    recordChatTransitionDebug() {}, scrollChatToBottom() {}, reflectAssistantModelFallback() {},
    refreshEvidenceRailFromAnswerText() {}, answerModeRailText: value => value,
    appendMessageAriaSource(bubble, text) { return bubble.dataset.ariaText = (bubble.dataset.ariaText || '') + text; },
    messageAriaLabel: (_role, text) => text, looksLikeMojibake: () => false,
    renderAnswerIntegrityWarning() {}, modelStatusRailValue: value => value,
    sessionIdFromPayload: () => null, sessionTraceLabel: () => null,
    finalAnswerMode: payload => payload.answerMode || 'streamed', normalizedAnswerMode: value => value,
    setStatusRailValue(target, value) { if (target) target.textContent = value || ''; },
    setCurrentModelBadge() {}, renderExecutionModeReceipt() {},
    suppressDirectLiteralDiagnostics: () => true, suppressCompactExternalProofDiagnostics: () => true,
    suppressLocalUiModeDiagnostics: () => true, shouldSuppressMessageDiagnostics: () => true,
    updateOrchestrationSignalBar(value) { statuses.push(value); },
    resetCurrentTurnHealthOverlay() {}, renderPrimaryDiagnostic() {}, selectPrimaryDiagnostic: value => value,
    currentTurnHealthOverlay: null, persistAnswerModeBadge() {}, upsertSessionModeBadgeInList() {},
    renderGoogleSearchRescue() {}, dispatchBrainStateSignal(type, value) { signals.push({ type, value }); },
    strictBackendSessionId: () => null, sameActiveRunIdentity: expected => Boolean(expected),
    clearActiveRunIdentity() {}, clearSelectionEntropyTrace() {}, renderMessageFailedDiagnostic() {},
    setMessageContent(bubble, _role, text, state) {
      bubble.textContent = text; bubble.dataset.ariaText = text; bubble.dataset.state = state;
    },
    chatFailureError: meta => Object.assign(new Error('chat_failure'), { chatFailure: meta }),
    classifyChatFailure: ({ protocolCode }) => ({ failureKind: 'stream_failed', retryable: false,
      serverCode: protocolCode, nextAction: 'check_run' }),
  });
  const functions = ['filterAssistantReasoningChunk', 'stripAssistantReasoningBlocks',
    'appendTextWithBreaks', 'renderAssistantAnswer', 'markAssistantAnswerReady',
    'rememberAssistantStreamText', 'cancelScheduledStreamRender', 'recordClientStreamMetric',
    'flushScheduledStreamRender', 'scheduleStreamRender', 'clearAssistantStreamTextBuffer',
    'authoritativeFinalAnswerText', 'enhanceAnswerPresentation',
    'renderAssistantFinalAnswer', 'rememberAnswerBody', 'chatFailureMessage', 'renderChatFailureNotice',
    'applyChatFailureState', 'setCoreStatus', 'normalizeMessageTurnId', 'renderAnswerUnderstanding', 'renderChatEvent'];
  vm.runInContext(functions.map(activeFunction).join('\n'), context);
  context.dom.coreStatusRail = node();
  return { assistant, signals, statuses, context,
    render(payload) { return context.renderChatEvent({ type: 'final', data: 'synthetic answer', ...payload }, assistant); },
    core() { return context.dom.coreStatusRail.dataset.coreStatus; },
  };
}
const incomplete = { status: 'incomplete', partial: true, hasText: true, reason: 'responses_incomplete',
  incompleteReason: 'max_output_tokens', responseId: 'synthetic-private-id', providerCode: 'synthetic-private-code' };

for (const receipt of [undefined, { status: 'completed', partial: false }]) {
  test(`completed final remains ready/done (${receipt?.status || 'legacy'})`, () => {
    const h = harness(); h.render({ generationTermination: receipt });
    assert.equal(h.assistant.dataset.state, 'ready');
    assert.equal(h.core(), 'done');
    assert.equal(h.assistant.textContent, 'synthetic answer');
    assert.equal(h.signals.filter(s => s.type === 'answer').length, 1);
    assert.equal(h.assistant.dataset.failureCode, undefined);
  });
}
for (const prior of ['', 'earlier streamed fragment']) {
  test(`incomplete final preserves final partial text and marks failure (prior=${!!prior})`, () => {
    const h = harness();
    if (prior) h.render({ type: 'token', data: prior });
    h.render({ data: 'received partial answer', generationTermination: incomplete });
    assert.equal(h.assistant.dataset.ariaText, 'received partial answer');
    assert.equal(h.assistant.dataset.state, 'error');
    assert.equal(h.core(), 'error');
    assert.equal(h.assistant.dataset.failureCode, 'stream_incomplete');
    assert.equal(h.assistant.dataset.failureRetryable, 'false');
    assert.equal(h.assistant.dataset.failureNextAction, 'check_run');
    assert.match(h.assistant.textContent, /received partial answer/);
    assert.match(h.assistant.textContent, /\uC751\uB2F5\uC774 \uC644\uB8CC\uB418\uC9C0 \uC54A\uC558\uC2B5\uB2C8\uB2E4/);
    assert.doesNotMatch(h.assistant.textContent, /synthetic-private|responses_incomplete|max_output_tokens/);
    assert.equal(h.signals.filter(s => s.type === 'answer').length, 0);
  });
}
test('empty incomplete final preserves previously received text', () => {
  const h = harness(); h.render({ type: 'token', data: 'already received partial' });
  h.render({ data: '', generationTermination: incomplete });
  assert.equal(h.assistant.dataset.ariaText, 'already received partial');
  assert.match(h.assistant.textContent, /already received partial/);
  assert.equal(h.assistant.dataset.state, 'error'); assert.equal(h.core(), 'error');
});
test('incomplete final without visible text shows the failure notice', () => {
  const h = harness();
  h.render({ data: '', generationTermination: { status: 'incomplete', partial: false, hasText: false } });
  assert.equal(h.assistant.dataset.state, 'error'); assert.equal(h.core(), 'error');
  assert.match(h.assistant.textContent, /\uC751\uB2F5\uC774 \uC644\uB8CC\uB418\uC9C0/);
});
test('legacy empty final is still a malformed terminal event', () => {
  const h = harness();
  assert.throws(() => h.render({ data: '' }), error => error.chatFailure.serverCode === 'malformed_terminal_event');
});
test('ordinary error final remains an error', () => {
  const h = harness(); h.render({ type: 'error' });
  assert.equal(h.assistant.dataset.state, 'error'); assert.equal(h.core(), 'error');
});
test('late incomplete final cannot overwrite a stopped assistant', () => {
  const h = harness(); h.assistant.dataset.state = 'stopped'; h.assistant.dataset.streamCancelState = 'stopped';
  h.assistant.textContent = 'stopped partial'; h.render({ generationTermination: incomplete });
  assert.equal(h.assistant.dataset.state, 'stopped');
  assert.equal(h.assistant.textContent, 'stopped partial');
});
