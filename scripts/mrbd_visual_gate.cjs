// MRBD visual gate driver (DEMO1-MRBD-VISUAL-GATE). Loads the REAL meta/index.html +
// receiver.js at 600x600 in headless Chromium, feeds fake /api/assist/display/lens/text
// payloads (no server, never 18180), screenshots every case and judges geometry.
// Usage: node mrbd_visual_gate.cjs <config.json>   (written by mrbd_visual_gate.py)
'use strict';
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let pw;
for (const p of cfg.playwrightCandidates) { try { pw = require(p); break; } catch (e) { /* next */ } }
if (!pw) { console.error('GATE_NO_PLAYWRIGHT ' + cfg.playwrightCandidates.join(';')); process.exit(4); }
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css', '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.woff2': 'font/woff2' };
const TOKEN = 'a'.repeat(64);
const ORIGIN = 'http://mrbd.gate';

async function measure(page) {
  return page.evaluate(() => {
    const vis = el => el && !el.hidden && getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().height > 0;
    const R = el => { const r = el.getBoundingClientRect(); return { x: +r.left.toFixed(1), y: +r.top.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1), b: +r.bottom.toFixed(1), r: +r.right.toFixed(1) }; };
    const stage = document.querySelector('.stage');
    const ss = getComputedStyle(stage), sr = stage.getBoundingClientRect();
    const inner = { top: sr.top + parseFloat(ss.borderTopWidth) + parseFloat(ss.paddingTop), bottom: sr.bottom - parseFloat(ss.borderBottomWidth) - parseFloat(ss.paddingBottom), left: sr.left + parseFloat(ss.borderLeftWidth) + parseFloat(ss.paddingLeft), right: sr.right - parseFloat(ss.borderRightWidth) - parseFloat(ss.paddingRight) };
    const ids = ['hint', 'transcript', 'status', 'nova-focus', 'luna-tp', 'gesture-pick', 'luna-scripts',
      'nova-status', 'nova-draft', 'nova-question', 'nova-answer', 'luna-title', 'luna-body', 'luna-page'];
    const els = {};
    for (const id of ids) {
      const el = document.getElementById(id); if (!vis(el)) continue;
      const cs = getComputedStyle(el), lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.25;
      const er = el.getBoundingClientRect();
      const contentTop = er.top + parseFloat(cs.borderTopWidth) + parseFloat(cs.paddingTop);
      let textLines = 0, textBottom = null, firstTop = null;
      try { const rg = document.createRange(); rg.selectNodeContents(el); const tops = new Set(); for (const q of rg.getClientRects()) { if (q.width > 0 && q.height > 0) { tops.add(Math.round(q.top)); textBottom = Math.max(textBottom || 0, q.bottom); } } textLines = tops.size; } catch (e) { /* ignore */ }
      // First visible *glyph* line: text-node rects only — element rects would also
      // report emptied/placeholder rows that carry no glyphs (e.g. a sliding-out row).
      try {
        const tw = el.ownerDocument.createTreeWalker(el, 4 /* NodeFilter.SHOW_TEXT */);
        let n;
        while ((n = tw.nextNode())) {
          const r2 = el.ownerDocument.createRange(); r2.selectNodeContents(n);
          for (const q of r2.getClientRects()) if (q.width > 0 && q.height > 0 && q.bottom > contentTop + 1) firstTop = firstTop == null ? q.top : Math.min(firstTop, q.top);
        }
      } catch (e) { /* ignore */ }
      els[id] = { textLines, textBottom: textBottom == null ? null : +textBottom.toFixed(1), contentTop: +contentTop.toFixed(1), firstLineTop: firstTop == null ? null : +firstTop.toFixed(1), box: R(el), scrollH: el.scrollHeight, clientH: el.clientHeight, scrollW: el.scrollWidth, clientW: el.clientWidth, lineH: +lh.toFixed(2), fontPx: parseFloat(cs.fontSize), lines: +(el.clientHeight / lh).toFixed(2), text: (el.textContent || ''), overflowY: cs.overflowY, childCount: el.childElementCount };
      if (id === 'luna-scripts' && el.childElementCount) {
        let mn = null, lh0 = null;
        for (const ch of el.children) { const hh = ch.getBoundingClientRect().height; if (mn == null || hh < mn) mn = hh; if (lh0 == null) { const ccs = getComputedStyle(ch); lh0 = parseFloat(ccs.lineHeight) || parseFloat(ccs.fontSize) * 1.25; } }
        els[id].rowMinH = mn == null ? null : +mn.toFixed(1); els[id].rowLineH = lh0 == null ? null : +lh0.toFixed(2);
      }
    }
    return { viewport: { w: innerWidth, h: innerHeight }, doc: { scrollW: document.documentElement.scrollWidth, scrollH: document.documentElement.scrollHeight }, stage: { box: R(stage), inner, scrollH: stage.scrollHeight, clientH: stage.clientHeight }, els, vars: { capFont: stage.style.getPropertyValue('--cap-font'), hintFont: stage.style.getPropertyValue('--hint-font'), capLines: stage.style.getPropertyValue('--cap-lines'), hintLines: stage.style.getPropertyValue('--hint-lines') } };
  });
}

function judge(c, m) {
  const f = [], E = m.els, tol = 1;
  const add = (sev, rule, detail) => f.push({ sev, rule, detail });
  if (m.viewport.w !== 600 || m.viewport.h !== 600) add('HIGH', 'VIEWPORT_NOT_600', `${m.viewport.w}x${m.viewport.h}`);
  if (m.doc.scrollW > 600 + tol || m.doc.scrollH > 600 + tol) add('HIGH', 'PAGE_OVERFLOW', `doc ${m.doc.scrollW}x${m.doc.scrollH}`);
  if (m.stage.scrollH > m.stage.clientH + tol) add('HIGH', 'STAGE_OVERFLOW', `stage scrollH ${m.stage.scrollH} > clientH ${m.stage.clientH}`);
  const I = (m.stage && m.stage.inner) || (m.stage && m.stage.box ? { top: m.stage.box.y, bottom: m.stage.box.b, left: m.stage.box.x, right: m.stage.box.r } : { top: 0, bottom: 600, left: 0, right: 600 });
  for (const [id, e] of Object.entries(E)) {
    if (['gesture-pick', 'luna-scripts'].includes(id)) continue;
    const b = e.box;
    if (b.y < I.top - tol || b.b > I.bottom + tol || b.x < I.left - tol || b.r > I.right + tol) add('HIGH', 'OUTSIDE_STAGE', `${id} [${b.y},${b.b}] outside content [${I.top.toFixed(1)},${I.bottom.toFixed(1)}]`);
    if (b.b > 600 + tol || b.r > 600 + tol || b.x < -tol || b.y < -tol) add('HIGH', 'OUTSIDE_600', `${id} box ${JSON.stringify(b)}`);
    if (e.scrollH > e.clientH + Math.max(2, 0.2 * e.lineH) && ['hint', 'transcript', 'luna-tp'].includes(id)) add('HIGH', 'TEXT_CLIPPED', `${id} scrollH ${e.scrollH} > clientH ${e.clientH} (${(e.scrollH / e.lineH).toFixed(1)} vs ${e.lines} lines)`);
    else if (e.scrollH > e.clientH + 2 && ['hint', 'transcript', 'luna-tp'].includes(id)) add('MED', 'TEXT_CLIPPED_SUBLINE', `${id} scrollH ${e.scrollH} - clientH ${e.clientH} = ${e.scrollH - e.clientH}px clipped (< 1 line)`);
    if (e.scrollW > e.clientW + tol) add('HIGH', 'TEXT_CLIPPED_X', `${id} scrollW ${e.scrollW} > clientW ${e.clientW}`);
    if (['hint', 'transcript'].includes(id) && e.text.trim()) { const frac = e.clientH / e.lineH - Math.floor(e.clientH / e.lineH + 0.05); if (frac > 0.2 && e.scrollH > e.clientH + 1) add('MED', 'PARTIAL_LINE', `${id} clientH ${e.clientH} = ${(e.clientH / e.lineH).toFixed(2)} lines`); }
    // Top-edge partial line: the first visible text row must start at the content top.
    // scrollHeight/clientHeight cannot see transform/clipped top rows (overflow:hidden
    // boxes report scrollH==clientH while a translated row is half-cut). Only
    // overflow hidden/clip can actually cut a glyph line; visible/auto/scroll cannot.
    if (e.text && e.text.trim() && e.firstLineTop != null && e.contentTop != null && (e.overflowY === 'hidden' || e.overflowY === 'clip')) {
      const cut = e.contentTop - e.firstLineTop;
      if (cut > 2 && cut < e.lineH) add('HIGH', 'TOP_LINE_CLIPPED', `${id} first visible line starts ${cut.toFixed(1)}px above content top (lineH ${e.lineH})`);
    }
  }
  const pairs = [['hint', 'transcript'], ['hint', 'status'], ['transcript', 'status']];
  for (const [a, b] of pairs) if (E[a] && E[b]) { const A = E[a].box, B = E[b].box; const ov = Math.min(A.b, B.b) - Math.max(A.y, B.y); if (ov > tol && Math.min(A.r, B.r) - Math.max(A.x, B.x) > tol) add('HIGH', 'OVERLAP', `${a}/${b} ${ov.toFixed(1)}px`); }
  if (E.status && E.status.text.trim() && E.status.clientH > E.status.lineH * 1.5) add('MED', 'STATUS_MULTILINE', `status ${E.status.lines} lines: "${E.status.text.slice(0, 60)}"`);
  if (c.expect && c.expect.transcriptTail) {
    const t = E.transcript ? E.transcript.text.replace(/\s+/g, ' ').trim() : '';
    if (!t) add('HIGH', 'TRANSCRIPT_BLANK', 'conversation sent but transcript empty/hidden');
    else if (!c.expect.transcriptTail.endsWith(t.slice(-12))) add('HIGH', 'TRANSCRIPT_TAIL_LOST', `shown tail "${t.slice(-20)}"`);
    if (E.transcript && t) { const sent = c.expect.transcriptTail.length; if (E.transcript.textLines <= 1 && t.length < Math.min(40, sent * 0.15)) add('HIGH', 'TRANSCRIPT_COLLAPSED', `only "${t.slice(-24)}" (${t.length}/${sent} chars) visible in the transcript band`); }
    if (E.transcript && t) { const cap = Math.floor((E.transcript.clientH - 2) / E.transcript.lineH + 0.05); const need = Math.min(cap, c.expect.needLines || cap); if (E.transcript.textLines < need - 1) add('MED', 'TRANSCRIPT_UNDERFILLED', `${E.transcript.textLines} text line(s) shown in a ${cap}-line band (tail-only after sentence drop)`); if (E.transcript.textBottom != null && E.transcript.box.b - E.transcript.textBottom > E.transcript.lineH * 0.9) add('MED', 'TRANSCRIPT_NOT_BOTTOM', `newest line ends ${(E.transcript.box.b - E.transcript.textBottom).toFixed(0)}px above band bottom`); }
    if (E.transcript && c.expect.minTranscriptLines && E.transcript.clientH / E.transcript.lineH < c.expect.minTranscriptLines - 0.1) add('MED', 'TRANSCRIPT_SQUEEZED', `${(E.transcript.clientH / E.transcript.lineH).toFixed(2)} lines < floor ${c.expect.minTranscriptLines}`);
  }
  if (c.expect && c.expect.hint && !E.hint) add('HIGH', 'HINT_MISSING', 'hint sent but not visible');
  if (c.overlay) {
    // overlay screens (Luna teleprompter / Nova focus / gesture-pick / luna-scripts):
    // children measured too; rules ported from the overlay survey harness.
    const OV = ['nova-focus', 'nova-status', 'nova-draft', 'nova-question', 'nova-answer',
      'luna-tp', 'luna-title', 'luna-body', 'luna-page', 'gesture-pick', 'luna-scripts'];
    const focus = (c.payload && c.payload.focus) || {};
    const novaShould = focus.active === true;
    const lunaShould = !!(focus.luna && focus.luna.active === true) && !novaShould;
    const want = /^pick-/.test(c.id) ? 'gesture-pick' : /^luna-scripts/.test(c.id) ? 'luna-scripts' : null;
    const expectVis = { 'nova-focus': novaShould, 'luna-tp': lunaShould, 'gesture-pick': want === 'gesture-pick', 'luna-scripts': want === 'luna-scripts' };
    for (const id of OV) {
      const e = E[id];
      if (expectVis[id] && !e) { add('HIGH', 'OVL_HIDDEN', `${id} expected visible`); continue; }
      if (!e) continue;
      const b = e.box;
      if (['gesture-pick', 'luna-scripts'].includes(id) && (b.b > 600 + tol || b.r > 600 + tol || b.x < -tol || b.y < -tol)) add('HIGH', 'OUTSIDE_600', `${id} box ${JSON.stringify(b)}`);
      if (e.scrollH > e.clientH + 2) {
        if (e.overflowY === 'auto' || e.overflowY === 'scroll') add('MED', 'SCROLLBAR_ON_LENS', `${id} scrollH ${e.scrollH} > clientH ${e.clientH} (overflow:${e.overflowY})`);
        else add('HIGH', 'CONTENT_CLIPPED', `${id} scrollH ${e.scrollH} > clientH ${e.clientH} (overflow:${e.overflowY}, ${e.childCount} children)`);
      }
      if (e.scrollW > e.clientW + tol) add('HIGH', 'CLIP_X', `${id} scrollW ${e.scrollW} > clientW ${e.clientW}`);
      if (id === 'luna-scripts' && e.rowMinH != null && e.rowLineH != null && e.rowMinH + 1 < e.rowLineH) add('HIGH', 'OVL_ROW_SQUEEZED', `luna-scripts row ${e.rowMinH}px < lineH ${e.rowLineH}px`);
      if (['gesture-pick', 'luna-scripts'].includes(id) && b.y < 0) add('HIGH', 'OVL_ABOVE_TOP', `${id} top ${b.y}`);
    }
  }
  return f;
}

(async () => {
  const launch = { headless: true, args: ['--disable-gpu', '--hide-scrollbars', '--font-render-hinting=none'] };
  if (cfg.chrome && fs.existsSync(cfg.chrome)) launch.executablePath = cfg.chrome;
  const browser = await pw.chromium.launch(launch);
  const ctx = await browser.newContext({ viewport: { width: 600, height: 600 }, deviceScaleFactor: 1, locale: 'ko-KR', timezoneId: 'Asia/Seoul' });
  let current = null;
  await ctx.route('**/*', async route => {
    const req = route.request(), u = new URL(req.url());
    if (u.origin !== ORIGIN) return route.abort();
    if (u.pathname === '/api/assist/display/lens/text') {
      if (current.httpStatus) return route.fulfill({ status: current.httpStatus, contentType: 'application/json', body: '{}' });
      const now = Date.now(), p = JSON.parse(JSON.stringify(current.payload));
      if (p.autoVoiceTrigger) { p.autoVoiceTrigger.activationValidUntil = now + 600000; p.autoVoiceTrigger.hintDisplayValidUntil = now + 600000; }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(p) });
    }
    if (u.pathname.startsWith('/api/')) return route.fulfill({ status: 204, body: '' });
    let file = path.join(cfg.staticRoot, decodeURIComponent(u.pathname).replace(/^\/+/, ''));
    if (cfg.receiverOverride && u.pathname === '/assets/display/meta/receiver.js') file = cfg.receiverOverride;
    if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) return route.fulfill({ status: 404, body: '' });
    return route.fulfill({ status: 200, contentType: MIME[path.extname(file)] || 'application/octet-stream', body: fs.readFileSync(file) });
  });
  const results = [], consoleErr = [];
  fs.mkdirSync(path.join(cfg.out, 'shots'), { recursive: true });
  for (const c of cfg.cases) {
    current = c;
    const page = await ctx.newPage();
    page.on('pageerror', e => consoleErr.push(c.id + ': ' + e.message));
    await page.goto(`${ORIGIN}/assets/display/meta/index.html#view=${TOKEN}&preview=1`, { waitUntil: 'load' });
    try {
      await page.waitForFunction(w => { const s = document.getElementById('status'); const t = s ? s.textContent : ''; if (w.statusRe) return new RegExp(w.statusRe).test(t); return !/Connecting/.test(t); }, { statusRe: c.waitStatus || '' }, { timeout: 8000 });
    } catch (e) { /* judged below */ }
    await page.evaluate(() => document.fonts && document.fonts.ready);
    await page.waitForTimeout(c.settleMs || 350);
    for (const k of (c.keys || [])) { await page.keyboard.press(k); await page.waitForTimeout(160); }
    if (c.keys && c.keys.length) await page.waitForTimeout(500); // inside pick(5s)/luna-list(3s) idle-close windows
    const m = await measure(page);
    const findings = judge(c, m);
    const shot = path.join(cfg.out, 'shots', c.id + '.png');
    await page.screenshot({ path: shot, clip: { x: 0, y: 0, width: 600, height: 600 } });
    results.push({ id: c.id, group: c.group, desc: c.desc, verdict: findings.some(x => x.sev === 'HIGH') ? 'FAIL' : findings.length ? 'WARN' : 'PASS', findings, shot: path.relative(cfg.out, shot), measure: m });
    await page.close();
  }
  // contact sheet: all FAIL/WARN first, then a few PASS, 4 per row at 50%
  const pick = results.filter(r => r.verdict !== 'PASS').concat(results.filter(r => r.verdict === 'PASS').slice(0, 4)).slice(0, 24);
  if (pick.length) {
    const sheet = await ctx.newPage();
    await sheet.setViewportSize({ width: 1240, height: 600 });
    const cells = pick.map(r => `<figure><img src="data:image/png;base64,${fs.readFileSync(path.join(cfg.out, r.shot)).toString('base64')}"><figcaption class="${r.verdict}">${r.verdict} ${r.id}<br>${r.findings.map(f => f.rule).join(', ')}</figcaption></figure>`).join('');
    await sheet.setContent(`<style>body{margin:8px;background:#222;color:#eee;font:12px sans-serif;display:flex;flex-wrap:wrap;gap:8px}figure{margin:0;width:300px}img{width:300px;height:300px;border:1px solid #555}.FAIL{color:#ff6b6b}.WARN{color:#ffd166}.PASS{color:#7bd389}</style><h3 style="width:100%;margin:0">MRBD visual gate ${cfg.label} — ${results.filter(r=>r.verdict==='FAIL').length} FAIL / ${results.length}</h3>${cells}`);
    await sheet.screenshot({ path: path.join(cfg.out, 'contact-sheet.png'), fullPage: true });
  }
  await browser.close();
  fs.writeFileSync(path.join(cfg.out, 'raw-results.json'), JSON.stringify({ results, pageErrors: consoleErr }, null, 1));
  console.log('GATE_DRIVER_OK ' + results.length);
})().catch(e => { console.error('GATE_DRIVER_ERROR ' + (e && e.stack || e)); process.exit(5); });
