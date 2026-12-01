#!/usr/bin/env node
// lens_visual_check — real-render check of the Meta Display (MRBD 600x600) lens page.
// Rule SSOT: docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md
// Read-only: GET static assets only; every /api/** call is intercepted in-browser
// (lens/text answered with worst-case fixtures, everything else 204) unless --url
// (a real Meta Display link) is given, in which case preview=1 is forced.
// Deps: existing playwright-core (var/input-verify/node_modules) — no new install.
'use strict';
const fs = require('fs'), path = require('path'), http = require('http'), crypto = require('crypto');
const { createRequire } = require('module');
const ROOT = path.resolve(__dirname, '..', '..');
function loadPlaywright() {
  const tries = [process.env.LVC_PLAYWRIGHT_FROM, path.join(ROOT, 'var', 'input-verify', 'package.json'), path.join(ROOT, 'package.json')].filter(Boolean);
  for (const t of tries) { try { return createRequire(t)('playwright-core'); } catch (_) {} }
  try { return require('playwright-core'); } catch (_) {}
  console.error('LVC_NO_PLAYWRIGHT: playwright-core not found (looked in var/input-verify/node_modules). Set LVC_PLAYWRIGHT_FROM=<dir>/package.json');
  process.exit(2);
}
function arg(name, def) { const i = process.argv.indexOf('--' + name); if (i < 0) return def; const v = process.argv[i + 1]; return (v === undefined || v.startsWith('--')) ? true : v; }
const BASE = String(arg('base', 'http://127.0.0.1:18180')).replace(/\/$/, '');
const LIVE_URL = arg('url', '');
const SERVE_SOURCE = arg('serve-source', false) === true;
const SIZES = String(arg('sizes', '600x600')).split(',').map(s => { const [w, h] = s.split('x').map(Number); return { w, h, tag: w + 'x' + h }; });
const STAMP = new Date(Date.now() + 9 * 3600e3).toISOString().replace(/[-:]/g, '').replace('T', '-').slice(0, 13);
const OUT = path.resolve(String(arg('out', path.join(ROOT, 'data', 'agent-handoff', 'lens-visual-check', STAMP + (SERVE_SOURCE ? '-source' : LIVE_URL ? '-link' : '-live')))));
const CHROME = process.env.LVC_CHROME || [
  path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1187', 'chrome-win', 'chrome.exe'),
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'].find(p => p && fs.existsSync(p));

const KO = '한국어 렌즈 힌트 문장입니다. ', CV = '전사 자막 테스트 문장. ';
const fill = (s, n) => { let t = ''; while (Array.from(t).length < n) t += s; return Array.from(t).slice(0, n).join(''); };
const HINT = fill(KO, 1090), CONV = fill(CV, 270);
const disp = (f, m, hp) => ({ transcriptFontPx: f, hintFontPx: f, transcriptMaxLines: m, hintPageLines: hp, transcriptTtlMs: 60000, hintTtlMs: 60000, autoPageMs: 0 });
const COMBOS = [
  ['nocue-f36-cap8-hp13', disp(36, 8, 13), '', CONV], ['f20-cap3-hp4', disp(20, 3, 4), HINT, CONV],
  ['f20-cap8-hp13', disp(20, 8, 13), HINT, CONV], ['f26-cap4-hp11-default', disp(26, 4, 11), HINT, CONV],
  ['f26-cap8-hp13', disp(26, 8, 13), HINT, CONV], ['f30-cap8-hp8-READ_EASY', disp(30, 8, 8), HINT, CONV],
  ['f22-cap8-hp13-DENSE', disp(22, 8, 13), HINT, CONV], ['f30-cap8-hp13', disp(30, 8, 13), HINT, CONV],
  ['f36-cap3-hp13', disp(36, 3, 13), HINT, CONV], ['f36-cap8-hp4', disp(36, 8, 4), HINT, CONV],
  ['f36-cap8-hp13', disp(36, 8, 13), HINT, CONV]];

function sha12(buf) { return crypto.createHash('sha256').update(buf).digest('hex').slice(0, 12).toUpperCase(); }
function getBuf(url) { return new Promise(res => { http.get(url, r => { const c = []; r.on('data', d => c.push(d)); r.on('end', () => res({ status: r.statusCode, buf: Buffer.concat(c) })); }).on('error', e => res({ status: 0, err: e.message })); }); }

async function serveSource() {
  const dir = path.join(ROOT, 'main', 'resources', 'static');
  const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json' };
  const srv = http.createServer((q, r) => {
    const p = path.normalize(path.join(dir, decodeURIComponent(q.url.split('?')[0])));
    if (!p.startsWith(dir) || !fs.existsSync(p) || fs.statSync(p).isDirectory()) { r.writeHead(404); return r.end(); }
    r.writeHead(200, { 'Content-Type': types[path.extname(p)] || 'application/octet-stream', 'Cache-Control': 'no-store' }); fs.createReadStream(p).pipe(r);
  });
  for (let port = 18190; port <= 18199; port++) {
    const ok = await new Promise(res => { srv.once('error', () => res(false)); srv.listen(port, '127.0.0.1', () => res(true)); });
    if (ok) return { srv, base: 'http://127.0.0.1:' + port };
  }
  throw new Error('no free port 18190-18199');
}

async function measure(page, d) {
  return page.evaluate((d) => {
    const stageEl = document.querySelector('.stage'); const stage = stageEl.getBoundingClientRect();
    const info = id => { const el = document.getElementById(id); if (!el) return { hidden: true }; const b = el.getBoundingClientRect(), cs = getComputedStyle(el);
      return { hidden: el.hidden || cs.display === 'none' || b.height === 0, top: +b.top.toFixed(1), bottom: +b.bottom.toFixed(1), h: +b.height.toFixed(1), clientH: el.clientHeight, scrollH: el.scrollHeight,
        lh: +(parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.25).toFixed(1), chars: (el.textContent || '').length }; };
    const hint = info('hint'), tr = info('transcript'), st = info('status'), fails = [];
    const inside = r => r.top >= stage.top - 0.75 && r.bottom <= stage.bottom + 0.75 && r.bottom <= window.innerHeight + 0.75;
    for (const [n, r] of [['hint', hint], ['transcript', tr], ['status', st]]) if (!r.hidden && !inside(r)) fails.push(n + '_outside_stage');
    const vis = [['hint', hint], ['transcript', tr], ['status', st]].filter(x => !x[1].hidden);
    for (let a = 0; a < vis.length; a++) for (let b = a + 1; b < vis.length; b++) { const r1 = vis[a][1], r2 = vis[b][1]; if (!(r1.bottom <= r2.top + 0.5 || r2.bottom <= r1.top + 0.5)) fails.push('overlap_' + vis[a][0] + '_' + vis[b][0]); }
    if (st.hidden) fails.push('status_hidden'); else if (st.h < 14 || st.h > 26) fails.push('status_height_' + st.h);
    if (!tr.hidden && tr.scrollH - tr.clientH > 2) fails.push('transcript_clipped_' + (tr.scrollH - tr.clientH) + 'px');
    if (!hint.hidden && hint.scrollH - hint.clientH > 2) fails.push('hint_clipped_' + (hint.scrollH - hint.clientH) + 'px');
    if (d && !tr.hidden && tr.lh > 0) { const lines = Math.round(tr.h / tr.lh); if (lines > d.transcriptMaxLines) fails.push('transcript_lines_' + lines + '_gt_cap_' + d.transcriptMaxLines); }
    if (stageEl.scrollHeight > stageEl.clientHeight + 1) fails.push('stage_overflow_' + (stageEl.scrollHeight - stageEl.clientHeight) + 'px');
    if (document.documentElement.scrollHeight > window.innerHeight + 1 && window.innerHeight <= 600) fails.push('page_overflow');
    return { hint, transcript: tr, status: st, stageH: +stage.height.toFixed(1), stageScrollH: stageEl.scrollHeight, statusText: (document.getElementById('status') || {}).textContent || '', fails };
  }, d);
}

(async () => {
  if (!CHROME) { console.error('LVC_NO_CHROME'); process.exit(2); }
  const { chromium } = loadPlaywright();
  fs.mkdirSync(OUT, { recursive: true });
  let srv = null, base = BASE;
  if (SERVE_SOURCE) { const s = await serveSource(); srv = s.srv; base = s.base; }
  const mode = LIVE_URL ? 'link' : SERVE_SOURCE ? 'source' : 'live-stub';
  const srcSha = sha12(fs.readFileSync(path.join(ROOT, 'main/resources/static/assets/display/meta/receiver.js')));
  let servedSha = null, servedNote = '';
  const baseForSha = LIVE_URL ? new URL(LIVE_URL).origin : base;
  if (baseForSha.startsWith('http://')) { const r = await getBuf(baseForSha + '/assets/display/meta/receiver.js'); servedSha = r.buf ? sha12(r.buf) : null; servedNote = 'http ' + r.status; } else servedNote = 'https origin: sha not fetched';
  const report = { schema: 'lens-visual-check.v1', at_kst: STAMP, mode, base: LIVE_URL ? '(link given)' : base, chrome: CHROME, sourceReceiverSha12: srcSha, servedReceiverSha12: servedSha, servedNote,
    liveMatchesSource: servedSha ? servedSha === srcSha : null, sizes: SIZES.map(s => s.tag), results: [] };
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  try {
    for (const size of SIZES) {
      const ctx = await browser.newContext({ viewport: { width: size.w, height: size.h }, deviceScaleFactor: 1, serviceWorkers: 'block' });
      const page = await ctx.newPage(); let cur = null; const apiSeen = [];
      if (!LIVE_URL) await page.route('**/api/**', route => { const u = route.request().url(); apiSeen.push(route.request().method() + ' ' + new URL(u).pathname);
        if (u.includes('/api/assist/display/lens/text') && cur) { const now = Date.now();
          return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ conversation: cur[3], hint: cur[2], hintId: 'lvc-' + cur[0], hintExpiresAt: now + 120000, conversationExpiresAt: now + 120000, display: cur[1] }) }); }
        return route.fulfill({ status: 204, body: '' }); });
      const list = LIVE_URL ? [['link', null, null, null]] : COMBOS;
      for (let i = 0; i < list.length; i++) {
        cur = list[i];
        let url;
        if (LIVE_URL) { const u = new URL(LIVE_URL); const h = new URLSearchParams(u.hash.slice(1)); if (!h.get('preview')) h.set('preview', '1'); u.hash = h.toString(); url = u.toString(); }
        else url = base + '/assets/display/meta/index.html?preview=1&lvc=' + i + '#view=' + 'a'.repeat(64);
        await page.goto(url, { waitUntil: 'load', timeout: 20000 });
        if (!LIVE_URL) await page.waitForFunction(c => { const t = document.getElementById('transcript'); return t && (t.textContent || '').length > 0; }, null, { timeout: 8000 }).catch(() => {});
        await page.waitForTimeout(LIVE_URL ? 3000 : 900);
        const m = await measure(page, cur[1]);
        if (!LIVE_URL && m.transcript.chars === 0) m.fails.push('no_render(stub not applied)');
        const shot = path.join(OUT, size.tag + '-' + cur[0] + '.png');
        await page.screenshot({ path: shot });
        report.results.push({ size: size.tag, combo: cur[0], display: cur[1], verdict: m.fails.length ? 'FAIL' : 'PASS', fails: m.fails, metrics: m, screenshot: path.relative(ROOT, shot) });
      }
      report.apiIntercepted = [...new Set(apiSeen)];
      await ctx.close();
    }
  } finally { await browser.close(); if (srv) srv.close(); }
  const fails = report.results.filter(r => r.verdict !== 'PASS');
  report.verdict = fails.length ? 'FAIL' : 'PASS';
  if (mode === 'link' || (mode === 'live-stub' && report.liveMatchesSource === true)) report.evidenceGate = fails.length ? 'FAIL' : 'LIVE_PASS';
  else if (mode === 'live-stub') report.evidenceGate = 'LIVE_STALE(served receiver.js != source; ' + (fails.length ? 'served code FAILS' : 'served code passes') + '; source fix not verified live => max PARTIAL)';
  else report.evidenceGate = fails.length ? 'FAIL' : 'SOURCE_ONLY_PASS(=PARTIAL: deploy + ?v= bump, then rerun on 18180 or the real link)';
  fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(report, null, 2));
  const md = ['# lens_visual_check ' + STAMP + ' KST', '', '- mode: ' + mode + '  base: ' + report.base, '- receiver.js source sha12 ' + srcSha + ' / served ' + (servedSha || '-') + ' (' + servedNote + ') -> liveMatchesSource=' + report.liveMatchesSource,
    '- verdict: **' + report.verdict + '**  evidenceGate: **' + report.evidenceGate + '**', '', '| size | combo | verdict | fails | hintH | trH | trScroll/Client | stageScroll | screenshot |', '|---|---|---|---|---|---|---|---|---|',
    ...report.results.map(r => `| ${r.size} | ${r.combo} | ${r.verdict} | ${r.fails.join(',') || '-'} | ${r.metrics.hint.hidden ? 0 : r.metrics.hint.h} | ${r.metrics.transcript.hidden ? 0 : r.metrics.transcript.h} | ${r.metrics.transcript.scrollH}/${r.metrics.transcript.clientH} | ${r.metrics.stageScrollH} | ${r.screenshot} |`)];
  fs.writeFileSync(path.join(OUT, 'SUMMARY.md'), md.join('\n') + '\n');
  console.log(md.slice(0, 5).join('\n'));
  for (const r of report.results) console.log(r.size.padEnd(8) + r.combo.padEnd(26) + r.verdict + (r.fails.length ? ' ' + r.fails.join(',') : ''));
  console.log('LVC_RESULT ' + report.verdict + ' gate=' + report.evidenceGate + ' out=' + path.relative(ROOT, OUT));
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error('LVC_ERROR ' + (e && e.stack || e)); process.exit(2); });
