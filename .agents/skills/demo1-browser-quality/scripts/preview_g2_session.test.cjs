'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const {createBridge} = require('./preview-g2-live.cjs');
const {EventEmitter} = require('node:events');
const {createClient} = require('../../../../main/resources/static/assets/g2-display/g2-core.js');

const final = {
  type: 'final', data: '정답은 43입니다.', sessionId: 99,
  modelUsed: 'gpt-6-luna', observedModel: 'gpt-6-luna', observedProvider: 'chatgpt_oauth', fallbackCount: 0
};
const headers = {'content-type': 'text/event-stream; charset=utf-8'};
const event = (name, data) => `event: ${name}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`;

test('continues the same chat when the server keeps its cookie without reissuing it', async t => {
  const page = new EventEmitter();
  const frame = {url: () => 'https://g2-preview.invalid/assets/g2-display/index.html',
    locator: () => ({inputValue: async () => 'OFF'})};
  page.mainFrame = () => frame;
  const bridge = createBridge(page);
  const state = {chat: 0};
  const owner = 'ownerKey=00000000-0000-4000-8000-000000000002';
  let count = 0;
  t.mock.method(globalThis, 'fetch', async (_url, init) => {
    count++;
    const body = JSON.parse(init.body);
    assert.equal(init.headers.cookie, count === 1 ? undefined : owner);
    assert.equal(body.sessionId, count === 1 ? null : 99);
    const responseHeaders = count === 1 ? {...headers, 'set-cookie': owner + '; HttpOnly'} : headers;
    return new Response(event('final', final), {headers: responseHeaders});
  });
  const send = sessionId => bridge({
    request: () => ({frame: () => frame, postDataJSON: () => ({message: 'example', sessionId})}),
    fulfill: response => assert.equal(response.json.sessionId, 1)
  }, state);
  await send(null);
  await send(1);
  await send(1);
  assert.equal(state.last.priorTurns, 2);
});

test('a failed follow-up can be submitted again with the same preview session', async t => {
  const page = new EventEmitter();
  const frame = {
    url: () => 'https://g2-preview.invalid/assets/g2-display/index.html',
    locator: () => ({inputValue: async () => 'OFF'})
  };
  page.mainFrame = () => frame;
  const bridge = createBridge(page);
  const state = {chat: 0};
  const owner = 'ownerKey=00000000-0000-4000-8000-000000000003';
  const sends = [];
  t.mock.method(globalThis, 'fetch', async (_url, init) => {
    sends.push({sessionId: JSON.parse(init.body).sessionId, owner: init.headers.cookie});
    if (sends.length === 2) return new Response(event('error', {data: 'run_active'}), {headers});
    if (sends.length === 4) return new Response(null, {status: 409});
    const responseHeaders = sends.length === 1 ? {...headers, 'set-cookie': owner} : headers;
    return new Response(event('final', final), {headers: responseHeaders});
  });
  const fetchImpl = async (_url, init) => {
    let reply;
    await bridge({
      request: () => ({frame: () => frame, postDataJSON: () => JSON.parse(init.body)}),
      fulfill: response => { reply = Response.json(response.json, response); }
    }, state);
    return reply;
  };
  const client = createClient({fetchImpl});
  client.setMessage('first');
  await client.submit();
  assert.equal(client.state.phase, 'RESULT');
  client.setMessage('first follow-up');
  await client.submit();
  assert.equal(client.state.error.code, 'request-failed');
  assert.equal(sends.length, 2);
  await client.submit();
  assert.equal(client.state.phase, 'RESULT');
  assert.equal(client.state.sessionId, 1);
  client.setMessage('second follow-up');
  await client.submit();
  assert.equal(client.state.error.code, 'request-conflict');
  assert.equal(sends.length, 4);
  await client.submit();
  assert.equal(client.state.phase, 'RESULT');
  assert.equal(client.state.sessionId, 1);
  assert.deepEqual(sends.map(send => send.sessionId), [null, 99, 99, 99, 99]);
  assert.deepEqual(sends.map(send => send.owner), [undefined, owner, owner, owner, owner]);
});
