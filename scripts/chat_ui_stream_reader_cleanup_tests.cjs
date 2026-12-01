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
  cancelOutcome = 'resolve', renderError = false, stale = false } = {}) {
  let cancelCount = 0;
  let renderCount = 0;
  let heartbeatStops = 0;
  const body = new ReadableStream({
    start(controller) {
      if (readError) return controller.error(new TypeError('fixture transport read failed'));
      if (type) controller.enqueue(new TextEncoder().encode(
        `event: ${type}\ndata: ${JSON.stringify({ type, data: 'answer', code: 'cancelled' })}\n\n`));
      if (close) controller.close();
    },
    cancel() {
      cancelCount++;
      if (cancelOutcome === 'reject') return Promise.reject(new Error('fixture cancel failed'));
      if (cancelOutcome === 'pending') return new Promise(() => {});
    }
  });
  const assistant = { dataset: {} };
  const noop = () => {};
  const context = vm.createContext({
    ReadableStream, AbortController, TextEncoder, TextDecoder, Uint8Array,
    Promise, Date, console,
    MAX_SSE_EVENT_UTF8_BYTES: 131072, STREAM_STALE_WAIT_MS: 15000,
    document: { getElementById: () => assistant },
    window: { setInterval: () => 1 },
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
    activeRunIdentitySnapshot: () => null,
    clearActiveRunIdentity: noop, applyChatResponseHeaders: noop,
    classifyChatFailure: meta => meta,
    sseFailureCode: payload => payload.code,
    chatFailureError: meta => Object.assign(new Error('chat_failure'), { chatFailure: meta }),
    streamProtocolError: code => Object.assign(new Error(code), { streamFailureCode: code }),
    streamAbortError: () => Object.assign(new Error('abort'), { name: 'AbortError' }),
    responseHeader: (_response, name) => name.toLowerCase() === 'content-type' ? 'text/event-stream' : null,
    async fetch() { return { ok: true, status: 200, body }; },
    renderChatEvent() {
      renderCount++;
      if (renderError) throw new Error('fixture render failed');
      assistant.dataset.ariaText = 'answer';
    },
    // Use the production parser and decoder. This fixture mocks only the DOM,
    // HTTP response and lifecycle collaborators, not the reader being tested.
    sseFieldValue(line, field) {
      const value = line.slice(field.length + 1);
      return value.startsWith(' ') ? value.slice(1) : value;
    }
  });
  vm.runInContext(section('function createSseEventParser(', 'function streamClientDeadlineError('), context);
  vm.runInContext(section('async function streamChat(', 'function dispatchBrainStateSignal('), context);
  let error = null;
  let timeout;
  try {
    await Promise.race([
      context.streamChat({ sessionId: 1 }, 'assistant-fixture'),
      new Promise((_, reject) => {
        timeout = setTimeout(() => reject(new Error('cleanup blocked terminal completion')), 1000);
      })
    ]);
  } catch (failure) {
    error = failure;
  } finally {
    clearTimeout(timeout);
  }
  await Promise.resolve();
  return { body, cancelCount, renderCount, heartbeatStops, error };
}

test('final event cancels an open response and releases its reader lock', async () => {
  const result = await probe();
  assert.equal(result.error, null);
  assert.equal(result.renderCount, 1);
  assert.equal(result.cancelCount, 1, 'terminal final must cancel the unread response transport');
  assert.equal(result.body.locked, false, 'terminal final must release the response reader');
  assert.equal(result.heartbeatStops, 1);
});

test('terminal error cancels unread response and preserves the typed failure', async () => {
  const result = await probe({ type: 'error' });
  assert.equal(result.error?.message, 'chat_failure');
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
  assert.equal(result.error?.chatFailure?.protocolCode, 'stream_incomplete');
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
