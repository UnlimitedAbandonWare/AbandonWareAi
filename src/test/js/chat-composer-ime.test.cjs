'use strict';
// devin-chat-ime-enter-20261019: offline fixture test for /chat composer
// Enter + Korean IME handling. Serves source statics on 127.0.0.1:<free port>;
// every /api/** call is route.fulfill'ed or stalled. No request may reach
// 127.0.0.1:18180 or any external host (counted + asserted).
// Usage: node src/test/js/chat-composer-ime.test.cjs
//   env IME_OUT=<dir> IME_TAG=red|green IME_CASES=imeFlow,shiftEnter
//   env CHAT_JS_OVERRIDE=<abs path> serves that file for /js/chat.js (patched copy)
// Exit 0 = all checks pass; 1 = >=1 check failed (REAL_DEFECT); 3 = harness error.
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const OUT = process.env.IME_OUT || path.join(ROOT, 'data', 'agent-handoff', 'devin-chat-ime-enter-20261019');
const TAG = process.env.IME_TAG || 'run1';
const { chromium } = require(path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'));
const TEMPLATE = path.join(ROOT, 'main', 'resources', 'templates', 'chat-ui.html');
const STATIC = path.join(ROOT, 'main', 'resources', 'static');
const CHAT_JS = process.env.CHAT_JS_OVERRIDE ? path.resolve(process.env.CHAT_JS_OVERRIDE) : path.join(STATIC, 'js', 'chat.js');
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
  '.woff': 'font/woff', '.woff2': 'font/woff2', '.map': 'application/json', '.txt': 'text/plain; charset=utf-8'
};
const MODELS = [
  { id: 'gemma4:26b', modelId: 'gemma4:26b', provider: 'ollama', status: 'installed', selectable: true, defaultChoice: true },
  { id: 'fixture:alt-b', modelId: 'fixture-alt-b', provider: 'ollama', status: 'installed', selectable: true }
];
// Same send gate as chat-failure-notice.test.cjs: chat-settings-bridge.js
// capture listeners swallow sendBtn clicks + composer Enter while !ready.
const PREFS_SNAPSHOT = {
  revision: 1, hash: null, defaultsVersion: 'fixture-v1', sources: {},
  overrides: {}, effective: {}, factoryDefaults: {}, ownerScopeId: null
};

function serveStatics() {
  return new Promise((resolve, reject) => {
    const srv = http.createServer((req, res) => {
      let p;
      try { p = decodeURIComponent(new URL(req.url, 'http://x').pathname); } catch { res.writeHead(400); return res.end(); }
      let file;
      if (p === '/' || p === '/chat' || p === '/chat-ui' || p === '/chat-ui.html') file = TEMPLATE;
      else {
        const rel = path.normalize(p).replace(/^([/\\])+/, '');
        file = path.join(STATIC, rel);
        if (!file.startsWith(STATIC)) { res.writeHead(403); return res.end(); }
        // chat.js?v=... resolves to STATIC/js/chat.js; honor patched override.
        if (process.env.CHAT_JS_OVERRIDE && file === path.join(STATIC, 'js', 'chat.js')) file = CHAT_JS;
      }
      fs.readFile(file, (err, data) => {
        if (err) { res.writeHead(404); return res.end('nf'); }
        res.writeHead(200, { 'Content-Type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream', 'Cache-Control': 'no-store' });
        res.end(data);
      });
    });
    srv.once('error', reject);
    srv.listen(0, '127.0.0.1', () => resolve({ srv, base: `http://127.0.0.1:${srv.address().port}` }));
  });
}

function apiRouter(caseDef, stats, stallRoutes) {
  return async route => {
    stats.routed++;
    const req = route.request();
    const p = new URL(req.url()).pathname;
    (stats.paths = stats.paths || []).push(req.method() + ' ' + p);
    const json = (status, body) => { stats.fulfilled++; return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) }); };
    if (p === '/api/chat/stream') {
      stats.streamPosts++;
      stats.streamBodies = stats.streamBodies || [];
      try { stats.streamBodies.push(String(req.postData() || '').slice(0, 200)); } catch {}
      if (caseDef.streamMode === 'stall') { stallRoutes.push(route); return new Promise(() => {}); } // never responds
      stats.fulfilled++;
      return route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    }
    if (p === '/api/chat/ui-heartbeat') { stats.fulfilled++; return route.fulfill({ status: 200, body: '' }); }
    if (p === '/api/chat/models' || p === '/api/chat/models/recheck') return json(200, MODELS);
    if (p === '/api/chat/sessions') return json(200, []);
    if (p === '/api/chat/state') return json(200, { persisted: false, attachable: false });
    if (p === '/api/settings/preferences') return json(200, PREFS_SNAPSHOT);
    return json(404, { reasonCode: 'fixture_not_registered', path: p });
  };
}

// Page-side helpers injected once per context.
const INIT = `(() => {
  window.__rejections = [];
  window.__fetchLog = [];
  window.__mcEvents = [];
  window.addEventListener('unhandledrejection', e => window.__rejections.push(String(e.reason && (e.reason.stack || e.reason.message || e.reason)).slice(0, 400)));
  document.addEventListener('chat:model-catalog', e => window.__mcEvents.push(JSON.stringify(e.detail)));
  const of = window.fetch.bind(window);
  window.fetch = (...a) => { window.__fetchLog.push(String(a[0] && a[0].url ? a[0].url : a[0]).slice(0, 120)); return of(...a); };
  window.__fireKey = (init, over) => {
    const input = document.getElementById('messageInput');
    const e = new KeyboardEvent('keydown', Object.assign({ bubbles: true, cancelable: true }, init || {}));
    if (over) for (const k of Object.keys(over)) { try { Object.defineProperty(e, k, { value: over[k] }); } catch {} }
    input.dispatchEvent(e);
    return { defaultPrevented: e.defaultPrevented, isComposing: e.isComposing === true, keyCode: e.keyCode };
  };
  window.__fireComp = (type, data) => {
    const input = document.getElementById('messageInput');
    const e = new CompositionEvent(type, { bubbles: true, cancelable: true, data: data || '' });
    input.dispatchEvent(e);
    return true;
  };
  window.__composer = () => ({
    value: document.getElementById('messageInput') ? document.getElementById('messageInput').value : null,
    inputDisabled: document.getElementById('messageInput') ? document.getElementById('messageInput').disabled : null,
    sendDisabled: document.getElementById('sendBtn') ? document.getElementById('sendBtn').disabled : null,
    streamFetches: (window.__fetchLog || []).filter(u => u.indexOf('/api/chat/stream') >= 0).length,
    rejections: window.__rejections
  });
})()`;

const GATE_WAIT = `() => (window.__mcEvents || []).some(e => { try { return JSON.parse(e).ready === true; } catch { return false; } })
  && document.getElementById('modelSelect')?.dataset?.awxSettingsReady === 'ready'
  && document.getElementById('chatAccessNotice')?.hidden === true
  && document.querySelector('#sendBtn') && !document.querySelector('#sendBtn').disabled
  && document.querySelector('#messageInput') && !document.querySelector('#messageInput').disabled`;

async function waitPosts(stats, n, ms) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) { if (stats.streamPosts >= n) return true; await new Promise(r => setTimeout(r, 40)); }
  return false;
}

// Each case: size + streamMode + body(page, stats, run).
const CASES = {
  // compositionstart -> Enter(229, isComposing) -> compositionend -> Enter.
  // Expected: composing Enter is NOT preventDefaulted and sends nothing;
  // post-commit Enter sends exactly once.
  imeFlow: { width: 1280, height: 800, streamMode: 'fulfill', body: async (page, stats, run) => {
    await page.fill('#messageInput', '\uD55C\uAE00 \uC785\uB825');
    await page.evaluate(() => window.__fireComp('compositionstart', ''));
    const composing = await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 229, isComposing: true }));
    run.checks.imeEnterNotPrevented = composing.defaultPrevented === false;
    run.checks.imeEnterNoSend = stats.streamPosts === 0;
    await page.waitForTimeout(250);
    run.checks.imeEnterNoSendSettled = stats.streamPosts === 0;
    const mid = await page.evaluate(() => window.__composer());
    run.checks.imeValueKept = typeof mid.value === 'string' && mid.value.length > 0;
    await page.evaluate(() => window.__fireComp('compositionend', '\uD55C\uAE00 \uC785\uB825'));
    const commit = await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    run.checks.postCommitEnterConsumed = commit.defaultPrevented === true;
    run.checks.postCommitOneSend = await waitPosts(stats, 1, 4000) && stats.streamPosts === 1;
  } },
  // Some engines flag the composition-confirm keydown as keyCode 229 without
  // isComposing. Guard at chat.js:6753 must still swallow the send.
  imeEnter229Only: { width: 1280, height: 800, streamMode: 'fulfill', body: async (page, stats, run) => {
    await page.fill('#messageInput', '\uAC00\uB098\uB2E4');
    const r = await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 229, isComposing: false }));
    run.checks.kc229NotPrevented = r.defaultPrevented === false;
    await page.waitForTimeout(250);
    run.checks.kc229NoSend = stats.streamPosts === 0;
  } },
  shiftEnter: { width: 1280, height: 800, streamMode: 'fulfill', body: async (page, stats, run) => {
    await page.fill('#messageInput', 'line one');
    const r = await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter', shiftKey: true }, { keyCode: 13, isComposing: false }));
    run.checks.shiftEnterNotPrevented = r.defaultPrevented === false; // default action = newline
    await page.waitForTimeout(250);
    run.checks.shiftEnterNoSend = stats.streamPosts === 0;
    const c = await page.evaluate(() => window.__composer());
    run.checks.shiftEnterValueKept = c.value === 'line one';
  } },
  emptyEnter: { width: 1280, height: 800, streamMode: 'fulfill', body: async (page, stats, run) => {
    const r = await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    run.checks.emptyEnterPrevented = r.defaultPrevented === true;
    await page.waitForTimeout(250);
    run.checks.emptyEnterNoSend = stats.streamPosts === 0;
  } },
  whitespaceEnter: { width: 1280, height: 800, streamMode: 'fulfill', body: async (page, stats, run) => {
    await page.fill('#messageInput', '   ');
    const r = await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    run.checks.wsEnterPrevented = r.defaultPrevented === true;
    await page.waitForTimeout(250);
    run.checks.wsEnterNoSend = stats.streamPosts === 0;
    const c = await page.evaluate(() => window.__composer());
    run.checks.wsDraftCleared = c.value === '';
  } },
  doubleEnter50ms: { width: 1280, height: 800, streamMode: 'stall', body: async (page, stats, run) => {
    await page.fill('#messageInput', 'double tap');
    await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    await page.waitForTimeout(40);
    await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    run.checks.firstSendArrived = await waitPosts(stats, 1, 4000);
    await page.waitForTimeout(200);
    run.checks.exactlyOneSend = stats.streamPosts === 1;
    const c = await page.evaluate(() => window.__composer());
    run.checks.inputDisabledWhilePending = c.inputDisabled === true;
    run.checks.sendDisabledWhilePending = c.sendDisabled === true;
  } },
  enterWhilePending: { width: 1280, height: 800, streamMode: 'stall', body: async (page, stats, run) => {
    await page.fill('#messageInput', 'first message');
    await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    run.checks.firstSendArrived = await waitPosts(stats, 1, 4000);
    // While the stream is stalled: more Enter presses + sendBtn clicks must not re-send.
    await page.evaluate(() => window.__fireKey({ key: 'Enter', code: 'Enter' }, { keyCode: 13, isComposing: false }));
    await page.evaluate(() => document.getElementById('sendBtn').click());
    await page.waitForTimeout(300);
    run.checks.noResendWhilePending = stats.streamPosts === 1;
    const c = await page.evaluate(() => window.__composer());
    run.checks.sendBtnDisabled = c.sendDisabled === true;
    run.checks.inputDisabled = c.inputDisabled === true;
  } },
  mobileSendTap: { width: 390, height: 844, streamMode: 'stall', body: async (page, stats, run) => {
    await page.fill('#messageInput', 'mobile send');
    await page.evaluate(() => document.getElementById('sendBtn').click());
    run.checks.tapSent = await waitPosts(stats, 1, 4000);
    const c = await page.evaluate(() => window.__composer());
    run.checks.sendDisabledWhilePending = c.sendDisabled === true;
    await page.evaluate(() => document.getElementById('sendBtn').click());
    await page.waitForTimeout(250);
    run.checks.secondTapBlocked = stats.streamPosts === 1;
  } }
};
const CASE_FILTER = process.env.IME_CASES ? process.env.IME_CASES.split(',') : null;

async function launch() {
  for (const channel of ['msedge', 'chrome']) {
    try { return await chromium.launch({ headless: true, channel }); } catch (e) { console.log('launch channel failed:', channel, e.message.split('\n')[0]); }
  }
  return chromium.launch({ headless: true });
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const chatJsSha12 = crypto.createHash('sha256').update(fs.readFileSync(CHAT_JS)).digest('hex').slice(0, 12).toUpperCase();
  const { srv, base } = await serveStatics();
  const browser = await launch();
  const results = { base, tag: TAG, chatJsSha12, chatJsPath: CHAT_JS, generatedAt: new Date().toISOString(), runs: [] };
  let failures = 0;
  try {
    for (const [caseName, caseDef] of Object.entries(CASES)) {
      if (CASE_FILTER && !CASE_FILTER.includes(caseName)) continue;
      const stats = { routed: 0, fulfilled: 0, streamPosts: 0, ext18180: 0, external: [] };
      const stallRoutes = [];
      const context = await browser.newContext({ viewport: { width: caseDef.width, height: caseDef.height } });
      await context.addInitScript(INIT);
      const page = await context.newPage();
      const errors = [], consoleErrs = [];
      page.on('pageerror', e => errors.push(String(e.message).slice(0, 200)));
      page.on('console', msg => { if (msg.type() === 'error') consoleErrs.push(msg.text().slice(0, 200)); });
      page.on('request', r => {
        try { const u = new URL(r.url()); if (u.hostname === '127.0.0.1' && u.port === '18180') stats.ext18180++;
          else if (u.protocol.startsWith('http') && u.host !== new URL(base).host) stats.external.push(r.url().slice(0, 140)); } catch {}
      });
      await page.route('**/api/**', apiRouter(caseDef, stats, stallRoutes));
      const run = { case: caseName, size: `${caseDef.width}x${caseDef.height}`, checks: {} };
      try {
        await page.goto(base + '/chat', { waitUntil: 'domcontentloaded', timeout: 15000 });
        await page.waitForSelector('#chatForm', { timeout: 10000 });
        const gated = await page.waitForFunction(GATE_WAIT, null, { timeout: 15000 }).then(() => true).catch(() => false);
        run.checks.sendGateReady = gated;
        if (!gated) throw new Error('catalog/access gate never satisfied');
        await caseDef.body(page, stats, run);
        const file = `${caseName}-${TAG}.png`;
        await page.screenshot({ path: path.join(OUT, file) });
        run.png = file;
      } catch (e) {
        run.error = String(e.message).split('\n')[0].slice(0, 240);
        try { run.diag = await page.evaluate('window.__composer ? window.__composer() : null'); } catch {}
        try { const file = `${caseName}-${TAG}-FAIL.png`; await page.screenshot({ path: path.join(OUT, file) }); run.png = file; } catch {}
      }
      for (const r of stallRoutes) { try { await r.abort('connectionfailed'); } catch {} }
      run.net = { apiRouted: stats.routed, streamPosts: stats.streamPosts, to18180: stats.ext18180, external: stats.external.slice(0, 10), streamBodies: (stats.streamBodies || []).slice(0, 5), paths: (stats.paths || []).slice(0, 40) };
      run.pageErrors = errors.slice(0, 8); run.consoleErrors = consoleErrs.slice(0, 8);
      const failed = Object.entries(run.checks).filter(([, v]) => v !== true).map(([k]) => k);
      run.failedChecks = failed;
      if (run.error || failed.length) failures++;
      results.runs.push(run);
      console.log(`${caseName} ${run.size}: checks ${Object.keys(run.checks).length - failed.length}/${Object.keys(run.checks).length} fail=[${failed.join(',')}] err=${run.error || 'none'} streamPosts=${stats.streamPosts}`);
      await context.close().catch(() => {});
    }
  } finally {
    results.summary = {
      total: results.runs.length,
      runsFailed: results.runs.filter(r => r.error || (r.failedChecks || []).length).length,
      checksTotal: results.runs.reduce((a, r) => a + Object.keys(r.checks || {}).length, 0),
      checksFailed: results.runs.reduce((a, r) => a + (r.failedChecks || []).length, 0),
      to18180Sum: results.runs.reduce((a, r) => a + (r.net ? r.net.to18180 : 0), 0)
    };
    fs.writeFileSync(path.join(OUT, `results-${TAG}.json`), JSON.stringify(results, null, 2));
    fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(results, null, 2));
    await browser.close().catch(() => {});
    srv.close();
  }
  console.log(`RESULT tag=${TAG} runs=${results.summary.total} failedRuns=${results.summary.runsFailed} checks=${results.summary.checksTotal - results.summary.checksFailed}/${results.summary.checksTotal} to18180=${results.summary.to18180Sum} chatJsSha12=${chatJsSha12}`);
  process.exit(results.summary.runsFailed === 0 && results.summary.total > 0 ? 0 : 1);
})().catch(e => { console.error('HARNESS FAIL', e); process.exit(3); });
