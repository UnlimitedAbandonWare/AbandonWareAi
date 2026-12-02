'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const sourcePath = process.env.CHAT_JS || path.resolve('main/resources/static/js/chat.js');
const source = fs.readFileSync(sourcePath, 'utf8');
const boundary = /\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s|\n(?:if|for|while|switch|try|do)\b/;
function functionSource(name) {
  const declaration = new RegExp('\\n(?:async\\s+)?function\\s+' + name + '\\s*\\(').exec(source);
  assert.ok(declaration, 'production function missing: ' + name);
  const rest = source.slice(declaration.index + 1);
  const next = boundary.exec(rest);
  return next ? rest.slice(0, next.index) : rest;
}
const sse = (type, payload) => `event: ${type}\ndata: ${JSON.stringify(payload)}\n\n`;
const flush = () => new Promise(setImmediate);

function setup() {
  const observed = { now: 0, reads: [], rendered: [], status: [], signals: [], ackCalls: 0,
    fetches: 0, heartbeatClears: 0 };
  const assistant = { dataset: {} };
  const run = { sessionId: 912, runToken: 'synthetic-final-ack-run' };
  let activeRun = run;
  let tick;
  let timerActive = false;
  let releaseAck;
  const ack = new Promise(resolve => { releaseAck = resolve; });
  const context = vm.createContext({
    TextEncoder, TextDecoder, AbortController,
    MAX_SSE_EVENT_UTF8_BYTES: 100000, STREAM_STALE_WAIT_MS: 60000,
    document: { getElementById: () => assistant },
    window: { setInterval(callback) { tick = callback; timerActive = true; return 1; } },
    activeStreamAssistant: null, streamController: null, activeStreamHeartbeatTimer: null,
    streamCancelRequested: false, streamRenderSuppressed: false,
    nowMs: () => observed.now,
    invalidatePendingSessionSelectionForTranscriptOwnership() {},
    syncSessionSelectionCapability() {},
    clearActiveStreamHeartbeat() { timerActive = false; observed.heartbeatClears++; },
    streamClientDeadlineMs: () => 1000, streamServerBudgetMs: () => 1000,
    streamServerBudgetHeaders: () => ({}), generationIdempotencyHeaders: () => ({}),
    withChatCorrelationHeaders: headers => headers,
    normalizeSessionIdValue: value => value || null,
    chatTraceRequestUrl: url => url,
    responseHeader: (response, name) => response.headers.get(name),
    applyChatResponseHeaders() {}, markAssistantClientWait() {},
    updateOrchestrationSignalBar: signal => observed.signals.push(signal),
    setCoreStatus: (status, detail) => observed.status.push({ status, detail }),
    streamClientDeadlineError: () => Object.assign(new Error('deadline'), { name: 'DeadlineError' }),
    streamAbortError: () => Object.assign(new Error('abort'), { name: 'AbortError' }),
    streamProtocolError: code => Object.assign(new Error(code), { streamFailureCode: code }),
    classifyChatFailure: meta => meta,
    chatFailureError: meta => Object.assign(new Error('typed failure'), { chatFailure: meta }),
    sseFailureCode: payload => payload.code,
    activeRunIdentitySnapshot: () => activeRun,
    clearActiveRunIdentity() { activeRun = null; },
    clearActiveRunIdentityIfMatch(expected) { if (expected === activeRun) activeRun = null; },
    isActiveStreamRenderTarget: (bubble, controller) =>
      bubble === assistant && controller === context.streamController && !controller.signal.aborted,
    isAssistantStreamStopped: () => false, recordChatTransitionDebug() {},
    renderChatEvent(payload, bubble, type) {
      observed.rendered.push(type);
      if (type === 'final') {
        bubble.dataset.ariaText = payload.data;
        context.setCoreStatus('done', 'final');
      }
    },
    acknowledgeExactRun: () => { observed.ackCalls++; return ack; },
    fetch: async () => {
      observed.fetches++;
      return { ok: true, status: 200, redirected: false,
        headers: { get: name => name.toLowerCase() === 'content-type' ? 'text/event-stream' : null },
        body: { getReader: () => ({
          read: () => new Promise(resolve => observed.reads.push(resolve))
        }) }
      };
    }
  });
  for (const name of ['sseFieldValue', 'createSseEventParser', 'decodeSseEvent', 'streamChat']) {
    vm.runInContext(functionSource(name), context, { filename: sourcePath + '#' + name });
  }
  return {
    observed, context, run, releaseAck,
    async start() {
      this.outcome = context.streamChat({ model: 'synthetic-model' }, 'assistant')
        .then(() => ({ ok: true }), error => ({ error }));
      await flush();
    },
    async deliver(wire, at = observed.now) {
      observed.now = at;
      assert.equal(observed.reads.length, 1, 'one read must be pending');
      observed.reads.shift()({ done: false, value: new TextEncoder().encode(wire) });
      await flush();
    },
    tick(at) { observed.now = at; if (timerActive) tick(); },
  };
}

test('final at absolute ceiling remains complete while final ACK is pending', async () => {
  const h = setup();
  await h.start();
  await h.deliver(sse('final', { data: 'complete answer' }), 3999);
  h.tick(4000);
  h.releaseAck(true);
  const result = await h.outcome;
  assert.equal(result.ok, true, result.error?.stack);
  assert.equal(h.context.streamController.signal.aborted, false);
  assert.equal(h.observed.ackCalls, 1);
  assert.equal(h.observed.fetches, 1, 'no generation or reattach for a delivered final');
  assert.equal(h.context.activeRunIdentitySnapshot(), null);
});

test('heartbeat cannot replace done with streaming while final ACK is pending', async () => {
  const h = setup();
  await h.start();
  await h.deliver(sse('final', { data: 'complete answer' }), 1);
  h.tick(250);
  h.releaseAck(true);
  await h.outcome;
  assert.equal(h.observed.signals.length, 0, 'terminal final must retire stream progress updates');
  assert.equal(h.observed.status.at(-1).status, 'done');
  assert.equal(h.observed.heartbeatClears, 1);
});

test('unacknowledged final keeps exact recovery identity without turning into timeout', async () => {
  const h = setup();
  await h.start();
  await h.deliver(sse('final', { data: 'complete answer' }), 3999);
  h.tick(4000);
  h.releaseAck(false);
  const result = await h.outcome;
  assert.equal(result.ok, true, result.error?.stack);
  assert.equal(h.context.activeRunIdentitySnapshot(), h.run);
  assert.equal(h.observed.ackCalls, 1);
});

test('nonterminal silent transport still detaches at its idle deadline', async () => {
  const h = setup();
  await h.start();
  h.tick(1000);
  const result = await h.outcome;
  assert.equal(result.error?.name, 'DeadlineError');
  assert.equal(h.context.streamController.signal.aborted, true);
  assert.equal(h.context.activeRunIdentitySnapshot(), h.run);
  assert.equal(h.observed.ackCalls, 0);
});

test('EOF without terminal preserves the exact run for recovery', async () => {
  const h = setup();
  await h.start();
  h.observed.reads.shift()({ done: true });
  const result = await h.outcome;
  assert.equal(result.error?.message, 'exact_run_transport_eof');
  assert.equal(result.error?.exactRun, h.run);
  assert.equal(h.observed.ackCalls, 0);
});

test('duplicate final and late token in the same chunk stay suppressed', async () => {
  const h = setup();
  await h.start();
  await h.deliver(sse('final', { data: 'complete answer' }) +
    sse('final', { data: 'duplicate' }) + sse('token', { data: 'late' }));
  h.releaseAck(true);
  assert.equal((await h.outcome).ok, true);
  assert.deepEqual(h.observed.rendered, ['final']);
  assert.equal(h.observed.ackCalls, 1);
});

test('terminal error remains a failure and never acknowledges an answer', async () => {
  const h = setup();
  await h.start();
  await h.deliver(sse('error', { code: 'model_unavailable' }));
  const result = await h.outcome;
  assert.equal(result.error?.chatFailure?.streamCode, 'model_unavailable');
  assert.equal(h.observed.ackCalls, 0);
  assert.equal(h.observed.heartbeatClears, 1);
});
