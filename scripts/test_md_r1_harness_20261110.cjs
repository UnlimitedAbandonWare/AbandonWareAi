'use strict';
// md40 R1 harness self-test: verifies the PASS/FAIL judge, severity counting,
// API dispatcher and scenario runner using a fake page — no real browser here.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');

const HARNESS = path.join(__dirname, 'md_r1_harness_20261110.cjs');

test('harness module exists and exports the contract', () => {
  assert.ok(fs.existsSync(HARNESS), 'harness file missing');
  const h = require(HARNESS);
  for (const name of ['SEVERITIES', 'finding', 'summarize', 'createApiState', 'dispatchApi', 'judgeScenario', 'buildScenarios', 'runScenarios']) {
    assert.ok(h[name], `missing export ${name}`);
  }
});

function load() { delete require.cache[require.resolve(HARNESS)]; return require(HARNESS); }

test('summarize counts severities and marks not-run scenarios', () => {
  const { summarize, finding } = load();
  const s = summarize([
    { id: 'a', status: 'DONE', findings: [finding('심각', 'R1'), finding('가벼움', 'R2')] },
    { id: 'b', status: 'DONE', findings: [finding('중간', 'R3')] },
    { id: 'c', status: 'NOT_RUN' },
  ]);
  assert.equal(s.counts['심각'], 1);
  assert.equal(s.counts['중간'], 1);
  assert.equal(s.counts['가벼움'], 1);
  assert.deepEqual(s.notRun, ['c:NOT_RUN']);
  assert.equal(s.verdict, 'PARTIAL');
  assert.equal(summarize([{ id: 'x', status: 'DONE', findings: [] }]).verdict, 'PASS');
  assert.equal(summarize([{ id: 'x', status: 'DONE', findings: [finding('심각', 'R')] }]).verdict, 'FAIL');
});

test('dispatchApi records calls, honors failNext and scripted responders', async () => {
  const { createApiState, dispatchApi } = load();
  const api = createApiState();
  api.set('POST /api/assist/display/lens/text', () => ({ status: 200, json: { hint: 'h1' } }));
  api.failNext('POST /api/assist/display/lens/text', 1);
  const r1 = await dispatchApi(api, { method: 'POST', path: '/api/assist/display/lens/text', body: '{}' });
  const r2 = await dispatchApi(api, { method: 'POST', path: '/api/assist/display/lens/text', body: '{}' });
  assert.equal(r1.status, 500);
  assert.equal(r2.status, 200);
  assert.equal(JSON.parse(r2.body).hint, 'h1');
  assert.equal(api.calls.length, 2);
  const miss = await dispatchApi(api, { method: 'GET', path: '/api/none', body: null });
  assert.equal(miss.status, 404);
});

test('judgeScenario emits findings only for failed checks', async () => {
  const { judgeScenario, buildScenarios } = load();
  const scenario = {
    id: 'fake', checks: [
      { kind: 'evalEq', sev: '심각', expr: 'document.getElementById("hint").textContent', expect: 'hello', rule: 'HINT_TEXT', file: 'x.js', line: 1 },
      { kind: 'apiCount', sev: '중간', method: 'POST', pathPrefix: '/api/assist/', min: 1, rule: 'POLL_SEEN' },
      { kind: 'noErrors', sev: '가벼움', rule: 'NO_PAGEERROR' },
    ],
  };
  const okObs = { evals: new Map([['document.getElementById("hint").textContent', 'hello']]), apiCalls: [{ method: 'POST', path: '/api/assist/x' }], errors: [] };
  assert.equal((await judgeScenario(scenario, okObs)).length, 0);
  const badObs = { evals: new Map(), apiCalls: [], errors: ['boom'] };
  const fs2 = await judgeScenario(scenario, badObs);
  assert.equal(fs2.length, 3);
  assert.equal(fs2[0].severity, '심각');
  assert.equal(fs2[0].file, 'x.js');
  assert.equal(fs2[0].line, 1);
  const all = buildScenarios();
  assert.ok(all.length >= 7, 'expected at least 7 R1 scenarios');
  assert.ok(all.every(s => s.id && s.page && Array.isArray(s.checks)), 'scenario shape');
});

function fakeSession(scripted) {
  const { dispatchApi } = load();
  const evals = new Map(Object.entries(scripted.evals || {}));
  const api = scripted.api || null;
  return {
    api,
    setApi(k, v) { api && api.set(k, v); },
    failNext(k, n) { api && api.failNext(k, n); },
    async call(c) { if (api) await dispatchApi(api, { ...c, via: 'page' }); },
    async otherDevice(c) { if (api) await dispatchApi(api, { ...c, via: 'other-device' }); },
    async waitApiCount() {},
    async waitApiField() {},
    async reload() {},
    async evalPage(expr) { return evals.get(expr); },
    async shot() { return null; },
    async observe() { return { evals, apiCalls: api ? api.calls : (scripted.apiCalls || []), errors: scripted.errors || [] }; },
    async close() {},
  };
}

test('runScenarios drives fake sessions and returns per-scenario results', async () => {
  const { runScenarios } = load();
  const scenarios = [{
    id: 't-ok', page: 'meta',
    steps: [],
    checks: [{ kind: 'apiCount', sev: '중간', method: 'POST', pathPrefix: '/api/assist/display/lens/text', min: 1, rule: 'POLL' }],
  }, {
    id: 't-fail', page: 'meta',
    steps: [],
    checks: [{ kind: 'noErrors', sev: '심각', rule: 'NO_ERR' }],
  }];
  const factory = async (sc) => fakeSession(sc.id === 't-ok'
    ? { apiCalls: [{ method: 'POST', path: '/api/assist/display/lens/text' }], errors: [] }
    : { apiCalls: [], errors: ['pageerror'] });
  const results = await runScenarios(scenarios, factory);
  assert.equal(results.length, 2);
  assert.equal(results[0].status, 'DONE');
  assert.equal(results[0].findings.length, 0);
  assert.equal(results[1].findings.length, 1);
  assert.equal(results[1].findings[0].severity, '심각');
});

// R8 follow-up: the same scenario must not report a clean PASS when the product
// handler that produces the checked requests is disabled. Runs the real
// headless product against the harness API, once intact and once with
// receiver.js gesture() neutered via the staticOverrides seam.
test('broken product actions cannot pass R1 scenarios', async (t) => {
  const h = load();
  assert.equal(typeof h.browserSessionFactory, 'function', 'harness must export browserSessionFactory for the staticOverrides seam');
  const pw = h.loadPlaywright(path.join(__dirname, '..'));
  if (!pw) { t.skip('playwright-core unavailable'); return; }
  const root = path.join(__dirname, '..');
  const outDir = path.join(root, 'data/agent-handoff/devin-md-r1-harness-r4-b35e7d68/browser-test');
  const scenario = h.buildScenarios().find(s => s.id === 'voice-utterance-cycle');
  assert.ok(scenario, 'voice-utterance-cycle scenario missing');

  const runOnce = async (staticOverrides) => {
    const api = h.createApiState();
    api.set('*', { status: 200, json: {} });
    const factory = await h.browserSessionFactory(pw, root, outDir, api, staticOverrides ? { staticOverrides } : {});
    try {
      const [r] = await h.runScenarios([scenario], factory);
      return r;
    } finally { await factory.close(); }
  };

  const good = await runOnce(null);
  assert.equal(good.status, 'DONE', `intact run did not finish: ${JSON.stringify(good)}`);

  // Mutant: gesture() throws before its fetch — the pick UI still works but no
  // product request can reach /api/assist/display/lens/gesture.
  const recv = path.join(root, 'main/resources/static/assets/display/meta/receiver.js');
  const orig = fs.readFileSync(recv, 'utf8');
  const anchor = "const response=await fetchImpl('/api/assist/display/lens/gesture'";
  const mutant = orig.replace(anchor, "throw Error('r1-mutant-gesture-off');" + anchor);
  assert.notEqual(mutant, orig, 'gesture anchor not found in receiver.js — mutation not applied');
  const bad = await runOnce({ '/assets/display/meta/receiver.js': () => mutant });

  const badClean = bad.status === 'DONE' && (bad.findings || []).length === 0;
  assert.ok(!badClean, `mutated product produced a clean PASS — scenario does not verify product behavior: ${JSON.stringify(bad)}`);
});

// R4 fixture audit: every focus block the harness serves must survive the real
// product contract — NovaFocus.decode throws invalid_focus on missing
// draftText/questionText/phase, which leaves #nova-answer permanently empty.
test('lens focus fixtures satisfy the product NovaFocus.decode contract', () => {
  const h = load();
  const root = path.join(__dirname, '..');
  const NovaFocus = require(path.join(root, 'main/resources/static/assets/display/display-focus.js'));
  const ids = ['focus-two-turn', 'voice-utterance-cycle'];
  const payloads = [];
  for (const id of ids) {
    const sc = h.buildScenarios().find(s => s.id === id);
    assert.ok(sc, `scenario ${id} missing`);
    for (const st of sc.steps) {
      if (!st.setApi || !st.setApi[0].includes('lens/text')) continue;
      const p = JSON.parse(st.setApi[1]());
      if (p.focus) payloads.push([id, p.focus]);
    }
  }
  assert.ok(payloads.length >= 3, 'expected at least 3 focus payloads across scenarios');
  for (const [id, f] of payloads) {
    assert.doesNotThrow(() => NovaFocus.decode(f), `${id} focus payload fails product decode: ${JSON.stringify(f).slice(0, 200)}`);
  }
});

// R4: the meta scenarios must render what the fixture serves — r3 probed empty
// #hint/#nova-answer because waits keyed on raw poll count, not on the served
// payload. Runs the real headless product; must be CLEAN for fixture verdict.
test('r4 meta scenarios render the values the fixture serves', async (t) => {
  const h = load();
  const pw = h.loadPlaywright(path.join(__dirname, '..'));
  if (!pw) { t.skip('playwright-core unavailable'); return; }
  const root = path.join(__dirname, '..');
  const outDir = path.join(root, 'data/agent-handoff/devin-md-r1-harness-r4-b35e7d68/browser-test');
  const api = h.createApiState();
  api.set('*', { status: 200, json: {} });
  api.set('POST /api/assist/display/lens/text', () => h.lensPayload({}));
  const factory = await h.browserSessionFactory(pw, root, outDir, api);
  try {
    const picks = h.buildScenarios().filter(s => ['hint-ttl-hide', 'focus-two-turn'].includes(s.id));
    assert.equal(picks.length, 2, 'expected hint-ttl-hide + focus-two-turn');
    const results = await h.runScenarios(picks, factory);
    for (const r of results) {
      assert.equal(r.status, 'DONE', `${r.id} did not finish: ${JSON.stringify(r)}`);
      assert.deepEqual(r.findings, [], `${r.id} findings: ${JSON.stringify(r.findings)}`);
    }
  } finally { await factory.close(); }
});

test('scenario step executor runs api mutations and expr waits on fake session', async () => {
  const { runScenarios, createApiState } = load();
  const api = createApiState();
  api.set('POST /api/poke', () => ({ status: 200, json: { ok: 1 } }));
  const scenarios = [{
    id: 't-steps', page: 'display',
    steps: [
      { call: { method: 'POST', path: '/api/poke', body: '{}' } },
      { setApi: ['POST /api/poke', { status: 500, json: { e: 1 } }] },
      { call: { method: 'POST', path: '/api/poke', body: '{}' } },
    ],
    checks: [{ kind: 'apiCount', sev: '가벼움', method: 'POST', pathPrefix: '/api/poke', min: 2, rule: 'TWO_CALLS' }],
  }];
  const factory = async () => fakeSession({ api });
  const [r] = await runScenarios(scenarios, factory);
  assert.equal(r.status, 'DONE');
  assert.equal(r.findings.length, 0);
  assert.equal(api.calls.length, 2);
});
