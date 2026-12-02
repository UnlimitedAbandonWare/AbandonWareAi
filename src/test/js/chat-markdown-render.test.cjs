'use strict';
// chat-markdown-render.test.cjs — RED/GREEN contract for devin-chat-md-render-20261018.
// Verifies that a restored assistant answer in the main /chat transcript is routed
// through ChatAnswerRenderer (marked + DOMPurify) instead of landing as raw text.
// Env MDR_CHATJS = absolute path of a patched chat.js to serve instead of the live one.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const { chromium } = require(path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'));
const TEMPLATE = path.join(ROOT, 'main', 'resources', 'templates', 'chat-ui.html');
const STATIC = path.join(ROOT, 'main', 'resources', 'static');
const CHATJS_OVERRIDE = process.env.MDR_CHATJS ? path.resolve(process.env.MDR_CHATJS) : null;
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.png': 'image/png',
  '.svg': 'image/svg+xml', '.woff': 'font/woff', '.woff2': 'font/woff2', '.map': 'application/json'
};

const ANSWER = [
  '표와 코드를 함께 렌더합니다.',
  '',
  '| 단계 | 호출 | 결과 |',
  '|---|---|---|',
  '| 목록 | GET /api/chat/sessions | rows |',
  '| 상세 | GET /api/chat/sessions/{id} | messages |',
  '',
  '```js',
  'const meta = classifyChatFailure({ status: 200 });',
  '```',
  '',
  '<img src="https://invalid.example/pixel" onerror="window.__xss=1"><script>window.__xss=2</script>'
].join('\n');

const FIXTURE = {
  sessions: [{ id: 7, title: 'markdown restore', answerMode: 'AUTO' }],
  detail: {
    id: 7,
    messages: [
      { role: 'user', content: '표와 코드 fence, img onerror를 섞어서 답해줘.', turnId: 71 },
      { role: 'assistant', content: ANSWER, turnId: 72 }
    ],
    turnTraces: [], settings: {}
  }
};

function serveStatics() {
  return new Promise((resolve, reject) => {
    const srv = http.createServer((req, res) => {
      let p;
      try { p = decodeURIComponent(new URL(req.url, 'http://x').pathname); } catch { res.writeHead(400); return res.end(); }
      let file;
      if (p === '/' || p === '/chat' || p === '/chat-ui' || p === '/chat-ui.html') file = TEMPLATE;
      else if (CHATJS_OVERRIDE && p === '/js/chat.js') file = CHATJS_OVERRIDE;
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

test('restored assistant answer renders markdown through ChatAnswerRenderer', async (t) => {
  const { srv, base } = await serveStatics();
  let browser;
  try {
    for (const channel of ['msedge', 'chrome']) {
      try { browser = await chromium.launch({ headless: true, channel }); break; }
      catch { /* next channel */ }
    }
    if (!browser) browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();
    const pageErrors = [];
    page.on('pageerror', e => pageErrors.push(String(e.message).slice(0, 160)));
    const ext18180 = { count: 0 };
    page.on('request', r => {
      try { const u = new URL(r.url()); if (u.hostname === '127.0.0.1' && u.port === '18180') ext18180.count++; } catch { }
    });
    await page.route('**/api/**', async route => {
      const p = new URL(route.request().url()).pathname;
      const json = (status, body) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
      if (p === '/api/chat/ui-heartbeat') return route.fulfill({ status: 200, body: '' });
      if (p === '/api/chat/models' || p === '/api/chat/models/recheck') {
        return json(200, [{ id: 'fixture:m', modelId: 'fixture-m', provider: 'ollama', status: 'installed', selectable: true, defaultChoice: true }]);
      }
      if (p === '/api/chat/sessions') return json(200, FIXTURE.sessions);
      if (p === '/api/chat/sessions/7') return json(200, FIXTURE.detail);
      if (p === '/api/chat/state') return json(200, { persisted: false, attachable: false });
      if (p === '/api/settings/preferences') return json(404, { reasonCode: 'fixture_not_registered' });
      return json(404, { reasonCode: 'fixture_not_registered', path: p });
    });
    await page.goto(base + '/chat', { waitUntil: 'domcontentloaded', timeout: 15000 });
    await page.waitForSelector('#chatForm', { timeout: 8000 });
    if (await page.evaluate(() => !document.getElementById('historyPanel')?.open)) {
      await page.click('#historyPanel > summary');
    }
    await page.waitForSelector('[data-session-list-row]', { state: 'visible', timeout: 8000 });
    await page.click('[data-session-list-row]');
    await page.waitForSelector('#chatWindow .message.assistant', { timeout: 8000 });
    await page.waitForTimeout(400);

    const probe = await page.evaluate(() => {
      const bubble = document.querySelector('#chatWindow .message.assistant');
      if (!bubble) return { missing: true };
      return {
        cls: bubble.className,
        hasTable: Boolean(bubble.querySelector('table')),
        tdCount: bubble.querySelectorAll('td').length,
        hasPreCode: Boolean(bubble.querySelector('pre code')),
        hasStrong: Boolean(bubble.querySelector('strong')),
        hasImg: Boolean(bubble.querySelector('img')),
        hasScript: Boolean(bubble.querySelector('script')),
        hasOnerror: Boolean(bubble.querySelector('[onerror]')),
        xss: Boolean(window.__xss),
        textHead: (bubble.textContent || '').slice(0, 120),
        rawFence: (bubble.textContent || '').includes('```'),
        rawTableSyntax: (bubble.textContent || '').includes('|---')
      };
    });
    assert.equal(ext18180.count, 0, 'no request may reach 127.0.0.1:18180');
    assert.equal(pageErrors.length, 0, 'page errors: ' + pageErrors.join(' | '));
    assert(!probe.missing, 'assistant bubble missing');
    assert(probe.hasTable, 'markdown table must render as <table>');
    assert(probe.tdCount >= 4, 'table cells missing');
    assert(probe.hasPreCode, 'code fence must render as <pre><code>');
    assert(!probe.hasImg, 'raw <img> must not survive');
    assert(!probe.hasScript, 'raw <script> must not survive');
    assert(!probe.hasOnerror, 'onerror attribute must not survive');
    assert(!probe.xss, 'XSS payload executed');
    assert(!probe.rawTableSyntax, 'raw table pipes still visible as literal text');
    assert(!probe.rawFence, 'raw fence markers still visible as literal text');
    assert(/chat-answer-body/.test(probe.cls), 'renderer class missing: ' + probe.cls);
  } finally {
    if (browser) await browser.close().catch(() => { });
    srv.close();
  }
});
