// Execute the active UI functions with synthetic events; no network or provider calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const source = fs.readFileSync(path.join(__dirname, '../main/resources/static/js/chat.js'), 'utf8');
function activeFunction(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, 'm').exec(source);
  assert.ok(match, `active function missing: ${name}`);
  const end = source.indexOf('\n}', match.index);
  assert.ok(end > match.index, `function boundary missing: ${name}`);
  return source.slice(match.index, end + 2);
}

function reasoningHarness() {
  const context = vm.createContext({
    window: {},
    isAssistantStreamStopped: bubble => bubble?.stopped === true,
    recordChatTransitionDebug() {}, recordClientStreamMetric() {}, clearAssistantPendingPlaceholder() {},
    appendTextWithBreaks(bubble, text) {
      bubble.textContent += text;
      if (text.trim()) bubble.dataset.state = 'ready';
    },
    refreshEvidenceRailFromAnswerText() {}, scrollChatToBottom() {}, state: {}, dom: {},
  });
  const declarations = source.split('\n').filter(line =>
    /^(?:const|let) (?:assistantReasoningPattern|suppressAssistantReasoning|assistantReasoningStates|assistantStreamTextBuffers|pendingStreamRenderFrames|assistantStreamRenderState)\b/.test(line));
  vm.runInContext([
    ...declarations, activeFunction('stripAssistantReasoningBlocks'),
    activeFunction('filterAssistantReasoningChunk'), activeFunction('rememberAssistantStreamText'),
    activeFunction('flushScheduledStreamRender'), activeFunction('scheduleStreamRender'), activeFunction('renderChatEvent'),
  ].join('\n'), context);
  const bubble = () => ({ textContent: '', dataset: {}, stopped: false });
  const token = (target, data) => context.renderChatEvent({ type: 'token', data }, target);
  return { context, bubble, token };
}

test('visible prefix survives an unfinished reasoning opening; hidden suffix never renders', () => {
  const h = reasoningHarness(), a = h.bubble();
  h.token(a, 'Visible <think>synthetic-hidden');
  assert.equal(a.textContent, 'Visible ');
  h.token(a, ' still-hidden</think> answer');
  assert.equal(a.textContent, 'Visible  answer');
});

for (const tag of ['think', 'reasoning']) {
  test(`every split of the ${tag} opening and closing tags stays hidden`, () => {
    const open = `<${tag}>`, close = `</${tag}>`;
    for (let left = 1; left < open.length; left++) {
      for (let right = 1; right < close.length; right++) {
        const h = reasoningHarness(), a = h.bubble();
        for (const chunk of ['prefix ', open.slice(0, left), open.slice(left), 'synthetic-hidden',
          close.slice(0, right), close.slice(right), ' suffix']) h.token(a, chunk);
        assert.equal(a.textContent, 'prefix  suffix', `opening split ${left}, closing split ${right}`);
      }
    }
  });
}

test('complete blocks preserve surrounding streamed whitespace', () => {
  const h = reasoningHarness(), a = h.bubble();
  for (const chunk of ['a ', '<think>hidden</think>', ' b ', '<reasoning>hidden</reasoning> c']) h.token(a, chunk);
  assert.equal(a.textContent, 'a  b  c');
});

test('mixed-case and nested reasoning stay hidden through the outer closing tag', () => {
  const h = reasoningHarness(), a = h.bubble();
  for (const chunk of ['a<THINK>one<reasoning>two</reasoning>', 'three</THINK>b']) h.token(a, chunk);
  assert.equal(a.textContent, 'ab');
});

test('unclosed reasoning in a stopped assistant cannot suppress a fresh assistant', () => {
  const h = reasoningHarness(), a = h.bubble();
  h.token(a, '<think>');
  a.stopped = true; // The real rendering boundary rejects late events for this assistant.
  h.token(a, '</think>late');
  const b = h.bubble();
  h.token(b, 'Next visible answer');
  assert.equal(a.textContent, '');
  assert.equal(b.textContent, 'Next visible answer');
});

test('interleaved assistant identities keep independent suppression and pending suffixes', () => {
  const h = reasoningHarness(), a = h.bubble(), b = h.bubble();
  h.token(a, '<thi');
  h.token(b, 'other answer');
  h.token(a, 'nk>hidden</think>first answer');
  assert.equal(a.textContent, 'first answer');
  assert.equal(b.textContent, 'other answer');
});

test('ordinary angle text and nonmatching tag prefixes pass unchanged', () => {
  const h = reasoningHarness(), a = h.bubble();
  for (const chunk of ['2 < 3; <th', 'imble> text <b>bold</b>']) h.token(a, chunk);
  assert.equal(a.textContent, '2 < 3; <thimble> text <b>bold</b>');
});

test('Unicode text before a reasoning tag does not shift tag boundaries', () => {
  const h = reasoningHarness(), a = h.bubble();
  h.token(a, '\u0130 한글 <think>hidden</think> visible');
  assert.equal(a.textContent, '\u0130 한글  visible');
});

test('a clean EOF flushes an ordinary incomplete marker suffix', () => {
  const h = reasoningHarness(), a = h.bubble();
  h.token(a, 'literal <thi');
  a.textContent += h.context.filterAssistantReasoningChunk('', a, true);
  assert.equal(a.textContent, 'literal <thi');
});

test('same-assistant reconnect retains the hidden block until its close', () => {
  const h = reasoningHarness(), a = h.bubble();
  h.token(a, 'prefix<think>');
  // A reconnect supplies the same bubble to the active renderer.
  h.token(a, 'hidden-after-reconnect</think>suffix');
  assert.equal(a.textContent, 'prefixsuffix');
});

test('complete-answer sanitizer is independent of an unfinished streamed block', () => {
  const h = reasoningHarness(), a = h.bubble();
  h.token(a, '<think>');
  assert.equal(h.context.stripAssistantReasoningBlocks('<think>hidden</think> final answer'), 'final answer');
  assert.equal(h.context.stripAssistantReasoningBlocks('visible <reasoning>unfinished-hidden'), 'visible');
  assert.equal(h.context.stripAssistantReasoningBlocks('literal <thi'), 'literal <thi');
});

function transcriptViewport() {
  const messages = [];
  const operations = [];
  const rowHeight = 40;
  const clientHeight = 120;
  let top = 0;
  const viewport = {
    children: messages,
    clientHeight,
    get scrollHeight() { return messages.length * rowHeight; },
    get scrollTop() { return top; },
    set scrollTop(value) {
      top = Math.max(0, Math.min(value, this.scrollHeight - clientHeight));
      operations.push(['write', messages.length, top]);
    },
    appendChild(node) { messages.push(node); },
    replaceChildren() { messages.length = 0; top = 0; },
    getBoundingClientRect() { return { top: 0, bottom: clientHeight, height: clientHeight }; },
    querySelectorAll(selector) {
      if (selector === '.message.assistant') {
        operations.push(['latest', messages.length]);
        return messages.filter(node => node.className === 'message assistant');
      }
      assert.equal(selector, '.message[data-turn-id]');
      return messages.filter(node => node.dataset.turnId != null);
    },
  };
  function createElement() {
    const node = {
      dataset: {},
      children: [],
      setAttribute() {},
      appendChild(child) { this.children.push(child); },
      getBoundingClientRect() {
        const start = messages.indexOf(this) * rowHeight - top;
        return { top: start, bottom: start + rowHeight };
      },
    };
    return node;
  }
  return { viewport, messages, operations, createElement };
}

function hydrationHarness() {
  let calls = 0;
  let focuses = 0;
  const { viewport, messages, operations, createElement } = transcriptViewport();
  const shortcut = {};
  const restoredTraces = [];
  const frames = new Map();
  let frameId = 0;
  let savedScroll = null;
  const context = vm.createContext({
    state: { currentSessionId: 42 }, dom: { chatMessages: viewport }, historyPanel: null,
    requestAnimationFrame(callback) { frames.set(++frameId, callback); return frameId; },
    cancelAnimationFrame(id) { frames.delete(id); },
    document: { createElement, getElementById: id => id === 'chatJumpLatest' ? shortcut : null },
    window: { addEventListener() {}, sessionStorage: { getItem: () => JSON.stringify(savedScroll) } },
    markControlHydrationReady() {}, chatTraceRequestUrl: url => url,
    stripAssistantReasoningBlocks: reasoningHarness().context.stripAssistantReasoningBlocks,

    turnTracesByTurnId: traces => new Map(traces.map(row => [row.turnId, row])),
    renderRestoredTurnTrace(node, trace) { restoredTraces.push([node.dataset.turnId, trace.turnId]); },
    renderExecutionModeReceipt() {},
    renderEvidenceRail(evidence, node) {
      return context.mountEvidenceRail({ dataset: {}, matches: () => true }, node, evidence);
    },
    enhanceAnswerPresentation() {}, projectExecutionTraceForEvidence: value => value,
    executionModeReceipts: new WeakMap(),
    sessionIdFromPayload: p => p.sessionId, restoreCurrentSessionId: () => 42,
    normalizeSessionIdValue: n => n, beginChatTransitionDebugTurn() {},
    apiCall: async url => { calls++; return context.response(url); },
    response: async () => ({ json: async () => ({ found: true, turnTraces: [], messages: [{ role: 'assistant', content: 'restored', turnId: 7 }] }) }),
    validateSessionDetail: (sid, detail) => detail.valid === false ? null : detail,
    resetCurrentTurnPresentation() {}, clearSelectionEntropyTrace() {},
    rememberCurrentSessionId(id) { context.state.currentSessionId = id; },
    setMessageContent(node, role, content, state) { node.content = content; node.dataset.state = state || 'ready'; },
    markAssistantClientWait() {},
    applyRestoredTerminalStoppedState() {}, applyRestoredSessionSettings() {}, restoreSessionModeBadge() {},
    activeRunIdentitySnapshot: () => null,
    resumeStoredRunIfNeeded() {}, focusRestoredComposerIfDocumentOwned() { focuses++; },
    clearSessionModeDiagnostics() {}, clearActiveRunIdentity() {}, setStatusRailValue() {},
    forgetCurrentSessionId() { context.state.currentSessionId = null; },
    clearOrphanedSessionlessTranscript() { viewport.replaceChildren(); },
    isHttp403: error => error?.status === 403,
    sessionSelectionBusy: () => false, sessionListRowMetadata: () => ({}), setSessionSelectionNotice() {},
    withChatCorrelationHeaders: value => value, resetExecutionModeToDefault() {},
    syncSelectedSessionRow() {}, syncSessionSelectionCapability() {}, dispatchBrainStateSignal() {},
    historyMutationPending: false, sendMessageInFlight: false, pendingStopBeforeToken: null,
    sendFailureNotice: "", clearUnconfirmedSubmissionFence() {}, syncControlStatus() {},
    pendingAttachments: [], renderAttachChips() {}, activeStreamAssistant: null,
    syncComposerDraftState() {}, setCoreStatus() {}, setComposerBusy() {},
  });
  vm.runInContext([
    ...source.split('\n').filter(line => /^let restoredSessionHydrat(?:ed|ionGeneration|ionPending|ionBlocked) = /.test(line)),
    'let sessionSelectionGeneration = 0, sessionListRefreshGeneration = 0, localControlOverrideActive = false;',
    source.slice(source.indexOf('const CHAT_SCROLL_BOTTOM_TOLERANCE_PX'), source.indexOf('function messageAriaLabel')),
    source.match(/^const renderedAnswerBodies = .*;$/m)[0],
    ...['rememberAnswerBody', 'restoredMessageRenderState', 'appendRestoredTranscriptMessage', 'hydrateRestoredSessionTranscript', 'isRestoredSessionReplayBlocked',
      'appendMessage', 'normalizeMessageTurnId', 'strictBackendSessionId',
      'selectSessionCandidate', 'startNewChatSession', 'latestEvidenceRail', 'mountEvidenceRail'].map(activeFunction),
  ].join('\n'), context);
  return { context, messages, calls: () => calls, hydrate: () => context.hydrateRestoredSessionTranscript(),
    viewport, operations, shortcut, restoredTraces, focuses: () => focuses,
    saveScroll(value) { savedScroll = value; },
    flushFrames() {
      for (const [id, callback] of frames) {
        frames.delete(id);
        callback();
      }
    },
    run: text => vm.runInContext(text, context) };
}

for (const failure of ['503', 'invalid-json', 'invalid-detail']) {
  test(`restoration retries after ${failure} and hydrates only once`, async () => {
    const h = hydrationHarness(), success = h.context.response;
    h.context.response = async () => {
      if (failure === '503') throw Object.assign(new Error('synthetic transient'), { status: 503 });
      return { json: async () => {
        if (failure === 'invalid-json') throw new SyntaxError('synthetic malformed fixture');
        return { valid: false };
      } };
    };
    assert.equal(await h.hydrate(), false);
    h.context.response = success;
    assert.equal(await h.hydrate(), true);
    assert.equal(await h.hydrate(), false);
    assert.equal(h.calls(), 2);
    assert.equal(h.messages.length, 1);
  });
}

test('concurrent restoration requests share the in-flight exclusion', async () => {
  const h = hydrationHarness(), success = h.context.response;
  let resolve;
  h.context.response = () => new Promise(done => { resolve = done; });
  const first = h.hydrate();
  assert.equal(await h.hydrate(), false);
  assert.equal(h.calls(), 1);
  resolve(await success());
  assert.equal(await first, true);
  assert.equal(h.messages.length, 1);
});

function activeRunRestoreHarness(runState = { attachable: true, runStatus: 'running' }) {
  const h = hydrationHarness();
  const timers = new Map();
  const requests = [];
  h.context.window.setTimeout = (callback, delay) => timers.set(delay, callback);
  h.context.response = async url => {
    requests.push(url);
    if (url === '/api/chat/state?sessionId=42') {
      if (typeof runState === 'function') return runState();
      return { json: async () => runState };
    }
    assert.equal(url, '/api/chat/sessions/42?restoreProbe=true');
    return h.detail();
  };
  Object.assign(h.context, {
    sendMessageInFlight: false, activeSessionId: 42, activeRunToken: 'synthetic-run',
    activeRunGeneration: 1, lastAttachGeneration: -1, activeStreamAssistant: null, restoredRunResumeInFlight: null,
    assistantMessageSequence: 0, activeRunUnderstandingRequested: false, streamCancelRequested: false,
    setComposerBusy() {}, setCoreStatus() {}, syncSendButtonState() {},
    clearOrphanedSessionlessTranscript: () => false,
    restoreCurrentSessionId: () => h.context.state.currentSessionId,
    restoreActiveRunIdentity: () => null,
    clearActiveRunIdentity() {
      h.context.activeSessionId = h.context.activeRunToken = null;
      h.context.activeRunGeneration++;
    },
    invalidatePendingSessionSelectionForTranscriptOwnership() {},
    async streamChat({ attach, sessionId, runToken }) {
      requests.push(attach && sessionId === 42 && runToken === 'synthetic-run' ? 'attach' : 'unexpected stream');
      h.messages.at(-1).content = 'reattached answer';
      h.context.clearActiveRunIdentity(); // The terminal event is acknowledged by the stream owner.
    },
  });
  h.run([
    'resumeStoredRunIfNeeded', 'claimRunAttach', 'activeRunIdentitySnapshot', 'normalizeRunToken', 'sameActiveRunIdentity',
    'clearActiveRunIdentityIfMatch', 'showRestoredUnansweredStatus', 'isChatSendInFlight', 'reconcileRestoredSessionTranscript',
    'scheduleRestoredSessionTranscriptReconcile',
  ].map(activeFunction).join('\n'));
  return Object.assign(h, { timers, requests });
}

const restoredDetailUrl = '/api/chat/sessions/42?restoreProbe=true';
const restoredStateUrl = '/api/chat/state?sessionId=42';
const flushRestoration = () => new Promise(resolve => setImmediate(resolve));
const savedQuestion = () => ({
  id: 42, turnTraces: [], messages: [{ role: 'user', turnId: 7, content: 'saved question' }],
  latestRunState: { runStatus: 'running' },
});
const rejectRestore = status => Object.assign(new Error('synthetic HTTP failure'), { status });
const transientDetailFailures = [
  ['HTTP 503', () => rejectRestore(503)],
  ['fetch transport', h => h.run('new TypeError("Failed to fetch")')],
  ['XHR transport', h => h.run('new Error("xhr_network_error")')],
];

test('scheduler and pageshow leave the saved question in place before reattaching an active run', async () => {
  const h = activeRunRestoreHarness();
  let releaseDetail;
  h.detail = () => ({ json: () => new Promise(resolve => { releaseDetail = resolve; }) });
  h.context.scheduleRestoredSessionTranscriptReconcile();
  h.timers.get(0)();
  await flushRestoration();
  h.timers.get(100)();
  h.context.reconcileRestoredSessionTranscript();
  await flushRestoration();
  const pendingRequests = [...h.requests];
  releaseDetail(savedQuestion());
  await flushRestoration();

  assert.deepEqual({
    pendingRequests,
    requests: h.requests,
    transcript: h.messages.map(node => [node.className, node.content]),
  }, {
    pendingRequests: [restoredDetailUrl],
    requests: [restoredDetailUrl, restoredStateUrl, 'attach'],
    transcript: [['message user', 'saved question'], ['message assistant', 'reattached answer']],
  });
});

for (const [failure, createError] of transientDetailFailures) {
  test(`one late ${failure} failure recovers after the last scheduler tick with no fresh visibility event`, async () => {
    const h = activeRunRestoreHarness();
    let rejectFirst;
    h.detail = () => h.requests.length === 1
      ? new Promise((_, reject) => { rejectFirst = reject; })
      : { json: async () => savedQuestion() };
    h.context.scheduleRestoredSessionTranscriptReconcile();
    for (const delay of [0, 100, 500, 1500]) {
      h.timers.get(delay)();
      h.context.reconcileRestoredSessionTranscript();
    }
    assert.deepEqual(h.requests, [restoredDetailUrl]);
    rejectFirst(createError(h)); // The delayed HTTP fixture responds at 1900 ms.
    await flushRestoration();
    assert.deepEqual(h.requests, [restoredDetailUrl, restoredDetailUrl, restoredStateUrl, 'attach']);
    h.context.reconcileRestoredSessionTranscript();
    h.context.reconcileRestoredSessionTranscript();
    await flushRestoration();
    assert.deepEqual(h.requests, [restoredDetailUrl, restoredDetailUrl, restoredStateUrl, 'attach']);
    assert.deepEqual(h.messages.map(node => [node.className, node.content]),
      [['message user', 'saved question'], ['message assistant', 'reattached answer']]);
  });
}

for (const status of [401, 403, 404, 429, 503]) {
  test(`repeated reconciliation does not replay a blocked restore or a failed retry after HTTP ${status}`, async () => {
    const h = activeRunRestoreHarness();
    h.detail = () => { throw rejectRestore(status); };
    assert.equal(await h.hydrate(), false);
    h.context.scheduleRestoredSessionTranscriptReconcile();
    for (const timer of h.timers.values()) {
      timer();
      await flushRestoration();
    }
    const attempts = status === 503 ? 2 : 1;
    assert.deepEqual(h.requests, Array(attempts).fill(restoredDetailUrl));
    assert.equal(h.messages.length, 0);
  });
}

for (const [failure, createError] of transientDetailFailures.slice(1)) {
  test(`a second ${failure} failure consumes the only immediate recovery attempt`, async () => {
    const h = activeRunRestoreHarness();
    h.detail = () => { throw createError(h); };
    assert.equal(await h.hydrate(), false);
    assert.deepEqual(h.requests, [restoredDetailUrl, restoredDetailUrl]);
    h.context.reconcileRestoredSessionTranscript();
    h.context.reconcileRestoredSessionTranscript();
    await flushRestoration();
    assert.deepEqual(h.requests, [restoredDetailUrl, restoredDetailUrl]);
    assert.equal(h.messages.length, 0);
  });
}

for (const [failure, createError] of [
  ['AbortError', h => h.run('Object.assign(new Error("aborted"), { name: "AbortError" })')],
  ['generic error', h => h.run('new Error("unexpected response error")')],
]) {
  test(`a late ${failure} cannot trigger automatic detail recovery`, async () => {
    const h = activeRunRestoreHarness();
    let rejectDetail;
    h.detail = () => new Promise((_, reject) => { rejectDetail = reject; });
    h.context.scheduleRestoredSessionTranscriptReconcile();
    for (const timer of h.timers.values()) timer();
    rejectDetail(createError(h));
    await flushRestoration();
    assert.deepEqual(h.requests, [restoredDetailUrl]);
    assert.equal(h.messages.length, 0);
  });
}

test('a missing history response clears the job without retrying or attaching', async () => {
  const h = activeRunRestoreHarness();
  h.detail = () => ({ json: async () => ({ found: false }) });
  assert.equal(await h.hydrate(), false);
  h.context.reconcileRestoredSessionTranscript();
  await flushRestoration();
  assert.deepEqual(h.requests, [restoredDetailUrl]);
  assert.equal(h.context.activeSessionId, null);
});

for (const reason of ['no exact run', 'stopped locally', 'stale session']) {
  test(`late failure avoids recovery for ${reason}`, async () => {
    const h = activeRunRestoreHarness();
    let rejectDetail;
    h.detail = () => new Promise((_, reject) => { rejectDetail = reject; });
    if (reason === 'no exact run') h.context.clearActiveRunIdentity();
    const first = h.hydrate();
    if (reason === 'stopped locally') h.context.streamCancelRequested = true;
    if (reason === 'stale session') h.run('restoredSessionHydrationGeneration++; state.currentSessionId = 43;');
    rejectDetail(rejectRestore(503));
    assert.equal(await first, false);
    assert.deepEqual(h.requests, [restoredDetailUrl]);
    assert.equal(h.messages.length, 0);
  });
}

test('a stopped run never attaches after the recovered history request', async () => {
  const h = activeRunRestoreHarness({ attachable: false, runStatus: 'stopped' });
  h.detail = () => {
    if (h.requests.length === 1) throw rejectRestore(503);
    return { json: async () => savedQuestion() };
  };
  assert.equal(await h.hydrate(), true);
  await flushRestoration();
  assert.deepEqual(h.requests, [restoredDetailUrl, restoredDetailUrl, restoredStateUrl]);
  assert.deepEqual(h.messages.map(node => node.content), ['saved question']);
});

for (const status of [401, 403, 429]) {
  test(`run state HTTP ${status} stops duplicate resume attempts after detail recovery`, async () => {
    const h = activeRunRestoreHarness(() => { throw rejectRestore(status); });
    h.detail = () => {
      if (h.requests.length === 1) throw rejectRestore(503);
      return { json: async () => savedQuestion() };
    };
    assert.equal(await h.hydrate(), true);
    await flushRestoration();
    h.context.reconcileRestoredSessionTranscript();
    h.context.reconcileRestoredSessionTranscript();
    await flushRestoration();
    assert.deepEqual(h.requests, [restoredDetailUrl, restoredDetailUrl, restoredStateUrl]);
    assert.deepEqual(h.messages.map(node => node.content), ['saved question']);
  });
}

test('a failed old generation cannot unlock a newer successful session', async () => {
  const h = hydrationHarness();
  let reject;
  h.context.response = () => new Promise((_, fail) => { reject = fail; });
  const old = h.hydrate();
  h.run('restoredSessionHydrationGeneration++; restoredSessionHydrated = true; state.currentSessionId = 43;');
  reject(Object.assign(new Error('synthetic stale failure'), { status: 503 }));
  assert.equal(await old, false);
  assert.equal(h.run('restoredSessionHydrated'), true);
  assert.equal(h.context.state.currentSessionId, 43);
});

test('stale transcript responses do not append and may revalidate the same session', async () => {
  const h = hydrationHarness(), success = h.context.response;
  let resolve;
  h.context.response = () => new Promise(done => { resolve = done; });
  const old = h.hydrate();
  h.messages.push({ role: 'user', content: 'new live message' });
  resolve(await success());
  assert.equal(await old, false);
  h.context.response = success;
  assert.equal(await h.hydrate(), false); // Revalidate without duplicating the visible transcript.
  assert.equal(h.calls(), 2);
  assert.equal(h.messages.length, 1);
  assert.equal(h.run('restoredSessionHydrated'), true);
});

for (const status of [403, 404]) {
  test(`restoration ${status} still forgets the inaccessible session`, async () => {
    const h = hydrationHarness();
    h.context.response = async () => { throw Object.assign(new Error('synthetic inaccessible'), { status }); };
    assert.equal(await h.hydrate(), false);
    assert.equal(h.context.state.currentSessionId, null);
    assert.equal(h.messages.length, 0);
  });
}

function longHistory(id) {
  const messages = Array.from({ length: 200 }, (_, i) => ({
    turnId: i + 1, role: i % 2 ? 'assistant' : 'user',
    content: `session ${id} message ${i + 1}`,
    ...(i % 2 ? { evidence: [{ title: 'Synthetic source' }] } : {}),
  }));
  const turnTraces = messages.filter(message => message.role === 'assistant');
  return { json: async () => ({ id, messages, turnTraces }) };
}

for (const mode of ['selection', 'reload']) {
  for (const [position, saved, expected] of [
    ['bottom', null, 7880],
    ['saved turn offset', { sessionId: 42, scrollTop: 625, turnId: 41, offset: 17 }, 1583],
    ['saved pixel offset', { sessionId: 42, scrollTop: 625 }, 625],
    ['wrong session', { sessionId: 99, scrollTop: 625 }, 7880],
    ['invalid pixel offset', { sessionId: 42, scrollTop: -10 }, 7880],
  ]) {
    test(`${mode} restores 200 alternating messages with one scroll decision at ${position}`, async () => {
      const h = hydrationHarness();
      h.context.response = async () => longHistory(42);
      h.saveScroll(saved);
      h.run('scrollChatToBottom(false, { stream: true })');
      const restored = mode === 'selection' ? await h.context.selectSessionCandidate(42) : await h.hydrate();
      h.flushFrames();
      assert.equal(restored, true);
      assert.equal(h.messages.length, 200);
      assert.equal(h.messages[0].content, 'session 42 message 1');
      assert.equal(h.messages.at(-1).content, 'session 42 message 200');
      assert.equal(h.messages.at(-1).children.length, 1, 'the restored evidence rail is mounted');
      assert.equal(h.restoredTraces.length, 100);
      assert.deepEqual(h.restoredTraces.at(-1), ['200', 200]);
      const summary = h.operations.map(([type, count]) => `${type}@${count}`).reduce((counts, key) => {
        counts[key] = (counts[key] || 0) + 1;
        return counts;
      }, {});
      assert.equal(h.operations.length, 2,
        `scroll writes=${h.operations.filter(([type]) => type === 'write').length}, latest lookups=${h.operations.filter(([type]) => type === 'latest').length}, final operations=${(summary['write@200'] || 0) + (summary['latest@200'] || 0)}`);
      assert.deepEqual(h.operations, [['write', 200, expected], ['latest', 200]]);
      assert.equal(h.shortcut.hidden, expected === 7880);
      assert.equal(h.focuses(), mode === 'reload' && expected === 7880 ? 1 : 0);
    });
  }
}

test('history keeps manual scrolling and ordinary user sends still pin and follow', async () => {
  const h = hydrationHarness();
  h.context.response = async () => longHistory(42);
  h.run('chatScrollFollowPinned = false');
  assert.equal(await h.hydrate(), true);
  assert.deepEqual(h.operations, [['latest', 200]]);
  assert.equal(h.run('chatScrollFollowPinned'), false);
  h.run('appendMessage("user", "next")');
  assert.deepEqual(h.operations.slice(1), [['write', 201, 7920], ['latest', 201]]);
  assert.equal(h.run('chatScrollFollowPinned'), true);
});

for (const [name, target, saved, expectedScroll, pinned] of [
  ['a different session follows the new history', 43, null, 7880, true],
  ['a different session honors its saved offset', 43, { sessionId: 43, scrollTop: 240 }, 240, false],
  ['reselecting the same session keeps the manual intent', 42, null, null, false],
]) {
  test(name, async () => {
    const h = hydrationHarness();
    h.context.response = async url => longHistory(Number(url.split('/').at(-1)));
    assert.equal(await h.context.selectSessionCandidate(42), true);
    h.viewport.scrollTop = 400;
    h.run('noteChatUserScrollIntent()');
    assert.equal(h.run('chatScrollFollowPinned'), false);
    h.saveScroll(saved);
    h.operations.length = 0;
    assert.equal(await h.context.selectSessionCandidate(target), true);
    assert.equal(h.messages.at(-1).content, `session ${target} message 200`);
    if (expectedScroll !== null) assert.equal(h.viewport.scrollTop, expectedScroll);
    assert.equal(h.run('chatScrollFollowPinned'), pinned);
    const writes = expectedScroll === null ? [] : [['write', 200, expectedScroll]];
    assert.deepEqual(h.operations, [...writes, ['latest', 200]]);
  });
}

test('two rapid selections and a pending reload leave only the newest history scroll', async () => {
  const h = hydrationHarness();
  const pending = new Map();
  h.context.response = url => new Promise(resolve => pending.set(url, resolve));
  const reload = h.hydrate();
  const selectionA = h.context.selectSessionCandidate(43);
  const selectionB = h.context.selectSessionCandidate(44);
  h.saveScroll({ sessionId: 44, scrollTop: 240 });
  pending.get('/api/chat/sessions/44')(longHistory(44));
  assert.equal(await selectionB, true);
  pending.get('/api/chat/sessions/43')(longHistory(43));
  pending.get('/api/chat/sessions/42?restoreProbe=true')(longHistory(42));
  assert.equal(await selectionA, false);
  assert.equal(await reload, false);
  assert.equal(h.messages.at(-1).content, 'session 44 message 200');
  assert.deepEqual(h.operations.slice(-2), [['write', 200, 240], ['latest', 200]]);
  assert.equal(h.operations.length, 2);
});

for (const saved of [null, { sessionId: 43, scrollTop: 240 }]) {
  test(`after new chat, history makes its own scroll decision, saved=${Boolean(saved)}`, async () => {
    const h = hydrationHarness();
    h.context.response = async url => longHistory(Number(url.split('/').at(-1)));
    assert.equal(await h.context.selectSessionCandidate(42), true);
    h.viewport.scrollTop = 400;
    h.run('noteChatUserScrollIntent()');
    assert.equal(h.run('chatScrollFollowPinned'), false);
    assert.equal(h.context.startNewChatSession(), true);
    h.saveScroll(saved);
    h.operations.length = 0;
    assert.equal(await h.context.selectSessionCandidate(43), true);
    const expectedScroll = saved?.scrollTop ?? 7880;
    assert.equal(h.viewport.scrollTop, expectedScroll);
    assert.deepEqual(h.operations, [['write', 200, expectedScroll], ['latest', 200]]);
  });
}

test('individual recovered assistant and stream frames retain ordinary scrolling', () => {
  const h = hydrationHarness();
  h.context.appendRestoredTranscriptMessage({ role: 'assistant', content: 'recovered', turnId: 7 }, 42, new Map());
  assert.deepEqual(h.operations, [['write', 1, 0], ['latest', 1]]);
  h.run('scrollChatToBottom(false, { stream: true })');
  assert.equal(h.operations.length, 2);
  h.flushFrames();
  assert.deepEqual(h.operations.slice(2), [['write', 1, 0], ['latest', 1]]);
});
