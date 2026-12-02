import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer, request } from 'node:http';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { Readable } from 'node:stream';
import { createPlayer, readEvents, reviewedContext, updateNotes } from './app.mjs';
import { askRag, ragConfig } from './rag.mjs';
import { spokenSentences } from './voice.mjs';
import { createVoiceServer } from './server.mjs';

const appToken = randomBytes(32).toString('base64url');
const ragToken = 'awxe_' + randomBytes(32).toString('base64url');
const answer = { reply: '질문에 맞게 답했습니다. 작업 결과를 수치로 설명해 보세요.',
  relevance: '질문에 답했습니다.', star: '행동과 결과를 구분하세요.',
  next: '무엇을 개선했나요?', example: '[상황]에서 [행동]을 하여 [결과]를 확인했습니다.' };
const turn = (extra = {}) => ({ id: randomUUID(), text: '개발 면접: 테스트를 추가했습니다.',
  topic: 'interview', concise: true, speak: false, voice: 'Kore', ...extra });

function completion(fields = answer, overrides = {}) {
  return Response.json({ object: 'chat.completion', model: 'fixture-model',
    choices: [{ finish_reason: 'stop', message: { role: 'assistant', content: JSON.stringify(fields) } }],
    ...overrides });
}

async function fixture(t, options = {}) {
  const env = {
    VOICE_ORIGIN: 'https://voice.example.invalid', VOICE_APP_TOKEN: appToken,
    VOICE_RAG_ORIGIN: 'http://127.0.0.1:18180', VOICE_RAG_TOKEN: ragToken,
    VOICE_GEMINI_KEY: randomBytes(16).toString('hex'), VOICE_DEEPGRAM_KEY: randomBytes(16).toString('hex'),
    ...options.env,
  };
  const server = createVoiceServer({ ragFetch: async () => completion(), ...options, env });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { server.closeAllConnections(); return new Promise(resolve => server.close(resolve)); });
  const endpoint = 'http://127.0.0.1:' + server.address().port;
  const call = (path, { token, method = 'POST', body, headers = {}, signal } = {}) => new Promise((resolve, reject) => {
    const binary = Buffer.isBuffer(body);
    const payload = binary || body === undefined ? body : JSON.stringify(body);
    const req = request(endpoint + path, { method, signal, headers: {
      Host: 'voice.example.invalid', ...(token ? { Authorization: 'Bearer ' + token } : {}),
      ...(body ? { 'Content-Type': binary ? 'application/octet-stream' : 'application/json' } : {}), ...headers,
    } }, res => {
      const empty = [204, 304].includes(res.statusCode);
      if (empty) res.resume();
      resolve(new Response(empty ? null : Readable.toWeb(res), { status: res.statusCode, headers: res.headers }));
    });
    req.once('error', reject);
    req.end(payload);
  });
  async function connect() {
    const response = await call('/api/session', { token: appToken });
    assert.equal(response.status, 201);
    return response.json();
  }
  return { call, connect };
}

async function events(response, onEvent = () => {}) {
  assert.equal(response.status, 200);
  const rows = [];
  await readEvents(response, AbortSignal.timeout(4_000), async (kind, data) => {
    rows.push([kind, data]);
    await onEvent(kind, data);
  });
  return rows;
}

test('typed interview uses only the direct sync bearer and asks for grounded STAR feedback', async t => {
  let requests = 0;
  const { connect, call } = await fixture(t, {
    ragFetch: async (url, init) => {
      requests++;
      assert.equal(url, 'http://127.0.0.1:18180/api/chat/sync');
      assert.equal(init.redirect, 'manual');
      assert.equal(init.headers.Authorization, 'Bearer ' + ragToken);
      const { stream, messages } = JSON.parse(init.body);
      assert.equal(stream, false);
      assert.equal(messages.length, 1);
      assert.match(messages[0].content, /12월 5일.*면접/);
      assert.match(messages[0].content, /관련성.*STAR.*다음 연습 질문/);
      assert.match(messages[0].content, /지어내지 않는다/);
      assert.match(messages[0].content, /테스트를 추가했습니다/);
      assert.doesNotMatch(messages[0].content, /개인 발췌/);
      return completion();
    },
  });
  const { session, availability } = await connect();
  assert.equal(availability.ragBarrier, 'full_answer');
  const body = turn({ notes: ['별도 보관 중인 개인 발췌'] });
  const rows = await events(await call('/api/turn', { token: session, body }));
  assert.deepEqual(rows, [['answer', { ...answer, model: 'fixture-model', evidenceCount: null }], ['done', {}]]);
  assert.equal((await call('/api/turn', { token: session, body })).status, 409);
  assert.equal(requests, 1);
});

test('private approved context only matches the chosen topic and supports editing, deletion and reset', () => {
  let notes = [];
  const input = { action: 'save', id: 'a', topic: 'interview', text: '테스트 개선', approved: false };
  assert.deepEqual(updateNotes(notes, input), []);
  notes = updateNotes(notes, { ...input, approved: true });
  notes = updateNotes(notes, { ...input, topic: 'development', approved: true, text: '테스트 배포' });
  assert.deepEqual(reviewedContext(notes, 'interview', '테스트 사례'), ['테스트 개선']);
  assert.deepEqual(reviewedContext(notes, 'bicycle', '테스트 사례'), []);
  notes = updateNotes(notes, { ...input, approved: true, text: '테스트 수치 개선' });
  assert.deepEqual(reviewedContext(notes, 'interview', '테스트'), ['테스트 수치 개선']);
  notes = updateNotes(notes, { ...input, topic: 'development', action: 'delete' });
  assert.deepEqual(reviewedContext(notes, 'development', '테스트'), []);
  assert.deepEqual(updateNotes(notes, { ...input, action: 'reset' }), []);
});

test('RAG accepts whitespace inserted within JSON strings by the native G2 formatter', async () => {
  const wrapped = '{"reply":"A result. Then a\ndetail.","relevance":"Relevant.",' +
    '"star":"Show\nevidence.","next":"What\nchanged?","example":"Ran the check."}';
  const config = ragConfig('http://127.0.0.1:18180', ragToken);
  const result = await askRag(config, turn(), new AbortController().signal, async () => completion(answer, {
    choices: [{ finish_reason: 'stop', message: { role: 'assistant', content: wrapped } }],
  }));
  assert.equal(result.reply, 'A result. Then a detail.');
  assert.equal(result.star, 'Show evidence.');
  assert.equal(result.next, 'What changed?');
});

test('RAG rejects redirects, authentication/rate-limit, fallback, incomplete and SSE output without retry', async () => {
  const config = ragConfig('http://127.0.0.1:18180', ragToken);
  const cases = [
    [new Response(null, { status: 302, headers: { Location: 'https://redirect.example.invalid' } }), 'rag_redirect'],
    ...[401, 403, 429].map(code => [new Response(null, { status: code }), 'rag_http_' + code]),
    [completion(answer, { fallbackReason: 'generation_timeout' }), 'rag_incomplete'],
    [completion(answer, { model: 'g2-fallback' }), 'rag_incomplete'],
    [completion(answer, { choices: [] }), 'rag_incomplete'],
    [completion(answer, { choices: [{ finish_reason: 'length' }] }), 'rag_incomplete'],
    [new Response('data: {}', { headers: { 'Content-Type': 'text/event-stream' } }), 'rag_content_type'],
    [completion({ ...answer, reply: '근거는 [1]입니다.' }), 'rag_format'],
    [completion({ ...answer, example: undefined }), 'rag_format'],
  ];
  let attempts = 0;
  for (const [response, code] of cases) {
    await assert.rejects(askRag(config, turn(), new AbortController().signal,
      async () => { attempts++; return response; }), { code });
  }
  assert.equal(attempts, cases.length);
});

test('app auth protects operations, static allowlist and cross-origin ingress', async t => {
  const { call, connect } = await fixture(t);
  const { session } = await connect();
  for (const [path, method] of [['/api/turn', 'POST'], ['/api/asr', 'POST'], ['/api/asr/chunk', 'POST'],
    ['/api/asr/finish', 'POST'], ['/api/work', 'DELETE'], ['/api/session', 'DELETE']]) {
    assert.equal((await call(path, { method })).status, 401);
  }
  assert.equal((await call('/api/turn', { token: appToken, body: turn() })).status, 401);
  assert.equal((await call('/api/turn', { token: session, headers: { Origin: 'https://bad.example.invalid' } })).status, 403);
  const page = await call('/', { method: 'GET' });
  assert.equal(page.status, 200);
  assert.match(await page.text(), /Fold6에 저장된 녹음 선택/);
  assert.equal((await call('/server.mjs', { method: 'GET' })).status, 404);
  assert.equal((await call('/api/session', { token: session, method: 'DELETE' })).status, 204);
  assert.equal((await call('/api/turn', { token: session, body: turn() })).status, 401);
});

class FakeSocket extends EventTarget {
  readyState = 0;
  bufferedAmount = 0;
  sent = [];
  constructor() {
    super();
    queueMicrotask(() => { this.readyState = 1; this.dispatchEvent(new Event('open')); });
  }
  send(data) { this.sent.push(data); }
  message(data) { this.dispatchEvent(new MessageEvent('message', { data: JSON.stringify(data) })); }
  end(code) {
    this.readyState = 3;
    this.dispatchEvent(Object.assign(new Event('close'), { code }));
  }
  close() { this.end(1000); }
  text(transcript, final, start = 0) {
    this.message({ type: 'Results', start, is_final: final, channel: { alternatives: [{ transcript }] } });
  }
}

test('ASR streams interim/final separately, deduplicates chunks and makes a draft only after explicit finish', async t => {
  let socket;
  let ragCalls = 0;
  const { connect, call } = await fixture(t, {
    createSocket: (url, init) => {
      const parsed = new URL(url);
      assert.equal(parsed.origin, 'wss://api.deepgram.com');
      assert.equal(parsed.pathname, '/v1/listen');
      assert.equal(parsed.searchParams.get('language'), 'ko');
      assert.equal(parsed.searchParams.get('model'), 'nova-3');
      assert.equal(parsed.searchParams.get('encoding'), 'linear16');
      assert.equal(parsed.searchParams.get('mip_opt_out'), 'true');
      assert.ok(init.headers.Authorization.startsWith('Token '));
      return socket = new FakeSocket();
    },
    ragFetch: async () => { ragCalls++; return completion(); },
  });
  const { session } = await connect();
  const other = (await connect()).session;
  const id = randomUUID();
  const response = await call('/api/asr', { token: session, body: { id, rate: 16_000 } });
  const expected = [['ready', {}], ['transcript', { stable: '', partial: '대충' }],
    ['transcript', { stable: '확정', partial: '' }], ['transcript', { stable: '확정 발화', partial: '' }],
    ['draft', { text: '확정 발화' }], ['done', {}]];
  const rows = await events(response, async (kind, data) => {
    const headers = { 'X-Work-Id': id, 'X-Sequence': '0' };
    if (kind === 'ready') {
      assert.equal((await call('/api/asr/chunk', { token: other, headers, body: Buffer.alloc(2) })).status, 409);
      assert.equal((await call('/api/asr/chunk', { token: session, headers, body: Buffer.alloc(20_002) })).status, 413);
      assert.equal((await call('/api/asr/chunk', { token: session, headers: { ...headers, 'X-Sequence': '1' },
        body: Buffer.alloc(2) })).status, 409);
      for (let i = 0; i < 2; i++) {
        assert.equal((await call('/api/asr/chunk', { token: session, headers, body: Buffer.alloc(2) })).status, 204);
      }
      assert.equal(socket.sent.length, 1);
      socket.text('대충', false);
      socket.text('확정', true);
    }
    if (kind === 'transcript' && data.stable === '확정') {
      assert.equal(ragCalls, 0);
      assert.equal((await call('/api/asr/finish', { token: session, headers })).status, 204);
      assert.equal(socket.sent[1], '{"type":"CloseStream"}');
      socket.text('발화', true, 1);
      socket.message({ type: 'Metadata' });
      socket.end(1000);
    }
  });
  assert.deepEqual(rows, expected);
  assert.equal(ragCalls, 0);
});

test('Node WebSocket supports server-only auth headers on a synthetic upgrade', async t => {
  const secret = randomBytes(16).toString('hex');
  const server = createServer();
  server.on('upgrade', (request, socket) => {
    const key = request.headers['sec-websocket-key'];
    const accept = createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
    assert.equal(request.headers.authorization, 'Token ' + secret);
    socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n');
    socket.once('data', () => socket.end(Buffer.from([0x88, 0x02, 0x03, 0xe8])));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise(resolve => server.close(resolve)));
  const ws = new WebSocket('ws://127.0.0.1:' + server.address().port, { headers: { Authorization: 'Token ' + secret } });
  await once(ws, 'open');
  ws.close();
  await once(ws, 'close');
});

test('ASR missing final metadata produces a visible error and no completed draft', async t => {
  let socket;
  const { connect, call } = await fixture(t, { createSocket: () => socket = new FakeSocket() });
  const { session } = await connect();
  const body = { id: randomUUID(), rate: 16_000 };
  const response = await call('/api/asr', { token: session, body });
  await assert.rejects(events(response, async kind => {
    assert.equal(kind, 'ready');
    const headers = { 'X-Work-Id': body.id, 'X-Sequence': '0' };
    assert.equal((await call('/api/asr/chunk', { token: session, headers, body: Buffer.alloc(2) })).status, 204);
    assert.equal((await call('/api/asr/finish', { token: session, headers })).status, 204);
    socket.end(1000);
  }), { code: 'asr_incomplete' });
});

test('first playable PCM arrives before turn done and before the next sentence starts', async t => {
  const firstHeard = Promise.withResolvers();
  const sentences = [];
  const { connect, call } = await fixture(t, { streamTts: async function* ({ text, voice }) {
    assert.equal(voice, 'Aoede');
    sentences.push(text);
    if (sentences.length === 1) {
      yield Buffer.from([0, 1]);
      await firstHeard.promise;
      yield Buffer.from([2]);
      yield Buffer.from([3]);
    } else {
      yield Buffer.from([4, 5]);
    }
  } });
  const { session } = await connect();
  const rows = await events(await call('/api/turn', { token: session,
    body: turn({ concise: false, speak: true, voice: 'Aoede' }) }),
    (kind, data) => {
      if (kind === 'audio' && data.seq === 0) {
        assert.equal(sentences.length, 1);
        firstHeard.resolve();
      }
    });
  assert.deepEqual(rows.map(([kind]) => kind), ['answer', 'audio', 'audio', 'audio', 'done']);
  assert.deepEqual(rows.filter(([kind]) => kind === 'audio').map(([, data]) => [data.seq, ...Buffer.from(data.pcm, 'base64')]),
    [[0, 0, 1], [1, 2, 3], [2, 4, 5]]);
  assert.equal(sentences.length, 2);
  assert.deepEqual(spokenSentences('출처: 기사입니다. 검색 중입니다.'), []);
  assert.deepEqual(spokenSentences('검색 중입니다.'), []);
  assert.deepEqual(spokenSentences('완료하지 않은 문장'), []);
});

test('explicit stop cancels work without post-cancel audio or terminal success', async t => {
  const aborted = Promise.withResolvers();
  const { connect, call } = await fixture(t, { streamTts: async function* ({ signal }) {
    yield Buffer.alloc(2);
    if (!signal.aborted) await new Promise(resolve => signal.addEventListener('abort', resolve, { once: true }));
    aborted.resolve();
    yield Buffer.alloc(2, 1);
  } });
  const { session } = await connect();
  const body = turn({ speak: true });
  const prior = await call('/api/turn', { token: session, body });
  const received = [];
  await assert.rejects(events(prior, async kind => {
    received.push(kind);
    if (kind === 'audio') {
      assert.equal((await call('/api/work', {
        method: 'DELETE', token: session, headers: { 'X-Work-Id': body.id },
      })).status, 204);
      await aborted.promise;
    }
  }), { code: 'stream_incomplete' });
  assert.deepEqual(received, ['answer', 'audio']);
  assert.deepEqual((await events(await call('/api/turn', { token: session, body: turn() }))).map(row => row[0]),
    ['answer', 'done']);
});

test('replacement and disconnected clients cancel pending RAG without any synthesis', async t => {
  const requested = [Promise.withResolvers(), Promise.withResolvers()];
  const cancelled = [Promise.withResolvers(), Promise.withResolvers()];
  let calls = 0;
  let ttsCalls = 0;
  const { connect, call } = await fixture(t, {
    ragFetch: async (_url, { signal }) => {
      const index = calls++;
      if (index === 1) return completion();
      const slot = index === 0 ? 0 : 1;
      requested[slot].resolve();
      if (!signal.aborted) await new Promise(resolve => signal.addEventListener('abort', resolve, { once: true }));
      cancelled[slot].resolve();
      signal.throwIfAborted();
    },
    streamTts: async function* () { ttsCalls++; },
  });
  const { session } = await connect();
  const first = await call('/api/turn', { token: session, body: turn({ speak: true }) });
  await requested[0].promise;
  const replacement = await call('/api/turn', { token: session, body: turn() });
  await cancelled[0].promise;
  await assert.rejects(events(first), { code: 'stream_incomplete' });
  assert.deepEqual((await events(replacement)).map(row => row[0]), ['answer', 'done']);
  const controller = new AbortController();
  await call('/api/turn', { token: session, body: turn({ speak: true }), signal: controller.signal });
  await requested[1].promise;
  controller.abort();
  await cancelled[1].promise;
  assert.equal(ttsCalls, 0);
});

test('client rejects a truncated stream and plays ordered PCM without replaying or retaining stopped sources', async () => {
  await assert.rejects(readEvents(new Response('event: answer\ndata: {}\n\n', {
    headers: { 'Content-Type': 'text/event-stream' },
  }), new AbortController().signal, () => {}), { code: 'stream_incomplete' });
  const starts = [];
  let stops = 0;
  const player = createPlayer({
    currentTime: 0,
    createBuffer(channels, length, rate) {
      assert.deepEqual([channels, rate], [1, 24_000]);
      return { duration: length / rate, getChannelData: () => new Float32Array(length) };
    },
    createBufferSource: () => ({
      connect() {}, disconnect() {}, start(time) { starts.push(time); }, stop() { stops++; },
    }),
  });
  const controller = new AbortController();
  const chunk = { seq: 0, pcm: 'AAE=' };
  await player.enqueue(chunk, controller.signal);
  await player.enqueue(chunk, controller.signal);
  await player.enqueue({ ...chunk, seq: 1 }, controller.signal);
  assert.equal(starts.length, 2);
  assert.ok(starts[1] > starts[0]);
  player.stop();
  controller.abort();
  await assert.rejects(player.enqueue(chunk, controller.signal), { name: 'AbortError' });
  assert.equal(stops, 2);
});

test('text-only configuration reports disabled ASR/TTS and makes no fallback provider calls', async t => {
  let providerCalls = 0;
  const { connect, call } = await fixture(t, { env: { VOICE_TEXT_ONLY: '1' },
    streamTts: async function* () { providerCalls++; },
    createSocket: () => { providerCalls++; },
  });
  const { session, availability } = await connect();
  assert.deepEqual([availability.asr, availability.tts], ['disabled', 'disabled']);
  assert.equal((await call('/api/asr', { token: session, body: { id: randomUUID(), rate: 16_000 } })).status, 503);
  const seen = [];
  await assert.rejects(events(await call('/api/turn', { token: session, body: turn({ speak: true }) }),
    kind => seen.push(kind)), { code: 'tts_disabled' });
  assert.deepEqual(seen, ['answer']);
  assert.equal(providerCalls, 0);
});
