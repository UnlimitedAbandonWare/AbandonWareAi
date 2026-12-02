const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

// Streaming auto-scroll contract for the main chat (chat-ui.html + js/chat.js):
// the transcript sticks to the bottom while an answer streams, stops following
// once the user scrolls up to read, resumes when they return to the bottom or
// send again, and never jumps when the answer finishes. Boots the full chat.js
// inside the shared DOM fixture (scripts/chat_ui_stream_contract_tests.js,
// everything before its own product load) with a controllable SSE reader.
// No network: window.fetch is a stub.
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
    { filename: 'chat-autoscroll-fixture.cjs', timeout: 20000 }
  );
  return ret;
}

const tick = () => new Promise(resolve => setImmediate(resolve));
const event = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;

function evalIn(context, code) {
  return vm.runInContext(code, context);
}

function dispatchUserScroll(chatWindow) {
  // Fixture elements keep a single listener per type under .listeners.
  chatWindow.listeners?.scroll?.({ target: chatWindow, currentTarget: chatWindow });
}

async function waitFor(predicate, tries = 60) {
  for (let i = 0; i < tries; i += 1) {
    if (predicate()) return true;
    await tick();
  }
  return false;
}

async function startStream(h, text, sessionId) {
  const els = h.elements;
  els.get('messageInput').value = text;
  const sending = evalIn(h.context, 'sendMessage()');
  assert.equal(await waitFor(() => h.context.__streamReaders.length >= 1), true,
    'stream fetch did not start');
  const reader = h.context.__streamReaders[h.context.__streamReaders.length - 1];
  reader.__push(event('session', { type: 'session', sessionId, data: `run-${sessionId}` }));
  await tick();
  return { reader, sending };
}

test('streamed chunks keep the view pinned to the bottom', async () => {
  const h = boot();
  const cw = h.elements.get('chatWindow');
  cw.clientHeight = 200;
  const { reader, sending } = await startStream(h, 'follow question', 881);
  cw.scrollHeight = 800;
  reader.__push(event('token', { type: 'token', data: 'chunk-one ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 800, 'view did not follow the first streamed chunk');
  cw.scrollHeight = 1400;
  reader.__push(event('token', { type: 'token', data: 'chunk-two ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 1400, 'view did not keep following streamed chunks');
  reader.__push(event('final', { type: 'final', sessionId: 881, data: 'chunk-one chunk-two', answerMode: 'streamed', evidence: [] }));
  reader.__end();
  await sending;
  assert.equal(cw.scrollTop, 1400, 'pinned view moved after the answer finished');
});

test('user scrolled up: streamed chunks do not drag the view', async () => {
  const h = boot();
  const cw = h.elements.get('chatWindow');
  cw.clientHeight = 200;
  const { reader, sending } = await startStream(h, 'stay-put question', 882);
  cw.scrollHeight = 800;
  reader.__push(event('token', { type: 'token', data: 'part-a ' }));
  await tick(); await tick();
  // User scrolls up to read an earlier message.
  cw.scrollTop = 100;
  dispatchUserScroll(cw);
  cw.scrollHeight = 1200;
  reader.__push(event('token', { type: 'token', data: 'part-b ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 100, 'stream dragged a scrolled-up view');
  cw.scrollHeight = 1600;
  reader.__push(event('token', { type: 'token', data: 'part-c ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 100, 'stream kept dragging a scrolled-up view');
  reader.__push(event('final', { type: 'final', sessionId: 882, data: 'part-a part-b part-c', answerMode: 'streamed', evidence: [] }));
  reader.__end();
  await sending;
  assert.equal(cw.scrollTop, 100, 'finishing the answer moved a scrolled-up view');
});

test('returning to the bottom or sending again resumes follow', async () => {
  const h = boot();
  const cw = h.elements.get('chatWindow');
  cw.clientHeight = 200;
  const first = await startStream(h, 'resume question', 883);
  cw.scrollHeight = 800;
  first.reader.__push(event('token', { type: 'token', data: 'r1 ' }));
  await tick(); await tick();
  cw.scrollTop = 60;
  dispatchUserScroll(cw);
  cw.scrollHeight = 1500;
  first.reader.__push(event('token', { type: 'token', data: 'r2 ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 60, 'still following after user scrolled up');
  // User scrolls back to the bottom: next chunk must be followed again.
  cw.scrollTop = 1300;
  dispatchUserScroll(cw);
  cw.scrollHeight = 1800;
  first.reader.__push(event('token', { type: 'token', data: 'r3 ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 1800, 'did not resume following after return to bottom');
  first.reader.__push(event('final', { type: 'final', sessionId: 883, data: 'r1 r2 r3', answerMode: 'streamed', evidence: [] }));
  first.reader.__end();
  await first.sending;
  // Scroll up, then send a new question: sending re-pins to the bottom.
  cw.scrollTop = 40;
  dispatchUserScroll(cw);
  const second = await startStream(h, 'again question', 884);
  assert.equal(cw.scrollTop, 1800, 'sending again did not jump back to the bottom');
  cw.scrollHeight = 2400;
  second.reader.__push(event('token', { type: 'token', data: 'a1 ' }));
  await tick(); await tick();
  assert.equal(cw.scrollTop, 2400, 'follow not resumed after sending again');
  second.reader.__push(event('final', { type: 'final', sessionId: 884, data: 'a1', answerMode: 'streamed', evidence: [] }));
  second.reader.__end();
  await second.sending;
});

test('answer finishing with evidence does not jump a scrolled-up view', async () => {
  const h = boot();
  const cw = h.elements.get('chatWindow');
  cw.clientHeight = 200;
  const { reader, sending } = await startStream(h, 'evidence question', 885);
  cw.scrollHeight = 900;
  reader.__push(event('token', { type: 'token', data: 'ev part ' }));
  await tick(); await tick();
  cw.scrollTop = 120;
  dispatchUserScroll(cw);
  reader.__push(event('final', {
    type: 'final', sessionId: 885, data: 'ev part done', answerMode: 'streamed',
    evidence: [
      { title: 'Guide', url: 'https://docs.example.test/policy', snippet: 'public snippet' },
      { source: 'Vector memo', text: 'local context chunk' }
    ]
  }));
  reader.__end();
  await sending;
  assert.equal(cw.scrollTop, 120, 'evidence rail on final jumped a scrolled-up view');
});
