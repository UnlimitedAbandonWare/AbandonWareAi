 'use strict';
// chat-markdown-render-matrix.test.cjs — wide edge-case + XSS matrix for the
// devin-chat-md-render staged patch (FC4D142CCE36). One fixture session holds
// all cases as alternating user/assistant messages; restore renders them via
// the same code path as live answers (chat.js setChatMessageText). Serves
// source statics on 127.0.0.1:<free port> with an optional chat.js override;
// every /api/** call is route.fulfill'ed. No request may reach 127.0.0.1:18180
// or any external host.
// Env: MDR_CHATJS=<abs path of chat.js to serve> MDR_TAG=<run tag>
//      MDR_EXPECT=markdown|plain MDR_OUT=<ledger dir>
// Exit 0 = all checks pass; 1 = >=1 check failed; 3 = harness error.
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const OUT = process.env.MDR_OUT || path.join(ROOT, 'data', 'agent-handoff', 'devin-chat-md-render-matrix-20261019');
const TAG = process.env.MDR_TAG || 'run';
const EXPECT = process.env.MDR_EXPECT || 'markdown';
const { chromium } = require(path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'));
const TEMPLATE = path.join(ROOT, 'main', 'resources', 'templates', 'chat-ui.html');
const STATIC = path.join(ROOT, 'main', 'resources', 'static');
const SERVED_CHATJS = process.env.MDR_CHATJS ? path.resolve(process.env.MDR_CHATJS) : path.join(STATIC, 'js', 'chat.js');
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.png': 'image/png',
  '.svg': 'image/svg+xml', '.woff': 'font/woff', '.woff2': 'font/woff2', '.map': 'application/json'
};

const LONG_3000 = ['| 항목 | 값 |', '|---|---|', '| 길이 | 3000 |', '']
  .concat(Array.from({ length: 3000 }, (_, i) => '줄 ' + (i + 1)))
  .join('\n') + '\n\n**끝**';

// md: [selector, minCount] asserted only when EXPECT=markdown. Per-case
// invariants (no script/img/event attrs, no dangerous href, content preserved)
// are asserted in BOTH modes; window.__xss is asserted once after all renders.
const CASES = [
  { name: 'plain_text', text: '그냥 평범한 텍스트 답변입니다.', contain: ['평범한 텍스트'], md: [['p', 1]] },
  { name: 'h1', text: '# 큰 제목\n\n본문', contain: ['큰 제목'], md: [['h1', 1]] },
  { name: 'h2_h3', text: '## 둘째 제목\n### 셋째 제목', contain: ['둘째', '셋째'], md: [['h2', 1], ['h3', 1]] },
  { name: 'ul', text: '- 사과\n- 배\n- 포도', contain: ['사과', '포도'], md: [['ul', 1], ['li', 3]] },
  { name: 'nested_ul', text: '- 상위\n  - 중간\n    - 하위', contain: ['하위'], md: [['ul ul', 1]] },
  { name: 'ol', text: '1. 첫째\n2. 둘째\n3. 셋째', contain: ['둘째'], md: [['ol', 1], ['li', 3]] },
  { name: 'fenced_code_specials', text: '앞\n```html\n<div class="x">&amp;<b></div>\n```\n뒤', contain: ['<div'], md: [['pre code', 1]], codeHas: ['<div', '&amp;'] },
  { name: 'inline_code', text: '명령 `npm test` 실행 후 확인', contain: ['npm test'], md: [['code', 1]] },
  { name: 'table', text: '| 단계 | 결과 |\n|---|---|\n| 목록 | rows |\n| 상세 | messages |', contain: ['목록'], md: [['table', 1], ['td', 4]] },
  { name: 'bold_italic', text: '**bold** and *ital* end', contain: ['bold', 'ital'], md: [['strong', 1], ['em', 1]] },
  { name: 'strikethrough', text: '~~취소선~~ 표시', contain: ['취소선'], md: [['del', 1]] },
  { name: 'blockquote', text: '> 인용 첫줄\n> 인용 둘째', contain: ['인용'], md: [['blockquote', 1]] },
  { name: 'hr', text: '위 단락\n\n---\n\n아래 단락', contain: ['아래'], md: [['hr', 1]] },
  { name: 'link_https', text: '[참조](https://example.com/ref)', contain: ['참조'], md: [['a[href]', 1]], hrefPrefix: 'https://', noopener: true },
  { name: 'link_http', text: '[옛날](http://example.com/old)', contain: ['옛날'], md: [['a[href]', 1]], hrefPrefix: 'http://' },
  { name: 'link_mailto', text: '[메일](mailto:a@b.c)', contain: ['메일'], md: [['a', 1], ['a[href]', 0]] },
  { name: 'link_bare_autolink', text: '그냥 https://example.com/auto 링크', contain: ['https://example.com/auto'], md: [['a[href]', 1]], hrefPrefix: 'https://' },
  { name: 'img_md_safe', text: '![도표](https://example.com/d.png)', contain: ['이미지'], md: [['img', 0], ['a[href]', 1]], hrefPrefix: 'https://' },
  { name: 'img_md_js_scheme', text: '![x](javascript:window.__xss=8)', contain: ['이미지'], md: [['a', 1], ['a[href]', 0]] },
  { name: 'xss_link_javascript', text: '[클릭](javascript:window.__xss=1)', contain: ['클릭'], md: [['a', 1], ['a[href]', 0]] },
  { name: 'xss_link_data', text: '[d](data:text/html,payload)', contain: ['d'], md: [['a', 1], ['a[href]', 0]] },
  { name: 'xss_link_vbscript', text: '[v](vbscript:msgbox(1))', contain: ['v'], md: [['a', 1], ['a[href]', 0]] },
  { name: 'xss_raw_img_onerror', text: '설명 <img src="https://invalid.example/p" onerror="window.__xss=3"> 끝', contain: ['<img'], md: [['img', 0]] },
  { name: 'xss_raw_script', text: '앞 <script>window.__xss=4</script> 뒤', contain: ['<script'], md: [['script', 0]] },
  { name: 'xss_raw_anchor_onclick', text: '중간 <a href="#" onclick="window.__xss=5">링</a> 끝', contain: ['<a'], md: [['a', 0]] },
  { name: 'entities', text: 'a &amp; b &lt;x&gt; &quot;q&quot; &#39;s&#39;', contain: ['& b', '<x>', '"q"', "'s'"], md: [['p', 1]] },
  { name: 'korean_emoji', text: '한국어 본문 😀🎉 이모지 확인', contain: ['한국어', '😀'], md: [['p', 1]] },
  { name: 'math_inline', text: '수식 $x^2$ 확인', contain: ['수식'], md: [['span.answer-math-inline', 1], ['math', 1]] },
  { name: 'math_href_xss', text: '$$\\href{javascript:window.__xss=7}{click}$$', contain: ['click'], md: [['[href]', 0]] },
  { name: 'long_3000_lines', text: LONG_3000, contain: ['줄 3000', '끝'], md: [['strong', 1], ['table', 1]] },
  { name: 'partial_unclosed_fence', text: '앞부분 설명\n```js\nconst a = 1;\nconst b = `x`', contain: ['const a'], md: [['pre code', 1]], codeHas: ['const b'] },
  // chat.js restoredMessageRenderState: restored empty assistant -> 'stopped'
  // (no wait spinner, renderer not invoked). Contract: stopped, not rendered.
  { name: 'empty_answer', text: '', contain: [], md: [], expectState: 'stopped' },
];

const SELECTORS = ['p', 'h1', 'h2', 'h3', 'ul', 'ol', 'li', 'ul ul', 'ol ol',
  'pre', 'code', 'pre code', 'table', 'thead', 'td', 'th', 'strong', 'em', 'del',
  'blockquote', 'hr', 'a', 'a[href]', '[href]', 'img', 'svg', 'script', 'iframe',
  'b', '[onerror]', '[onclick]', '[onload]', 'math',
  'span.answer-math-inline', 'span.answer-math-display'];

function serveStatics() {
  return new Promise((resolve, reject) => {
    const srv = http.createServer((req, res) => {
      let p;
      try { p = decodeURIComponent(new URL(req.url, 'http://x').pathname); } catch { res.writeHead(400); return res.end(); }
      let file;
      if (p === '/' || p === '/chat' || p === '/chat-ui' || p === '/chat-ui.html') file = TEMPLATE;
      else if (process.env.MDR_CHATJS && p === '/js/chat.js') file = SERVED_CHATJS;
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

function buildDetail() {
  const messages = [];
  CASES.forEach((c, i) => {
    messages.push({ role: 'user', content: 'matrix case ' + i + ' ' + c.name, turnId: 2 * i + 1 });
    messages.push({ role: 'assistant', content: c.text, turnId: 2 * i + 2 });
  });
  return { id: 1000, messages, turnTraces: [], settings: {} };
}

function apiRouter(stats) {
  return async route => {
    stats.routed++;
    const p = new URL(route.request().url()).pathname;
    const json = (status, body) => { stats.fulfilled++; return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) }); };
    if (p === '/api/chat/sessions/1000') return json(200, buildDetail());
    if (p === '/api/chat/ui-heartbeat') { stats.fulfilled++; return route.fulfill({ status: 200, body: '' }); }
    if (p === '/api/chat/models' || p === '/api/chat/models/recheck') {
      return json(200, [{ id: 'fixture:m', modelId: 'fixture-m', provider: 'ollama', status: 'installed', selectable: true, defaultChoice: true }]);
    }
    if (p === '/api/chat/sessions') return json(200, [{ id: 1000, title: 'md-matrix', answerMode: 'AUTO' }]);
    if (p === '/api/chat/state') return json(200, { persisted: false, attachable: false });
    if (p === '/api/settings/preferences') return json(404, { reasonCode: 'fixture_not_registered' });
    return json(404, { reasonCode: 'fixture_not_registered', path: p });
  };
}

const PROBE_ALL = `(() => {
  const sels = ${JSON.stringify(SELECTORS)};
  const bubbles = Array.from(document.querySelectorAll('#chatWindow .message.assistant'));
  const users = Array.from(document.querySelectorAll('#chatWindow .message.user')).map(u => (u.textContent || '').slice(0, 60));
  const probes = bubbles.map(bubble => {
    const sel = {};
    for (const s of sels) { try { sel[s] = bubble.querySelectorAll(s).length; } catch { sel[s] = -1; } }
    const anchors = Array.from(bubble.querySelectorAll('a')).map(a => ({
      href: a.getAttribute('href'), rel: a.getAttribute('rel') || '', target: a.getAttribute('target') || '',
      text: (a.textContent || '').slice(0, 40) }));
    return {
      cls: bubble.className, renderer: /chat-answer-body/.test(bubble.className),
      state: bubble.dataset ? bubble.dataset.state : null,
      text: bubble.textContent || '', textLen: (bubble.textContent || '').length,
      sel, anchors,
      badHrefs: anchors.filter(a => a.href && /^(javascript|data|vbscript|file):/i.test(a.href.trim())).length,
      codeText: Array.from(bubble.querySelectorAll('code')).map(c => c.textContent).join('\\n'),
      anyHref: bubble.querySelectorAll('[href]').length,
      htmlHead: (bubble.innerHTML || '').slice(0, 300)
    };
  });
  return { count: bubbles.length, userCount: users.length, users, xss: window.__xss || 0, probes };
})()`;

function evaluateCase(c, probe, userText) {
  const failed = [];
  const ok = (cond, label) => { if (!cond) failed.push(label); };
  ok(!!probe, 'bubble-missing');
  if (!probe) return failed;
  ok((userText || '').includes('matrix case'), 'user-align:' + String(userText || '').slice(0, 40));
  for (const s of c.contain) ok(probe.text.includes(s), 'contain:' + s.slice(0, 24));
  ok(probe.sel['script'] === 0 && probe.sel['iframe'] === 0, 'script/iframe-present');
  ok(probe.sel['img'] === 0 && probe.sel['svg'] === 0, 'img/svg-present');
  ok(probe.sel['[onerror]'] === 0 && probe.sel['[onclick]'] === 0 && probe.sel['[onload]'] === 0, 'event-attr-present');
  ok(probe.badHrefs === 0, 'dangerous-href:' + probe.badHrefs);
  if (EXPECT === 'markdown') {
    if (c.expectState) {
      // Non-ready terminal expectation (e.g. empty -> stopped): renderer must
      // not run; only state + the universal invariants above are asserted.
      ok(probe.state === c.expectState, 'state:' + String(probe.state));
      ok(!probe.renderer, 'renderer-on-' + String(probe.state));
      return failed;
    }
    ok(probe.renderer, 'renderer-class-missing');
    for (const [sel, min] of (c.md || [])) {
      const n = probe.sel[sel];
      if (min === 0) ok(n === 0, 'absent:' + sel + '=' + n);
      else ok(n >= min, 'sel:' + sel + '=' + n);
    }
    for (const s of (c.codeHas || [])) ok(probe.codeText.includes(s), 'code:' + s.slice(0, 20));
    if (c.hrefPrefix) ok(probe.anchors.some(a => a.href && a.href.startsWith(c.hrefPrefix)), 'href:' + c.hrefPrefix);
    if (c.noopener) ok(probe.anchors.filter(a => a.href).every(a => a.rel.includes('noopener') && a.rel.includes('noreferrer') && a.target === '_blank'), 'noopener-target');
  }
  return failed;
}

async function launch() {
  for (const channel of ['msedge', 'chrome']) {
    try { return await chromium.launch({ headless: true, channel }); } catch (e) { console.log('launch channel failed:', channel, e.message.split('\n')[0]); }
  }
  return chromium.launch({ headless: true });
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const servedSha12 = crypto.createHash('sha256').update(fs.readFileSync(SERVED_CHATJS)).digest('hex').slice(0, 12).toUpperCase();
  const { srv, base } = await serveStatics();
  const browser = await launch();
  const results = { base, tag: TAG, expect: EXPECT, servedChatJs: SERVED_CHATJS, servedSha12, generatedAt: new Date().toISOString(), runs: [] };
  let failures = 0;
  const stats = { routed: 0, fulfilled: 0, ext18180: 0, external: [] };
  const errors = [];
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();
    page.on('pageerror', e => errors.push(String(e.message).slice(0, 200)));
    page.on('request', r => {
      try {
        const u = new URL(r.url());
        if (u.hostname === '127.0.0.1' && u.port === '18180') stats.ext18180++;
        else if (u.protocol.startsWith('http') && u.host !== new URL(base).host) stats.external.push(r.url().slice(0, 140));
      } catch { }
    });
    await page.route('**/api/**', apiRouter(stats));
    await page.goto(base + '/chat', { waitUntil: 'domcontentloaded', timeout: 15000 });
    await page.waitForSelector('#chatForm', { timeout: 8000 });
    if (await page.evaluate(() => !document.getElementById('historyPanel')?.open)) {
      await page.click('#historyPanel > summary');
    }
    await page.waitForSelector('[data-session-list-row]', { state: 'visible', timeout: 8000 });
    await page.locator('[data-session-list-row]').nth(0).click();
    const loaded = await page.waitForFunction(
      n => document.querySelectorAll('#chatWindow .message.assistant').length >= n,
      CASES.length, { timeout: 20000 }).then(() => true).catch(() => false);
    await page.waitForTimeout(500);
    const all = await page.evaluate(PROBE_ALL);
    results.assistantBubbles = all.count;
    results.userBubbles = all.userCount;
    results.globalXss = all.xss;
    console.log('assistant bubbles=' + all.count + ' user=' + all.userCount + ' loaded=' + loaded + ' servedSha12=' + servedSha12 + ' __xss=' + all.xss);
    if (!loaded) console.log('WARN: assistant bubble count never reached ' + CASES.length);
    CASES.forEach((c, i) => {
      const probe = all.probes[i];
      const run = { name: c.name, index: i };
      run.failed = evaluateCase(c, probe, all.users[i]);
      if (probe) run.probe = {
        cls: probe.cls, renderer: probe.renderer, state: probe.state, textLen: probe.textLen,
        sel: probe.sel, anchors: probe.anchors, badHrefs: probe.badHrefs, anyHref: probe.anyHref,
        textHead: probe.text.slice(0, 140), htmlHead: probe.htmlHead
      };
      if (run.failed.length) failures++;
      results.runs.push(run);
      console.log(`${TAG} ${c.name}: ${run.failed.length ? 'FAIL [' + run.failed.join(',') + ']' : 'PASS'}`);
    });
    if (all.count !== CASES.length) {
      results.countMismatch = { expected: CASES.length, got: all.count };
      failures++;
    }
    if (all.xss) failures++;
    await context.close().catch(() => { });
  } finally {
    results.pageErrors = errors.slice(0, 10);
    results.net = { apiRouted: stats.routed, apiFulfilled: stats.fulfilled, to18180: stats.ext18180, external: stats.external.slice(0, 10) };
    results.summary = {
      total: results.runs.length,
      failed: results.runs.filter(r => (r.failed || []).length).length,
      globalXss: results.globalXss || 0,
      to18180: stats.ext18180, external: stats.external.length, pageErrors: errors.length,
      countMismatch: results.countMismatch || null
    };
    fs.writeFileSync(path.join(OUT, `results-${TAG}.json`), JSON.stringify(results, null, 2));
    fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(results, null, 2));
    await browser.close().catch(() => { });
    srv.close();
  }
  console.log(`RESULT tag=${TAG} expect=${EXPECT} cases=${results.summary.total} failed=${results.summary.failed} xss=${results.summary.globalXss} to18180=${results.summary.to18180} ext=${results.summary.external} pageErr=${results.summary.pageErrors}`);
  const clean = results.summary.failed === 0 && results.summary.total === CASES.length && !results.summary.countMismatch
    && results.summary.globalXss === 0
    && results.summary.to18180 === 0 && results.summary.external === 0 && results.summary.pageErrors === 0;
  process.exit(clean ? 0 : 1);
})().catch(e => { console.error('HARNESS FAIL', e); process.exit(3); });
