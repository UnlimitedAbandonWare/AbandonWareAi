// DRAFT (devin-g2g-authurl-261103g2g): /api/display/g2/auth 연동 단위 테스트.
// g2-auth-qr.js + g2-auth-qr-endpoint.patch 적용 후 `node --test src/test/js/g2-auth-qr-endpoint.test.cjs`.
const test = require('node:test');
const assert = require('node:assert/strict');
const G2AuthQr = require('../../../main/resources/static/assets/g2-display/g2-auth-qr.js');

test('authCardLines without operation asks to open the login surface', () => {
  assert.deepEqual(G2AuthQr.authCardLines({}), ['OPEN TO LOGIN', 'NO OPERATION']);
  assert.deepEqual(G2AuthQr.authCardLines(null), ['OPEN TO LOGIN', 'NO OPERATION']);
});

test('authCardLines with operation renders scan + expiry countdown', () => {
  const lines = G2AuthQr.authCardLines({ operationId: 'op-1', expiresInSec: 305 });
  assert.equal(lines[0], 'SCAN TO LOGIN');
  assert.equal(lines[1], 'EXPIRES 05:05');
});

test('authCardLines without expiry falls back to phase label', () => {
  const lines = G2AuthQr.authCardLines({ operationId: 'op-1', phase: 'CALLBACK_RECEIVED' });
  assert.equal(lines[1], 'CALLBACK RECEIVED');
});

test('fetchAuthCardState maps qrUrl and operationId', async () => {
  const body = { schemaVersion: 'awx.g2.auth-url.v1', operationId: 'abc',
    qrUrl: 'https://abandonwareai.kro.kr/api/chatgpt-oauth/recovery/operations/abc',
    surfaceUrl: 'https://abandonwareai.kro.kr/chat', phase: 'WAITING_FOR_USER', expiresInSec: 240 };
  const st = await G2AuthQr.fetchAuthCardState('http://h/', async (url, init) => {
    assert.equal(url, 'http://h/api/display/g2/auth');
    assert.equal(init.credentials, 'same-origin');
    return { ok: true, status: 200, json: async () => body };
  });
  assert.equal(st.url, body.qrUrl);
  assert.equal(st.operationId, 'abc');
  assert.deepEqual(st.lines, ['SCAN TO LOGIN', 'EXPIRES 04:00']);
});

test('fetchAuthCardState strips trailing slashes from base', async () => {
  let seen;
  await G2AuthQr.fetchAuthCardState('http://h///', async (url) => { seen = url; return { ok: false, status: 503 }; });
  assert.equal(seen, 'http://h/api/display/g2/auth');
});

test('non-ok status renders a label instead of throwing', async () => {
  const st = await G2AuthQr.fetchAuthCardState('', async () => ({ ok: false, status: 401 }));
  assert.equal(st.url, '');
  assert.deepEqual(st.lines, ['AUTH 401', 'RETRY LATER']);
  assert.equal(st.status, 401);
});

test('renderAuthCardFromEndpoint renders a scannable card for an active operation', async () => {
  const card = await G2AuthQr.renderAuthCardFromEndpoint('', {}, async () => ({
    ok: true, status: 200, json: async () => ({
      operationId: 'op-9', qrUrl: 'https://abandonwareai.kro.kr/api/chatgpt-oauth/recovery/operations/op-9',
      phase: 'WAITING_FOR_USER', expiresInSec: 300 })
  }));
  assert.equal(card.width, 576); assert.equal(card.height, 288); assert.equal(card.bpp, 4);
  assert.equal(card.meta.authState.operationId, 'op-9');
  assert.ok(card.meta.scale >= 3); // QR 스캔 하한 — authqr 레인 계약
});

test('qrUrl field never carries OAuth material (contract guard)', async () => {
  const st = await G2AuthQr.fetchAuthCardState('', async () => ({ ok: true, status: 200, json: async () => ({
    operationId: 'x', qrUrl: 'https://abandonwareai.kro.kr/api/chatgpt-oauth/recovery/operations/x' }) }));
  for (const bad of ['token', 'verifier', 'secret', 'code=', 'state=', 'client_id'])
    assert.ok(!st.url.includes(bad), bad);
});
