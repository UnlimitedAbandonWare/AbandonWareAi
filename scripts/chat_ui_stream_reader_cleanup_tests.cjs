'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const source = fs.readFileSync(path.join(__dirname, '../main/resources/static/js/chat.js'), 'utf8');
function section(start, end) {
  const first = source.indexOf(start);
  const last = source.indexOf(end, first);
  assert(first >= 0 && last > first, `missing production section: ${start}`);
  return source.slice(first, last);
}

async function probe({ type = 'final', close = false, readError = false,
  cancelOutcome = 'resolve', renderError = false, stale = false,
  frames = null, coalesce = false, delayMs = 0, productionRenderer = false,
  readErrorAfterFrames = false, trackRun = false } = {}) {
  let cancelCount = 0;
  let renderCount = 0;
  let ackCount = 0;
  let activeRun = trackRun ? { sessionId: 1, runToken: 'fixture-run' } : null;
  let heartbeatStops = 0;
  const rendered = [];
  const timers = [];
  const coreStatuses = [];
  let fixtureController;
  const body = new ReadableStream({
    start(controller) {
      fixtureController = controller;
      if (readError) return controller.error(new TypeError('fixture transport read failed'));
      let chunks = (frames || (type ? [{ event: type,
        payload: { type, data: 'answer', code: 'cancelled' } }] : []))
        .map(frame => `event: ${frame.event}\ndata: ${JSON.stringify(frame.payload)}\n\n`);
      if (coalesce && chunks.length) chunks = [chunks.join('')];
      chunks.forEach((chunk, index) => {
        const emit = () => {
          controller.enqueue(new TextEncoder().encode(chunk));
          if (close && index === chunks.length - 1) controller.close();
        };
        if (index && delayMs) timers.push(setTimeout(emit, index * delayMs));
        else emit();
      });
      if (close && !chunks.length) controller.close();
    },
    pull(controller) {
      if (readErrorAfterFrames) controller.error(new TypeError('fixture transport read failed'));
    },
    cancel() {
      cancelCount++;
      timers.forEach(clearTimeout);
      if (cancelOutcome === 'reject') return Promise.reject(new Error('fixture cancel failed'));
      if (cancelOutcome === 'pending') return new Promise(() => {});
    }
  }, { highWaterMark: readErrorAfterFrames ? 0 : 1 });
  const assistant = { dataset: {} };
  const progressWrites = [];
  const progress = {
    get textContent() { return progressWrites.at(-1) || ''; },
    set textContent(value) { progressWrites.push(value); }
  };
  const noop = () => {};
  const context = vm.createContext({
    ReadableStream, AbortController, TextEncoder, TextDecoder, Uint8Array,
    Promise, Date, console, setTimeout, clearTimeout,
    MAX_SSE_EVENT_UTF8_BYTES: 131072, STREAM_STALE_WAIT_MS: 15000,
    document: { getElementById: id => id === 'chatRagProgress' ? progress : assistant },
    window: { setInterval: () => 1, setTimeout, clearTimeout },
    activeStreamAssistant: null, streamController: null, activeStreamHeartbeatTimer: null,
    streamCancelRequested: false, streamRenderSuppressed: false,
    nowMs: () => Date.now(),
    generationIdempotencyHeaders: () => ({}), normalizeSessionIdValue: value => value,
    invalidatePendingSessionSelectionForTranscriptOwnership: noop,
    syncSessionSelectionCapability: noop, markAssistantClientWait: noop,
    streamClientDeadlineMs: () => null, streamServerBudgetMs: () => 600000,
    streamServerBudgetHeaders: () => ({}), withChatCorrelationHeaders: headers => headers,
    chatTraceRequestUrl: url => url, updateOrchestrationSignalBar: noop, setCoreStatus: noop,
    clearActiveStreamHeartbeat: () => { heartbeatStops++; },
    isAssistantStreamStopped: () => false,
    isActiveStreamRenderTarget: () => !stale,
    recordChatTransitionDebug: noop,
    cancelScheduledStreamRender: noop, recordClientStreamMetric: noop,
    state: { currentSessionId: activeRun?.sessionId }, sessionIdFromPayload: data => data?.sessionId ?? null,
    activeRunIdentitySnapshot: () => activeRun,
    clearActiveRunIdentity: () => { activeRun = null; },
    acknowledgeExactRun: async () => { ackCount++; return false; },
    applyChatResponseHeaders: noop,
    streamProtocolError: code => Object.assign(new Error(code), { streamFailureCode: code }),
    streamAbortError: () => Object.assign(new Error('abort'), { name: 'AbortError' }),
    responseHeader: (_response, name) => name.toLowerCase() === 'content-type' ? 'text/event-stream' : null,
    async fetch() { return { ok: true, status: 200, body }; },
    renderChatEvent(payload, _assistant, eventType) {
      renderCount++;
      if (renderError) throw new Error('fixture render failed');
      rendered.push({ payload, eventType });
      assistant.dataset.ariaText = payload.data || '';
      return eventType === 'final' && Boolean(assistant.dataset.ariaText);
    },
    // Use the production parser and decoder. This fixture mocks only the DOM,
    // HTTP response and lifecycle collaborators, not the reader being tested.
    sseFieldValue(line, field) {
      const value = line.slice(field.length + 1);
      return value.startsWith(' ') ? value.slice(1) : value;
    }
  });
  vm.runInContext(section('const CHAT_FAILURE_BODY_CODES =', 'let chatAccessState ='), context);
  vm.runInContext(section('function chatFailureMeta(', 'const CHAT_FAILURE_BODY_CODES ='), context);
  vm.runInContext(section('function boundedFailureCode(', 'function chatFailureMessage('), context);
  vm.runInContext(section('function chatFailureError(', 'function applyChatFailureState('), context);
  vm.runInContext(section('function createSseEventParser(', 'function streamClientDeadlineError('), context);
  if (productionRenderer) {
    Object.assign(context, {
      state: { currentSessionId: activeRun?.sessionId }, dom: { modelSelect: { value: 'fixture' } },
      assistantReasoningStates: new WeakMap(), currentTurnHealthOverlay: null,
      assistantStreamTextBuffers: new WeakMap(), pendingStreamRenderFrames: new WeakMap(),
      assistantStreamRenderState: new WeakMap(), recordClientStreamMetric: noop,
      clearAssistantPendingPlaceholder: noop, stripAssistantReasoningBlocks: value => value,
      sessionIdFromPayload: () => null, finalAnswerMode: () => null,
      normalizedAnswerMode: () => null, scrollChatToBottom: noop,
      renderAssistantFinalAnswer(bubble, text) {
        renderCount++;
        bubble.dataset.ariaText = text;
      },
      rememberAnswerBody: noop, setStatusRailValue: noop, modelStatusRailValue: value => value,
      renderExecutionModeReceipt: noop, suppressDirectLiteralDiagnostics: () => true,
      suppressCompactExternalProofDiagnostics: () => true, suppressLocalUiModeDiagnostics: () => true,
      resetCurrentTurnHealthOverlay: noop, renderPrimaryDiagnostic: noop,
      selectPrimaryDiagnostic: () => ({}), persistAnswerModeBadge: noop,
      upsertSessionModeBadgeInList: noop, renderGoogleSearchRescue: noop,
      renderChatFailureNotice: noop, applyChatFailureState: noop,
      setCoreStatus: status => coreStatuses.push(status), strictBackendSessionId: () => null
    });
    assistant.replaceChildren = () => { assistant.dataset.ariaText = ''; };
    vm.runInContext([
      'normalizeMessageTurnId', 'cancelScheduledStreamRender', 'clearAssistantStreamTextBuffer',
      'authoritativeFinalAnswerText', 'renderChatEvent'
    ].map(name => section(`function ${name}(`, '\nfunction ')).join('\n'), context);
  }
  vm.runInContext(section('async function streamChat(', 'function dispatchBrainStateSignal('), context);
  let error = null;
  let timeout;
  try {
    await Promise.race([
      context.streamChat({ sessionId: 1 }, 'assistant-fixture'),
      new Promise((_, reject) => {
        timeout = setTimeout(() => {
          const failure = new Error('cleanup blocked terminal completion');
          fixtureController.error(failure);
          reject(failure);
        }, 2000);
      })
    ]);
  } catch (failure) {
    error = failure;
  } finally {
    clearTimeout(timeout);
    timers.forEach(clearTimeout);
  }
  await Promise.resolve();
  return { body, cancelCount, renderCount, heartbeatStops, error, rendered, assistant, coreStatuses, ackCount, activeRun, progressWrites };
}

test('streaming writes the same progress stage only once', async () => {
  const tokenCount = 128;
  const frames = Array.from({ length: tokenCount }, () => ({
    event: 'token', payload: { type: 'token', data: 'x' }
  }));
  frames.push({ event: 'final', payload: { type: 'final', data: 'complete' } });

  const result = await probe({ frames, coalesce: true });
  assert.equal(result.error, null);
  assert.equal(result.renderCount, tokenCount + 1);
  assert.equal(result.progressWrites.length, 3);
  assert.deepEqual(result.progressWrites.map(text => text.split(' / ').at(-1)),
    ['응답 · 대기', '응답 · 스트리밍', '응답 · 최종 수신']);
});

test('HTTP headers without a complete SSE frame leave first-SSE time unset', async () => {
  const result = await probe({ type: null, close: true });
  assert.equal(result.assistant.dataset.streamHttpStatus, '200');
  assert.match(result.assistant.dataset.streamHeadersMs, /^\d+$/);
  assert.equal(result.assistant.dataset.streamSseStartMs, undefined);
});

function renderFrameFixture() {
  const frames = [];
  const display = [];
  const rails = [];
  const attributes = new Map();
  let elapsed = 7;
  let liveBody = null;
  const bubble = {
    dataset: { streamStartedAt: '0' },
    querySelector: () => liveBody,
    appendChild: node => { liveBody = node; },
    setAttribute: (name, value) => attributes.set(name, value)
  };
  const context = vm.createContext({
    window: {
      ChatAnswerRenderer: { renderStreaming: (node, value) => { node.textContent = value; } },
      AwxChatProgressView: { observeDisplay: (_bubble, kind) => display.push(kind) }
    },
    document: { createElement: () => ({ dataset: {} }) },
    assistantStreamTextBuffers: new WeakMap(), assistantStreamRenderState: new WeakMap(),
    assistantReasoningStates: new WeakMap(), pendingStreamRenderFrames: new WeakMap(),
    nowMs: () => elapsed, scrollChatToBottom() {},
    evidenceMarker: item => item.marker, evidenceAnswerTextIndex: () => Infinity,
    evidenceUrl: item => item.url, updateOrchestrationSignalBar() {},
    renderEvidenceRail(items, target, options) {
      if (Array.isArray(items)) target.__awxEvidenceRailItems = items;
      rails.push(options);
    },
    isAssistantStreamStopped: () => false, clearAssistantPendingPlaceholder() {},
    state: {}, dom: {}, streamController: null,
    isActiveStreamRenderTarget: (_bubble, controller) => controller === context.streamController,
    __awxLastStreamMetrics: { totalStreamMs: 99 },
    reflectAssistantModelFallback() {}, looksLikeMojibake: () => false,
    messageAriaLabel: (_speaker, text) => `Assistant: ${text}`,
    requestAnimationFrame: frame => frames.push(frame)
  });
  vm.runInContext([
    'appendMessageAriaSource', 'markAssistantAnswerReady', 'filterAssistantReasoningChunk',
    'rememberAssistantStreamText', 'cancelScheduledStreamRender', 'recordClientStreamMetric',
    'flushScheduledStreamRender', 'scheduleStreamRender', 'renderChatEvent',
    'streamedAssistantAnswerText', 'refreshEvidenceRailFromAnswerText', 'citedEvidenceMarkersFromText'
  ].map(name => section(`function ${name}(`, '\nfunction ')).join('\n'), context);
  return { bubble, context, display, attributes, frames, rails,
    paint(time) { elapsed = time; frames.shift()(); },
    text: () => liveBody?.textContent,
    evidence: items => context.renderChatEvent({ type: 'evidence', evidence: items }, bubble),
    token: data => context.renderChatEvent({ type: 'token', data }, bubble) };
}

test('split nested reasoning stays hidden in the live body and ARIA over multiple frames', () => {
  const h = renderFrameFixture();
  h.token('First <thi');
  h.paint(12);
  h.token('nk>hidden<reasoning>nested</reasoning> still hidden');
  assert.equal(h.frames.length, 0);
  h.token('</think>answer');
  h.paint(20);
  assert.equal(h.text(), 'First answer');
  assert.equal(h.attributes.get('aria-label'), 'Assistant: First answer');
});

test('a real body paint stamps the first visible answer without inheriting another run total', () => {
  const h = renderFrameFixture();
  h.token('<think>hidden</think>Visible');
  assert.equal(h.bubble.dataset.streamFirstAnswerMs, undefined);
  assert.deepEqual(h.display, []);
  h.paint(12);
  assert.equal(h.context.__awxLastStreamMetrics.firstAnswerMs, 12);
  assert.equal(h.context.__awxLastStreamMetrics.firstTokenRenderedMs, 12);
  assert.equal(h.context.__awxLastStreamMetrics.totalStreamMs, null);
  assert.deepEqual(h.display, ['body']);
});

test('a scheduled paint loses authority when its stream controller is replaced', () => {
  const h = renderFrameFixture();
  h.context.streamController = {};
  h.token('stale answer');
  h.context.streamController = {};
  h.paint(12);
  assert.equal(h.text(), undefined);
  assert.equal(h.bubble.dataset.ariaText, undefined);
  assert.deepEqual(h.display, []);
});

test('evidence before Markdown tokens cites only the painted filtered answer', () => {
  const h = renderFrameFixture();
  h.evidence([{ marker: 'W1' }, { marker: 'W2' }]);
  h.token('**Proof** [W1] <think>hidden [W2]</think>');
  assert.equal(h.rails.length, 1);
  h.paint(12);
  assert.equal(h.rails.at(-1).answerText, '**Proof** [W1] ');
  assert.deepEqual([...h.rails.at(-1).citedMarkers], ['W1']);
});

test('evidence after live rendering excludes unwritten frames and rail text', () => {
  const h = renderFrameFixture();
  h.token('**First** [W1]');
  h.paint(12);
  h.token(' Later [W2]');
  h.bubble.childNodes = [{ nodeType: 1, nodeName: 'ASIDE', textContent: 'rail [W3]' }];
  h.evidence([{ marker: 'W1' }, { marker: 'W2' }, { marker: 'W3' }]);
  assert.equal(h.rails.at(-1).answerText, '**First** [W1]');
  h.paint(18);
  assert.equal(h.rails.at(-1).answerText, '**First** [W1] Later [W2]');
  assert.deepEqual([...h.rails.at(-1).citedMarkers], ['W1', 'W2']);
});

test('lowercase citation variants remain prose in streamed text and Markdown links', () => {
  const h = renderFrameFixture();
  const items = [{ marker: 'W1', url: 'https://example.test/citation' }];
  for (const [text, expected] of [['[w1]', []], ['[W1]', ['W1']]]) {
    assert.deepEqual([...h.context.citedEvidenceMarkersFromText(text, items, false, { streaming: true })], expected);
    h.context.window.ChatAnswerRenderer.lex = () => [
      { type: 'link', text, href: items[0].url }
    ];
    assert.deepEqual([...h.context.citedEvidenceMarkersFromText(`[${text}](${items[0].url})`, items)], expected);
  }
});

test('final event cancels an open response and releases its reader lock', async () => {
  const result = await probe();
  assert.equal(result.error, null);
  assert.equal(result.renderCount, 1);
  assert.equal(result.cancelCount, 1, 'terminal final must cancel the unread response transport');
  assert.equal(result.body.locked, false, 'terminal final must release the response reader');
  assert.equal(result.heartbeatStops, 1);
});

test('terminal error cancels unread response and preserves the typed failure', async () => {
  const result = await probe({ frames: [
    { event: 'error', payload: { type: 'error', data: 'request_cancelled' } }
  ] });
  assert.equal(result.error?.message, 'chat_failure');
  assert.equal(result.error?.chatFailure?.serverCode, 'request_cancelled');
  assert.equal(result.renderCount, 0);
  assert.equal(result.cancelCount, 1);
  assert.equal(result.body.locked, false);
});

test('server cancellation status also closes the open transport', async () => {
  const result = await probe({ type: 'status' });
  assert.equal(result.error, null);
  assert.equal(result.cancelCount, 1);
  assert.equal(result.body.locked, false);
});

test('reader rejection releases the lock without replacing the transport error', async () => {
  const result = await probe({ readError: true });
  assert.equal(result.error?.message, 'fixture transport read failed');
  assert.equal(result.body.locked, false);
  assert.equal(result.heartbeatStops, 1);
});

test('EOF without a terminal event retains the incomplete-stream failure', async () => {
  const result = await probe({ type: null, close: true });
  assert.equal(result.error?.chatFailure?.serverCode, 'stream_incomplete');
  assert.equal(result.body.locked, false);
});

test('renderer failure still cancels and releases the response', async () => {
  const result = await probe({ renderError: true });
  assert.equal(result.error?.message, 'fixture render failed');
  assert.equal(result.cancelCount, 1);
  assert.equal(result.body.locked, false);
});

test('rejected cancel cannot hide a delivered final or retain the reader lock', async () => {
  const result = await probe({ cancelOutcome: 'reject' });
  assert.equal(result.error, null);
  assert.equal(result.cancelCount, 1);
  assert.equal(result.body.locked, false);
});

test('pending cancel cannot delay final completion or retain the reader lock', async () => {
  const result = await probe({ cancelOutcome: 'pending' });
  assert.equal(result.error, null);
  assert.equal(result.cancelCount, 1);
  assert.equal(result.body.locked, false);
});

test('a naturally closed final releases its reader without invoking source cancel', async () => {
  const result = await probe({ close: true });
  assert.equal(result.error, null);
  assert.equal(result.cancelCount, 0);
  assert.equal(result.body.locked, false);
});

const oauthCode = 'chatgpt_oauth_response_incomplete';
const oauthError = { event: 'error', payload: { type: 'error', data: oauthCode } };
const partialFinal = { event: 'final', payload: {
  type: 'final', data: 'synthetic partial answer',
  generationTermination: { status: 'incomplete', reason: oauthCode, partial: true, hasText: true }
} };

for (const transport of [
  { label: 'same chunk', coalesce: true },
  { label: 'separate chunks', delayMs: 10 }
]) {
  test(`OAuth error preserves its matching incomplete final in ${transport.label}`, async () => {
    const result = await probe({ frames: [oauthError, partialFinal], productionRenderer: true, ...transport });
    assert.equal(result.assistant.dataset.ariaText, partialFinal.payload.data,
      'the consumer must deliver the partial answer to the existing incomplete-final renderer');
    assert.equal(result.renderCount, 1);
    assert.equal(result.assistant.dataset.state, 'error', 'the actual renderer must keep generation incomplete');
    assert.equal(result.coreStatuses.includes('done'), false, 'no completed-answer signal is allowed');
    assert.equal(result.error, null,
      'a handled incomplete final must not trigger caller rollback or another failure notice');
    assert.equal(result.cancelCount, 1);
    assert.equal(result.body.locked, false);
  });
}

test('ordinary errors still block late tokens and final answers', async () => {
  const result = await probe({ coalesce: true, frames: [
    { event: 'error', payload: { type: 'error', data: 'auth_required' } },
    { event: 'token', payload: { type: 'token', data: 'late token' } }, partialFinal
  ] });
  assert.equal(result.renderCount, 0);
  assert.equal(result.error?.chatFailure?.serverCode, 'auth_required');
  assert.equal(result.body.locked, false);
});

for (const next of [
  { event: 'token', payload: { type: 'token', data: 'late token' } },
  { event: 'final', payload: { type: 'final', data: 'late complete answer' } },
  { event: 'final', payload: { ...partialFinal.payload,
    generationTermination: { ...partialFinal.payload.generationTermination, reason: 'unrelated' } } }
]) {
  test(`OAuth failure rejects an unrelated ${next.event} receipt`, async () => {
    const result = await probe({ frames: [oauthError, next], trackRun: true });
    assert.equal(result.renderCount, 0);
    assert.equal(result.error?.chatFailure?.serverCode, oauthCode);
    assert.equal(result.error?.chatFailure?.retryable, false);
    assert.equal(result.ackCount, 0);
    assert.equal(result.body.locked, false);
  });
}

test('OAuth error without its final preserves failure on EOF', async () => {
  const result = await probe({ frames: [oauthError], close: true });
  assert.equal(result.error?.chatFailure?.serverCode, oauthCode);
  assert.equal(result.error?.chatFailure?.retryable, false);
  assert.equal(result.renderCount, 0);
  assert.equal(result.body.locked, false);
});

test('OAuth terminal failure survives a rejected read before the partial final', async () => {
  const result = await probe({ frames: [oauthError], readErrorAfterFrames: true, trackRun: true });
  assert.equal(result.error?.chatFailure?.serverCode, oauthCode);
  assert.equal(result.ackCount, 0);
  assert.equal(result.activeRun, null);
  assert.equal(result.renderCount, 0);
  assert.equal(result.body.locked, false);
});

test('OAuth partial final renders without a persisted-delivery acknowledgment', async () => {
  const result = await probe({ frames: [oauthError, partialFinal], trackRun: true });
  assert.equal(result.error, null);
  assert.equal(result.renderCount, 1);
  assert.equal(result.ackCount, 0);
  assert.equal(result.activeRun, null);
  const complete = await probe({ trackRun: true });
  assert.equal(complete.ackCount, 1);
});

test('OAuth error without its final cannot keep an open reader waiting indefinitely', async () => {
  const result = await probe({ frames: [oauthError] });
  assert.equal(result.error?.chatFailure?.serverCode, oauthCode);
  assert.equal(result.cancelCount, 1);
  assert.equal(result.body.locked, false);
});

for (const [event, payloadType] of [['final', 'token'], ['error', 'token'], ['token', 'final']]) {
  test(`conflicting ${event}/${payloadType} terminal types fail closed without waiting for EOF`, async () => {
    const result = await probe({ frames: [{ event,
      payload: { type: payloadType, data: 'synthetic conflicting receipt' } }] });
    assert.equal(result.error?.chatFailure?.serverCode, 'malformed_terminal_event');
    assert.equal(result.renderCount, 0);
    assert.equal(result.cancelCount, 1);
    assert.equal(result.body.locked, false);
  });
}

test('default message envelopes still accept a payload final', async () => {
  const result = await probe({ frames: [{ event: 'message', payload: { type: 'final', data: 'answer' } }] });
  assert.equal(result.error, null);
  assert.equal(result.renderCount, 1);
  assert.equal(result.body.locked, false);
});

function recoveryFixture(apiCall) {
  const timers = new Map();
  const expectedRun = { sessionId: 1, runToken: 'synthetic' };
  const context = vm.createContext({
    AbortController,
    apiCall,
    chatTraceRequestUrl: url => url,
    withChatCorrelationHeaders: headers => headers,
    sameActiveRunIdentity: run => run === expectedRun,
    clearActiveRunIdentityIfMatch() {},
    window: {
      setTimeout(callback, delay) {
        assert.equal(delay, 5000);
        const handle = Symbol('recovery timer');
        timers.set(handle, callback);
        return handle;
      },
      clearTimeout: handle => timers.delete(handle)
    }
  });
  vm.runInContext(section('async function recoverExactRunAfterTransportLoss(',
    'function reconcileRestoredSessionTranscript('), context);
  return { recover: () => context.recoverExactRunAfterTransportLoss(expectedRun, 'synthetic'), timers };
}

for (const stage of ['headers', 'body']) {
  test('exact-run recovery bounds stalled ' + stage + ' before touching the partial answer', async () => {
    const stalled = new Promise(() => {});
    let signal;
    let jsonRead = false;
    const fixture = recoveryFixture(async (_url, options) => {
      signal = options.signal;
      return stage === 'headers' ? stalled : { json() {
        jsonRead = true;
        return stalled;
      } };
    });
    const recovery = fixture.recover();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(jsonRead, stage === 'body');
    assert.equal(fixture.timers.size, 1);
    assert.equal(signal?.aborted, false);
    fixture.timers.values().next().value();

    assert.equal(await recovery, false);
    assert.equal(signal.aborted, true);
    assert.equal(fixture.timers.size, 0);
  });
}

test('exact-run recovery clears its timer on an ordinary state response', async () => {
  let signal;
  const fixture = recoveryFixture(async (_url, options) => {
    signal = options.signal;
    return { json: async () => ({ attachable: false }) };
  });

  assert.equal(await fixture.recover(), false);
  assert.equal(signal?.aborted, false);
  assert.equal(fixture.timers.size, 0);
});
