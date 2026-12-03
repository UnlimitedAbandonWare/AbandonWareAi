'use strict';

const assert = require('node:assert/strict');
const { randomBytes, randomUUID } = require('node:crypto');
const { EventEmitter, on } = require('node:events');
const { existsSync, readdirSync } = require('node:fs');
const { copyFile, mkdtemp, rmdir, unlink } = require('node:fs/promises');
const { createRequire } = require('node:module');
const path = require('node:path');
const test = require('node:test');
const { pathToFileURL } = require('node:url');

const project = path.resolve(__dirname, '../../..');
const runtimeRoot = path.join(project, 'var/codex-runtime/soniox-sidecar');
const source = path.join(project, 'main/resources/soniox-sidecar');
const runtime = existsSync(runtimeRoot) && readdirSync(runtimeRoot, { withFileTypes: true })
  .filter(entry => entry.isDirectory() && /^[a-f0-9]{24}$/.test(entry.name))
  .map(entry => path.join(runtimeRoot, entry.name))
  .find(dir => ['ws', '@soniox/node'].every(dep => existsSync(path.join(dir, 'node_modules', dep, 'package.json'))));
const integrationSkip = runtime ? false : 'No prepared Soniox sidecar runtime with ws and @soniox/node';
const frame = seq => JSON.stringify({ seq, pcm: Buffer.alloc(640).toString('base64') });
const token = (text, is_final) => ({ text, is_final });

async function loadServerModule(t) {
  const staged = await mkdtemp(path.join(runtime, 'v6-test-'));
  const files = ['server.mjs', 'session.mjs'];
  t.after(async () => {
    for (const name of files) {
      await unlink(path.join(staged, name)).catch(error => { if (error.code !== 'ENOENT') throw error; });
    }
    await rmdir(staged);
  });
  for (const name of files) await copyFile(path.join(source, name), path.join(staged, name));
  const serverUrl = pathToFileURL(path.join(staged, 'server.mjs'));
  const { startServer } = await import(serverUrl.href);
  const WebSocket = createRequire(serverUrl)('ws');
  return { startServer, WebSocket };
}

async function receiveType(receive, type) {
  for (;;) {
    const message = await receive();
    if (message.type === type) return message;
  }
}

async function sessionFixture(t, model) {
  const { createSession } = await import(pathToFileURL(path.join(source, 'session.mjs')).href);
  const sdk = new EventEmitter();
  const events = [], failures = [], audio = [];
  sdk.connect = async () => {};
  sdk.sendAudio = pcm => audio.push(pcm.length);
  sdk.finish = async () => sdk.emit('finished');
  sdk.close = () => {};
  const session = createSession({ sdk, model, emit: event => events.push(event), fail: reason => failures.push(reason) });
  t.after(() => session.close());
  await session.start();
  return { sdk, session, events, failures, audio };
}

for (const model of ['stt-rt-v6', 'stt-rt-v5']) {
  test('websocket ' + model + ' carries partial and final transcripts through finish', {
    timeout: 5000,
    skip: integrationSkip
  }, async t => {
    const { startServer, WebSocket } = await loadServerModule(t);
    const bearerSeed = randomBytes(32).toString('hex');
    let sdkOptions;
    const sdk = new EventEmitter();
    sdk.connect = async () => {};
    sdk.sendAudio = () => {};
    sdk.finish = async () => sdk.emit('finished');
    sdk.close = () => {};
    const client = { realtime: { stt(options) { sdkOptions = options; return sdk; } } };
    const server = await startServer({ bearerSeed, credential: randomUUID(), model, client });
    t.after(() => server.close());
    const ws = new WebSocket('ws://127.0.0.1:' + server.port + '/stream', {
      headers: { Authorization: 'Bearer ' + bearerSeed, 'X-Soniox-Language': 'ko' }
    });
    const messages = on(ws, 'message');
    const receive = async () => JSON.parse((await messages.next()).value[0]);
    const closed = new Promise(resolve => ws.once('close', (...details) => resolve(details)));
    try {
      const ready = await receiveType(receive, 'ready');
      assert.equal(ready.runtime.model, model);
      assert.equal(ready.runtime.modelEvidence, 'configured_provider_model');
      assert.equal(sdkOptions.model, model);
      assert.deepEqual(sdkOptions.language_hints, ['ko']);
      ws.send(frame(27));
      assert.deepEqual(await receiveType(receive, 'ack'), { type: 'ack', seq: 27, scope: 'node_sdk_accepted', queueLength: 0 });
      sdk.emit('result', { tokens: [token('hello', true), token(' draft', false)] });
      const partialTranscript = await receiveType(receive, 'transcript');
      assert.equal(partialTranscript.text, 'hello draft');
      assert.equal(partialTranscript.final, false);
      assert.equal(partialTranscript.runtime.model, model);
      ws.send(JSON.stringify({ type: 'finish' }));
      const finished = await receiveType(receive, 'finished');
      assert.equal(finished.reason, 'finished');
      assert.equal(finished.runtime.model, model);
      assert.equal(finished.runtime.modelEvidence, 'configured_provider_model');
      const [status, reason] = await closed;
      assert.equal(status, 1000);
      assert.equal(reason.toString(), 'finished');
    } finally {
      await messages.return();
      ws.terminate();
    }
  });
}

for (const [model, markers] of [
  ['stt-rt-v6', ['<end>', '<fin>']],
  ['stt-rt-v5', ['<fin>', '<end>']]
]) {
  test(model + ' final ' + markers.join('/') + ' tokens close utterances after partial transcripts', async t => {
    const { sdk, events, failures } = await sessionFixture(t, model);
    sdk.emit('result', { tokens: [token('hello', true), token(' draft', false)] });
    sdk.emit('result', { tokens: [token(markers[0], true)] });
    sdk.emit('result', { tokens: [token('next', true), token(' part', false)] });
    sdk.emit('result', { tokens: [token(markers[1], true)] });
    const transcripts = events.filter(event => event.type === 'transcript');
    assert.deepEqual(transcripts.map(({ text, final, utteranceId }) => [text, final, utteranceId]), [
      ['hello draft', false, 'sx-0'], ['hello', true, 'sx-0'],
      ['next part', false, 'sx-1'], ['next', true, 'sx-1']
    ]);
    for (const transcript of transcripts) {
      assert.equal(transcript.runtime.model, model);
      assert.equal(transcript.runtime.modelEvidence, 'configured_provider_model');
    }
    assert.deepEqual(failures, []);
  });
}

test('finish flushes stable text without trusting provider-observed model fields', async t => {
  const { sdk, session, events, failures } = await sessionFixture(t, 'stt-rt-v6');
  sdk.emit('result', { tokens: [token('done', true), token(' draft', false)], raw: { model: 'provider-observed-model' } });
  await session.finish();
  assert.deepEqual(events.filter(event => event.type === 'transcript').map(({ text, final, utteranceId }) => [text, final, utteranceId]), [
    ['done draft', false, 'sx-0'], ['done', true, 'sx-0']
  ]);
  assert.equal(events.at(-1).type, 'finished');
  for (const { runtime } of events) {
    assert.equal(runtime.model, 'stt-rt-v6');
    assert.equal(runtime.modelEvidence, 'configured_provider_model');
  }
  assert.deepEqual(failures, []);
});

test('provider disconnect surfaces ASR_PROVIDER_DISCONNECTED', async t => {
  const { sdk, events, failures } = await sessionFixture(t, 'stt-rt-v6');
  sdk.emit('disconnected');
  assert.deepEqual(failures, ['ASR_PROVIDER_DISCONNECTED']);
  assert.equal(events.some(event => event.type === 'finished'), false);
});

for (const [name, cause, expected] of [
  ['auth', { raw: { error_code: 401, error_type: 'invalid_api_key' } }, 'ASR_AUTH_FAILED'],
  ['quota', { raw: { error_code: 402, error_type: 'quota_exceeded' } }, 'ASR_QUOTA_EXCEEDED'],
  ['rate limit', { raw: { error_code: 429, error_type: 'rate_limit_exceeded' } }, 'ASR_RATE_LIMITED'],
  ['invalid model', { raw: { error_code: 400, error_type: 'invalid_model' } }, 'ASR_AUDIO_FORMAT_INVALID'],
  ['forbidden status', { statusCode: 403 }, 'ASR_AUTH_FAILED'],
  ['unknown provider failure', {}, 'ASR_PROVIDER_FAILED']
]) {
  test('maps provider ' + name + ' error to ' + expected, async t => {
    const { sdk, failures } = await sessionFixture(t, 'stt-rt-v6');
    sdk.emit('error', cause);
    assert.deepEqual(failures, [expected]);
  });
}

test('maps error frames inside provider results to bounded error codes', async t => {
  const { sdk, failures } = await sessionFixture(t, 'stt-rt-v5');
  sdk.emit('result', { raw: { error_code: 429, error_type: 'rate_limit_exceeded' }, tokens: [] });
  assert.deepEqual(failures, ['ASR_RATE_LIMITED']);
});
