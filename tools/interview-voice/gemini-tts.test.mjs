import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import test from 'node:test';

import { streamGeminiTts } from './gemini-tts.mjs';

const fixtureText = 'Synthetic interview: 안녕하세요.';
const fixtureKey = randomUUID();
const options = { text: fixtureText, voice: 'Kore', apiKey: fixtureKey };
const audioType = 'text/event-stream; charset=utf-8';

function event(type, data, newline = '\n') {
  return `event: ${type}${newline}data: ${JSON.stringify({ ...data, event_type: type })}${newline}${newline}`;
}

function audio(bytes, metadata = {}) {
  return event('step.delta', {
    index: 0,
    delta: { type: 'audio', data: Buffer.from(bytes).toString('base64'), ...metadata },
  });
}

function completion(status = 'completed') {
  return event('interaction.completed', { interaction: { status } });
}

function bodyResponse(body) {
  return new Response(body, { headers: { 'content-type': audioType } });
}

function fixture(sse, { bytewise = false, onCancel } = {}) {
  const bytes = Buffer.from(sse);
  return bodyResponse(new ReadableStream({
    start(controller) {
      if (bytewise) {
        for (let index = 0; index < bytes.length; index++) {
          controller.enqueue(bytes.subarray(index, index + 1));
        }
      } else {
        controller.enqueue(bytes);
      }
      if (!onCancel) controller.close();
    },
    cancel: onCancel,
  }));
}

async function collect(fetchImpl, overrides = {}) {
  const chunks = [];
  for await (const chunk of streamGeminiTts({ ...options, fetchImpl, ...overrides })) {
    assert.ok(Buffer.isBuffer(chunk));
    chunks.push(chunk);
  }
  return chunks;
}

test('posts the Interactions speech payload and decodes byte-split SSE in order', async () => {
  const first = Buffer.from([0x00, 0x80, 0xfe, 0xff]);
  const second = Buffer.from([0x01, 0x00, 0xff, 0x7f]);
  const metadata = { mime_type: 'audio/l16', sample_rate: 24000, channels: 1 };
  const prelude = '\uFEFF: 안녕하세요\r\n\r\n'
    + 'event: interaction.created\rdata: {"event_type":"interaction.created",\r'
    + 'data: "interaction":{"status":"in_progress"}}\r\r';
  const response = fixture(prelude + audio(first, metadata)
    + event('step.delta', { delta: { type: 'text', text: 'ignored' } }, '\r\n')
    + audio(second) + completion() + 'event: done\ndata: [DONE]\n\n', { bytewise: true });
  const request = [];
  const controller = new AbortController();
  const chunks = await collect(async (...args) => {
    request.push(args);
    return response;
  }, { signal: controller.signal });

  assert.deepEqual(chunks, [first, second]);
  assert.deepEqual(chunks.map((chunk) => chunk.readInt16LE(0)), [-32768, 1]);
  assert.equal(request.length, 1);
  const [[url, init]] = request;
  assert.equal(url, 'https://generativelanguage.googleapis.com/v1beta/interactions');
  assert.equal(init.method, 'POST');
  assert.equal(init.redirect, 'error');
  assert.equal(init.signal, controller.signal);
  const headers = new Headers(init.headers);
  assert.equal(headers.get('x-goog-api-key'), fixtureKey);
  assert.equal(headers.get('accept'), 'text/event-stream');
  assert.equal(headers.get('content-type'), 'application/json');
  assert.deepEqual(JSON.parse(init.body), {
    model: 'gemini-3.8-flash-lite-tts',
    input: [{ type: 'user_input', content: [{ type: 'text', text: fixtureText }] }],
    response_format: { type: 'audio', mime_type: 'audio/l16', sample_rate: 24000 },
    generation_config: { speech_config: [{ voice: 'Kore' }] },
    stream: true,
    store: false,
  });
});

test('yields audio before completion and closes on the terminal event', async () => {
  let producer;
  let canceled = 0;
  let model;
  const response = bodyResponse(new ReadableStream({
    start(controller) { producer = controller; },
    cancel() { canceled++; },
  }));
  const iterator = streamGeminiTts({
    ...options, model: 'gemini-3.8-flash-tts',
    fetchImpl: async (_url, init) => {
      model = JSON.parse(init.body).model;
      return response;
    },
  });
  producer.enqueue(Buffer.from(audio([4, 0])));
  assert.deepEqual(await iterator.next(), { done: false, value: Buffer.from([4, 0]) });
  assert.equal(model, 'gemini-3.8-flash-tts');
  producer.enqueue(Buffer.from(completion()));
  assert.deepEqual(await iterator.next(), { done: true, value: undefined });
  assert.equal(canceled, 1);
  assert.equal(response.body.locked, false);
});

test('rejects HTTP 401, 403, and 429 with status only and one fetch each', async () => {
  for (const status of [401, 403, 429]) {
    let canceled = 0;
    let calls = 0;
    const body = new ReadableStream({
      start(controller) { controller.enqueue(Buffer.from('private upstream payload')); },
      cancel() { canceled++; },
    });
    await assert.rejects(collect(async () => {
      calls++;
      return new Response(body, { status, statusText: 'private upstream status' });
    }), { code: 'GEMINI_TTS_HTTP', status, message: `Gemini TTS HTTP ${status}` });
    assert.equal(calls, 1);
    assert.equal(canceled, 1);
  }
});

test('rejects incorrect content type and sanitizes fetch and body failures', async () => {
  await assert.rejects(collect(async () => new Response('private upstream payload')), {
    code: 'GEMINI_TTS_MALFORMED', message: 'Gemini TTS expected an SSE response body',
  });
  const brokenBody = bodyResponse(new ReadableStream({
    start(controller) { controller.error(new Error('private body failure')); },
  }));
  for (const fetchImpl of [
    async () => { throw new Error('private fetch failure'); },
    async () => brokenBody,
  ]) {
    await assert.rejects(collect(fetchImpl), (error) => {
      assert.equal(error.code, 'GEMINI_TTS_TRANSPORT');
      assert.doesNotMatch(error.message, /private/);
      assert.equal(error.cause, undefined);
      return true;
    });
  }
});

test('rejects malformed SSE and incompatible audio without returning upstream data', async () => {
  const malformed = [
    'event: step.delta\ndata: {private malformed data}\n\n',
    'event: step.delta\ndata: {"event_type":"interaction.completed"}\n\n',
    'event: error\ndata: []\n\n',
    event('step.delta', { delta: { type: 'audio', data: 'invalid private bytes' } }),
    event('step.delta', { delta: { type: 'audio', uri: 'private audio locator' } }),
    audio([1, 0], { mime_type: 'audio/wav' }),
    audio([1, 0], { sample_rate: 16000 }),
    audio([1, 0], { channels: 2 }),
  ];
  for (const sse of malformed) {
    await assert.rejects(collect(async () => fixture(sse + completion())), (error) => {
      assert.equal(error.code, 'GEMINI_TTS_MALFORMED');
      assert.doesNotMatch(error.message, /private/);
      assert.equal(error.cause, undefined);
      return true;
    });
  }
  await assert.rejects(collect(async () => bodyResponse(Uint8Array.of(0xff))), {
    code: 'GEMINI_TTS_MALFORMED', message: 'Gemini TTS invalid SSE text',
  });
});

test('requires successful completion with a nonempty PCM stream', async () => {
  const partial = audio([1, 0]);
  const terminalFailures = [
    partial,
    partial + 'event: done\ndata: [DONE]\n\n',
    partial + completion().trimEnd(),
    partial + completion('failed'),
    partial + completion('incomplete'),
    partial + completion('requires_action'),
    partial + event('interaction.status_update', { status: 'cancelled' }),
    partial + event('error', { error: { code: 'private', message: 'private upstream error' } }),
    completion(),
    audio([1]) + completion(),
  ];
  for (const sse of terminalFailures) {
    await assert.rejects(collect(async () => fixture(sse)), (error) => {
      assert.equal(error.code, 'GEMINI_TTS_TERMINAL');
      assert.doesNotMatch(error.message, /private/);
      return true;
    });
  }
});

test('pre-aborted signal prevents fetch and sanitizes the caller abort reason', async () => {
  let calls = 0;
  const signal = AbortSignal.abort(new Error('private abort reason'));
  await assert.rejects(collect(async () => { calls++; }, { signal }), {
    name: 'AbortError', message: 'Gemini TTS aborted',
  });
  assert.equal(calls, 0);
});

test('abort cancels a stalled body read and releases the lock', async () => {
  const controller = new AbortController();
  let canceled = 0;
  let readStarted;
  const pendingRead = new Promise((resolve) => { readStarted = resolve; });
  const response = bodyResponse(new ReadableStream({
    start(stream) { stream.enqueue(Buffer.from(audio([1, 0]))); },
    pull() { readStarted(); },
    cancel() { canceled++; },
  }, { highWaterMark: 0 }));
  const iterator = streamGeminiTts({ ...options, signal: controller.signal, fetchImpl: async () => response });
  assert.deepEqual(await iterator.next(), { done: false, value: Buffer.from([1, 0]) });
  const next = iterator.next();
  await pendingRead;
  controller.abort(new Error('private abort reason'));
  await assert.rejects(next, { name: 'AbortError', message: 'Gemini TTS aborted' });
  assert.equal(canceled, 1);
  assert.equal(response.body.locked, false);
});

test('closing the consumer early cancels the body and releases the lock', async () => {
  let canceled = 0;
  const response = fixture(audio([1, 0]), { onCancel: () => { canceled++; } });
  for await (const chunk of streamGeminiTts({ ...options, fetchImpl: async () => response })) {
    assert.deepEqual(chunk, Buffer.from([1, 0]));
    break;
  }
  assert.equal(canceled, 1);
  assert.equal(response.body.locked, false);
});
