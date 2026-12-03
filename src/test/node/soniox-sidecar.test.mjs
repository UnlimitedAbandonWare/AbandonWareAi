import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import test from 'node:test';
import { createSession } from '../../../main/resources/soniox-sidecar/session.mjs';

const pcm = Buffer.alloc(640).toString('base64');
const frame = seq => JSON.stringify({ seq, pcm });
const token = (text, is_final) => ({ text, is_final });

async function fixture(t, model) {
  const sdk = new EventEmitter();
  const events = [], failures = [], audio = [];
  sdk.connect = async () => {};
  sdk.sendAudio = pcm => audio.push(pcm.length);
  sdk.finish = async () => { sdk.emit('finished'); };
  sdk.close = () => {};
  const session = createSession({ sdk, model, emit: event => events.push(event), fail: reason => failures.push(reason) });
  t.after(() => session.close());
  await session.start();
  return { sdk, session, events, failures, audio };
}

test('a new session ACKs buffered audio starting at a nonzero sequence', async t => {
  const { session, events, failures, audio } = await fixture(t);
  session.audio(frame(41));
  session.audio(frame(42));
  assert.deepEqual(audio, [640, 640]);
  assert.deepEqual(events.filter(event => event.type === 'ack').map(event => [event.seq, event.scope]),
    [[41, 'node_sdk_accepted'], [42, 'node_sdk_accepted']]);
  assert.deepEqual(failures, []);
});

for (const sequence of [-1, 1.5, '41', Number.MAX_SAFE_INTEGER + 1]) {
  test('rejects invalid first sequence ' + JSON.stringify(sequence), async t => {
    const { session, failures, audio } = await fixture(t);
    session.audio(frame(sequence));
    assert.deepEqual(audio, []);
    assert.deepEqual(failures, ['ASR_PROTOCOL_FAILED']);
  });
}

for (const sequence of [40, 41, 43]) {
  test('rejects sequence ' + sequence + ' after accepting 41', async t => {
    const { session, failures, audio } = await fixture(t);
    session.audio(frame(41));
    session.audio(frame(sequence));
    assert.deepEqual(audio, [640]);
    assert.deepEqual(failures, ['ASR_PROTOCOL_FAILED']);
  });
}

test('only final endpoint markers commit an utterance and finished flushes stable text', async t => {
  const { sdk, session, events, failures } = await fixture(t, 'stt-rt-v6');
  sdk.emit('result', { tokens: [token('안녕', true), token('<fin>', false)] });
  sdk.emit('result', { tokens: [token('<fin>', true)] });
  sdk.emit('result', { tokens: [token('hello', true), token('<end>', false)] });
  sdk.emit('result', { tokens: [token('<end>', true)] });
  sdk.emit('result', { tokens: [token('done', true), token(' draft', false)] });
  await session.finish();
  assert.deepEqual(events.filter(event => event.type === 'transcript').map(({ text, final, utteranceId }) => [text, final, utteranceId]), [
    ['안녕', false, 'sx-0'], ['안녕', true, 'sx-0'],
    ['hello', false, 'sx-1'], ['hello', true, 'sx-1'],
    ['done draft', false, 'sx-2'], ['done', true, 'sx-2']
  ]);
  assert.equal(events.at(-1).type, 'finished');
  assert.deepEqual(failures, []);
});

test('runtime carries the configured model through ready, progress, transcript and finish', async t => {
  const { sdk, session, events } = await fixture(t, 'stt-rt-v6');
  sdk.emit('result', { tokens: [token('hello', true)], raw: { model: 'untrusted-model-field' } });
  await session.finish();
  assert.deepEqual(events.map(event => event.type), ['ready', 'progress', 'transcript', 'transcript', 'finished']);
  for (const { runtime } of events) {
    assert.equal(runtime.model, 'stt-rt-v6');
    assert.equal(runtime.modelEvidence, 'configured_provider_model');
  }
});

for (const model of [undefined, 6, ' ', 'invalid model']) {
  test('omits model evidence for configuration ' + JSON.stringify(model), async t => {
    const { events } = await fixture(t, model);
    assert.equal(Object.hasOwn(events[0].runtime, 'model'), false);
    assert.equal(Object.hasOwn(events[0].runtime, 'modelEvidence'), false);
  });
}
