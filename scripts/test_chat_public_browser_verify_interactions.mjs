// Dedicated regression tests for health gate, modal open/close pointer disclosure,
// smoke per-answer trace, and strict expected-sha trace expectation completeness.
import http from 'node:http';
import path from 'node:path';
import assert from 'node:assert/strict';
import { test as nodeTest } from 'node:test';
import {
  ROOT, validateTarget, validateOutPath, sha256, verifyChatPage,
} from './chat_public_browser_verify.mjs';

const SELF_TEST_DIR = path.join('var', 'chat-browser-verify', 'self-test-interactions');
const JS_BYTES = Buffer.from(`/* fixture chat.js */
document.addEventListener('DOMContentLoaded', () => {
  const ht = document.getElementById('historyTrigger');
  const hp = document.getElementById('historyPanel');
  const hc = hp?.querySelector('form[method="dialog"] button');
  if (ht && hp && !window.__skipHistoryWiring) {
    ht.addEventListener('click', () => hp.showModal());
    hp.addEventListener('close', () => ht.focus());
    hc?.addEventListener('click', () => hp.close());
  }
  const sendBtn = document.getElementById('sendBtn');
  const cw = document.getElementById('chatWindow');
  sendBtn?.addEventListener('click', () => {
    if (sendBtn.disabled) return;
    const msg = document.createElement('div');
    msg.className = 'message assistant';
    msg.dataset.streamStartedAt = String(Date.now());
    msg.dataset.state = 'ready';
    msg.dataset.ariaText = 'ok';
    cw.appendChild(msg);
    if (!window.__omitSmokeTrace) {
      const det = document.createElement('details');
      det.setAttribute('data-chat-mechanism', '1');
      det.open = !window.__closeSmokeTrace;
      det.innerHTML = '<summary>Execution Trace</summary><div data-chat-execution-trace>실제 모델 mock-1</div>';
      cw.appendChild(det);
    }
  });
});
`);
const CSS_BYTES = Buffer.from('dialog[open]{display:block}\n[data-chat-execution-trace]{display:block}\ndetails:not([open])>[data-chat-execution-trace]{display:none}\n');
const TRACE_JS = Buffer.from(`
window.AwxChatTraceUi = { upsertSummary(answer, data) {
  const facts = data?.executionTrace?.facts || {};
  const panel = document.createElement('details');
  panel.dataset.chatMechanism = '1';
  const heading = document.createElement('summary');
  heading.textContent = facts['executionMode.effective'] === 'STRIKE' ? '빠른 경로'
    : facts.fallbackCount === 1 ? '모델 폴백 1회' : 'Trace';
  const receipt = document.createElement('div');
  receipt.dataset.chatExecutionTrace = '';
  receipt.textContent = facts.observedModel || '';
  panel.append(heading, receipt);
  const slot = document.createElement('div');
  slot.className = 'awx-trace-slot';
  answer.after(slot, panel);
} };
`);
const PROG_JS = Buffer.from('/* progress */ window.__prog = 1;');

function richHtml({ omitHealthPill = false, inline = '' } = {}) {
  return `<!doctype html><html><head><meta charset="utf-8"><title>rich-fixture</title>
<link rel="stylesheet" href="/css/chat-style.css?v=1">
<script defer src="/js/chat-trace-ui.js"></script>
<script defer src="/js/chat-progress-view.js"></script>
<script defer src="/js/chat.js"></script></head><body>
${omitHealthPill ? '' : '<span class="status-pill"><span id="healthStatus" data-status="ok">OK</span></span>'}
<button id="historyTrigger" type="button">History</button>
<dialog id="historyPanel"><form method="dialog"><button type="submit" aria-label="Close">X</button></form></dialog>
<div id="chatWindow" role="log"></div>
<form id="chatForm"><textarea id="messageInput"></textarea><button id="sendBtn" type="button">Send</button></form>
${inline}</body></html>`;
}

function startServer(routes) {
  const server = http.createServer((req, res) => {
    const u = new URL(req.url, 'http://127.0.0.1');
    const hit = u.pathname === '/favicon.ico' ? Buffer.from([0, 0, 1, 0]) : routes[u.pathname];
    if (hit == null) { res.writeHead(404); res.end('nf'); return; }
    res.writeHead(200, {
      'content-type': u.pathname === '/chat' ? 'text/html'
        : u.pathname.endsWith('.json') || u.pathname.includes('heartbeat') ? 'application/json'
        : u.pathname.endsWith('.css') ? 'text/css' : 'application/javascript',
    });
    res.end(hit);
  });
  return new Promise(r => server.listen(0, '127.0.0.1',
    () => r({ server, base: `http://127.0.0.1:${server.address().port}/chat` })));
}

function opts(base, extra = {}) {
  return {
    target: validateTarget(base),
    outPath: validateOutPath(path.join(SELF_TEST_DIR, 'report.json')),
    requireExecutionTrace: true,
    requireHealthOk: true,
    verifyModals: true,
    expectedAssetShas: {
      '/js/chat.js': sha256(JS_BYTES),
      '/css/chat-style.css': sha256(CSS_BYTES),
      '/js/chat-trace-ui.js': sha256(TRACE_JS),
      '/js/chat-progress-view.js': sha256(PROG_JS),
    },
    timeoutMs: 20000,
    smokeTimeoutMs: 10000,
    ...extra,
  };
}

await nodeTest('1. heartbeat WARN band fails verdict unless --allow-health-warn', async () => {
  const { server, base } = await startServer({
    '/chat': richHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-trace-ui.js': TRACE_JS, '/js/chat-progress-view.js': PROG_JS,
    '/api/chat/ui-heartbeat': Buffer.from(JSON.stringify({ statusBand: 'WARN', reasonCode: 'heartbeat_unavailable' })),
  });
  try {
    const failR = await verifyChatPage(opts(base));
    assert.equal(failR.verdict, 'FAIL');
    assert.ok(failR.errors.includes('heartbeat_not_ok:WARN'), JSON.stringify(failR.errors));
  } finally { server.close(); }
});

await nodeTest('2. heartbeat unreachable (404) & missing #healthStatus both fail requireHealthOk gate', async () => {
  const { server, base } = await startServer({
    '/chat': richHtml({ omitHealthPill: true }), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-trace-ui.js': TRACE_JS, '/js/chat-progress-view.js': PROG_JS,
  });
  try {
    const r = await verifyChatPage(opts(base));
    assert.equal(r.verdict, 'FAIL');
    assert.equal(r.dom.healthPill.exists, false);
    assert.ok(r.errors.includes('health_pill_missing'));
    assert.ok(r.errors.includes('heartbeat_not_ok:404'));
  } finally { server.close(); }
});

await nodeTest('3. modal disclosure PASS on real click/Escape/close, FAIL when trigger unwired', async () => {
  const baseRoutes = {
    '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-trace-ui.js': TRACE_JS, '/js/chat-progress-view.js': PROG_JS,
    '/api/chat/ui-heartbeat': Buffer.from(JSON.stringify({ statusBand: 'OK' })),
  };
  const s1 = await startServer({ ...baseRoutes, '/chat': richHtml() });
  try {
    const okR = await verifyChatPage(opts(s1.base, { chatSmoke: true }));
    assert.equal(okR.verdict, 'PASS', JSON.stringify(okR.errors));
    assert.equal(okR.executionTrace.syntheticDisclosure, 'PASS');
    assert.equal(okR.modals.historyOpenClose, 'PASS');
    assert.equal(okR.chatSmoke.traceVerified, true);
  } finally { s1.server.close(); }

  const s2 = await startServer({
    ...baseRoutes,
    '/chat': richHtml({ inline: '<script>window.__skipHistoryWiring = true;</script>' }),
  });
  try {
    const badR = await verifyChatPage(opts(s2.base));
    assert.equal(badR.verdict, 'FAIL');
    assert.equal(badR.modals.historyOpenClose, 'FAIL');
    assert.ok(badR.errors.includes('modal_disclosure_failed:history'));
  } finally { s2.server.close(); }
});

await nodeTest('4. a prior answer trace cannot verify a new answer with no trace', async () => {
  const { server, base } = await startServer({
    '/chat': richHtml({ inline: `<script>
window.__omitSmokeTrace = true;
document.querySelector('#chatWindow').innerHTML = '<div class="message assistant" data-stream-started-at="1"></div>' +
  '<details data-chat-mechanism open><summary>Earlier Trace</summary><div data-chat-execution-trace>earlier model</div></details>';
</script>` }),
    '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-trace-ui.js': TRACE_JS, '/js/chat-progress-view.js': PROG_JS,
    '/api/chat/ui-heartbeat': Buffer.from(JSON.stringify({ statusBand: 'OK' })),
  });
  try {
    const r = await verifyChatPage(opts(base, { chatSmoke: true }));
    assert.equal(r.chatSmoke.signal, 'answer-rendered');
    assert.equal(r.verdict, 'FAIL');
    assert.ok(r.errors.includes('chat_smoke_trace_missing'), JSON.stringify(r.errors));
  } finally { server.close(); }
});

await nodeTest('a closed fresh trace fails smoke before any interaction', async () => {
  const { server, base } = await startServer({
    '/chat': richHtml({ inline: '<script>window.__closeSmokeTrace = true;</script>' }),
    '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-trace-ui.js': TRACE_JS, '/js/chat-progress-view.js': PROG_JS,
    '/api/chat/ui-heartbeat': Buffer.from(JSON.stringify({ statusBand: 'OK' })),
  });
  try {
    const result = await verifyChatPage(opts(base, { chatSmoke: true }));
    assert.equal(result.chatSmoke.signal, 'answer-rendered');
    assert.equal(result.chatSmoke.traceVerified, false);
    assert.ok(result.errors.includes('chat_smoke_trace_not_default_open'), JSON.stringify(result.errors));
    assert.equal(result.verdict, 'FAIL');
  } finally { server.close(); }
});

await nodeTest('5. expected-sha mode fails closed when trace asset shas are omitted', async () => {
  const { server, base } = await startServer({
    '/chat': richHtml(), '/js/chat.js': JS_BYTES, '/css/chat-style.css': CSS_BYTES,
    '/js/chat-trace-ui.js': TRACE_JS, '/js/chat-progress-view.js': PROG_JS,
    '/api/chat/ui-heartbeat': Buffer.from(JSON.stringify({ statusBand: 'OK' })),
  });
  try {
    const r = await verifyChatPage(opts(base, {
      expectedAssetShas: {},
      expectedJsSha: sha256(JS_BYTES),
      expectedCssSha: sha256(CSS_BYTES),
    }));
    assert.equal(r.verdict, 'FAIL');
    assert.ok(r.errors.some(e => e.startsWith('freshness_expectation_gap:')), JSON.stringify(r.errors));
  } finally { server.close(); }
});
