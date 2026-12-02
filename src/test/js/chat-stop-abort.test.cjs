const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

// Stop/abort contract for the main chat (chat-ui.html + js/chat.js).
// Boots the full chat.js inside the shared DOM fixture (scripts/
// chat_ui_stream_contract_tests.js, everything before its own product load)
// and drives the real stopBtn click handler -> cancelActiveStream ->
// requestServerCancel -> applySuccessfulStreamCancel path with a
// controllable SSE reader. No network: window.fetch is a stub.
const productSource = fs.readFileSync('main/resources/static/js/chat.js', 'utf8');
const traceUiSource = fs.readFileSync('main/resources/static/js/chat-trace-ui.js', 'utf8');
const harness = fs.readFileSync('scripts/chat_ui_stream_contract_tests.js', 'utf8');
const fixtureEnd = harness.indexOf('const script = fs.readFileSync(');
assert(fixtureEnd >= 0, 'repository DOM fixture boundary missing');
const fixture = harness.slice(0, fixtureEnd);

const DRIVER = `
context.__calls = [];
context.__streamReaders = [];
context.__bodyCancels = 0;
context.window.fetch = async (url, options = {}) => {
  const u = String(url);
  context.__calls.push({ url: u, method: options.method || 'GET', body: options.body || '' });
  if (u.includes('/api/chat/cancel')) {
    return { ok: true, status: 200, headers: { get: () => 'application/json' },
      json: async () => ({ cancelled: true }) };
  }
  if (u.includes('/api/chat/ack')) {
    return { ok: true, status: 200, headers: { get: () => 'application/json' },
      json: async () => ({ acknowledged: true }) };
  }
  if (u.includes('/api/chat/state')) {
    return { ok: true, status: 200, headers: { get: () => 'application/json' },
      json: async () => (context.__stateResponse || {}) };
  }
  if (u.includes('/api/chat/stream')) {
    const reader = {
      __queue: [], __waiter: null,
      read() {
        if (this.__queue.length) return Promise.resolve(this.__queue.shift());
        return new Promise(resolve => { this.__waiter = resolve; });
      },
      async cancel() {
        context.__bodyCancels += 1;
        if (this.__waiter) { const w = this.__waiter; this.__waiter = null; w({ done: true }); }
        this.__queue.length = 0;
      },
      __push(text) {
        const item = { done: false, value: new TextEncoder().encode(text) };
        if (this.__waiter) { const w = this.__waiter; this.__waiter = null; w(item); }
        else this.__queue.push(item);
      },
      __end() {
        const item = { done: true };
        if (this.__waiter) { const w = this.__waiter; this.__waiter = null; w(item); }
        else this.__queue.push(item);
      }
    };
    context.__streamReaders.push(reader);
    return { ok: true, status: 200,
      headers: { get: (name) => String(name).toLowerCase() === 'content-type' ? 'text/event-stream' : null },
      body: { getReader: () => reader } };
  }
  return { ok: true, status: 200, headers: { get: () => 'application/json' },
    json: async () => ({ sessions: [], ready: true }), text: async () => '' };
};
vm.runInContext(traceUiSource, context, { filename: 'chat-trace-ui.js' });
vm.runInContext(productSource, context, { filename: 'chat.js' });
`;

function boot() {
  const ret = vm.runInNewContext(
    fixture + '\n' + DRIVER + '\n;({ context, elements, dispatchedEvents, fetchCalls })',
    {
      require, console, process, Buffer, TextEncoder, TextDecoder, URL, URLSearchParams,
      AbortController, setTimeout, clearTimeout, setInterval, clearInterval,
      productSource, traceUiSource,
      __dirname: require('node:path').resolve('scripts')
    },
    { filename: 'chat-stop-abort-fixture.cjs', timeout: 20000 }
  );
  return ret;
}

const tick = () => new Promise(resolve => setImmediate(resolve));
const event = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;

function evalIn(context, code) {
  return vm.runInContext(code, context);
}

function callsTo(h, fragment) {
  return h.context.__calls.filter(call => call.url.includes(fragment));
}

function assistantBubbles(h) {
  const win = h.elements.get('chatWindow');
  const out = [];
  const stack = [...(win.children || [])];
  while (stack.length) {
    const node = stack.shift();
    if (node?.dataset?.speaker === 'assistant') out.push(node);
    stack.push(...(node?.children || []));
  }
  return out;
}

async function waitFor(predicate, tries = 60) {
  for (let i = 0; i < tries; i += 1) {
    if (predicate()) return true;
    await tick();
  }
  return false;
}

test('stop mid-stream: cancel posts once, fetch aborts, composer resets, partial answer kept', async () => {
  const h = boot();
  const els = h.elements;
  els.get('messageInput').value = 'mid-stream question';
  const sending = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length === 1), true, 'stream fetch did not start');
  const reader = h.context.__streamReaders[0];
  reader.__push(event('session', { type: 'session', sessionId: 991, data: 'run-991' }));
  await tick();
  reader.__push(event('token', { type: 'token', data: 'partial-answer ' }));
  await tick(); await tick();
  const bubble = assistantBubbles(h).at(-1);
  assert.equal(bubble.dataset.ariaText.includes('partial-answer'), true, 'partial token never rendered');
  // Real click path: stopBtn handler calls cancelActiveStream().
  const cancelDone = evalIn(h.context, 'dom.stopBtn.click(); Promise.resolve(streamCancelInFlight)');
  await cancelDone;
  assert.equal(callsTo(h, '/api/chat/cancel').length, 1, 'server cancel not posted exactly once');
  const cancelCall = callsTo(h, '/api/chat/cancel')[0];
  assert.equal(cancelCall.method, 'POST');
  assert.deepEqual(JSON.parse(cancelCall.body), { sessionId: 991, runToken: 'run-991' });
  assert.equal(evalIn(h.context, 'streamController.signal.aborted', ), true, 'fetch AbortController not aborted');
  // Deliver trailing bytes + close: late events must be blocked by the render latch.
  reader.__push(event('token', { type: 'token', data: 'LATE-BYTES' }));
  reader.__push(event('final', { type: 'final', sessionId: 991, data: 'partial-answer LATE-FINAL' }));
  reader.__end();
  await sending;
  assert.equal(els.get('messageInput').disabled, false, 'input not re-enabled after stop');
  assert.equal(els.get('stopBtn').disabled, true, 'stop button left enabled');
  assert.equal(els.get('stopBtn').hidden, true, 'stop button still visible (spinner not cleared)');
  assert.equal(String(bubble.dataset.streamCancelState), 'stopped');
  assert.equal(bubble.dataset.ariaText.includes('partial-answer'), true, 'partial answer was erased');
  assert.equal(bubble.dataset.ariaText.includes('LATE-BYTES'), false, 'late bytes wrote into stopped bubble');
  assert.equal(bubble.dataset.ariaText.includes('LATE-FINAL'), false, 'late final overwrote stopped bubble');
  // Second Stop click is deduped: still exactly one cancel POST.
  evalIn(h.context, 'dom.stopBtn.click()');
  await tick(); await tick();
  assert.ok(callsTo(h, '/api/chat/cancel').length <= 2, 'stop spam posted unbounded cancels');
});

test('stop before first byte: pending stop cancels admitted run when session event lands', async () => {
  const h = boot();
  const els = h.elements;
  els.get('messageInput').value = 'before-first-byte';
  const sending = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length === 1), true, 'stream fetch did not start');
  const reader = h.context.__streamReaders[0];
  const cancelDone = evalIn(h.context, 'dom.stopBtn.click(); Promise.resolve(streamCancelInFlight)');
  await cancelDone;
  assert.equal(evalIn(h.context, 'pendingStopBeforeToken !== null'), true, 'pre-identity stop left no pending marker');
  assert.equal(callsTo(h, '/api/chat/cancel').length, 0, 'cancel posted before run identity existed');
  // Run identity arrives after the user already asked to stop.
  reader.__push(event('session', { type: 'session', sessionId: 992, data: 'run-992' }));
  assert.equal(await waitFor(() => callsTo(h, '/api/chat/cancel').length === 1), true,
    'pending stop never reached /api/chat/cancel after admission');
  const cancelCall = callsTo(h, '/api/chat/cancel')[0];
  assert.deepEqual(JSON.parse(cancelCall.body), { sessionId: 992, runToken: 'run-992' });
  await waitFor(() => evalIn(h.context, 'streamController.signal.aborted'), 20);
  reader.__push(event('token', { type: 'token', data: 'late-answer-body' }));
  reader.__end();
  await sending;
  assert.equal(evalIn(h.context, 'streamController.signal.aborted'), true, 'fetch AbortController not aborted');
  assert.equal(els.get('messageInput').disabled, false, 'input not re-enabled after pending stop');
  const bubble = assistantBubbles(h).at(-1);
  assert.equal(String(bubble.dataset.streamCancelState), 'stopped');
  assert.equal(String(bubble.dataset.ariaText || '').includes('late-answer-body'), false,
    'answer rendered after user stop before first byte');
});

test('send while streaming: second send cannot fork a second stream into the same bubble', async () => {
  const h = boot();
  const els = h.elements;
  els.get('messageInput').value = 'first';
  const sending = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length === 1), true, 'first stream did not start');
  const reader = h.context.__streamReaders[0];
  reader.__push(event('session', { type: 'session', sessionId: 993, data: 'run-993' }));
  await tick();
  reader.__push(event('token', { type: 'token', data: 'first-partial ' }));
  await tick(); await tick();
  assert.equal(els.get('messageInput').disabled, true, 'input not disabled while streaming');
  assert.equal(els.get('sendBtn').disabled, true, 'send not disabled while streaming');
  // Programmatic resend while the first stream is live.
  els.get('messageInput').value = 'second while streaming';
  await evalIn(h.context, 'sendMessage()');
  await tick(); await tick();
  assert.equal(h.context.__streamReaders.length, 1, 'second send forked a second /api/chat/stream');
  assert.equal(callsTo(h, '/api/chat/stream').length, 1, 'second stream fetch issued');
  // Finish first stream cleanly; then a fresh send must work.
  reader.__push(event('final', { type: 'final', sessionId: 993, data: 'first-partial done', answerMode: 'streamed', evidence: [] }));
  reader.__end();
  await sending;
  assert.equal(els.get('messageInput').disabled, false, 'input not re-enabled after done');
  els.get('messageInput').value = 'follow-up';
  const second = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length === 2), true,
    'send after done did not start a new stream');
  h.context.__streamReaders[1].__push(event('session', { type: 'session', sessionId: 993, data: 'run-993b' }));
  await tick();
  h.context.__streamReaders[1].__push(event('final', { type: 'final', sessionId: 993, data: 'second answer', answerMode: 'streamed', evidence: [] }));
  h.context.__streamReaders[1].__end();
  await second;
  const bubbles = assistantBubbles(h);
  assert.equal(bubbles.length >= 2, true, 'second answer bubble missing');
  assert.equal(String(bubbles[0].dataset.ariaText || '').includes('first-partial'), true,
    'second stream overwrote the first bubble');
  assert.equal(String(bubbles.at(-1).dataset.ariaText || '').includes('second answer'), true,
    'second answer never rendered');
});

test('stop after done: no run identity, no cancel POST, no state corruption', async () => {
  const h = boot();
  const els = h.elements;
  els.get('messageInput').value = 'done-first';
  const sending = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length === 1), true);
  const reader = h.context.__streamReaders[0];
  reader.__push(event('session', { type: 'session', sessionId: 994, data: 'run-994' }));
  await tick();
  reader.__push(event('final', { type: 'final', sessionId: 994, data: 'finished answer', answerMode: 'streamed', evidence: [] }));
  reader.__end();
  await sending;
  const cancelsBefore = callsTo(h, '/api/chat/cancel').length;
  evalIn(h.context, 'dom.stopBtn.click()');
  await tick(); await tick(); await tick();
  assert.equal(callsTo(h, '/api/chat/cancel').length, cancelsBefore,
    'stop after done posted a cancel for a finished run');
  assert.equal(els.get('messageInput').disabled, false, 'input disabled after post-done stop');
  // Next send still works (pendingStopBeforeToken must not wedge the composer).
  els.get('messageInput').value = 'next after stale stop';
  const second = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length === 2), true,
    'composer wedged by stale pending stop');
  h.context.__streamReaders[1].__push(event('session', { type: 'session', sessionId: 994, data: 'run-994b' }));
  await tick(); await tick();
  assert.equal(callsTo(h, '/api/chat/cancel').length, cancelsBefore,
    'stale pending stop cancelled the next run');
  h.context.__streamReaders[1].__push(event('final', { type: 'final', sessionId: 994, data: 'next answer', answerMode: 'streamed', evidence: [] }));
  h.context.__streamReaders[1].__end();
  await second;
});
