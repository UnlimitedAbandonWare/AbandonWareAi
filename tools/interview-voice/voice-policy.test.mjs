import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { request } from 'node:http';
import { randomBytes, randomUUID } from 'node:crypto';
import { makePrompt } from './rag.mjs';
import { createVoiceServer } from './server.mjs';

const origin = 'voice.example.invalid';
const APP_TOKEN = randomBytes(24).toString('base64url');
const RAG_TOKEN = 'awxe_' + randomBytes(24).toString('base64url');
const GEMINI_KEY = randomBytes(24).toString('base64url');
const model = 'gemini-3.8-flash-lite-tts';
const firstAction = '테스트 결과를 답변의 첫 문장에 넣으세요.';
const feedback = {
  relevance: '질문에 맞는 사례입니다.',
  star: '행동과 결과를 나눠 설명하세요.',
  next: '테스트로 무엇을 확인했나요?',
  example: '[결과]를 확인했습니다.',
};
const makeTurn = (topic = 'interview', extra = {}) => ({
  id: randomUUID(), topic, text: '어떻게 개선할까요?', concise: true,
  speak: true, voice: 'Aoede', ...extra,
});

function complete(fields) {
  return Response.json({
    object: 'chat.completion', model: 'fixture-model',
    choices: [{ finish_reason: 'stop', message: { role: 'assistant', content: JSON.stringify(fields) } }],
  });
}

async function fixture(t, { answer, ...options } = {}) {
  const server = createVoiceServer({
    env: {
      VOICE_ORIGIN: 'https://' + origin, VOICE_APP_TOKEN: APP_TOKEN,
      VOICE_RAG_ORIGIN: 'http://127.0.0.1:18180', VOICE_RAG_TOKEN: RAG_TOKEN, VOICE_GEMINI_KEY: GEMINI_KEY,
    },
    ragFetch: async () => complete(answer),
    ...options,
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => {
    server.closeAllConnections();
    return new Promise(resolve => server.close(resolve));
  });

  function post(path, token, data) {
    return new Promise((resolve, reject) => {
      const req = request({ hostname: '127.0.0.1', port: server.address().port, path, method: 'POST',
        headers: { Host: origin, Authorization: 'Bearer ' + token,
          ...(data && { 'Content-Type': 'application/json' }) } }, resp => {
        const chunks = [];
        resp.setEncoding('utf8');
        resp.on('data', chunk => chunks.push(chunk));
        resp.on('end', () => resolve({ code: resp.statusCode, body: chunks.join('') }));
        resp.on('error', reject);
      });
      req.on('error', reject);
      req.end(data ? JSON.stringify(data) : undefined);
    });
  }

  return {
    async session() {
      const { code, body } = await post('/api/session', APP_TOKEN);
      assert.equal(code, 201);
      return JSON.parse(body);
    },
    async turn(session, body) {
      const { code, body: wire } = await post('/api/turn', session, body);
      assert.equal(code, 200);
      return wire.trimEnd().split('\n\n').map(frame => {
        const [kind, data] = frame.split('\n');
        return [kind.slice(7), JSON.parse(data.slice(6))];
      });
    },
  };
}

test('Korean prompts shape the first action by topic and keep the extended formats', () => {
  const prompts = Object.fromEntries(['interview', 'development', 'bicycle'].map(topic =>
    [topic, makePrompt(makeTurn(topic))]));
  assert.match(prompts.interview, /관련성.*STAR.*다음 연습 질문/);
  assert.match(prompts.interview, /가장 먼저 고칠 점/);
  assert.match(prompts.development, /다음 구현·확인 작업/);
  assert.match(prompts.bicycle, /지금 할 수 있는 조치/);
  assert.match(prompts.bicycle, /자전거 상태나 조건이 불확실하면 확인할 항목/);
  assert.doesNotMatch(prompts.bicycle, /STAR/);
  for (const topic of ['interview', 'bicycle']) {
    assert.match(prompts[topic], /reply의 첫 문장은/);
    assert.match(prompts[topic], /110자 이하/);
    assert.match(prompts[topic], /사용자 입력 "어떻게 개선할까요\?"/);
    const extended = makePrompt(makeTurn(topic, { concise: false }));
    assert.match(extended, /최대 네 개/);
    assert.doesNotMatch(extended, /110자 이하/);
  }
  assert.doesNotMatch(prompts.development, /110자 이하/);
  assert.doesNotMatch(makePrompt(makeTurn('bicycle', { speak: false })), /110자 이하/);
});

test('compact interview and bicycle send one confirmed sentence while SSE retains the full answer', async t => {
  for (const [topic, action, fields] of [
    ['interview', firstAction, feedback],
    ['bicycle', '주행 전에 타이어 공기압을 확인하세요.', {}],
  ]) {
    const reply = action + ' 확인 항목이 더 있습니다.';
    const spoken = [];
    const app = await fixture(t, {
      answer: { reply, ...fields },
      streamTts: async function* ({ text, voice }) {
        spoken.push({ text, voice });
        yield Buffer.from([0, 1]);
      },
    });
    const { session } = await app.session();
    const events = await app.turn(session, makeTurn(topic));
    assert.deepEqual(events, [
      ['answer', { reply, ...fields, model: 'fixture-model', evidenceCount: null }],
      ['audio', { seq: 0, pcm: 'AAE=' }],
      ['done', {}],
    ]);
    assert.deepEqual(spoken, [{ text: action, voice: 'Aoede' }]);
  }
});

test('compact speech leaves validated feedback visible when the reply starts with an unsafe sentence', async t => {
  const tooLong = '가'.repeat(110) + '.';
  for (const reply of ['검색 중입니다. ' + firstAction, '검색 중. ' + firstAction,
    '추론: ' + firstAction, tooLong, firstAction.slice(0, -1)]) {
    let calls = 0;
    const app = await fixture(t, { answer: { reply, ...feedback },
      streamTts: async function* () { calls++; } });
    const { session } = await app.session();
    const events = await app.turn(session, makeTurn());
    assert.deepEqual(events, [
      ['answer', { reply, ...feedback, model: 'fixture-model', evidenceCount: null }],
      ['error', { code: 'tts_no_safe_sentence' }],
    ]);
    assert.equal(calls, 0);
  }
});

test('production TTS makes one request with the selected model and key for each terminal HTTP failure', async t => {
  let status;
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push({ url, payload: JSON.parse(init.body), sameKey: init.headers['x-goog-api-key'] === GEMINI_KEY });
    return new Response(null, { status });
  });
  const app = await fixture(t, { answer: { reply: firstAction + ' 보충 설명입니다.', ...feedback } });
  const { session } = await app.session();
  for (const code of [401, 403, 429]) {
    status = code;
    calls.length = 0;
    const rows = await app.turn(session, makeTurn('interview', { concise: false }));
    assert.deepEqual(rows.map(([kind]) => kind), ['answer', 'error']);
    assert.deepEqual(rows[1][1], { code: 'tts_http_' + code });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].sameKey, true);
    assert.equal(calls[0].payload.model, model);
    assert.equal(calls[0].payload.store, false);
  }
});

test('production session status quotes the published rates on both sides of the KST boundary', async t => {
  let now = Date.parse('2026-12-31T23:59:59.999+09:00');
  const app = await fixture(t, { now: () => now });
  for (const priceUsdPerMillion of [{ input: 0.5, output: 6 }, { input: 1, output: 12 }, { input: 1, output: 12 }]) {
    const { availability, status } = await app.session();
    assert.equal(availability.ragBarrier, 'full_answer');
    assert.deepEqual(status.ttsPolicy, { model, billing: 'google-project', priceUsdPerMillion });
    now += 1;
  }
});
