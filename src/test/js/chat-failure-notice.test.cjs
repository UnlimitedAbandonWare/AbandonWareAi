'use strict';
// devin-chat-failure-notice-20261018: offline fixture test for the send-failure
// path in chat-ui. Serves source statics on 127.0.0.1:<free port>; every
// /api/** call is route.fulfill'ed or stalled. No request may reach
// 127.0.0.1:18180 or any external host (counted + asserted).
// Usage: node src/test/js/chat-failure-notice.test.cjs
//   env CFN_OUT=<dir> CFN_TAG=run1 CFN_SIZES=390x844,1280x800 CFN_CASES=s503json
// Exit 0 = all checks pass; 1 = >=1 check failed (REAL_DEFECT); 3 = harness error.
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const OUT = process.env.CFN_OUT || path.join(ROOT, 'data', 'agent-handoff', 'devin-chat-failure-notice-20261018');
const TAG = process.env.CFN_TAG || 'run1';
const { chromium } = require(path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'));
const TEMPLATE = path.join(ROOT, 'main', 'resources', 'templates', 'chat-ui.html');
const STATIC = path.join(ROOT, 'main', 'resources', 'static');
const CHAT_JS = path.join(STATIC, 'js', 'chat.js');
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
  '.woff': 'font/woff', '.woff2': 'font/woff2', '.map': 'application/json', '.txt': 'text/plain; charset=utf-8'
};
const ALL_SIZES = [
  { name: '390x844', width: 390, height: 844 },
  { name: '768x1024', width: 768, height: 1024 },
  { name: '1280x800', width: 1280, height: 800 }
].filter(s => !process.env.CFN_SIZES || process.env.CFN_SIZES.split(',').includes(s.name));
const MODELS = [
  { id: 'gemma4:26b', modelId: 'gemma4:26b', provider: 'ollama', status: 'installed', selectable: true, defaultChoice: true },
  { id: 'fixture:alt-b', modelId: 'fixture-alt-b', provider: 'ollama', status: 'installed', selectable: true }
];
// chat-settings-bridge.js swallows sendBtn clicks + composer Enter (capture
// listeners, ready=false) until a *valid* preferences snapshot arrives and the
// model catalog is ready. Empty effective -> no pending overrides -> gate opens.
const PREFS_SNAPSHOT = {
  revision: 1, hash: null, defaultsVersion: 'fixture-v1', sources: {},
  overrides: {}, effective: {}, factoryDefaults: {}, ownerScopeId: null
};
// streamMode: how POST /api/chat/stream fails.
const CASES = {
  s503json: { streamMode: 'fulfill', status: 503, contentType: 'application/json', body: JSON.stringify({ reasonCode: 'backend_unavailable' }), expectKind: 'backend_unavailable' },
  s503html: { streamMode: 'fulfill', status: 503, contentType: 'text/html', body: '<html><body><h1>503 Service Unavailable</h1></body></html>', expectKind: 'service_unavailable' },
  netabort: { streamMode: 'abort', expectKind: 'network_error' },
  // ssestall: no response -> transport deadline ~5s -> StreamClientDeadlineError
  // -> generic renderChatFailureNotice path (chat.js:7164) which does NOT call
  // applyChatFailureState, so dataset.failureKind stays null by design.
  ssestall: { streamMode: 'stall', expectKind: null }
};
const CASE_FILTER = process.env.CFN_CASES ? process.env.CFN_CASES.split(',') : null;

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
      if (caseDef.streamMode === 'abort') { stats.fulfilled++; return route.abort('connectionfailed'); }
      if (caseDef.streamMode === 'stall') { stallRoutes.push(route); return new Promise(() => {}); } // never responds
      stats.fulfilled++;
      return route.fulfill({ status: caseDef.status, contentType: caseDef.contentType, body: caseDef.body });
    }
    if (p === '/api/chat/ui-heartbeat') { stats.fulfilled++; return route.fulfill({ status: 200, body: '' }); }
    if (p === '/api/chat/models' || p === '/api/chat/models/recheck') return json(200, MODELS);
    if (p === '/api/chat/sessions') return json(200, []); // empty array -> chatAccessState "ready"
    if (p === '/api/chat/state') return json(200, { persisted: false, attachable: false });
    if (p === '/api/settings/preferences') return json(200, PREFS_SNAPSHOT);
    return json(404, { reasonCode: 'fixture_not_registered', path: p });
  };
}

const MEASURE = `(() => {
  const r = el => { if (!el) return null; const b = el.getBoundingClientRect();
    return { x: +b.x.toFixed(1), y: +b.y.toFixed(1), w: +b.width.toFixed(1), h: +b.height.toFixed(1),
      top: +b.top.toFixed(1), bottom: +b.bottom.toFixed(1), left: +b.left.toFixed(1), right: +b.right.toFixed(1),
      inView: b.bottom > 0 && b.top < innerHeight && b.right > 0 && b.left < innerWidth,
      nonzero: b.width > 0 && b.height > 0 }; };
  const overlap = (a, b) => a && b ? Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)) * Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) : 0;
  const notices = Array.from(document.querySelectorAll('.chat-failure-notice'));
  const last = notices[notices.length - 1] || null;
  const host = last ? last.closest('.message.assistant') : null;
  const action = last ? last.querySelector('button.ghost, a.ghost') : null;
  return {
    noticeCount: notices.length,
    notice: r(last),
    noticeVisible: last ? (r(last).nonzero && getComputedStyle(last).visibility !== 'hidden') : false,
    noticeInTranscript: !!(last && last.closest('#chatWindow')),
    noticeText: last ? last.textContent.slice(0, 120) : null,
    actionLabel: action ? action.textContent.trim() : null,
    actionTag: action ? action.tagName.toLowerCase() : null,
    failureKind: host && host.dataset ? host.dataset.failureKind || null : null,
    failureStatus: host && host.dataset ? host.dataset.failureStatus || null : null,
    composer: r(document.querySelector('#chatForm')),
    composerDock: r(document.querySelector('.composer-dock')),
    overlapComposerPx2: last ? +overlap(r(last), r(document.querySelector('#chatForm'))).toFixed(1) : null,
    overlapDockPx2: last ? +overlap(r(last), r(document.querySelector('.composer-dock'))).toFixed(1) : null,
    inputValue: document.querySelector('#messageInput') ? document.querySelector('#messageInput').value : null,
    inputDisabled: document.querySelector('#messageInput') ? document.querySelector('#messageInput').disabled : null,
    sendDisabled: document.querySelector('#sendBtn') ? document.querySelector('#sendBtn').disabled : null,
    hOverflowPx: Math.max(0, document.documentElement.scrollWidth - innerWidth),
    mcEvents: window.__mcEvents || [],
    streamStatus: document.querySelector('#streamStatus') ? document.querySelector('#streamStatus').textContent : null
  }; })()`;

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
  const results = { base, tag: TAG, chatJsSha12, generatedAt: new Date().toISOString(), runs: [] };
  const shots = [];
  let failures = 0;
  try {
    for (const size of ALL_SIZES) {
      for (const [caseName, caseDef] of Object.entries(CASES)) {
        if (CASE_FILTER && !CASE_FILTER.includes(caseName)) continue;
        const stats = { routed: 0, fulfilled: 0, streamPosts: 0, ext18180: 0, external: [] };
        const stallRoutes = [];
        const context = await browser.newContext({ viewport: { width: size.width, height: size.height } });
        await context.addInitScript(() => {
          window.__mcEvents = [];
          window.__rejections = [];
          window.__fetchLog = [];
          window.__sendClicks = 0;
          document.addEventListener('chat:model-catalog', e => window.__mcEvents.push(JSON.stringify(e.detail)));
          window.addEventListener('unhandledrejection', e => window.__rejections.push(String(e.reason && (e.reason.stack || e.reason.message || e.reason)).slice(0, 400)));
          document.addEventListener('click', e => { if (e.target && e.target.id === 'sendBtn') window.__sendClicks++; }, true);
          const of = window.fetch.bind(window);
          window.fetch = (...a) => { window.__fetchLog.push(String(a[0] && a[0].url ? a[0].url : a[0]).slice(0, 120)); return of(...a); };
        });
        const page = await context.newPage();
        const errors = [], consoleErrs = [];
        page.on('pageerror', e => errors.push(String(e.message).slice(0, 200)));
        page.on('console', msg => { if (msg.type() === 'error') consoleErrs.push(msg.text().slice(0, 200)); });
        page.on('request', r => {
          try { const u = new URL(r.url()); if (u.hostname === '127.0.0.1' && u.port === '18180') stats.ext18180++;
            else if (u.protocol.startsWith('http') && u.host !== new URL(base).host) stats.external.push(r.url().slice(0, 140)); } catch {}
        });
        await page.route('**/api/**', apiRouter(caseDef, stats, stallRoutes));
        const run = { size: size.name, case: caseName, checks: {} };
        const draft = `draft-${caseName}-${size.name}-keep-me`;
        try {
          await page.goto(base + '/chat', { waitUntil: 'domcontentloaded', timeout: 15000 });
          await page.waitForSelector('#chatForm', { timeout: 10000 });
          await page.fill('#messageInput', draft);
          // Wait for the real send gate:
          // 1) model catalog ready event (chat.js chatModelCatalogReady)
          // 2) settings bridge ready flag (chat-settings-bridge capture listener
          //    swallows clicks/Enter while !ready; needs valid preferences)
          // 3) access notice hidden (chatAccessState ready via sessions 200)
          const gated = await page.waitForFunction(
            () => (window.__mcEvents || []).some(e => { try { return JSON.parse(e).ready === true; } catch { return false; } })
              && document.getElementById('modelSelect')?.dataset?.awxSettingsReady === 'ready'
              && document.getElementById('chatAccessNotice')?.hidden === true
              && document.querySelector('#sendBtn') && !document.querySelector('#sendBtn').disabled
              && document.querySelector('#messageInput') && !document.querySelector('#messageInput').disabled,
            null, { timeout: 15000 }).then(() => true).catch(() => false);
          run.checks.sendEnabledBeforeSend = gated;
          if (!gated) throw new Error('catalog/access gate never satisfied');
          await page.evaluate(() => document.getElementById('sendBtn').click());
          await page.waitForSelector('.chat-failure-notice', { timeout: 25000 });
          await page.waitForTimeout(350);
          const m1 = await page.evaluate(MEASURE);
          run.metrics = m1;
          run.checks.noticePresent = m1.noticeCount >= 1 && m1.noticeVisible === true;
          run.checks.noticeInTranscript = m1.noticeInTranscript === true;
          run.checks.noComposerOverlap = m1.overlapComposerPx2 === 0 && m1.overlapDockPx2 === 0;
          run.checks.inputPreserved = m1.inputValue === draft;
          run.checks.sendReEnabled = m1.sendDisabled === false && m1.inputDisabled === false;
          run.checks.actionPresent = m1.actionTag === 'button' || m1.actionTag === 'a';
          run.checks.expectedKind = m1.failureKind === caseDef.expectKind;
          run.checks.noHOverflow = m1.hOverflowPx === 0;
          run.checks.noLeak = stats.ext18180 === 0 && stats.external.length === 0;
          run.checks.streamAttempted = stats.streamPosts >= 1;
          // functional retry: preserved draft + re-enabled send -> second failure notice
          await page.evaluate(() => document.getElementById('sendBtn').click());
          const retried = await page.waitForFunction(
            n => document.querySelectorAll('.chat-failure-notice').length >= n,
            m1.noticeCount + 1, { timeout: 25000 }).then(() => true).catch(() => false);
          run.checks.retryResend = retried;
          const m2 = await page.evaluate(MEASURE);
          run.metricsAfterRetry = { noticeCount: m2.noticeCount, inputValue: m2.inputValue, sendDisabled: m2.sendDisabled };
          // screenshot with the latest notice scrolled into view
          await page.evaluate(() => { const ns = document.querySelectorAll('.chat-failure-notice'); const l = ns[ns.length - 1]; if (l) l.scrollIntoView({ block: 'center' }); });
          await page.waitForTimeout(150);
          const file = `${size.name}-${caseName}-${TAG}.png`;
          await page.screenshot({ path: path.join(OUT, file) });
          shots.push({ file, label: `${size.name} ${caseName} ${TAG}` });
          run.png = file;
        } catch (e) {
          run.error = String(e.message).split('\n')[0].slice(0, 240);
          try { run.postClickDiag = await page.evaluate(`(() => ({ rejections: window.__rejections || [], sendClicks: window.__sendClicks,
            fetchLog: (window.__fetchLog || []).slice(-15), mcEvents: window.__mcEvents,
            accessNoticeHidden: document.getElementById('chatAccessNotice')?.hidden,
            inputDisabled: document.querySelector('#messageInput')?.disabled,
            sendDisabled: document.querySelector('#sendBtn')?.disabled, msgCount: document.querySelectorAll('#chatWindow .message').length,
            userBubbles: document.querySelectorAll('#chatWindow .message.user').length,
            assistantBubbles: document.querySelectorAll('#chatWindow .message.assistant').length,
            inputValue: document.querySelector('#messageInput')?.value?.slice(0, 60),
            streamStatus: document.querySelector('#streamStatus')?.textContent, coreStatus: document.querySelector('#coreStatusRail')?.dataset?.coreStatus }))()`); } catch {}
          try { const file = `${size.name}-${caseName}-${TAG}-FAIL.png`; await page.screenshot({ path: path.join(OUT, file) }); run.png = file; shots.push({ file, label: `${size.name} ${caseName} ${TAG} FAIL` }); } catch {}
        }
        for (const r of stallRoutes) { try { await r.abort('connectionfailed'); } catch {} }
        run.net = { apiRouted: stats.routed, apiFulfilled: stats.fulfilled, streamPosts: stats.streamPosts, to18180: stats.ext18180, external: stats.external.slice(0, 10), paths: (stats.paths || []).slice(0, 40) };
        run.pageErrors = errors.slice(0, 8); run.consoleErrors = consoleErrs.slice(0, 8);
        const failed = Object.entries(run.checks).filter(([, v]) => v !== true).map(([k]) => k);
        run.failedChecks = failed;
        if (run.error || failed.length) failures++;
        results.runs.push(run);
        console.log(`${size.name} ${caseName}: checks ${Object.keys(run.checks).length - failed.length}/${Object.keys(run.checks).length} fail=[${failed.join(',')}] err=${run.error || 'none'} kind=${run.metrics ? run.metrics.failureKind : '-'} action=${run.metrics ? run.metrics.actionLabel : '-'}`);
        await context.close().catch(() => {});
      }
    }
    // contact sheet (same technique as viewport_check: in-browser base64 grid)
    if (shots.length) {
      const sheet = await browser.newPage({ viewport: { width: 1340, height: 1000 } });
      const cells = shots.map(s => {
        const b64 = fs.readFileSync(path.join(OUT, s.file)).toString('base64');
        return `<figure style="margin:0"><figcaption style="padding:4px 6px;background:#222">${s.label}</figcaption><img src="data:image/png;base64,${b64}" style="width:100%;display:block;border:1px solid #444"></figure>`;
      }).join('');
      await sheet.setContent(`<!doctype html><body style="margin:0;background:#111;color:#eee;font:13px/1.3 monospace"><div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:8px">${cells}</div></body>`);
      await sheet.waitForTimeout(400);
      const sheetFile = `contact-sheet-${TAG}.png`;
      await sheet.screenshot({ path: path.join(OUT, sheetFile), fullPage: true });
      results.contactSheet = sheetFile;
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
  console.log(`RESULT tag=${TAG} runs=${results.summary.total} failedRuns=${results.summary.runsFailed} checks=${results.summary.checksTotal - results.summary.checksFailed}/${results.summary.checksTotal} to18180=${results.summary.to18180Sum}`);
  process.exit(results.summary.runsFailed === 0 && results.summary.total > 0 ? 0 : 1);
})().catch(e => { console.error('HARNESS FAIL', e); process.exit(3); });
