'use strict';
// md40 R1 scenario harness (lane: devin-md-r1-harness-b35e7d68).
// Drives assets/display/index.html and assets/display/meta/index.html inside a
// headless browser against a fake /api server (route fulfill, no real server),
// acting like a user: save->reopen->refresh, two tabs, server rejection, hint
// TTL, focus 2-turn conversation, camera capture fail/retry, voice/gesture
// utterance start->speaking updates->utterance end. Findings are counted by
// severity (심각/중간/가벼움) with file:line + repro into BASELINE.md.
// Pure-logic parts (api state, dispatcher, judge, runner) are exported so
// test_md_r1_harness_20261110.cjs can verify PASS/FAIL logic on a fake page.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const SEVERITIES = ['심각', '중간', '가벼움'];
const TOKEN = 'a'.repeat(64);

function finding(sev, rule, file, line, repro) {
  return { severity: sev, rule, file: file || null, line: line || null, repro: repro || '' };
}

function summarize(results) {
  const counts = { '심각': 0, '중간': 0, '가벼움': 0 };
  const notRun = [];
  for (const r of results) {
    for (const f of r.findings || []) if (counts[f.severity] != null) counts[f.severity]++;
    if (r.status !== 'DONE') notRun.push(`${r.id}:${r.status}`);
  }
  const verdict = notRun.length ? 'PARTIAL' : (counts['심각'] || counts['중간'] ? 'FAIL' : 'PASS');
  return { counts, notRun, verdict, scenarioCount: results.length };
}

// ---- fake API state ------------------------------------------------------
// responder key: 'METHOD /exact/path' or 'METHOD /prefix/*'; '*' catches all.
function createApiState() {
  return {
    responders: new Map(),
    fails: new Map(),
    calls: [],
    set(key, responder) {
      this.responders.set(key, typeof responder === 'function' ? responder : () => responder);
    },
    failNext(key, n) { this.fails.set(key, (this.fails.get(key) || 0) + n); },
    match(method, p) {
      for (const k of [method + ' ' + p, method + ' ' + p.split('?')[0], '*']) {
        if (this.responders.has(k)) return k;
      }
      for (const [k] of this.responders) {
        if (k.endsWith('/*') && (method + ' ' + p).startsWith(k.slice(0, -1))) return k;
      }
      return null;
    },
  };
}

async function dispatchApi(api, req) {
  const method = req.method || 'GET';
  const p = req.path;
  const key = api.match(method, p);
  const rec = { method, path: p, body: req.body || null, status: 0, via: req.via || 'page', tag: req.tag || null };
  api.calls.push(rec);
  if (!key) { rec.status = 404; rec.json = { error: 'no_responder' }; return { status: 404, body: JSON.stringify(rec.json) }; }
  if ((api.fails.get(key) || 0) > 0) {
    api.fails.set(key, api.fails.get(key) - 1);
    rec.status = 500; rec.json = { error: 'fault_injected' };
    return { status: 500, body: JSON.stringify(rec.json) };
  }
  let out;
  try {
    out = await api.responders.get(key)({ method, path: p, body: safeJson(req.body), raw: req.body, api, via: rec.via, tag: rec.tag });
  } catch (e) {
    rec.status = 500; rec.json = { error: 'responder_throw', message: e.message };
    return { status: 500, body: JSON.stringify(rec.json) };
  }
  // Bare-string responders (lensPayload) are the response body, not {status,json}
  // wrappers — without this branch they were flattened to '{}' and every
  // lens/text poll died as a contract error, which is why r3 probed ''.
  if (typeof out === 'string') { rec.status = 200; rec.json = safeJson(out); return { status: 200, body: out }; }
  rec.status = out.status || 200;
  const payload = out.json !== undefined ? out.json : out.body;
  rec.json = payload;
  return { status: rec.status, body: typeof payload === 'string' ? payload : JSON.stringify(payload ?? {}) };
}
const safeJson = s => { try { return s ? JSON.parse(s) : null; } catch { return null; } };

// ---- judge ---------------------------------------------------------------
async function judgeScenario(scenario, obs) {
  const findings = [];
  const evals = obs.evals || new Map();
  const calls = obs.apiCalls || [];
  const errors = obs.errors || [];
  // Product-behavior accounting: by default only page-originated requests count.
  // Test-injected ('inject') and foreign-device ('other-device') calls never do,
  // so a scenario cannot pass on traffic it fabricated itself. c.via='any' or a
  // tag ('d2') opts into a different origin explicitly.
  const viaOk = (x, c) => c.via === 'any' ? true : (c.via ? (x.via === c.via || x.tag === c.via) : (!x.via || x.via === 'page'));
  const apiCount = c => calls.filter(x => viaOk(x, c) && (!c.method || x.method === c.method) && x.path.startsWith(c.pathPrefix || '')).length;
  for (const c of scenario.checks || []) {
    const fail = (detail) => findings.push({ severity: c.sev || '중간', rule: c.rule || c.kind, file: c.file || null, line: c.line || null, repro: `${scenario.id}: ${detail}` });
    if (c.kind === 'evalEq' || c.kind === 'evalContains' || c.kind === 'evalTruthy') {
      const v = evals.get(c.probe || c.expr);
      if (c.kind === 'evalTruthy' && !v) fail(`${c.probe || c.expr} expected truthy, got ${JSON.stringify(v)}`);
      if (c.kind === 'evalEq' && v !== c.expect) fail(`${c.probe || c.expr} expected ${JSON.stringify(c.expect)}, got ${JSON.stringify(v)}`);
      if (c.kind === 'evalContains') {
        const s = String(v ?? '');
        for (const w of c.contains || []) if (!s.includes(w)) fail(`${c.probe || c.expr} missing ${JSON.stringify(w)} in ${JSON.stringify(s)}`);
        for (const w of c.forbid || []) if (s.includes(w)) fail(`${c.probe || c.expr} still shows forbidden ${JSON.stringify(w)}`);
      }
    } else if (c.kind === 'apiCount') {
      const n = apiCount(c);
      if (c.min != null && n < c.min) fail(`api ${c.method || '*'} ${c.pathPrefix} count ${n} < min ${c.min}`);
      if (c.max != null && n > c.max) fail(`api ${c.method || '*'} ${c.pathPrefix} count ${n} > max ${c.max}`);
    } else if (c.kind === 'apiLastStatus') {
      const list = calls.filter(x => viaOk(x, c) && x.path.startsWith(c.pathPrefix || '') && (!c.method || x.method === c.method));
      const last = list[list.length - 1];
      if (!last || last.status !== c.expect) fail(`last ${c.pathPrefix} status ${last ? last.status : 'none'} != ${c.expect}`);
    } else if (c.kind === 'apiBodySeq') {
      const picks = calls.filter(x => viaOk(x, c) && x.path.startsWith(c.pathPrefix || '') && x.body).map(x => safeJson(x.body)?.[c.field]);
      for (const w of c.seq || []) {
        const i = picks.indexOf(w);
        if (i < 0) { fail(`api body seq ${c.pathPrefix} missing ${c.field}=${w} in ${JSON.stringify(picks)}`); break; }
        picks.splice(0, i + 1);
      }
    } else if (c.kind === 'noErrors') {
      if (errors.length) fail(`page errors: ${errors.slice(0, 2).join(' | ')}`);
    }
  }
  return findings;
}

// ---- scenarios -----------------------------------------------------------
const LENS_TEXT = 'POST /api/assist/display/lens/text';
const lensPayload = over => JSON.stringify({
  conversation: '', hint: '',
  display: { transcriptFontPx: 26, hintFontPx: 26, transcriptMaxLines: 8, hintPageLines: 13, transcriptTtlMs: 100000, hintTtlMs: 100000, autoPageMs: 0 },
  ...over,
});
// NovaFocus.decode requires draftText/questionText/answerText as strings and a
// valid phase even when active===false — partial payloads die as invalid_focus.
const focus = (text, over = {}) => ({ active: true, phase: 'PRESENTING', stateVersion: 1, serverInstanceId: 'r1-server', activationId: 'r1-act', turnId: 't1', draftText: '', questionText: '', answerText: text, answerVersion: 1, answerComplete: true, idleRemainingMs: 60000, renderTarget: 'lens', ...over });

// display page (index.html) contract: display-conversate.js post() requires a
// view with uuid assistId, epoch>=1, ready bool; settings version comes back in
// testStatus.lensSettingsVersion and is echoed as expectedSettingsVersion on save.
const ASSIST_ID = '11111111-1111-4111-8111-111111111111';
const BOOT = 'POST /api/assist/display/bootstrap';
const BOOT_PATH = '/api/assist/display/bootstrap';
const LSET = 'POST /api/assist/display/relay/lens-settings';
const LSET_PATH = '/api/assist/display/relay/lens-settings';
const bootView = (v) => ({ status: 200, json: { assistId: ASSIST_ID, epoch: 1, ready: true, version: 1, audioAvailable: false, hintsEnabled: false, testStatus: { lensDisplay: { hintTtlMs: 20000, transcriptTtlMs: 20000, transcriptFontPx: 26, hintFontPx: 26, transcriptMaxLines: 4, hintPageLines: 11, autoPageMs: 5000 }, lensSettingsVersion: v, lensSettingsScope: 'r1', relay: { enabled: true, segmentSeconds: 0 } } } });

function buildScenarios() {
  return [
    { id: 'server-reject-retry', page: 'meta',
      steps: [
        { setApi: [LENS_TEXT, () => lensPayload({ hint: '복구 힌트' })] },
        { failNext: [LENS_TEXT, 2] },
        { waitApiCount: ['POST', '/api/assist/display/lens/text', 3, 9000] },
        { waitMs: 900 },
        { probe: 'status', expr: `document.getElementById('status')?.textContent||''` },
        { shot: 'after-recovery' },
      ],
      checks: [
        { kind: 'apiCount', sev: '심각', method: 'POST', pathPrefix: '/api/assist/display/lens/text', min: 3, rule: 'LENS_POLL_NO_RETRY', file: 'main/resources/static/assets/display/meta/receiver.js' },
        { kind: 'noErrors', sev: '중간', rule: 'PAGE_ERROR_ON_500' },
      ] },
    { id: 'hint-ttl-hide', page: 'meta',
      steps: [
        { setApi: [LENS_TEXT, () => lensPayload({ hint: 'R1 수명 힌트', display: { hintTtlMs: 900, transcriptTtlMs: 100000 } })] },
        { waitApiField: ['POST', '/api/assist/display/lens/text', 'hint', 'R1 수명 힌트', 9000] },
        { waitMs: 400 },
        { probe: 'hintShown', expr: `(!document.getElementById('hint')?.hidden)&&document.getElementById('hint')?.textContent||''` },
        { waitMs: 1100 },
        { probe: 'hintAfter', expr: `document.getElementById('hint')?.hidden===false?document.getElementById('hint').textContent:''` },
        { shot: 'ttl' },
      ],
      checks: [
        { kind: 'evalContains', sev: '중간', probe: 'hintShown', contains: ['R1 수명 힌트'], rule: 'HINT_NOT_SHOWN', file: 'main/resources/static/assets/display/meta/receiver.js' },
        { kind: 'evalEq', sev: '가벼움', probe: 'hintAfter', expect: '', rule: 'HINT_TTL_NOT_EXPIRED' },
      ] },
    { id: 'focus-two-turn', page: 'meta',
      steps: [
        { setApi: [LENS_TEXT, (() => { let p = lensPayload({ focus: focus('첫 답변 알파') }); return () => p; })()] },
        { waitApiField: ['POST', '/api/assist/display/lens/text', 'focus.answerText', '첫 답변 알파', 9000] },
        { waitMs: 800 },
        { probe: 't1', expr: `document.getElementById('nova-answer')?.textContent||''` },
        { setApi: [LENS_TEXT, () => lensPayload({ focus: focus('둘째 답변 베타', { stateVersion: 2, turnId: 't2', answerVersion: 2 }) })] },
        { waitApiField: ['POST', '/api/assist/display/lens/text', 'focus.answerText', '둘째 답변 베타', 9000] },
        { waitMs: 800 },
        { probe: 't2', expr: `document.getElementById('nova-answer')?.textContent||''` },
        { setApi: [LENS_TEXT, () => lensPayload({ focus: focus('첫 답변 알파') })] },
        { waitApiField: ['POST', '/api/assist/display/lens/text', 'focus.stateVersion', 1, 9000] },
        { waitMs: 800 },
        { probe: 't3', expr: `document.getElementById('nova-answer')?.textContent||''` },
        { shot: 'turn2' },
      ],
      checks: [
        { kind: 'evalContains', sev: '심각', probe: 't2', contains: ['베타'], forbid: ['알파'], rule: 'FOCUS_TURN_NOT_REPLACED', file: 'main/resources/static/assets/display/meta/receiver.js' },
        { kind: 'evalContains', sev: '중간', probe: 't3', contains: ['베타'], forbid: ['알파'], rule: 'FOCUS_STALE_ACCEPTED' },
        { kind: 'noErrors', sev: '중간', rule: 'PAGE_ERROR_FOCUS' },
      ] },
    { id: 'settings-save-reopen-refresh', page: 'display',
      steps: [
        { setApi: [BOOT, () => bootView(1)] },
        { waitApiCount: ['POST', BOOT_PATH, 1, 9000] },
        { setApi: [LSET, ({ body, api }) => { api._saved = body?.display || null; return { status: 200, json: { assistId: ASSIST_ID, epoch: 1, ready: true, version: 1, testStatus: { lensDisplay: api._saved, lensSettingsVersion: 2, lensSettingsScope: 'r1' } } }; }] },
        { openDetails: true },
        { fill: ['#ld-hint-ttl', '33'] },
        { click: '#ld-apply' },
        { waitApiCount: ['POST', LSET_PATH, 1, 9000] },
        { waitMs: 600 },
        { probe: 'appliedVal', expr: `document.getElementById('ld-hint-ttl')?.value||''` },
        { reload: true },
        { waitApiCount: ['POST', BOOT_PATH, 2, 9000] },
        { waitMs: 800 },
        { probe: 'formExists', expr: `!!document.getElementById('lens-display')` },
        { shot: 'reopened' },
      ],
      checks: [
        { kind: 'apiLastStatus', sev: '심각', method: 'POST', pathPrefix: LSET_PATH, expect: 200, rule: 'SETTINGS_SAVE_REJECTED', file: 'main/resources/static/assets/display/display-conversate.js' },
        { kind: 'apiCount', sev: '심각', method: 'POST', pathPrefix: LSET_PATH, min: 1, rule: 'SETTINGS_SAVE_NOT_SENT', file: 'main/resources/static/assets/display/app.js' },
        { kind: 'evalTruthy', sev: '중간', probe: 'formExists', rule: 'SETTINGS_FORM_GONE', file: 'main/resources/static/assets/display/index.html' },
        { kind: 'noErrors', sev: '중간', rule: 'PAGE_ERROR_SETTINGS' },
      ] },
    { id: 'two-devices-stale-save', page: 'display', devices: 2,
      steps: [
        // Device d2 keeps the settings version it first saw (its own stale snapshot);
        // d1 always sees the newest. api._v is the mock server's authoritative version.
        { setApi: [BOOT, ({ api, tag }) => bootView(tag === 'd2' ? (api._d2v = api._d2v ?? (api._v || 1)) : (api._v || 1))] },
        { setApi: [LSET, ({ body, api }) => {
            api._v = api._v || 1;
            if (Number.isSafeInteger(body?.expectedSettingsVersion) && body.expectedSettingsVersion < api._v) return { status: 409, json: { reason: 'lens_settings_conflict' } };
            api._v++; return { status: 200, json: { assistId: ASSIST_ID, epoch: 1, ready: true, version: 1, testStatus: { lensDisplay: body?.display || {}, lensSettingsVersion: api._v, lensSettingsScope: 'r1' } } };
          }] },
        { waitApiCount: ['POST', BOOT_PATH, 1, 9000, 'd1'] },
        { waitApiCount: ['POST', BOOT_PATH, 1, 9000, 'd2'] },
        { openDetails: true },
        { fill: ['#ld-hint-ttl', '44'] },
        { click: '#ld-apply' },
        { waitApiCount: ['POST', LSET_PATH, 1, 9000, 'd1'] },
        { waitMs: 400 },
        { openDetails: true, device: 2 },
        { fill: ['#ld-hint-ttl', '55'], device: 2 },
        { click: '#ld-apply', device: 2 },
        { waitApiCount: ['POST', LSET_PATH, 1, 9000, 'd2'] },
        { waitMs: 500 },
        { probe: 'conflictNote', expr: `((document.getElementById('error')?.textContent)||'')+'|'+(document.getElementById('ld-status')?.textContent||'')`, device: 2 },
        { probe: 'draftKept', expr: `document.getElementById('ld-hint-ttl')?.value||''`, device: 2 },
        { shot: 'device2-conflict', device: 2 },
      ],
      checks: [
        { kind: 'apiLastStatus', sev: '중간', method: 'POST', pathPrefix: LSET_PATH, expect: 409, rule: 'STALE_SAVE_ACCEPTED', file: 'main/resources/static/assets/display/display-conversate.js' },
        { kind: 'evalTruthy', sev: '중간', probe: 'conflictNote', rule: 'CONFLICT_NOTICE_MISSING', file: 'main/resources/static/assets/display/app.js' },
        { kind: 'evalEq', sev: '가벼움', probe: 'draftKept', expect: '55', rule: 'DRAFT_LOST_ON_409', file: 'main/resources/static/assets/display/app.js' },
      ] },
    { id: 'camera-fail-retry', page: 'display', query: '?cam=single-any',
      steps: [
        { setApi: [BOOT, () => bootView(1)] },
        { waitApiCount: ['POST', BOOT_PATH, 1, 9000] },
        { waitMs: 600 },
        { openDetails: true },
        // fail phase: the product's own camera-allowed toggle is off — the test-shot
        // button must show its block message instead of capturing.
        { evalJs: `(()=>{const c=document.getElementById('nf-camera-allowed');if(c)c.checked=false;return true;})()` },
        { click: '#nf-snapshot-test' },
        { waitMs: 500 },
        { probe: 'stFail', expr: `document.getElementById('nf-snapshot-test-status')?.textContent||''` },
        // retry phase: allow the camera and shoot again — product must capture into the preview.
        { evalJs: `(()=>{const c=document.getElementById('nf-camera-allowed');if(c)c.checked=true;return true;})()` },
        { click: '#nf-snapshot-test' },
        { waitMs: 4000 },
        { probe: 'stRetry', expr: `document.getElementById('nf-snapshot-test-status')?.textContent||''` },
        { probe: 'previewOk', expr: `(()=>{const i=document.getElementById('nf-snapshot-preview');return !!(i&&!i.hidden&&/^data:image\\//.test(i.src||''));})()` },
        { shot: 'camera-retry' },
      ],
      checks: [
        { kind: 'evalTruthy', sev: '중간', probe: 'stFail', rule: 'CAMERA_BLOCK_NOT_SHOWN', file: 'main/resources/static/assets/display/display-focus-controls.js' },
        { kind: 'evalTruthy', sev: '심각', probe: 'previewOk', rule: 'CAMERA_RETRY_FAILED', file: 'main/resources/static/assets/display/display-snapshot.js' },
        { kind: 'noErrors', sev: '가벼움', rule: 'PAGE_ERROR_CAMERA' },
      ] },
    { id: 'voice-utterance-cycle', page: 'meta',
      steps: [
        { setApi: ['POST /api/assist/display/lens/gesture', () => ({ status: 200, json: { ok: true, accepted: true } })] },
        { setApi: [LENS_TEXT, () => lensPayload({ focus: focus('', { active: false, phase: 'OFF', gesture: { enabled: true } }) })] },
        { waitApiField: ['POST', '/api/assist/display/lens/text', 'focus.gesture.enabled', true, 9000] },
        { waitMs: 500 },
        // utterance start: user pinch (Enter) opens the pick layer, Enter selects 'nova'.
        { key: 'Enter' },
        { waitMs: 300 },
        { probe: 'pickOpen', expr: `document.getElementById('gesture-pick')?.hidden===false` },
        { key: 'Enter' },
        { waitApiCount: ['POST', '/api/assist/display/lens/gesture', 1, 9000] },
        // speaking: server pushes the focus answer; the lens must render it.
        { setApi: [LENS_TEXT, () => lensPayload({ focus: focus('노바 답변 텍스트', { gesture: { enabled: true }, stateVersion: 2 }) })] },
        { waitApiField: ['POST', '/api/assist/display/lens/text', 'focus.answerText', '노바 답변 텍스트', 9000] },
        { waitMs: 700 },
        { probe: 'novaAnswer', expr: `document.getElementById('nova-answer')?.textContent||''` },
        // utterance end: pinch again -> 'close' item -> Enter -> product sends gesture close.
        { key: 'Enter' },
        { waitMs: 300 },
        { key: 'Enter' },
        { waitApiCount: ['POST', '/api/assist/display/lens/gesture', 2, 9000] },
        { shot: 'voice-end' },
      ],
      checks: [
        { kind: 'evalTruthy', sev: '중간', probe: 'pickOpen', rule: 'PICK_LAYER_NOT_OPEN', file: 'main/resources/static/assets/display/meta/receiver.js' },
        { kind: 'apiBodySeq', sev: '심각', pathPrefix: '/api/assist/display/lens/gesture', field: 'pick', seq: ['nova', 'close'], rule: 'VOICE_ORDER_BROKEN', file: 'main/resources/static/assets/display/meta/receiver.js' },
        { kind: 'evalContains', sev: '중간', probe: 'novaAnswer', contains: ['노바 답변'], rule: 'FOCUS_ANSWER_NOT_SHOWN', file: 'main/resources/static/assets/display/meta/receiver.js' },
        { kind: 'noErrors', sev: '가벼움', rule: 'PAGE_ERROR_VOICE' },
      ] },
  ];
}

// ---- runner --------------------------------------------------------------
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function runSteps(scenario, session) {
  const evals = new Map();
  for (const s of scenario.steps || []) {
    if (s.setApi) session.setApi(s.setApi[0], s.setApi[1]);
    else if (s.failNext) session.failNext(s.failNext[0], s.failNext[1]);
    else if (s.call) await session.call(s.call);
    else if (s.otherDevice) await session.otherDevice(s.otherDevice);
    else if (s.waitApiCount) await session.waitApiCount(s.waitApiCount[0], s.waitApiCount[1], s.waitApiCount[2], s.waitApiCount[3], s.waitApiCount[4]);
    else if (s.waitApiField) await session.waitApiField(s.waitApiField[0], s.waitApiField[1], s.waitApiField[2], s.waitApiField[3], s.waitApiField[4], s.waitApiField[5]);
    else if (s.waitMs) await sleep(s.waitMs);
    else if (s.reload) await session.reload(s.device);
    else if (s.key) await session.key(s.key, s.device);
    else if (s.click) await session.click(s.click, s.device);
    else if (s.fill) await session.fill(s.fill[0], s.fill[1], s.device);
    else if (s.evalJs) await session.evalJs(s.evalJs, s.device);
    else if (s.openDetails) await session.evalJs(`document.querySelectorAll('details').forEach(d=>{d.open=true})`, s.device);
    else if (s.probe) evals.set(s.probe, await session.evalPage(s.expr, s.device));
    else if (s.shot) await session.shot(`${scenario.id}-${s.shot}`, s.device);
  }
  return evals;
}

async function runScenarios(scenarios, sessionFactory) {
  const results = [];
  for (const sc of scenarios) {
    let session;
    try { session = await sessionFactory(sc); } catch (e) {
      results.push({ id: sc.id, status: 'NOT_RUN', findings: [finding('중간', 'SESSION_OPEN_FAILED', null, null, e.message)] });
      continue;
    }
    try {
      const evals = await runSteps(sc, session);
      const obs = await session.observe(sc, evals);
      const findings = await judgeScenario(sc, obs);
      results.push({ id: sc.id, status: 'DONE', findings });
    } catch (e) {
      results.push({ id: sc.id, status: 'ERROR', findings: [finding('중간', 'SCENARIO_ERROR', null, null, `${sc.id}: ${e.message}`)] });
    } finally { try { await session.close(); } catch {} }
  }
  return results;
}

// ---- browser session -----------------------------------------------------
function loadPlaywright(root) {
  for (const c of [path.join(root, 'var/input-verify/node_modules/playwright-core'), 'playwright-core', 'playwright']) {
    try { return require(c); } catch {}
  }
  return null;
}

function pageUrl(sc) {
  const origin = 'http://r1-fixture.invalid';
  if (sc.page === 'meta') return `${origin}/assets/display/meta/index.html#view=${TOKEN}&preview=1`;
  if (sc.page === 'display') return `${origin}/assets/display/index.html${sc.query || ''}`;
  return `${origin}/assets/display/receiver.html`;
}

// opts.staticOverrides: { '/assets/display/meta/receiver.js': src => mutatedSrc }
// — the only product-source injection seam, used by the broken-product test to
// prove the scenarios actually depend on product behavior.
async function browserSessionFactory(pw, root, outDir, apiState, opts = {}) {
  const staticRoot = path.join(root, 'main/resources/static');
  const overrides = opts.staticOverrides || null;
  const origin = 'http://r1-fixture.invalid';
  const launch = { headless: true, args: ['--disable-gpu', '--hide-scrollbars', '--use-fake-device-for-media-stream'] };
  const chrome = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  if (fs.existsSync(chrome)) launch.executablePath = chrome;
  const browser = await pw.chromium.launch(launch);
  return withBrowserClose(async (sc) => {
    const seq0 = apiState.calls.length;
    const deviceCount = Math.max(1, sc.devices || 1);
    const errors = [], contexts = [], pages = [];
    for (let i = 0; i < deviceCount; i++) {
      const tag = 'd' + (i + 1);
      const ctx = await browser.newContext({ viewport: { width: 600, height: 600 }, deviceScaleFactor: 1, locale: 'ko-KR', timezoneId: 'Asia/Seoul', serviceWorkers: 'block', permissions: ['camera'] });
      contexts.push(ctx);
      const page = await ctx.newPage();
      page.on('pageerror', e => errors.push(tag + ':' + e.message));
      await ctx.route('**/*', async route => {
        const req = route.request(), u = new URL(req.url());
        if (u.origin !== origin) return route.abort();
        if (u.pathname.startsWith('/api/')) {
          const r = await dispatchApi(apiState, { method: req.method(), path: u.pathname, body: req.postData(), via: 'page', tag });
          return route.fulfill({ status: r.status, contentType: 'application/json', body: r.body });
        }
        if (req.method() !== 'GET') return route.abort();
        const file = path.resolve(staticRoot, '.' + decodeURIComponent(u.pathname));
        const ext = path.extname(file);
        const mime = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css', '.woff2': 'font/woff2', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
        if (!file.startsWith(staticRoot + path.sep) || !mime[ext] || !fs.existsSync(file)) return route.abort();
        let body = fs.readFileSync(file);
        const ov = overrides?.[u.pathname];
        if (typeof ov === 'function') body = Buffer.from(String(ov(body.toString('utf8'))), 'utf8');
        return route.fulfill({ status: 200, contentType: mime[ext], body });
      });
      await page.goto(pageUrl(sc), { waitUntil: 'load' }).catch(e => errors.push(tag + ':goto:' + e.message));
      pages.push(page);
    }
    const pick = dev => pages[Math.min(Math.max((dev || 1) - 1, 0), pages.length - 1)];
    const session = {
      api: apiState,
      setApi: (k, v) => apiState.set(k, v),
      failNext: (k, n) => apiState.failNext(k, n),
      // Test-originated traffic is marked 'inject' so apiCount/apiLastStatus/
      // apiBodySeq checks can never mistake it for product behavior.
      async call(c) { const r = await dispatchApi(apiState, { ...c, via: 'inject' }); return { status: r.status }; },
      async otherDevice(c) { await dispatchApi(apiState, { ...c, via: 'other-device' }); },
      async waitApiCount(method, prefix, n, timeoutMs, tag) {
        const deadline = Date.now() + (timeoutMs || 8000);
        while (Date.now() < deadline) {
          const got = apiState.calls.slice(seq0).filter(x => x.via === 'page' && (!tag || x.tag === tag) && (!method || x.method === method) && x.path.startsWith(prefix)).length;
          if (got >= n) return;
          await sleep(40);
        }
      },
      // Content gate: wait until a RESPONSE served after this step began carries
      // fieldPath===expected. Baseline is calls.length at step entry, so a poll
      // that pre-dates setApi (or an earlier identical value) cannot satisfy it.
      async waitApiField(method, prefix, fieldPath, expected, timeoutMs, tag) {
        const base = apiState.calls.length;
        const get = (o, p) => String(p).split('.').reduce((a, k) => (a == null ? a : a[k]), o);
        const deadline = Date.now() + (timeoutMs || 8000);
        while (Date.now() < deadline) {
          const hit = apiState.calls.slice(base).some(x => {
            if (x.via !== 'page' || (tag && x.tag !== tag) || (method && x.method !== method) || !x.path.startsWith(prefix)) return false;
            const j = typeof x.json === 'string' ? safeJson(x.json) : x.json;
            return get(j, fieldPath) === expected;
          });
          if (hit) return;
          await sleep(40);
        }
      },
      async reload(dev) { await pick(dev).reload({ waitUntil: 'load' }).catch(() => {}); },
      async key(k, dev) { await pick(dev).keyboard.press(k).catch(e => errors.push('key:' + e.message)); },
      async click(sel, dev) { await pick(dev).click(sel, { timeout: 5000 }).catch(e => errors.push('click:' + sel + ':' + e.message)); },
      async fill(sel, val, dev) { await pick(dev).fill(sel, String(val), { timeout: 5000 }).catch(e => errors.push('fill:' + sel + ':' + e.message)); },
      async evalJs(code, dev) { return pick(dev).evaluate(code).catch(() => null); },
      async evalPage(expr, dev) { return pick(dev).evaluate(`(()=>{try{return (${expr});}catch(e){return '__EVAL_ERR__:'+e.message;}})()`).catch(() => null); },
      async observe(sc2, evals) {
        const map = new Map(evals || []);
        for (const c of sc2.checks || []) {
          if ((c.kind === 'evalEq' || c.kind === 'evalContains' || c.kind === 'evalTruthy') && !c.probe && c.expr && !map.has(c.expr)) {
            map.set(c.expr, await session.evalPage(c.expr));
          }
        }
        // Per-scenario isolation: only requests made after this session opened
        // are evidence; earlier scenarios' traffic cannot leak in.
        return { evals: map, apiCalls: apiState.calls.slice(seq0), errors };
      },
      async shot(name, dev) {
        const dir = path.join(outDir, 'shots'); fs.mkdirSync(dir, { recursive: true });
        const p = path.join(dir, `${name}.png`);
        await pick(dev).screenshot({ path: p, clip: { x: 0, y: 0, width: 600, height: 600 } }).catch(() => null);
        return fs.existsSync(p) ? p : null;
      },
      async close() { for (const c of contexts) await c.close().catch(() => {}); },
    };
    return session;
  }, browser);
}

// The returned factory also owns the launched browser — callers must close it
// (factory.close()) or node --test hangs on the open driver connection.
function withBrowserClose(factory, browser) {
  factory.close = async () => { await browser.close().catch(() => {}); };
  return factory;
}

// ---- report + main -------------------------------------------------------
function writeBaseline(outPath, results, meta) {
  const s = summarize(results);
  const lines = [
    '# md40 R1 baseline (md_r1_harness_20261110.cjs)',
    `run: ${meta.startedAt} | browser: ${meta.browser || 'n/a'} | verdict: ${s.verdict}`,
    `scenarios: ${s.scenarioCount} | severity counts: 심각=${s.counts['심각']} 중간=${s.counts['중간']} 가벼움=${s.counts['가벼움']}`,
    s.notRun.length ? `not_run: ${s.notRun.join(', ')}` : 'not_run: none',
    '',
    '| scenario | status | sev | rule | file:line | repro |',
    '|---|---|---|---|---|---|',
  ];
  for (const r of results) {
    if (!r.findings || !r.findings.length) { lines.push(`| ${r.id} | ${r.status} | - | CLEAN | - | - |`); continue; }
    for (const f of r.findings) lines.push(`| ${r.id} | ${r.status} | ${f.severity} | ${f.rule} | ${f.file || ''}${f.line ? ':' + f.line : ''} | ${f.repro.replace(/\|/g, '/')} |`);
  }
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, lines.join('\n') + '\n', 'utf8');
  return s;
}

async function main() {
  const root = path.resolve(__dirname, '..');
  const outDir = path.join(root, 'data/agent-handoff/md40-r1');
  const ledgerDir = path.join(root, process.env.R1_LEDGER_DIR || 'data/agent-handoff/devin-md-r1-harness-r4-b35e7d68');
  const pw = loadPlaywright(root);
  const scenarios = buildScenarios();
  const apiState = createApiState();
  // default responders
  apiState.set(LENS_TEXT, () => lensPayload({}));
  // Bootstrap fires on page load, before scenario setApi — the first call must
  // get a valid view or the settings form never owns its fields.
  apiState.set(BOOT, () => bootView(1));
  apiState.set('POST /api/assist/display/relay/diagnostics', { status: 200, json: {} });
  apiState.set('POST /api/assist/display/relay/*', { status: 200, json: { ok: true } });
  apiState.set('POST /api/assist/display/lens/gesture', { status: 200, json: { ok: true } });
  apiState.set('POST /api/chat/sync', { status: 200, json: { session: { assistId: 'r1-fixture', epoch: 1 } } });
  apiState.set('GET /api/chat/models', { status: 200, json: { models: [] } });
  apiState.set('GET /api/diagnostics/display', { status: 200, json: { enabled: true } });
  apiState.set('*', { status: 200, json: {} });

  let results, browser = 'none';
  if (!pw) {
    results = scenarios.map(sc => ({ id: sc.id, status: 'NOT_RUN', findings: [finding('중간', 'NO_PLAYWRIGHT', null, null, 'playwright-core not installed')] }));
  } else {
    const factoryOuter = await browserSessionFactory(pw, root, ledgerDir, apiState);
    results = await runScenarios(scenarios, factoryOuter);
    await factoryOuter.close();
    browser = 'chromium/chrome-headless';
  }
  const summary = writeBaseline(path.join(outDir, 'BASELINE.md'), results, { startedAt: new Date().toISOString(), browser });
  fs.mkdirSync(ledgerDir, { recursive: true });
  fs.writeFileSync(path.join(ledgerDir, 'r1-results.json'), JSON.stringify({ summary, results, apiCalls: apiState.calls.length }, null, 2));
  console.log(JSON.stringify({ verdict: summary.verdict, counts: summary.counts, notRun: summary.notRun, apiCalls: apiState.calls.length }));
  process.exit(summary.verdict === 'PASS' ? 0 : 1);
}

if (require.main === module) main().catch(e => { console.error('HARNESS_FATAL', e.message); process.exit(2); });

module.exports = { SEVERITIES, finding, summarize, createApiState, dispatchApi, judgeScenario, buildScenarios, runScenarios, writeBaseline, loadPlaywright, browserSessionFactory, lensPayload, focus, bootView, TOKEN };
