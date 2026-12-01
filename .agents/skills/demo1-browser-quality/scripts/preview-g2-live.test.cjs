'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {readAnswer, requestBody, createBridge} = require('./preview-g2-live.cjs');
const {EventEmitter} = require('node:events');

const final = {
  type: 'final', data: '정답은 43입니다.', sessionId: 99,
  modelUsed: 'gpt-6-luna', observedModel: 'gpt-6-luna', observedProvider: 'chatgpt_oauth', fallbackCount: 0
};
const headers = {'content-type': 'text/event-stream; charset=utf-8'};
const event = (name, data) => `event: ${name}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;

test('accepts a split SSE final and ignores a preceding partial token', async () => {
  const bytes = new TextEncoder().encode(event('token', {data: 'partial'}) + event('final', final));
  const body = new ReadableStream({start(controller) {
    for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
    controller.close();
  }});
  assert.deepEqual(await readAnswer(new Response(body, {headers})),
    {content: final.data, sessionId: 99, model: 'gpt-6-luna', provider: 'chatgpt_oauth', evidenceCount: 0, sources: []});
});

test('rejects early errors, empty and absent finals, substitutions, and incomplete generation', async () => {
  const cases = [
    [event('error', {}) + event('final', final), 'upstream_error'],
    [event('final', final) + event('error', {}), 'upstream_error'],
    [event('final', final) + event('final', final), 'duplicate_final'],
    [event('token', {data: 'partial'}), 'missing_final'],
    [event('final', {...final, data: ' '}), 'missing_or_incomplete_answer'],
    [event('final', {...final, observedModel: undefined}), 'luna_not_observed'],
    [event('final', {...final, observedModel: 'gpt-6.2-sol'}), 'luna_not_observed'],
    [event('final', {...final, fallbackCount: 1}), 'luna_not_observed'],
    [event('final', {...final, generationTermination: {status: 'incomplete'}}), 'missing_or_incomplete_answer']
  ];
  for (const [body, reason] of cases) {
    await assert.rejects(readAnswer(new Response(body, {headers})), {reason});
  }
  for (const status of [401, 403, 429]) {
    await assert.rejects(readAnswer(new Response(null, {status})), {status, reason: 'upstream_http_' + status});
  }
});

test('isolates model, search choice and server session identity', () => {
  assert.deepEqual(requestBody('new question', null, 'OFF'), {
    message: 'new question', sessionId: null, model: 'chatgpt-oauth:gpt-6-luna', modelSelectionMode: 'strict',
    strictModelSelection: true, searchMode: 'OFF', useWebSearch: false, useRag: false, memoryMode: 'hybrid'
  });
  assert.equal(requestBody('new question', 99, 'AUTO').useWebSearch, true);
  assert.equal(requestBody('new question', 99, 'FORCE_LIGHT').useWebSearch, true);
});

test('accepts only a proven same-session history answer without weakening Luna proof', async () => {
  const history = {type: 'final', data: '직전 질문을 찾았습니다.', modelUsed: 'history:fallback:recent', sessionId: 99};
  const result = data => new Response(event('final', data), {headers});
  const accepted = await readAnswer(result(history), 99);
  assert.equal(accepted.content, history.data);
  assert.equal(accepted.answerOrigin, 'session_history');
  assert.equal(accepted.model, undefined);
  assert.equal(accepted.provider, undefined);
  await assert.rejects(readAnswer(result(history)), {reason: 'luna_not_observed'});
  await assert.rejects(readAnswer(result(history), 100), {reason: 'luna_not_observed'});
  await assert.rejects(readAnswer(result({...history, observedModel: 'gpt-6.2-sol'}), 99), {reason: 'luna_not_observed'});
  await assert.rejects(readAnswer(result({...history, fallbackCount: 1}), 99), {reason: 'luna_not_observed'});
  const contradictory = {...history, observedModel: final.observedModel,
    observedProvider: final.observedProvider, fallbackCount: final.fallbackCount};
  await assert.rejects(readAnswer(result(contradictory), 99), {reason: 'luna_not_observed'});
  await assert.rejects(readAnswer(result(contradictory)), {reason: 'luna_not_observed'});
});

test('uses only the isolated loopback owner and preserves delivered turns', async t => {
  const page = new EventEmitter();
  const frame = {url: () => 'https://g2-preview.invalid/assets/g2-display/index.html',
    locator: () => ({inputValue: async () => 'OFF'})};
  page.mainFrame = () => frame;
  const live = createBridge(page);
  const state = {chat: 0};
  const owner = 'ownerKey=00000000-0000-4000-8000-000000000001';
  const mock = t.mock.method(globalThis, 'fetch', async (url, init) => {
    assert.equal(url, 'http://127.0.0.1:18180/api/chat/stream');
    assert.equal(init.redirect, 'error');
    assert.equal(init.headers.authorization, undefined);
    assert.equal(init.headers.origin, undefined);
    return new Response(event('final', final), {headers: {...headers, 'set-cookie': owner + '; HttpOnly'}});
  });
  const send = (sessionId, fulfill, requestFrame = frame) => live({
    request: () => ({frame: () => requestFrame, postDataJSON: () => ({message: 'example', sessionId})}),
    fulfill, abort: () => 'blocked'
  }, state);
  await send(null, response => assert.deepEqual(response, {json: {content: final.data, sessionId: 1}}));
  let attempted = 0;
  await assert.rejects(send(1, () => { attempted++; throw new Error('closed'); }), /closed/);
  assert.equal(attempted, 1);
  await send(1, response => assert.equal(response.json.sessionId, 1));
  assert.equal(await send(null, assert.fail, {...frame}), 'blocked');
  await send(null, response => assert.equal(response.json.sessionId, 2));
  const calls = mock.mock.calls.map(call => call.arguments[1]);
  assert.deepEqual(calls.map(init => init.headers.cookie), [undefined, owner, owner, undefined]);
  assert.deepEqual(calls.map(init => JSON.parse(init.body).sessionId), [null, 99, 99, null]);
});
