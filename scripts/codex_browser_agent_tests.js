'use strict';
// Offline contract tests for codex_browser_agent. Child tools, catalog and policy
// are stubbed. The SSE test binds only its own ephemeral loopback fixture.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { parseArgs, runAgent } = require('./codex_browser_agent');

// The deployment plan is optional in a source checkout. The offline driver
// still exercises all six tools and the same budget with stubbed children.
const plan = path.resolve(__dirname, '../configs/codex-browser-agent-suites.json');
const SUITES = fs.existsSync(plan) ? plan : offlineSuiteFixture();

function offlineSuiteFixture() {
  const dir = tempLedger();
  const file = path.join(dir, 'offline-suites.json');
  const bundle = (id, tool, purpose, estGenerations, extra = {}) =>
    ({ id, title: id, tool: 'scripts/' + tool, purpose, estGenerations, ...extra });
  fs.writeFileSync(file, JSON.stringify({ maxApiGenerationsPerRun: 25, suites: [
    bundle('smoke', 'chat_practice_browser.js', 'auto', 2, {
      prompts: [{ text: 'fixture one', attachment: false }, { text: 'fixture two', attachment: false }] }),
    bundle('golden', 'chat_rag_golden_browser.js', 'quality', 10),
    bundle('fault', 'chat_ui_browser_fault_fixture.js', 'none', 0, { scenarios: ['error-late', 'cancel-late'] }),
    bundle('fullapp', 'phase2_full_app_browser_tests.js', 'regression', 5),
    bundle('gesture', 'chat_auth_model_matrix_browser.js', 'smoke', 6, {
      tests: 'scripts/chat_auth_model_matrix_browser_tests.js' }),
    bundle('trace', 'trace_dock_browser_probe.js', 'none', 0)
  ] }));
  test.after(() => { fs.unlinkSync(file); fs.rmdirSync(dir); });
  return file;
}

function makeDeps(over = {}) {
  const spawned = [];
  const deps = {
    spawned,
    spawn: (file, args, extra) => {
      spawned.push({ file, args });
      const tool = String(args[0] || '');
      if (tool.includes('chat_practice_browser'))
        return { status: 0, stdout: JSON.stringify({ verdict: 'ALL_OK', calls: 2,
          items: [0, 1].map(index => ({ index, selected: 'chatgpt-oauth:gpt-5.6-luna', observed: 'chatgpt-oauth:gpt-5.6-luna', http: 200, result: 'OK' })) }) };
      if (tool.includes('chat_rag_golden_browser'))
        return { status: 0, stdout: JSON.stringify({ sends: 9,
          results: ['C1', 'C2', 'C5', 'C3', 'C4', 'C6', 'C7', 'C8'].map(id => ({ id, round: 1, verdict: 'PASS', reasons: [] })) }) };
      if (tool.includes('phase2_full_app'))
        return { status: 0, stdout: JSON.stringify({ fullApplicationBrowserChecks: 12,
          modelPolicy: { http: 200, checkVerdict: 'OK' } }) };
      if (tool.includes('matrix_browser_tests'))
        return { status: 0, stdout: 'ok' };
      if (tool.includes('chat_auth_model_matrix_browser'))
        return { status: 0, stdout: JSON.stringify({ verdict: 'DONE',
          summary: { cells: 6, pass: 6, fail: 0, blocked: 0, not_observed: 0 } }) };
      if (tool.includes('trace_dock_browser_probe'))
        return { status: 0, stdout: JSON.stringify({ verdict: 'PASS', evidenceVerdict: 'PASS', acceptance: { scope: 'trace-dock-only', individualChecks: 'PASS', assetEvidence: 'PASS' } }) };
      return { status: 0, stdout: '{}' };
    },
    getCatalog: async () => [
      { id: 'chatgpt-oauth:gpt-5.6-luna', selectable: true },
      { id: 'gemma4:26b', selectable: true }],
    policy: args => {
      if (args[0] === 'resolve')
        return { verdict: 'RESOLVED', selected: 'chatgpt-oauth:gpt-5.6-luna',
          alternates: ['chatgpt-oauth:gpt-5.6-terra'] };
      if (args[0] === 'budget') return { verdict: 'OK', used: 0, remaining: 25, limit: 25 };
      return { verdict: 'OK' };
    },
    usageRows: run => [],
    exists: p => true,
    now: () => Date.now(),
    faultDriver: async (suite, options) => ({ verdict: 'PASS',
      cells: suite.scenarios.map(scenario => {
        const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/aGQAAAAASUVORK5CYII=', 'base64');
        const screenshot = path.join(options.shotDir, scenario + '.png');
        fs.writeFileSync(screenshot, png);
        return { scenario, verdict: 'PASS', observed: true, reasons: [], screenshot,
          screenshotCaptured: true, screenshotSha256: require('node:crypto').createHash('sha256').update(png).digest('hex') };
      }), generations: 0 }),
    env: {},
  };
  return Object.assign(deps, over);
}

function tempLedger() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'cba-test-'));
}

function opts(over = {}) {
  return Object.assign({ base: 'http://127.0.0.1:18180', dryRun: false, only: null,
    maxCalls: null, ledger: tempLedger(), run: 'test-run', suites: SUITES, headful: false }, over);
}

test('parseArgs enforces loopback, bounds and known flags', () => {
  assert.throws(() => parseArgs(['--base', 'https://example.com']), /loopback/);
  assert.throws(() => parseArgs(['--base', 'http://127.0.0.1:18180/x']), /loopback/);
  assert.throws(() => parseArgs(['--max-calls', '26']), /invalid_max_calls/);
  assert.throws(() => parseArgs(['--bogus']), /unknown_arg/);
  assert.equal(parseArgs(['--only', 'smoke']).only, 'smoke');
  assert.equal(parseArgs(['--base', 'http://localhost/']).base, 'http://localhost');
});

test('URL smoke accepts explicit loopback ports and rejects external or credentialed URLs', () => {
  for (const host of ['127.0.0.1', 'localhost', '[::1]']) {
    const url = `http://${host}:18190/dashboard?q=fixture`;
    const options = parseArgs(['--url-smoke', url, '--expect-text', 'Ready']);
    assert.equal(options.urlSmoke, url);
    assert.equal(options.expectText, 'Ready');
  }
  for (const url of ['http://example.org:18190/', 'http://user@localhost:18190/', 'http://localhost/',
    'http://127.1:18190/', 'https://127.0.0.1:18190/', 'http://@localhost:18190/']) {
    assert.throws(() => parseArgs(['--url-smoke', url]), /url_smoke/);
  }
});

test('browser profile is restricted to a descendant of repository var', t => {
  const root = path.resolve(__dirname, '..');
  const varRoot = path.join(root, 'var');
  const profile = path.join('var', 'codex-browser-agent-test-profile');
  assert.equal(parseArgs(['--user-data-dir', profile, '--browser-channel', 'msedge']).userDataDir,
    path.join(root, profile));
  for (const target of ['var', 'var/../var/profile', 'scripts/profile', path.join(os.tmpdir(), 'profile')]) {
    assert.throws(() => parseArgs(['--user-data-dir', target]), /user_data_dir/);
  }
  const fixture = fs.mkdtempSync(path.join(varRoot, 'browser-path-test-'));
  t.after(() => fs.rmSync(fixture, { recursive: true, force: true }));
  const link = path.join(fixture, 'linked');
  fs.symlinkSync(os.tmpdir(), link, 'junction');
  assert.throws(() => parseArgs(['--user-data-dir', path.join(link, 'profile')]), /user_data_dir/);
});

test('dry-run plans six bundles within the 25-generation cap and spawns nothing', async () => {
  const deps = makeDeps();
  const result = await runAgent(opts({ dryRun: true }), deps);
  assert.equal(result.suites.length, 6);
  assert.deepEqual(result.suites.map(s => s.id), ['smoke', 'golden', 'fault', 'fullapp', 'gesture', 'trace']);
  const total = result.suites.reduce((n, s) => n + s.estGenerations, 0);
  assert(total <= 25, 'planned generations ' + total + ' must stay <= 25');
  assert(result.suites.every(s => s.verdict === 'PLANNED'));
  assert.equal(deps.spawned.length, 0);
  assert.equal(result.generations.used, 0);
  assert.equal(result.publicSends, 0);
});

test('no selectable api route yields BLOCKED_API and marks generation suites NOT_RUN', async () => {
  const deps = makeDeps({ getCatalog: async () => [{ id: 'gemma4:26b', selectable: true }] });
  const result = await runAgent(opts({ dryRun: true }), deps);
  assert.equal(result.verdict, 'BLOCKED_API');
  for (const s of result.suites)
    if (s.estGenerations > 0) {
      assert.equal(s.verdict, 'NOT_RUN');
      assert(s.reasons[0].startsWith('api_blocked'));
    }
});

test('budget smaller than a bundle marks it and later large bundles NOT_RUN only', async () => {
  const deps = makeDeps({ policy: args => {
    if (args[0] === 'resolve') return { verdict: 'RESOLVED', selected: 'chatgpt-oauth:gpt-5.6-luna', alternates: [] };
    if (args[0] === 'budget') return { verdict: 'OK', used: 22, remaining: 3, limit: 25 };
    return { verdict: 'OK' };
  } });
  const result = await runAgent(opts({ dryRun: true }), deps);
  const byId = Object.fromEntries(result.suites.map(s => [s.id, s]));
  assert.equal(byId.smoke.verdict, 'PLANNED');
  assert.equal(byId.golden.verdict, 'NOT_RUN');
  assert.match(byId.golden.reasons[0], /budget_insufficient/);
  assert.equal(byId.fullapp.verdict, 'NOT_RUN');
  assert.equal(byId.fault.verdict, 'PLANNED');   // 0-generation suites still run
  assert.equal(byId.trace.verdict, 'PLANNED');
});

test('gesture bundle is NOT_RUN when the devin matrix tool or its tests are absent', async () => {
  const noFile = makeDeps({ exists: p => !String(p).includes('chat_auth_model_matrix_browser') });
  const r1 = await runAgent(opts({ only: 'gesture' }), noFile);
  assert.equal(r1.suites[0].verdict, 'NOT_RUN');
  assert.match(r1.suites[0].reasons[0], /tool_missing|matrix_tests_missing/);
  const badTests = makeDeps({ spawn: (file, args) => {
    if (String(args[0]).includes('_tests')) return { status: 1, stdout: 'fail' };
    return { status: 0, stdout: '{}' };
  } });
  const r2 = await runAgent(opts({ only: 'gesture' }), badTests);
  assert.equal(r2.suites[0].verdict, 'NOT_RUN');
  assert.match(r2.suites[0].reasons[0], /matrix not ready/);
});

test('happy path passes suites through and reports ledger-counted generations', async () => {
  const genRows = [];
  process.env.DEMO1_TEST_USER = 't'; process.env.DEMO1_TEST_PASS = 't'; process.env.DEMO1_ADMIN_TOKEN = 't';
  try {
    const deps = makeDeps();
    const innerSpawn = deps.spawn;
    deps.spawn = (file, args, extra) => {
      const tool = String(args[0] || '');
      if (/chat_practice_browser|chat_rag_golden_browser|phase2_full_app|chat_auth_model_matrix_browser\.js$/.test(tool))
        genRows.push({ run: 'test-run', kind: 'generation', model: 'chatgpt-oauth:gpt-5.6-luna', code: '200' });
      return innerSpawn(file, args, extra);
    };
    deps.usageRows = () => genRows;
    const result = await runAgent(opts({}), deps);
    assert.equal(result.verdict, 'PASS');
    assert.equal(result.suites.length, 6);
    assert(result.suites.every(s => s.verdict === 'PASS'), JSON.stringify(result.suites.map(s => [s.id, s.verdict])));
    assert.equal(result.generations.used, 4);   // one recorded send per gen-suite (smoke, golden, fullapp, gesture)
    assert(fs.existsSync(result.evidence.json));
    assert(fs.existsSync(result.evidence.md));
  } finally {
    delete process.env.DEMO1_TEST_USER; delete process.env.DEMO1_TEST_PASS; delete process.env.DEMO1_ADMIN_TOKEN;
  }
});

test('all-dead smoke results propagate api_blocked to later generation suites', async () => {
  const deps = makeDeps({ spawn: (file, args) => {
    const tool = String(args[0] || '');
    if (tool.includes('chat_practice_browser'))
      return { status: 6, stdout: JSON.stringify({ verdict: 'MIXED', calls: 2, items: [
        { selected: 'chatgpt-oauth:gpt-5.6-luna', observed: null, http: 503, result: 'BLOCKED_API' },
        { selected: 'chatgpt-oauth:gpt-5.6-luna', observed: null, http: 503, result: 'BLOCKED_API' }] }) };
    if (tool.includes('trace_dock')) return { status: 0, stdout: JSON.stringify({ verdict: 'PASS', evidenceVerdict: 'PASS', acceptance: { scope: 'trace-dock-only', individualChecks: 'PASS', assetEvidence: 'PASS' } }) };
    return { status: 0, stdout: '{}' };
  } });
  const result = await runAgent(opts({}), deps);
  const byId = Object.fromEntries(result.suites.map(s => [s.id, s]));
  assert.equal(byId.smoke.verdict, 'FAIL');
  for (const id of ['golden', 'fullapp', 'gesture']) {
    assert.equal(byId[id].verdict, 'NOT_RUN');
    assert.match(byId[id].reasons[0], /api_blocked/);
  }
  assert.equal(byId.fault.verdict, 'PASS');
  assert.equal(byId.trace.verdict, 'PASS');
  assert.equal(result.verdict, 'FAIL');
});

test('--only runs a single bundle and generation totals come from the usage ledger', async () => {
  const genRows = [];
  const deps = makeDeps({
    spawn: () => {
      genRows.push({ run: 'test-run', kind: 'generation', model: 'chatgpt-oauth:gpt-5.6-luna', code: '200' });
      genRows.push({ run: 'test-run', kind: 'generation', model: 'chatgpt-oauth:gpt-5.6-luna', code: '200' });
      return { status: 0, stdout: JSON.stringify({ verdict: 'ALL_OK', calls: 2, items: [] }) };
    },
    usageRows: () => genRows });
  const result = await runAgent(opts({ only: 'smoke' }), deps);
  assert.equal(result.suites.length, 1);
  assert.equal(result.suites[0].id, 'smoke');
  assert.equal(result.suites[0].generations, 2);
  assert.equal(result.generations.used, 2);
  assert.equal(result.generations.perModel['chatgpt-oauth:gpt-5.6-luna'], 2);
});

test('empty golden observations never pass', async () => {
  const r = await runAgent(opts({ only: 'golden' }), makeDeps({
    spawn: () => ({ status: 0, stdout: JSON.stringify({ results: [], sends: 0 }) }) }));
  assert.notEqual(r.suites[0].verdict, 'PASS');
  assert.notEqual(r.verdict, 'PASS');
});

test('blocked golden observations remain blocked at aggregate level', async () => {
  const r = await runAgent(opts({ only: 'golden' }), makeDeps({
    spawn: () => ({ status: 0, stdout: JSON.stringify({ results: [{ id: 'C1', verdict: 'BLOCKED' }] }) }) }));
  assert.equal(r.suites[0].verdict, 'BLOCKED');
  assert.notEqual(r.verdict, 'PASS');
});

test('unknown golden observation is not a success', async () => {
  const r = await runAgent(opts({ only: 'golden' }), makeDeps({
    spawn: () => ({ status: 0, stdout: JSON.stringify({ results: [{ id: 'C1', verdict: 'UNKNOWN' }] }) }) }));
  assert.notEqual(r.suites[0].verdict, 'PASS');
});

test('empty smoke ALL_OK is not an observed success', async () => {
  const r = await runAgent(opts({ only: 'smoke' }), makeDeps({
    spawn: () => ({ status: 0, stdout: JSON.stringify({ verdict: 'ALL_OK', items: [] }) }) }));
  assert.notEqual(r.verdict, 'PASS');
});

for (const summary of [undefined, { cells: 0, pass: 0, fail: 0, blocked: 0, not_observed: 0 },
  { cells: 1, pass: 0, fail: 0, blocked: 1, not_observed: 0 },
  { cells: 1, pass: 0, fail: 0, blocked: 0, not_observed: 1 }]) {
  test('gesture DONE cannot hide absent/blocked/unobserved cells ' + JSON.stringify(summary), async () => {
    const deps = makeDeps({ spawn: (_f, args) => String(args[0]).includes('_tests')
      ? { status: 0, stdout: 'ok' } : { status: 0, stdout: JSON.stringify({ verdict: 'DONE', summary }) } });
    const r = await runAgent(opts({ only: 'gesture' }), deps);
    assert.notEqual(r.suites[0].verdict, 'PASS');
    assert.notEqual(r.verdict, 'PASS');
  });
}

test('fault PASS with no cells is not an observation', async () => {
  const r = await runAgent(opts({ only: 'fault' }), makeDeps({
    faultDriver: async () => ({ verdict: 'PASS', cells: [] }) }));
  assert.notEqual(r.verdict, 'PASS');
});

test('fault screenshot failure cannot remain PASS', async () => {
  const r = await runAgent(opts({ only: 'fault' }), makeDeps({ faultDriver: async () => ({
    verdict: 'PASS', cells: [{ scenario: 'error-late', verdict: 'PASS', screenshotCaptured: false }]
  }) }));
  assert.notEqual(r.verdict, 'PASS');
});

test('trace exit zero without structured observations is not a PASS', async () => {
  const r = await runAgent(opts({ only: 'trace' }), makeDeps({ spawn: () => ({ status: 0, stdout: 'ok' }) }));
  assert.notEqual(r.verdict, 'PASS');
});

test('a dry-run is PLANNED and never aggregate PASS', async () => {
  const r = await runAgent(opts({ dryRun: true }), makeDeps());
  assert.equal(r.verdict, 'PLANNED');
});

test('offline synthetic skips catalog policy usage and child tools', async () => {
  const forbidden = () => { throw Error('unexpected_live_or_policy_call'); };
  const r = await runAgent(opts({ offlineSynthetic: true, only: 'fault' }), makeDeps({
    getCatalog: forbidden, policy: forbidden, usageRows: forbidden, spawn: forbidden }));
  assert.equal(r.mode, 'offline-synthetic');
  assert.equal(r.generations.used, 0);
  assert.equal(r.preflight.catalog, 'NOT_APPLICABLE');
});

test('offline flag accepts only fault and does not broaden suite selection', () => {
  assert.equal(parseArgs(['--offline-synthetic']).offlineSynthetic, true);
  assert.throws(() => parseArgs(['--offline-synthetic', '--only', 'trace']), /offline_synthetic/);
});

test('mixed known and unknown selection is rejected before preflight', async () => {
  const forbidden = () => { throw Error('preflight_must_not_run'); };
  const r = await runAgent(opts({ only: 'fault,unknown' }), makeDeps({ getCatalog: forbidden, policy: forbidden }));
  assert.equal(r.verdict, 'USAGE');
});

test('same-input historical PLANNED remains PLANNED without reusing execution', async () => {
  const first = await runAgent(opts({ dryRun: true, evidenceStage: 'candidate' }), makeDeps());
  const second = await runAgent(opts({ dryRun: true, evidenceStage: 'candidate', compareEvidence: first.evidence.json }), makeDeps());
  assert.equal(second.history.state, 'MATCH_RECORDED_INPUTS_ONLY');
  assert.equal(second.history.reusedExecution, false);
  assert.equal(second.verdict, 'PLANNED');
  assert.equal(second.counts.reportedRows, 0);
});

test('candidate historical evidence cannot match source stage', async () => {
  const first = await runAgent(opts({ dryRun: true, evidenceStage: 'candidate' }), makeDeps());
  const second = await runAgent(opts({ dryRun: true, evidenceStage: 'source', compareEvidence: first.evidence.json }), makeDeps());
  assert.equal(second.history.state, 'CONDITIONS_DIFFER');
});

test('legacy evidence with no conditions is incomplete', async () => {
  const ledger = tempLedger();
  const legacy = path.join(ledger, 'legacy.json');
  fs.writeFileSync(legacy, JSON.stringify({ verdict: 'PASS' }));
  const r = await runAgent(opts({ dryRun: true, evidenceStage: 'candidate', compareEvidence: legacy }), makeDeps());
  assert.equal(r.history.state, 'REFERENCE_INCOMPLETE');
});

test('a missing historical screenshot invalidates its artifact reference', async () => {
  const first = await runAgent(opts({ only: 'fault', evidenceStage: 'candidate' }), makeDeps());
  assert.equal(first.verdict, 'PASS');
  fs.unlinkSync(first.suites[0].cells[0].screenshot); // Explicit missing historical artifact.
  const second = await runAgent(opts({ only: 'fault', evidenceStage: 'candidate', compareEvidence: first.evidence.json }), makeDeps());
  assert.equal(second.history.state, 'REFERENCE_ARTIFACT_INVALID');
  assert.equal(second.history.reusedExecution, false);
});

test('child failure cannot be overridden by a successful JSON verdict', async () => {
  const deps = makeDeps();
  const spawn = deps.spawn;
  deps.spawn = (...args) => ({ ...spawn(...args), status: 1 });
  const r = await runAgent(opts({ only: 'smoke' }), deps);
  assert.equal(r.verdict, 'FAIL');
});

test('matrix JSON before its textual summary is still observed', async () => {
  const deps = makeDeps();
  const spawn = deps.spawn;
  deps.spawn = (...args) => {
    const out = spawn(...args);
    if (String(args[1][0]).endsWith('chat_auth_model_matrix_browser.js')) out.stdout += '\n[matrix] cells=6 pass=6';
    return out;
  };
  const r = await runAgent(opts({ only: 'gesture' }), deps);
  assert.equal(r.verdict, 'PASS');
});

for (const [url, method] of [['http://fixture.invalid/api/unexpected', 'POST'],
  ['https://external.invalid/api/chat/stream', 'POST'], ['http://fixture.invalid/api/chat/stream', 'GET']]) {
  test('offline unexpected requests are aborted ' + method + ' ' + url, async () => {
    const { routeOffline } = require('./codex_browser_agent');
    let handler, aborts = 0, continues = 0;
    const errors = [];
    const context = { route: async (_p, cb) => { handler = cb; }, routeWebSocket: async () => {} };
    await routeOffline(context, 'http://fixture.invalid', 'error-late', errors);
    await handler({ request: () => ({ url: () => url, method: () => method }),
      abort: async () => { aborts++; }, continue: async () => { continues++; },
      fulfill: async () => assert.fail('unexpected request cannot receive a success fixture') });
    assert.equal(aborts, 1);
    assert.equal(continues, 0);
    assert.equal(errors.length, 1);
  });
}

test('offline websocket is closed and recorded', async () => {
  const { routeOffline } = require('./codex_browser_agent');
  let handler, closed = 0;
  const errors = [];
  await routeOffline({ route: async () => {}, routeWebSocket: async (_p, cb) => { handler = cb; } },
    'http://fixture.invalid', 'error-late', errors);
  handler({ url: () => 'wss://external.invalid/socket', close: () => { closed++; } });
  assert.equal(closed, 1);
  assert.equal(errors.length, 1);
});

test('offline mode refuses an unavailable websocket interceptor', async () => {
  const { routeOffline } = require('./codex_browser_agent');
  await assert.rejects(routeOffline({ route: async () => {} }, 'http://fixture.invalid', 'error-late', []),
    /offline_websocket_interception_unavailable/);
});

test('input drift during a suite invalidates its PASS', async () => {
  const ledger = tempLedger();
  const tool = path.join(ledger, 'known-fixture.js');
  fs.writeFileSync(tool, '// before');
  const suites = path.join(ledger, 'suites.json');
  fs.writeFileSync(suites, JSON.stringify({ suites: [{ id: 'fault', tool, estGenerations: 0, purpose: 'none',
    scenarios: ['error-late', 'cancel-late'] }] }));
  const deps = makeDeps();
  const driver = deps.faultDriver;
  deps.faultDriver = async (...args) => { fs.writeFileSync(tool, '// after'); return driver(...args); };
  const r = await runAgent(opts({ only: 'fault', suites }), deps);
  assert.equal(r.suites[0].verdict, 'PASS');
  assert.equal(r.inputCurrentness, 'DRIFT');
  assert.equal(r.verdict, 'FAIL');
});

test('trace JSON PASS without acceptance observations is not a PASS', async () => {
  const r = await runAgent(opts({ only: 'trace' }), makeDeps({
    spawn: () => ({ status: 0, stdout: JSON.stringify({ verdict: 'PASS', evidenceVerdict: 'PASS' }) }) }));
  assert.notEqual(r.verdict, 'PASS');
});

test('offline ACK and cancel are limited to the exact synthetic run identity', async () => {
  const { routeOffline } = require('./codex_browser_agent');
  let handler, continued = 0, aborted = 0, fulfilled = [];
  const failures = [];
  const offline = await routeOffline({ route: async (_p, cb) => { handler = cb; }, routeWebSocket: async () => {} },
    'http://fixture.invalid', 'cancel-late', failures);
  const request = (endpoint, payload) => handler({ request: () => ({ method: () => 'POST',
    url: () => 'http://fixture.invalid' + endpoint, postDataJSON: () => payload }),
    continue: async () => { continued++; }, abort: async () => { aborted++; },
    fulfill: async value => { fulfilled.push(JSON.parse(value.body)); } });
  await request('/api/chat/ack', { sessionId: 424242, runToken: 'wrong-run', phase: 'ready' });
  assert.equal(aborted, 1);
  assert.equal(offline.state.acknowledged, false);
  await request('/api/chat/ack', { sessionId: 424242, runToken: 'synthetic-run', phase: 'ready' });
  assert.equal(fulfilled[0].acknowledged, true);
  await request('/api/chat/cancel', { sessionId: 424242, runToken: 'synthetic-run' });
  assert.equal(continued, 1);
  assert.equal(offline.state.cancelled, true);
});

test('offline session reads cannot broaden to a different conversation', async () => {
  const { routeOffline } = require('./codex_browser_agent');
  let handler, aborted = 0;
  await routeOffline({ route: async (_p, cb) => { handler = cb; }, routeWebSocket: async () => {} },
    'http://fixture.invalid', 'cancel-late', []);
  await handler({ request: () => ({ method: () => 'GET', url: () => 'http://fixture.invalid/api/chat/sessions/999?restoreProbe=true' }),
    abort: async () => { aborted++; }, fulfill: async () => assert.fail('different session must be rejected') });
  assert.equal(aborted, 1);
});

test('fault probe retains transient equal-length late assistant text', () => {
  const { installFaultDomObserver } = require('./codex_browser_agent');
  const initial = 'synthetic_before_cancel';
  const late = 'synthetic_cancel_late__';
  assert.equal(initial.length, late.length);
  let mutationCallback;
  const assistant = { closest: () => assistant };
  const text = { nodeType: 3, parentElement: assistant, textContent: initial };
  const clicks = {};
  const window = {};
  const document = { querySelector: () => null, querySelectorAll: () => [],
    addEventListener: (type, listener) => { clicks[type] = listener; },
    documentElement: {} };
  const MutationObserver = class {
    constructor(callback) { mutationCallback = callback; }
    observe() {}
  };
  vm.runInNewContext(`(${installFaultDomObserver})(${JSON.stringify({ initial, late: [late] })})`,
    { window, document, MutationObserver, performance: { now: () => 10, timeOrigin: 100 } });
  clicks.click({ target: { closest: selector => selector === '#sendBtn' } });
  mutationCallback([{ type: 'characterData', target: text, oldValue: late }]);
  assert.deepEqual(Array.from(window.__awxFaultObservation.lateMarkers), [late]);
  assert.equal(text.textContent, initial);
  window.__awxFaultObservation.lateMarkers.length = 0;
  text.parentElement = null;
  mutationCallback([{ type: 'characterData', target: text, oldValue: late },
    { type: 'childList', target: assistant, removedNodes: [text] }]);
  assert.deepEqual(Array.from(window.__awxFaultObservation.lateMarkers), [late]);
});

test('fault cancellation requires a positive response before stopped is rendered', () => {
  const { faultLifecycleReasons } = require('./codex_browser_agent');
  const dom = { submittedAt: 1, firstVisibleAt: 2, stopEnabledAt: 2, stopClickedAt: 4,
    stoppedAt: 7, composerRestoredAt: 8, initialStillVisible: true, lateMarkers: [] };
  const cancel = { requestedAt: 5, status: 200, completedAt: 6, confirmed: true };
  const transport = { streams: [{status: 200, sse: true, completedAt: 9}],
    readyAcks: [{status: 200, completedAt: 3}], cancels: [cancel] };
  const fixture = { cancels: [{}], streams: [{ status: 200, closedAt: 9,
    frames: [{type:'session'}, {type:'token'}], late: { disposition: 'closed-before-late' } }] };
  const reasons = () => faultLifecycleReasons('cancel-late', dom, transport, fixture);
  assert.deepEqual(reasons(), []);
  cancel.confirmed = false;
  assert.ok(reasons().includes('fixture_cancel_not_observed'));
  cancel.confirmed = true;
  cancel.completedAt = 9;
  assert.ok(reasons().includes('cancel_ui_lifecycle_incomplete'));
});

test('fault fixture records late frames written to an open SSE connection', async () => {
  const { createFaultFixture, FAULT_MARKERS } = require('./chat_ui_browser_fault_fixture');
  const fixture = createFaultFixture({ targetPort: null });
  await new Promise(resolve => fixture.listen(0, '127.0.0.1', resolve));
  try {
    const response = await fetch(`http://127.0.0.1:${fixture.address().port}/api/chat/stream`, { method: 'POST' });
    assert.equal(response.status, 200);
    assert.match(await response.text(), new RegExp(FAULT_MARKERS.errorLateFinal));
    await fixture.waitForObservation();
    const [stream] = fixture.observation.streams;
    assert.equal(stream.termination, 'server-ended');
    assert.equal(stream.late.disposition, 'written-to-stream');
    assert.deepEqual(stream.frames.map(frame => frame.type), ['error', 'token', 'final']);
  } finally {
    fixture.closeAllConnections();
    await new Promise(resolve => fixture.close(resolve));
  }
});

test('fault runner reports a missing suite configuration explicitly', async () => {
  const suites = path.join(tempLedger(), 'missing-suites.json');
  await assert.rejects(runAgent(opts({ offlineSynthetic: true, only: 'fault', suites }), makeDeps()),
    /SUITE_CONFIG_MISSING/);
});

test('offline fixture serves only template-declared local diagram assets', async t => {
  const { routeOffline } = require('./codex_browser_agent');
  const origin = 'http://fixture.invalid';
  const diagram = '/assets/chat/rag-orchestration.svg';
  const stylesheet = '/css/chat-style.css';
  const template = path.resolve(__dirname, '../main/resources/templates/chat-ui.html');
  const diagramPath = path.resolve(__dirname, '../main/resources/static' + diagram);
  const read = fs.readFileSync;

  async function installRoute() {
    let handler;
    await routeOffline({ route: async (_pattern, callback) => { handler = callback; },
      routeWebSocket: async () => {} }, origin, 'cancel-late', []);
    return url => handler({ request: () => ({ method: () => 'GET', url: () => url }),
      abort: async reason => reason, fulfill: async response => response });
  }

  const realTemplateGet = await installRoute();
  assert.equal((await realTemplateGet(origin + stylesheet)).contentType, 'text/css');
  assert.equal(await realTemplateGet(origin + diagram), 'blockedbyclient');

  const templateRead = t.mock.method(fs, 'readFileSync', (file, options) =>
    file === template && options === 'utf8' ? `<img src="${diagram}?fixture=1">` : read(file, options));
  const syntheticTemplateGet = await installRoute();
  templateRead.mock.restore();

  const served = await syntheticTemplateGet(origin + diagram + '?fixture=1');
  assert.equal(served.status, 200);
  assert.equal(served.contentType, 'image/svg+xml');
  assert.deepEqual(served.body, read(diagramPath));
  assert.equal(await syntheticTemplateGet(origin + stylesheet), 'blockedbyclient');
  assert.equal(await syntheticTemplateGet(origin + '/assets/chat/unlisted.svg'), 'blockedbyclient');
  assert.equal(await syntheticTemplateGet('https://foreign.invalid' + diagram), 'blockedbyclient');
});

test('zero-generation offline mode reports a zero generation limit', async () => {
  const r = await runAgent(opts({ offlineSynthetic: true, only: 'fault' }), makeDeps());
  assert.equal(r.generations.limit, 0);
  assert.equal(r.counts.observedFaultCells, 2);
});

test('fault rows without observed=true cannot be a PASS', async () => {
  const deps = makeDeps();
  const driver = deps.faultDriver;
  deps.faultDriver = async (...args) => {
    const out = await driver(...args);
    out.cells.forEach(c => { delete c.observed; });
    return out;
  };
  const r = await runAgent(opts({ only: 'fault' }), deps);
  assert.notEqual(r.verdict, 'PASS');
  assert.equal(r.counts.observedFaultCells, 0);
});

test('negative fixture counts cannot create a matrix PASS', async () => {
  const deps = makeDeps({ spawn: (_f, args) => String(args[0]).includes('_tests')
    ? { status: 0, stdout: 'ok' } : { status: 0, stdout: JSON.stringify({ verdict: 'DONE',
      summary: { cells: 1, fixtureCells: -1, pass: 0, fail: 0, blocked: 0, not_observed: 0 } }) } });
  const r = await runAgent(opts({ only: 'gesture' }), deps);
  assert.notEqual(r.verdict, 'PASS');
});

test('an API block does not hide an independently observed fault failure', async () => {
  const r = await runAgent(opts({ only: 'fault,smoke' }), makeDeps({ getCatalog: async () => [],
    faultDriver: async () => ({ verdict: 'FAIL', cells: [], reasons: ['fixture_failed'] }) }));
  assert.equal(r.verdict, 'FAIL');
  assert.equal(r.suites.find(s => s.id === 'smoke').verdict, 'NOT_RUN');
});
