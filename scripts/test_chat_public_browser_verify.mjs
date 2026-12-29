// Fixture test for chat_public_browser_verify.mjs. Starts a local Node
// http.Server on 127.0.0.1:<ephemeral> and verifies both PASS detection and
// FAIL detection (stale asset sha, console/page errors, same-origin 4xx,
// missing DOM). Boot-jar path is exercised via a synthetic stored-ZIP built
// in-process (crc32 + local headers + central directory + EOCD).
// Run: node scripts/test_chat_public_browser_verify.mjs  -> exit 0 on all PASS.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { test as nodeTest } from 'node:test';
import {
  ROOT, validateTarget, validateOutPath, parseArgs, sha256,
  readZipEntries, zipEntryBytes, expectedAssetsFromJar, verifyChatPage,
  compareServedAssetSha, finalTraceSignals, traceAttentionExpected, traceDefaultOpenExpected, traceExecutionFactsMatch,
} from './chat_public_browser_verify.mjs';

const SELF_TEST_DIR = path.join('var', 'chat-browser-verify', 'self-test');
const JS_BYTES = Buffer.from('/* fixture chat.js v1 */\nwindow.__fixtureChat = 1;\n');
const CSS_BYTES = Buffer.from('/* fixture chat-style.css */\n.composer{display:flex}\n');
const OTHER_JS = Buffer.from('/* fixture extra.js */\nwindow.__fixtureExtra = 1;\n');

const results = [];
async function test(name, fn) {
  try { await fn(); results.push(['PASS', name, '']); }
  catch (e) { results.push(['FAIL', name, String(e && e.message || e).slice(0, 160)]); }
}

function chatHtml({ extraHead = '', inline = '' } = {}) {
  return `<!doctype html><html><head><meta charset="utf-8"><title>fixture</title>
<link rel="stylesheet" href="/css/chat-style.css?v=fixture">
<script defer src="/js/chat.js?v=fixture"></script>${extraHead}</head><body>
<div id="chatWindow" role="log" aria-live="polite"></div>
<form id="chatForm" class="composer" method="post" action="/api/chat">
<textarea id="messageInput" name="message" rows="1"></textarea>
<div class="composer-submit"><button id="sendBtn" class="primary" type="button">send</button></div>
</form>${inline}</body></html>`;
}

const FAVICON = Buffer.from([0, 0, 1, 0, 0, 0]);

function startFixture(routes) {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://127.0.0.1');
    const p = url.pathname;
    const hit = p === '/favicon.ico' && routes[p] == null ? FAVICON : routes[p + url.search] ?? routes[p];
    if (hit == null) { res.writeHead(404); res.end('nf'); return; }
    res.writeHead(200, { 'content-type': p === '/chat' ? 'text/html' : p.endsWith('.css') ? 'text/css' : 'application/javascript' });
    res.end(hit);
  });
  return new Promise(resolve => server.listen(0, '127.0.0.1',
    () => resolve({ server, base: `http://127.0.0.1:${server.address().port}/chat` })));
}

// Stored-method ZIP writer (no compression) for boot-jar fixtures.
const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? (0xedb88320 ^ (c >>> 1)) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();
function crc32(buf) {
  let c = 0xffffffff;
  for (const b of buf) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function makeZip(entries) {
  const locals = [], centrals = [];
  let offset = 0;
  for (const [name, data] of entries) {
    const nb = Buffer.from(name, 'utf8'), crc = crc32(data);
    const lh = Buffer.alloc(30);
    lh.writeUInt32LE(0x04034b50, 0); lh.writeUInt16LE(20, 4); lh.writeUInt16LE(0, 8);
    lh.writeUInt32LE(crc, 14); lh.writeUInt32LE(data.length, 18); lh.writeUInt32LE(data.length, 22);
    lh.writeUInt16LE(nb.length, 26);
    locals.push(lh, nb, data);
    const ch = Buffer.alloc(46);
    ch.writeUInt32LE(0x02014b50, 0); ch.writeUInt16LE(20, 4); ch.writeUInt16LE(20, 6);
    ch.writeUInt32LE(crc, 16); ch.writeUInt32LE(data.length, 20); ch.writeUInt32LE(data.length, 24);
    ch.writeUInt16LE(nb.length, 28); ch.writeUInt32LE(offset, 42);
    centrals.push(ch, nb);
    offset += 30 + nb.length + data.length;
  }
  const cdir = Buffer.concat(centrals), eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0); eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10); eocd.writeUInt32LE(cdir.length, 12); eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, cdir, eocd]);
}

function optsFor(base, extra = {}) {
  return { target: validateTarget(base), outPath: validateOutPath(path.join(SELF_TEST_DIR, 'report.json')),
    screenshot: false, chatSmoke: false, timeoutMs: 20000, smokeTimeoutMs: 30000, ...extra };
}

await test('session options stay within repository var and CDP is loopback-only', () => {
  const args = ['--url', 'http://127.0.0.1:18180/chat', '--out', path.join(SELF_TEST_DIR, 'report.json')];
  const profile = path.join('var', 'operator-fixture-profile');
  assert.equal(parseArgs([...args, '--user-data-dir', profile, '--browser-channel', 'chrome']).userDataDir,
    path.join(ROOT, profile));
  assert.equal(parseArgs([...args, '--cdp-url', 'http://127.0.0.1:9222']).cdpUrl, 'http://127.0.0.1:9222');
  assert.throws(() => parseArgs([...args, '--cdp-url', 'http://example.com:9222']), /cdp_url/);
  assert.throws(() => parseArgs([...args, '--cdp-url', 'http://127.0.0.1:9222/devtools']), /cdp_url/);
  assert.throws(() => parseArgs([...args, '--user-data-dir', 'var/a/../fixture']), /user_data_dir/);
  assert.throws(() => parseArgs([...args, '--storage-state', 'var/../fixture.json']), /storage_state/);
  assert.throws(() => parseArgs([...args, '--cdp-url', 'http://127.0.0.1:9222', '--user-data-dir', profile]), /conflict/);
  assert.throws(() => parseArgs([...args, '--browser-channel', 'firefox']), /browser_channel/);
  assert.throws(() => parseArgs([...args, '--require-operator-auth']), /operator_auth_not_configured/);
  assert.equal(parseArgs([...args, '--require-operator-auth', '--user-data-dir', profile]).requireOperatorAuth, true);
});

await test('reused contexts classify login redirects and 401/403 without exposing URLs', async () => {
  for (const [status, finalPath] of [[401, '/chat'], [403, '/chat'], [200, '/login?token=fixture-marker']]) {
    const target = 'http://127.0.0.1:18180/chat';
    const page = { on() {}, goto: async () => ({ status: () => status }),
      url: () => new URL(finalPath, target).href, close: async () => {} };
    const context = { newPage: async () => page };
    let closed = false;
    const chromium = { connectOverCDP: async () => ({
      contexts: () => [context], close: async () => { closed = true; },
    }) };
    const report = await verifyChatPage(optsFor(target, { cdpUrl: 'http://127.0.0.1:9222' }), { chromium });
    assert.deepEqual(report.operatorAuth, {
      status: 'REAUTH_REQUIRED', mode: 'cdp', sessionReused: true, nonAdmin: true,
    });
    assert.equal(report.verdict, 'FAIL');
    assert.equal(closed, true);
    assert(!JSON.stringify(report).includes('fixture-marker'));
  }
});

await test('fresh and restored disclosure is independent of search attention', async () => {
  assert.equal(traceAttentionExpected({ facts: { ragUsed: false } }), false);
  assert.equal(traceAttentionExpected({ facts: {}, searches: [{ outcome: 'HTTP_503' }] }), true);
  assert.equal(traceAttentionExpected({ facts: {}, searches: [{ status: 'TIMEOUT' }] }), true);
  for (const outcome of ['ZERO', 'NOT_RUN', 'DISABLED', 'HTTP_200', 'HTTP_503_DETAIL']) {
    assert.equal(traceAttentionExpected({ facts: {}, searches: [{ outcome }] }), false, outcome);
  }
  assert.equal(traceAttentionExpected({ facts: { 'finalAnswer.presentationHeld': true } }), true);
  assert.equal(traceDefaultOpenExpected(), true);
  assert.equal(traceDefaultOpenExpected({ restored: true }), false);
});

await test('live attention distinguishes provider, method and internal wait failures', async () => {
  const opens = row => traceAttentionExpected({ facts: {}, searches: [row] });
  assert.equal(opens({ receiptKind: 'provider_wire', outcome: 'TIMEOUT' }), true);
  assert.equal(opens({ receiptKind: 'provider_search_method', failureReason: 'PARSE_ERROR' }), true);
  assert.equal(opens({ receiptKind: 'adapter_method', failureReason: 'TIMEOUT_OR_BUDGET' }), true);
  for (const receiptKind of ['codex_native', 'await', 'cache', 'filter', 'adapter_method']) {
    assert.equal(opens({ receiptKind, outcome: 'TIMEOUT' }), false, receiptKind);
  }
  assert.equal(opens({ engine: 'naver', waitedMs: 100, outcome: 'FAILED' }), false);
  assert.equal(opens({ receiptKind: 'provider_wire', failureReason: 'PARSE_ERROR' }), false);
});

await test('live attention uses exact provider HTTP_ERROR and EXCEPTION outcomes', async () => {
  for (const outcome of ['HTTP_ERROR', 'EXCEPTION']) {
    assert.equal(traceAttentionExpected({ searches: [{ receiptKind: 'provider_wire', outcome }] }), true, outcome);
    assert.equal(traceAttentionExpected({ searches: [{ status: outcome }] }), true, outcome);
    assert.equal(traceAttentionExpected({ searches: [{ outcome: outcome + '_DETAIL' }] }), false, outcome);
    for (const receiptKind of ['await', 'cache', 'filter', 'adapter_method', 'codex_native']) {
      assert.equal(traceAttentionExpected({ searches: [{ receiptKind, outcome }] }), false, receiptKind);
    }
  }
});

await test('live trace distinguishes a missing citation from absent or partial evidence', async () => {
  const opens = (facts, searches = []) => traceAttentionExpected({ facts, searches });
  for (const facts of [{ 'finalAnswer.releaseAllowed': false }, { 'finalAnswer.releaseStatus': 'WITHHELD' },
    { 'rag.lineage.silentDrop': true }]) assert.equal(opens(facts), true);
  const hit = [{ receiptKind: 'provider_wire', afterFilterCount: 4, httpStatus: 200 }];
  const empty = { 'finalAnswer.publicEvidenceCount': 0, 'finalAnswer.releaseStatus': 'UNVERIFIED',
    'finalAnswer.verificationStatus': 'not_run' };
  assert.equal(opens(empty, hit), true);
  assert.equal(opens(empty), false);
  assert.equal(opens(empty, [{ receiptKind: 'codex_native', rawSize: 5 }]), false);
  assert.equal(opens({ ...empty, 'finalAnswer.verificationStatus': 'partial' }, hit), false);
  const pass = { 'finalAnswer.verificationStatus': 'pass', 'prompt.webCount': '2' };
  assert.equal(opens(pass), false);
  assert.equal(opens({ ...pass, 'finalAnswer.publicEvidenceCount': 0 }), true);
  assert.equal(opens({ ...pass, 'finalAnswer.publicEvidenceCount': 1 }), false);
  assert.equal(opens({ ...pass, 'finalAnswer.publicEvidenceCount': '00' }), false);
});

await test('wire facts require the exact current visible receipt values', async () => {
  const facts = { observedModel: 'mock-1', observedProvider: 'chatgpt_oauth', serverElapsedMs: 424242, ragUsed: false };
  const lines = ['실제 모델 mock-1', '응답 제공자 chatgpt_oauth', '서버에서 답변 준비까지 (ms) 424,242',
    '웹·내부 검색 근거 사용 집계 아니요'];
  assert.equal(traceExecutionFactsMatch(facts, lines), true);
  assert.equal(traceExecutionFactsMatch({ ...facts, serverElapsedMs: 42424 }, lines), false);
  assert.equal(traceExecutionFactsMatch({ ...facts, ragUsed: true }, lines), false);
  assert.equal(traceExecutionFactsMatch({ ...facts, observedModel: 'mock' }, lines), false);
  assert.equal(traceExecutionFactsMatch(facts, lines.slice(0, 1)), false);
  assert.equal(traceExecutionFactsMatch({}, []), false);
});

await test('live trace checks only complete final frames and records no answer fields', async () => {
  const data = JSON.stringify({
    type: 'final', data: 'answer body', executionTrace: { facts: { ragUsed: false } }
  });
  const tick = 'event: token\r\ndata: ' + data + '\r\n\r\n';
  const final = 'event:final\r\ndata: ' + data + '\r\n\r\n';
  assert.deepEqual(finalTraceSignals(tick + final), {
    finalEvents: 1, executionTrace: true, facts: true, observedFact: true
  });
  assert.equal(finalTraceSignals(tick + final.trimEnd()).finalEvents, 0);
  assert.equal(finalTraceSignals(final + final).finalEvents, 2);
  assert.equal(finalTraceSignals(
    'event: final\ndata: {"type":"final","executionTrace":{"facts":{"serverElapsedMs":"1"}}}\n\n'
  ).observedFact, false);
});

await test('trace gate preserves two disclosures at desktop and mobile widths', async () => {
  const traceAssets = ['/js/chat-trace-ui.js', '/js/chat-progress-view.js'];
  const routes = Object.fromEntries(traceAssets.map(asset => [
    asset, fs.readFileSync(path.join(ROOT, 'main/resources/static', asset.slice(1)))
  ]));
  const { server, base } = await startFixture({
    ...routes,
    '/chat': chatHtml({ extraHead: traceAssets.map(asset => '<script defer src="' + asset + '"></script>').join('') }),
    '/js/chat.js': JS_BYTES,
    '/css/chat-style.css': CSS_BYTES
  });
  try {
    const report = await verifyChatPage(optsFor(base, { requireExecutionTrace: true }));
    assert.equal(report.executionTrace.syntheticDisclosure, 'PASS');
    assert.equal(report.verdict, 'PASS');
  } finally { server.close(); }
});

await test('live trace blocks model sends when the build matches but trace CSS is stale', async () => {
  const traceJs = ['/js/chat-trace-ui.js', '/js/chat-progress-view.js'];
  const routes = Object.fromEntries(traceJs.map(asset => [
    asset, fs.readFileSync(path.join(ROOT, 'main/resources/static', asset.slice(1)))
  ]));
  const stylesheet = '/css/chat-trace.css';
  const buildId = 'trace-fixture-build';
  const { server, base } = await startFixture({
    ...routes,
    '/chat': chatHtml({ extraHead: '<link rel="stylesheet" href="' + stylesheet + '">' +
      traceJs.map(asset => '<script defer src="' + asset + '"></script>').join('') }),
    '/js/chat.js': JS_BYTES,
    '/css/chat-style.css': CSS_BYTES,
    [stylesheet]: CSS_BYTES,
    '/api/chat/ui-heartbeat': JSON.stringify({ statusBand: 'OK', runtimeRelease: { buildId } })
  });
  try {
    const report = await verifyChatPage(optsFor(base, {
      requireExecutionTrace: true,
      traceLiveModel: 'chatgpt-oauth:fixture-model',
      expectedBuildId: buildId,
      expectedJsSha: sha256(JS_BYTES),
      expectedCssSha: sha256(CSS_BYTES),
      expectedAssetShas: {
        ...Object.fromEntries(traceJs.map(asset => [asset, sha256(routes[asset])])),
        [stylesheet]: sha256(Buffer.from('different trace stylesheet'))
      }
    }));
    assert.equal(report.heartbeat.match, true);
    assert.equal(report.executionTrace.syntheticDisclosure, 'PASS');
    assert.equal(report.executionTrace.live.status, 'NOT_RUN');
    assert.equal(report.executionTrace.live.sent, 0);
    assert.ok(report.errors.includes('execution_trace_live:release_verification_failed'));
    assert.equal(report.verdict, 'FAIL');
  } finally { server.close(); }
});

await test('trace gate fails when disclosure assets disappear', async () => {
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES
  });
  try {
    const report = await verifyChatPage(optsFor(base, { requireExecutionTrace: true }));
    assert.equal(report.verdict, 'FAIL');
    assert.ok(report.errors.includes('execution_trace_disclosure_failed'));
  } finally { server.close(); }
});

await test('url-scope: accepts public https + loopback http /chat, rejects others', async () => {
  assert.equal(validateTarget('https://abandonwareai.kro.kr/chat').scope, 'public');
  assert.equal(validateTarget('http://127.0.0.1:18180/chat').scope, 'loopback');
  assert.equal(validateTarget('http://localhost:18190/chat').scope, 'loopback');
  for (const bad of ['http://abandonwareai.kro.kr/chat', 'https://example.com/chat',
    'https://abandonwareai.kro.kr/admin', 'http://127.0.0.1:8080/other',
    'http://user:pw@127.0.0.1/chat', 'ftp://127.0.0.1/chat'])
    assert.throws(() => validateTarget(bad), /url_scope_invalid/, bad);
});

await test('arg-scope: --out must stay under var/chat-browser-verify as .json', async () => {
  assert.ok(parseArgs(['--url', 'http://127.0.0.1:1/chat', '--out', 'var/chat-browser-verify/x/report.json']));
  assert.throws(() => parseArgs(['--url', 'http://127.0.0.1:1/chat', '--out', 'data/x.json']), /out_scope_invalid/);
  assert.throws(() => parseArgs(['--url', 'http://127.0.0.1:1/chat', '--out', 'var/chat-browser-verify/x/r.txt']), /out_scope_invalid/);
  assert.throws(() => parseArgs(['--url', 'https://abandonwareai.kro.kr/chat', '--out', 'var/chat-browser-verify/x/r.json', '--expected-js-sha', 'zz']), /invalid_--expected-js-sha/);
  assert.throws(() => parseArgs(['--url', 'http://127.0.0.1:1/chat', '--out',
    'var/chat-browser-verify/x/report.json', '--with-chat-smoke', '--trace-live-model', 'chatgpt-oauth:fixture-model']),
  /conflicting_chat_verification_modes/);
});

await test('zip: stored-zip roundtrip + expectedAssetsFromJar maps BOOT-INF static assets', async () => {
  const jarDir = path.join(ROOT, SELF_TEST_DIR);
  fs.mkdirSync(jarDir, { recursive: true });
  const jarPath = path.join(jarDir, 'fixture.jar');
  fs.writeFileSync(jarPath, makeZip([
    ['BOOT-INF/classes/static/js/chat.js', JS_BYTES],
    ['BOOT-INF/classes/static/css/chat-style.css', CSS_BYTES],
    ['BOOT-INF/classes/application.properties', Buffer.from('x=1\n')],
    ['META-INF/MANIFEST.MF', Buffer.from('Manifest-Version: 1.0\n')],
  ]));
  const zip = readZipEntries(fs.readFileSync(jarPath));
  assert.deepEqual(zipEntryBytes(zip, 'BOOT-INF/classes/static/js/chat.js'), JS_BYTES);
  const map = expectedAssetsFromJar(jarPath);
  assert.equal(map.get('/js/chat.js'), sha256(JS_BYTES));
  assert.equal(map.get('/css/chat-style.css'), sha256(CSS_BYTES));
  assert.equal(map.size, 2);
});

await test('browser PASS: clean page + matching --expected-js-sha -> verdict PASS', async () => {
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(JS_BYTES) }));
    assert.equal(r.verdict, 'PASS', JSON.stringify(r));
    assert.equal(r.exitCode, 0);
    assert.equal(r.navigation.httpStatus, 200);
    assert.equal(r.navigation.htmlSha256, sha256(Buffer.from(chatHtml())));
    assert.equal(r.operatorAuth.status, 'NOT_RUN');
    assert.equal(r.console.errors.length, 0);
    assert.equal(r.assets.failedCount, 0);
    assert.deepEqual([r.dom.chatForm, r.dom.composerInput, r.dom.sendButton], [true, true, true]);
    const chatRow = r.freshness.probed.find(x => x.path === '/js/chat.js');
    assert.equal(chatRow.result, 'FRESH');
    assert.equal(chatRow.sha256, sha256(JS_BYTES));
    assert.equal(r.freshness.fresh, true);
  } finally { server.close(); }
});

await test('browser FAIL: stale script loaded by the document cannot be masked by a clean refetch', async () => {
  const stale = Buffer.from('/* stale fixture */\n');
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/js/chat.js?v=fixture': stale,
    '/css/chat-style.css': CSS_BYTES,
  });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(JS_BYTES) }));
    assert.equal(r.verdict, 'FAIL');
    const chatRow = r.freshness.probed.find(x => x.path === '/js/chat.js');
    assert.equal(chatRow.result, 'STALE');
    assert.equal(chatRow.sha256, sha256(stale));
  } finally { server.close(); }
});

await test('browser FAIL: required assets must be loaded by the chat page', async () => {
  const pageWithoutChatScript = chatHtml().replace('<script defer src="/js/chat.js?v=fixture"></script>', '');
  const { server, base } = await startFixture({
    '/chat': pageWithoutChatScript, '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
  });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(JS_BYTES) }));
    assert.equal(r.verdict, 'FAIL');
  } finally { server.close(); }
});

await test('browser FAIL: explicitly requested send is blocked', async () => {
  const disabled = chatHtml().replace('id="sendBtn"', 'id="sendBtn" disabled');
  const { server, base } = await startFixture({
    '/chat': disabled, '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
  });
  try {
    const r = await verifyChatPage(optsFor(base, { chatSmoke: true }));
    assert.equal(r.chatSmoke.reason, 'send-disabled');
    assert.equal(r.verdict, 'FAIL');
  } finally { server.close(); }
});

await test('browser FAIL: stale --expected-js-sha -> STALE + verdict FAIL', async () => {
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(Buffer.from('older bytes')) }));
    assert.equal(r.verdict, 'FAIL');
    assert.equal(r.exitCode, 3);
    assert.equal(r.freshness.probed.find(x => x.path === '/js/chat.js').result, 'STALE');
    assert.equal(r.freshness.fresh, false);
  } finally { server.close(); }
});

await test('browser FAIL: console.error + pageerror -> verdict FAIL', async () => {
  const bad = chatHtml({ inline: '<script>console.error("fixture-console-boom");setTimeout(()=>{throw new Error("fixture-page-boom")},0)</script>' });
  const { server, base } = await startFixture({
    '/chat': bad, '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(JS_BYTES) }));
    assert.equal(r.verdict, 'FAIL');
    assert.ok(r.console.errorCount >= 1, JSON.stringify(r.console));
    assert.ok(r.console.errors.some(e => e.includes('fixture-console-boom')));
  } finally { server.close(); }
});

await test('browser FAIL: same-origin 404 asset -> failedCount>=1 + verdict FAIL', async () => {
  const bad = chatHtml({ extraHead: '<script defer src="/js/missing.js"></script>' });
  const { server, base } = await startFixture({
    '/chat': bad, '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(JS_BYTES) }));
    assert.equal(r.verdict, 'FAIL');
    assert.ok(r.assets.failed.some(x => x.path === '/js/missing.js' && x.status === 404), JSON.stringify(r.assets));
  } finally { server.close(); }
});

await test('browser FAIL: missing #sendBtn -> dom gate + verdict FAIL', async () => {
  const noBtn = chatHtml().replace('<button id="sendBtn" class="primary" type="button">send</button>', '');
  const { server, base } = await startFixture({
    '/chat': noBtn, '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { expectedJsSha: sha256(JS_BYTES) }));
    assert.equal(r.verdict, 'FAIL');
    assert.equal(r.dom.sendButton, false);
  } finally { server.close(); }
});

await test('browser PASS via --boot-jar: jar entries prove freshness end-to-end', async () => {
  const jarDir = path.join(ROOT, SELF_TEST_DIR);
  fs.mkdirSync(jarDir, { recursive: true });
  const jarPath = path.join(jarDir, 'fixture-boot.jar');
  fs.writeFileSync(jarPath, makeZip([
    ['BOOT-INF/classes/static/js/chat.js', JS_BYTES],
    ['BOOT-INF/classes/static/css/chat-style.css', CSS_BYTES],
  ]));
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { bootJarPath: jarPath }));
    assert.equal(r.freshness.mode, 'boot-jar');
    assert.equal(r.verdict, 'PASS', JSON.stringify(r.freshness.probed));
    assert.equal(r.freshness.probed.find(x => x.path === '/css/chat-style.css').result, 'FRESH');
  } finally { server.close(); }
});

await test('design ticket checks the served walkthrough even when CSS and JS match', async () => {
  const jarPath = path.join(ROOT, SELF_TEST_DIR, 'design-ticket.jar');
  const intro = '<details class="rag-intro__details"><summary>Intro</summary><p>Current</p></details>';
  const html = chatHtml({ inline: intro });
  fs.writeFileSync(jarPath, makeZip([
    ['BOOT-INF/classes/static/js/chat.js', JS_BYTES],
    ['BOOT-INF/classes/static/css/chat-style.css', CSS_BYTES],
    ['BOOT-INF/classes/git.properties', Buffer.from('awx.design.introSha256=' + sha256(Buffer.from(html)) + '\n')],
    ['BOOT-INF/classes/templates/chat-ui.html', Buffer.from(html)],
  ]));
  for (const [body, verdict] of [[html, 'PASS'], [html.replace('Current', 'Stale'), 'FAIL']]) {
    const {server, base} = await startFixture({
      '/chat': body, '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES });
    try {
      const r = await verifyChatPage(optsFor(base, {bootJarPath: jarPath}));
      assert.equal(r.verdict, verdict);
      if (verdict === 'FAIL') assert.ok(r.errors.includes('design_intro_mismatch'));
      else assert.equal(r.dom.introSha256, sha256(Buffer.from(html)));
    } finally { server.close(); }
  }
});

await test('boot JAR with model picker requires the document to load it', async () => {
  const jarPath = path.join(ROOT, SELF_TEST_DIR, 'picker-required.jar');
  fs.mkdirSync(path.dirname(jarPath), { recursive: true });
  fs.writeFileSync(jarPath, makeZip([
    ['BOOT-INF/classes/static/js/chat.js', JS_BYTES],
    ['BOOT-INF/classes/static/js/chat-model-picker.js', JS_BYTES],
    ['BOOT-INF/classes/static/css/chat-style.css', CSS_BYTES],
  ]));
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-model-picker.js': JS_BYTES });
  try {
    const r = await verifyChatPage(optsFor(base, { bootJarPath: jarPath }));
    assert.equal(r.verdict, 'FAIL');
    assert.ok(r.freshness.probed.some(x => x.path === '/js/chat-model-picker.js' && x.result === 'NOT_LOADED'));
  } finally { server.close(); }
});

await test('heartbeat buildId: match PASS and mismatch FAIL', async () => {
  const hb = Buffer.from(JSON.stringify({
    statusBand: 'OK',
    runtimeRelease: { buildId: '37de9511-chat1126-prod', tag: '37de9511-dirty', classpathKind: 'jar' },
  }));
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/api/chat/ui-heartbeat': hb,
  });
  try {
    const passRep = await verifyChatPage(optsFor(base, {
      expectedJsSha: sha256(JS_BYTES), expectedBuildId: '37de9511-chat1126-prod',
    }));
    assert.equal(passRep.verdict, 'PASS', JSON.stringify(passRep.errors));
    assert.equal(passRep.heartbeat.match, true);
    const failRep = await verifyChatPage(optsFor(base, {
      expectedJsSha: sha256(JS_BYTES), expectedBuildId: 'different-build-999',
    }));
    assert.equal(failRep.verdict, 'FAIL');
    assert.equal(failRep.heartbeat.match, false);
  } finally { server.close(); }
});

await test('require-operator-auth: fails logged-out or unverified fixtures and passes server-observed auth', async () => {
  const stateDir = path.join(ROOT, SELF_TEST_DIR, 'auth-fixture');
  fs.mkdirSync(stateDir, { recursive: true });
  const emptyState = path.join(stateDir, 'empty-state.json');
  fs.writeFileSync(emptyState, JSON.stringify({ cookies: [], origins: [] }));
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
  });
  try {
    const loggedOut = await verifyChatPage(optsFor(base, {
      storageState: path.relative(ROOT, emptyState), requireOperatorAuth: true,
    }));
    assert.equal(loggedOut.verdict, 'FAIL');
    assert.equal(loggedOut.operatorAuth.status, 'UNAUTHENTICATED');
    assert.equal(loggedOut.operatorAuth.sessionReused, false);
    assert.equal(loggedOut.operatorAuth.cookieRead, true);
    assert.equal(loggedOut.operatorAuth.sessionCookieCount, 0);
    assert.ok(loggedOut.errors.includes('operator_auth_unverified'));
  } finally { server.close(); }

  const originHost = '127.0.0.1';
  const authedState = path.join(stateDir, 'authed-state.json');
  const srv = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/api/auth/session': Buffer.from(JSON.stringify({ authenticated: true, username: 'operator-fixture' })),
  });
  try {
    const port = Number(new URL(srv.base).port);
    fs.writeFileSync(authedState, JSON.stringify({
      cookies: [{ name: 'JSESSIONID', value: 'fixture-session', domain: originHost, path: '/', httpOnly: true }],
      origins: [],
    }));
    const authed = await verifyChatPage(optsFor(srv.base, {
      storageState: path.relative(ROOT, authedState), requireOperatorAuth: true,
    }));
    assert.equal(authed.verdict, 'PASS', JSON.stringify(authed));
    assert.equal(authed.operatorAuth.status, 'SESSION_REUSED');
    assert.equal(authed.operatorAuth.sessionReused, true);
    assert.equal(authed.operatorAuth.serverObserved, true);
    assert.equal(authed.operatorAuth.sessionCookieCount, 1);
    assert.ok(port > 0);
  } finally { srv.server.close(); }

  const genericJsonState = path.join(stateDir, 'pref-cookie-state.json');
  for (const statusCode of [403, 429]) {
    let hitDiag = 0;
    const srvFail = http.createServer((req, res) => {
      const p = new URL(req.url, 'http://127.0.0.1').pathname;
      if (p === '/chat') { res.writeHead(200, { 'content-type': 'text/html' }); res.end(chatHtml()); return; }
      if (p === '/js/chat.js') { res.writeHead(200, { 'content-type': 'application/javascript' }); res.end(JS_BYTES); return; }
      if (p === '/css/chat-style.css') { res.writeHead(200, { 'content-type': 'text/css' }); res.end(CSS_BYTES); return; }
      if (p === '/api/auth/session') { res.writeHead(statusCode, { 'content-type': 'application/json' }); res.end('{"error":"blocked"}'); return; }
      if (p === '/api/diagnostics/display') { hitDiag += 1; res.writeHead(200, { 'content-type': 'application/json' }); res.end('{"ok":true}'); return; }
      res.writeHead(404); res.end('nf');
    });
    await new Promise(resolve => srvFail.listen(0, '127.0.0.1', resolve));
    try {
      const portFail = srvFail.address().port;
      fs.writeFileSync(genericJsonState, JSON.stringify({
        cookies: [{ name: 'chat_prefs', value: 'compact', domain: originHost, path: '/' }],
        origins: [],
      }));
      const blockedRep = await verifyChatPage(optsFor(`http://127.0.0.1:${portFail}/chat`, {
        storageState: path.relative(ROOT, genericJsonState), requireOperatorAuth: true,
      }));
      assert.equal(blockedRep.verdict, 'FAIL');
      assert.equal(blockedRep.operatorAuth.status, statusCode === 429 ? 'AUTH_HOLD' : 'REAUTH_REQUIRED');
      assert.equal(blockedRep.operatorAuth.sessionReused, false);
      assert.equal(blockedRep.operatorAuth.sessionCookieCount, 0);
      assert.equal(hitDiag, 0);
    } finally { srvFail.close(); }
  }

  let postNavCalls = 0;
  const page429 = { on() {}, goto: async () => ({ status: () => 429 }), url: () => 'http://127.0.0.1:18190/chat', close: async () => {} };
  const ctx429 = {
    newPage: async () => page429,
    cookies: async () => { postNavCalls += 1; return [{ name: 'JSESSIONID', value: 'x' }]; },
    request: { get: async () => { postNavCalls += 1; return { status: () => 200, body: async () => Buffer.from('{"authenticated":true}') }; } },
  };
  const rep429 = await verifyChatPage(optsFor('http://127.0.0.1:18190/chat', {
    cdpUrl: 'http://127.0.0.1:9222', requireOperatorAuth: true,
  }), {
    chromium: { connectOverCDP: async () => ({ contexts: () => [ctx429], close: async () => {} }) },
  });
  assert.equal(rep429.verdict, 'FAIL');
  assert.equal(rep429.operatorAuth.status, 'AUTH_HOLD');
  assert.equal(rep429.operatorAuth.sessionReused, false);
  assert.equal(postNavCalls, 0);
});

await test('operator auth uses the protected loopback OAuth status when legacy probes lack identity', async () => {
  const dir = path.join(ROOT, SELF_TEST_DIR, 'auth-fixture');
  fs.mkdirSync(dir, { recursive: true });
  const state = path.join(dir, 'loopback-operator-state.json');
  fs.writeFileSync(state, JSON.stringify({ cookies: [
    { name: 'JSESSIONID', value: 'fixture-session', domain: '127.0.0.1', path: '/', httpOnly: true },
  ], origins: [] }));
  const { server, base } = await startFixture({
    '/chat': chatHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/api/diagnostics/display': Buffer.from(JSON.stringify({ status: 'OK' })),
    '/api/chatgpt-oauth/recovery': Buffer.from(JSON.stringify({
      schemaVersion: 'awx.chatgpt-oauth.recovery-operation.v1', state: 'RECOVERY_DISABLED', canStart: false,
    })),
  });
  try {
    const report = await verifyChatPage(optsFor(base, { storageState: path.relative(ROOT, state), requireOperatorAuth: true }));
    assert.equal(report.operatorAuth.status, 'SESSION_REUSED');
    assert.equal(report.operatorAuth.serverObserved, true);
  } finally { server.close(); }
});

// Pure compare coverage: no Playwright, no URL — runs under `node --test` too.
nodeTest('asset sha compare: FRESH/STALE/NO_EXPECTATION without browser or URL', () => {
  const live = sha256(JS_BYTES);
  assert.equal(compareServedAssetSha(live, live), 'FRESH');
  assert.equal(compareServedAssetSha(live, sha256(CSS_BYTES)), 'STALE');
  assert.equal(compareServedAssetSha(live, sha256(Buffer.from('older bytes'))), 'STALE');
  assert.equal(compareServedAssetSha(live, null), 'NO_EXPECTATION');
  assert.equal(compareServedAssetSha(live, undefined), 'NO_EXPECTATION');
  assert.equal(compareServedAssetSha(live, ''), 'NO_EXPECTATION');
});

const failed = results.filter(r => r[0] === 'FAIL');
for (const [v, name, detail] of results) console.log(`${v} ${name}${detail ? ' :: ' + detail : ''}`);
console.log(`${results.length - failed.length}/${results.length} tests passed`);
process.exitCode = failed.length ? 1 : 0;
