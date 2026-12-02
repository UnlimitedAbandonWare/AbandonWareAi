'use strict';
// Execute the real existing E2E entry points; replace only browser/network and private-profile I/O.
// Regressions caught: POST before durable baseline, full-profile rollback, auth retry, and lost conflict.
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm'), assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const crypto = require('node:crypto');
const ROOT = path.resolve(__dirname, '../../..'), tag = process.argv[2] || String(Date.now());
const OUT = path.join(ROOT, 'output/playwright/settings-guard-fixture-' + tag);
if (fs.existsSync(OUT)) throw Error('fresh_fixture_output_required');
fs.mkdirSync(OUT, { recursive: true });
const canonical = path.join(__dirname, 'camera-sequential-turn-browser.cjs');
const observer = path.join(ROOT, 'data/agent-handoff/codex-autonomy/photo-retry-browser-e2e-s4-20261023-r5/observe-original.cjs');
const frozen = path.join(ROOT, 'data/agent-handoff/codex-autonomy/camera-empty-body-retest-s4-20261022-cb28fbaa/frozen-exact-full.cjs');
const preimage = process.argv.includes('--preimage'), checkpoint = path.join(ROOT, 'data/agent-handoff/codex-autonomy/camera-settings-baseline-guard-s4-20261023-r7/checkpoint-01/before');
const sourceBytes = file => fs.readFileSync(preimage && file === canonical ? path.join(checkpoint, '0.bin') : preimage && file === observer ? path.join(checkpoint, '2.bin') : file);
const profile = 'C:/Users/nninn/AppData/Local/Temp/demo1-sequential-oracle-s4-c64f68ea';
const channel = 'test-c64f68eac64f68ea', clone = x => JSON.parse(JSON.stringify(x));
const base = { enabled: false, utteranceQuietMs: 3000, followupIdleMs: 60000, wakeListenTimeoutMs: 8000,
  recallEnabled: true, rememberFactsEnabled: true, webSearchEnabled: true,
  snapshot: { enabled: true, cameraAllowed: false, source: 'FOLD_REAR', lensMode: 'AUTO' },
  presentation: { sequentialTextEnabled: true, charIntervalMs: 50, maxVisibleLines: 8, autoFadeEnabled: false, tailHoldMs: 2000, fadeMs: 200 },
  unplannedPrivateCanary: 'FIXTURE_PRIVATE_CANARY_MUST_NOT_BE_STORED' };
const configured = { enabled: true, utteranceQuietMs: 4000, followupIdleMs: 120000, wakeListenTimeoutMs: 30000,
  recallEnabled: false, rememberFactsEnabled: false, webSearchEnabled: false,
  snapshot: { enabled: false, cameraAllowed: true, source: 'FOLD_REAR', lensMode: 'AUTO' } };
const merge = (a, b) => { for (const [key, value] of Object.entries(b)) { if (value && typeof value === 'object' && !Array.isArray(value)) merge(a[key] ||= {}, value); else a[key] = value; } return a; };
async function exercise(entry, name, cfg = {}) {
  const dir = path.join(OUT, entry + '-' + name); fs.mkdirSync(dir);
  const journalFile = path.join(dir, 'SETTINGS-JOURNAL.json');
  if (cfg.existing) fs.writeFileSync(journalFile, '{"foreign":true}');
  const state = { settings: cfg.noChange ? merge(clone(base), configured) : clone(base), version: 7, launchCalls: 0, reads: 0, writes: [], aborts: 0, events: [], durableBeforePOST: false, cacheScope: 'c'.repeat(64) };
  const initial = clone(state.settings), fds = new Map(), hidden = new Map(); let done;
  const completed = new Promise(resolve => { done = resolve; });
  const logs = [], proc = new EventEmitter(); proc.argv = ['node', entry === 'canonical' ? canonical : observer, '--mode', 'live', '--scenario', cfg.cleanCore ? 'failure-close' : 'output-queue', '--quiet-ms', '4000', '--out', dir]; proc.exitCode = 0;
  const io = new Proxy(fs, { get(target, key) {
    if (key === 'existsSync') return file => String(file).replace(/\\/g, '/').startsWith(profile) ? true : fs.existsSync(file);
    if (key === 'readdirSync') return file => String(file).replace(/\\/g, '/').startsWith(profile) ? [] : fs.readdirSync(file);
    if (key === 'mkdirSync') return (file, options) => String(file).replace(/\\/g, '/').startsWith(profile) ? undefined : fs.mkdirSync(file, options);
    if (key === 'openSync') return (file, ...args) => { const fd = fs.openSync(file, ...args); fds.set(fd, String(file)); return fd; };
    if (key === 'fsyncSync') return fd => { if (String(fds.get(fd)).includes('BROWSER-LAUNCH') && cfg.browserEvidenceFsyncFail) throw Object.assign(Error('fixture_launch_receipt_fsync_failed'), { code: 'EIO' }); if (String(fds.get(fd)).includes('SETTINGS-JOURNAL')) { state.events.push('journal_fsync'); if (cfg.fsyncFail) throw Object.assign(Error('fixture_fsync_failed'), { code: 'EIO' }); } return fs.fsyncSync(fd); };
    if (key === 'readFileSync') return (file, ...args) => {
      const fileName = String(file).replace(/\\/g, '/');
      if (file === canonical || file === observer) return args.length ? sourceBytes(file).toString('utf8') : sourceBytes(file);
      if (fileName === profile + '/owner.json') return JSON.stringify({ owner: 'camera-sequential-s4-c64f68ea', channel });
      if (fileName.startsWith(profile)) return hidden.get(fileName) || '{}';
      if (fileName.endsWith('/var/rag-launcher/LATEST.json')) return JSON.stringify({ springPid: 424242, runId: 'fixture-no-server' });
      if (fileName.endsWith('/photo-retry-browser-e2e-s4-20261023-r5/GATE.json')) return JSON.stringify({ runtime: { springPid: 424242, runId: 'fixture-no-server' } });
      const value = fs.readFileSync(file, ...args);
      if (String(file) === journalFile) { state.events.push('journal_readback'); if (cfg.corruptReadback) return args.length ? '{}' : Buffer.from('{}'); }
      return value;
    };
    if (key === 'writeFileSync') return (file, value, ...args) => {
      const fileName = String(file).replace(/\\/g, '/'); if (fileName.startsWith(profile)) { hidden.set(fileName, value); return; }
      fs.writeFileSync(file, value, ...args); if (String(file) === path.join(dir, 'RESULTS.json')) queueMicrotask(() => done(JSON.parse(value)));
    };
    return target[key];
  } });
  const context = new EventEmitter(); context.routes = []; context.pageList = []; let disposed = false;
  const response = (request, status, body) => ({ request: () => request, url: () => request.url(), status: () => status, json: async () => clone(body), body: async () => Buffer.from(JSON.stringify(body)), headers: () => ({}) });
  async function backend(request) {
    const route = new URL(request.url()).pathname.split('/focus/')[1], body = request.postDataJSON();
    if (route === 'settings/read') {
      state.reads++;
      if (cfg.readNetworkFailure && state.reads === 1) throw Object.assign(Error('fixture_read_timeout'), { code: 'ETIMEDOUT' });
      if (cfg.read403 && state.reads === 1) return response(request, 403, { reason: 'event_owner_required' });
      if (cfg.concurrentRestore && state.reads === 2) {
        try { await context.dispatch('settings', { settingsVersion: state.version, settings: { utteranceQuietMs: 5000 } }); state.concurrentBlocked = false; }
        catch { state.concurrentBlocked = true; }
      }
      if (cfg.scopeConflict && state.reads === 2) return response(request, 200, { settingsVersion: state.version, settings: state.settings, cacheScope: 'd'.repeat(64) });
      if (cfg.verifyMismatch && state.reads === 3) state.settings.utteranceQuietMs = 5000;
      return response(request, 200, { settingsVersion: state.version, settings: state.settings, cacheScope: state.cacheScope });
    }
    if (route === 'settings') {
      state.writes.push(clone(body)); state.events.push('api_settings_POST');
      if (state.writes.length === 1 && fs.existsSync(journalFile)) {
        const j = JSON.parse(fs.readFileSync(journalFile, 'utf8'));
        state.durableBeforePOST = j.settingsVersion === 7 && j.channel === channel && j.baseline?.utteranceQuietMs === 3000 && state.events.indexOf('journal_fsync') < state.events.indexOf('api_settings_POST') && state.events.indexOf('journal_readback') < state.events.indexOf('api_settings_POST');
      }
      if (cfg.write403 && state.writes.length === 1 || cfg.restore403 && state.writes.length === 2) return response(request, 403, { reason: 'event_owner_required' });
      if (cfg.restore409 && state.writes.length === 2) { state.settings.utteranceQuietMs = 5000; state.version++; return response(request, 409, { reason: 'focus_settings_conflict' }); }
      if (body.settingsVersion !== state.version) return response(request, 409, { reason: 'focus_settings_conflict' });
      merge(state.settings, body.settings); state.version++;
      return response(request, 200, { settingsVersion: state.version, settings: state.settings });
    }
    if (route === 'open') { client.state.focus = { active: true, cameraMode: true, phase: 'LISTENING', answerVersion: 0 }; return response(request, 200, client.state.focus); }
    if (route === 'input') { client.state.focusControl = { kind: 'snapshot', trigger: 'camera_wake', requestId: 'fixture-capture-request', captureId: 'fixture-photo' }; return response(request, 200, client.state.focus); }
    if (route === 'snapshot/claim') return response(request, 200, { granted: true });
    if (route === 'snapshot/result' && body.error) { client.state.focusControl = null; return response(request, 200, { accepted: true }); }
    if (route === 'close') { state.events.push('own_focus_close'); client.state.focus = { active: false, cameraMode: false, answerVersion: 0 }; return response(request, 200, client.state.focus); }
    throw Error('unexpected_fake_route_' + route);
  }
  context.route = async (pattern, handler) => { context.routes.push(handler); };
  context.dispatch = async (route, body) => {
    if (cfg.secretPatch && route === 'settings' && state.writes.length === 0) body = { ...body, settings: { ...body.settings, unsupportedSetting: null } };
    const request = { url: () => (cfg.foreignOrigin ? 'http://fixture.invalid' : 'http://127.0.0.1:18180') + '/api/assist/display/focus/' + route, method: () => 'POST', headers: () => ({ 'x-display-test-channel': cfg.wrongHeader ? 'live' : channel }), postDataJSON: () => ({ assistId: 'fixture-assist', epoch: 1, clientId: cfg.identityMismatch && route === 'settings' && state.writes.length === 0 ? 'b'.repeat(32) : 'a'.repeat(32), ...body }) };
    let result; const routed = { request: () => request, continue: async () => { result = await backend(request); }, fetch: async () => backend(request), fulfill: async value => { result = value.response || response(request, value.status || 200, value.json || JSON.parse(value.body)); }, abort: async () => { state.aborts++; throw Error('fixture_request_aborted'); } };
    if (context.routes.length) await context.routes.at(-1)(routed, request); else result = await backend(request);
    context.emit('response', result); const payload = await result.json();
    if (result.status() >= 400) throw Object.assign(Error(payload.reason), { status: result.status(), code: payload.reason });
    return payload;
  };
  const client = { state: { ready: true, focusProducer: true, focus: { active: false, answerVersion: 0 } }, reconnect: async () => {}, pause: () => {}, dispose: () => { disposed = true; }, focusRequest: (route, body = {}) => context.dispatch(route, body), lensLink: async () => {
    if (cfg.cleanCore) return {}; // Lens authorization is outside this settings-only fake browser fixture.
    if (cfg.foreignVersion) { state.version++; state.settings.utteranceQuietMs = 5000; }
    if (cfg.unrelated) state.settings.presentation.charIntervalMs = 90;
    if (cfg.alreadyRestored) { state.settings = clone(initial); state.settings.presentation.charIntervalMs = 90; state.version += 2; }
    throw Error('synthetic_end_after_settings');
  } };
  context.addInitScript = async () => {}; context.browser = () => ({ isConnected: () => !context.closed, close: async () => { context.closed = true; } }); context.pages = () => context.pageList;
  context.close = async () => { context.closed = true; };
  context.newPage = async () => {
    const page = new EventEmitter(), sandbox = { window: null, DisplayConversate: { createClient: () => client }, crypto: require('node:crypto'), console }; sandbox.window = sandbox;
    vm.createContext(sandbox); page.url = () => page.currentURL || 'about:blank'; page.goto = async url => { page.currentURL = url; }; page.evaluate = async (fn, arg) => { sandbox.__arg = arg; sandbox.__seqLastWire = clone(client.state.focus); return vm.runInContext('(' + fn.toString() + ')(__arg)', sandbox); }; page.addInitScript = async () => {}; page.setViewportSize = async () => {}; page.locator = () => ({ innerText: async () => '' }); page.screenshot = async () => {}; context.pageList.push(page); context.emit('page', page); return page;
  };
  const playwright = { chromium: { launchPersistentContext: async (userDataDir) => { state.launchCalls++; if (cfg.launchEvidenceTimeout) throw Error('browserType.launchPersistentContext: Timeout 20000ms exceeded.\n' + 'x'.repeat(900) + '\n<launching> chrome.exe --user-data-dir=' + userDataDir + '\n<launched> pid=424242\nFIXTURE_PRIVATE_TEXT_NOT_FOR_RECEIPT\n[pid=424242] <gracefully close start>'); if (cfg.launchTimeout) throw Error('fixture_browser_launch_timeout'); return context; } } }, cache = new Map();
  function load(file, main) {
    if (cache.has(file)) return cache.get(file).exports;
    const module = { exports: {} }; cache.set(file, module);
    const customRequire = name => name === 'node:fs' ? io : name.includes('/node_modules/playwright') ? playwright : name === canonical || name === frozen ? load(name, false) : require(name);
    customRequire.main = main ? module : null;
    const fixtureTimeout = cfg.cleanCore ? (fn, ms, ...args) => setTimeout(fn, 0, ...args) : setTimeout;
    const sandbox = { require: customRequire, module, exports: module.exports, __filename: file, __dirname: path.dirname(file), process: proc, console: { log: value => { try { logs.push(JSON.parse(value)); } catch {} }, error: () => {} }, Buffer, setTimeout: fixtureTimeout, clearTimeout, setInterval, clearInterval, URL, structuredClone, queueMicrotask };
    vm.runInNewContext(sourceBytes(file).toString('utf8'), sandbox, { filename: file }); return module.exports;
  }
  load(entry === 'canonical' ? canonical : observer, true);
  let timeout; const result = await Promise.race([completed, new Promise((_, reject) => { timeout = setTimeout(() => reject(Error('fixture_did_not_finish')), 4000); })]); clearTimeout(timeout);
  await new Promise(resolve => setImmediate(resolve)); proc.emit('beforeExit');
  const journal = fs.existsSync(journalFile) ? JSON.parse(fs.readFileSync(journalFile, 'utf8')) : null;
  fs.writeFileSync(path.join(dir, 'FLOW.json'), JSON.stringify({ reads: state.reads, settingVersions: state.writes.map(row => row.settingsVersion), finalQuietMs: state.settings.utteranceQuietMs, concurrentBlocked: state.concurrentBlocked, events: state.events, cleanup: journal?.restore }, null, 2));
  const observationFile = path.join(dir, 'OBSERVATION.json');
  const observation = fs.existsSync(observationFile) ? JSON.parse(fs.readFileSync(observationFile, 'utf8')) : null;
  const launchFile = path.join(dir, 'BROWSER-LAUNCH.json'); const launchRecord = fs.existsSync(launchFile) ? JSON.parse(fs.readFileSync(launchFile, 'utf8')) : null;
  return { state, result, journal, initial, journalFile, context, disposed, exitCode: proc.exitCode, logs, entry, observation, launchRecord };
}
const cases = [
  ['fsync failure blocks POST', { fsyncFail: true }, x => assert.equal(x.state.writes.length, 0)],
  ['corrupted readback blocks POST', { corruptReadback: true }, x => assert.equal(x.state.writes.length, 0)],
  ['durable allowlisted baseline before POST', {}, x => { assert.equal(x.state.durableBeforePOST, true); assert(!fs.readFileSync(x.journalFile, 'utf8').includes('FIXTURE_PRIVATE_CANARY')); }],
  ['baseline403 stops without writes or retry', { read403: true }, x => { assert.equal(x.state.reads, 1); assert.equal(x.state.writes.length, 0); }],
  ['apply403 stops without recovery retry', { write403: true }, x => { assert.equal(x.state.reads, 1); assert.equal(x.state.writes.length, 1); assert.equal(x.journal?.phase, 'AUTH_DENIED'); }],
  ['foreign version preserved and conflict recorded', { foreignVersion: true }, x => { assert.equal(x.state.settings.utteranceQuietMs, 5000); assert.equal(x.state.writes.length, 1); assert.equal(x.journal?.restore?.status, 'CONFLICT_VERSION'); }],
  ['only changed keys restored preserving unplanned data', { unrelated: true }, x => { assert.equal(x.state.settings.utteranceQuietMs, 3000); assert.equal(x.state.settings.presentation.charIntervalMs, 90); assert.equal(x.state.writes.length, 2); assert.equal(x.state.writes[1].settings.presentation, undefined); assert.equal(x.state.writes[1].settings.snapshot?.lensMode, undefined); assert.equal(x.journal?.restore?.ok, true); }],
  ['already restored needs no overwrite', { alreadyRestored: true }, x => { assert.equal(x.state.writes.length, 1); assert.equal(x.state.settings.presentation.charIntervalMs, 90); assert.equal(x.journal?.restore?.status, 'VERIFIED_ALREADY_RESTORED'); }],
  ['restore409 is conflict without retry', { restore409: true }, x => { assert.equal(x.state.writes.length, 2); assert.equal(x.state.settings.utteranceQuietMs, 5000); assert.equal(x.journal?.restore?.ok, false); assert.equal(x.journal?.restore?.status, 'CONFLICT_409'); }],
  ['restore403 is failure without retry', { restore403: true }, x => { assert.equal(x.state.writes.length, 2); assert.equal(x.state.reads, 2); assert.equal(x.journal?.restore?.ok, false); assert.equal(x.journal?.restore?.status, 'AUTH_DENIED'); }],
  ['restore readback mismatch cannot report success', { verifyMismatch: true }, x => { assert.equal(x.journal?.restore?.ok, false); assert.equal(x.journal?.restore?.status, 'VERIFY_FAILED'); }],
  ['unchanged settings cause no POST', { noChange: true }, x => { assert.equal(x.state.writes.length, 0); assert.equal(x.journal?.restore?.ok, true); }],
  ['unplanned field rejected before persistence or POST', { secretPatch: true }, x => { assert.equal(x.state.writes.length, 0); assert(!fs.existsSync(x.journalFile) || !fs.readFileSync(x.journalFile, 'utf8').includes('"unsupportedSetting"')); }],
  ['existing journal is not overwritten or applied', { existing: true }, x => { assert.equal(x.state.writes.length, 0); assert.equal(fs.readFileSync(x.journalFile, 'utf8'), '{"foreign":true}'); }],
  ['restore scope mismatch cannot write another profile', { scopeConflict: true }, x => { assert.equal(x.state.writes.length, 1); assert.equal(x.journal?.restore?.status, 'CONFLICT_SCOPE'); assert.equal(x.journal?.restore?.ok, false); }],
  ['live header cannot read or mutate settings', { wrongHeader: true }, x => { assert.equal(x.state.reads, 0); assert.equal(x.state.writes.length, 0); }],
  ['different client cannot reuse another baseline', { identityMismatch: true }, x => { assert.equal(x.state.writes.length, 0); }],
  ['foreign origin cannot bypass original route policy', { foreignOrigin: true }, x => { assert.equal(x.state.reads, 0); assert.equal(x.state.writes.length, 0); }],
  ['passing core cannot hide restore conflict', { cleanCore: true, restore409: true }, x => { assert.equal(x.result.failed, 0); assert.equal(x.result.error, undefined); assert.notEqual(x.exitCode, 0); assert.equal(x.journal?.restore?.ok, false); if (x.entry === 'canonical') assert.equal(x.result.pass, false); else { assert.equal(x.result.pass, true); assert.equal(x.logs.find(row => row.scope === 'ORIGINAL_CORE_AND_SETTINGS_TRANSACTION')?.pass, false); } }],
  ['passing core cannot hide failed readback', { cleanCore: true, verifyMismatch: true }, x => { assert.equal(x.result.failed, 0); assert.equal(x.result.error, undefined); assert.notEqual(x.exitCode, 0); assert.equal(x.journal?.restore?.ok, false); if (x.entry === 'canonical') assert.equal(x.result.pass, false); else { assert.equal(x.result.pass, true); assert.equal(x.logs.find(row => row.scope === 'ORIGINAL_CORE_AND_SETTINGS_TRANSACTION')?.pass, false); } }],
  ['read network failure aborts pending original request', { readNetworkFailure: true }, x => { assert.equal(x.state.reads, 1); assert.equal(x.state.writes.length, 0); assert.equal(x.state.aborts, 1); }],
  ['concurrent settings cannot bypass journaling during restore', { concurrentRestore: true }, x => { assert.equal(x.state.concurrentBlocked, true); assert.equal(x.state.settings.utteranceQuietMs, 3000); assert.equal(x.state.writes.length, 2); assert.equal(x.journal?.restore?.ok, true); }]
];
(async () => {
  const rows = [];
  for (const entry of ['canonical', 'observer']) for (let i = 0; i < cases.length; i++) {
    const [name, cfg, verify] = cases[i];
    try { const x = await exercise(entry, String(i + 1), cfg); verify(x); assert.equal(x.context.closed, true); rows.push({ entry, name, pass: true }); }
    catch (error) { rows.push({ entry, name, pass: false, error: error.message }); }
  }
  for (const entry of ['canonical', 'observer']) {
    const name = 'launch failure cannot claim confirmed browser cleanup';
    try {
      const x = await exercise(entry, 'launch-timeout', { launchTimeout: true });
      const cleanup = entry === 'canonical' ? x.result : x.observation;
      assert.equal(cleanup?.browserClosed, null); assert.equal(cleanup.browserCleanupStatus, 'NO_CONTEXT_HANDLE');
      assert.equal(x.context.closed, undefined); assert.equal(x.state.reads, 0); assert.equal(x.state.writes.length, 0);
      assert.equal(x.journal, null); assert.notEqual(x.exitCode, 0); rows.push({ entry, name, pass: true });
    } catch (error) { rows.push({ entry, name, pass: false, error: error.message }); }
  }
  for (const entry of ['canonical', 'observer']) {
    for (const [suffix, cfg, verify] of [
      ['timeout-evidence', { launchEvidenceTimeout: true }, x => {
        assert.equal(x.launchRecord?.phase, 'LAUNCH_FAILED'); assert.equal(x.launchRecord.processLog.launchedPid, 424242);
        assert.equal(x.launchRecord.processLog.expectedDirMatched, true); assert.equal(x.launchRecord.osCreationTime, null);
        assert.equal(x.launchRecord.processOwnership, 'UNVERIFIED'); assert.equal(x.launchRecord.terminateAllowed, false);
        assert.equal(x.launchRecord.request.expectedUserDataDir, path.join(profile, 'chrome-profile'));
        const linked = entry === 'canonical' ? x.result : x.observation; assert.equal(x.launchRecord.requestId, linked.browserLaunch.requestId);
        assert(!JSON.stringify(x.launchRecord).includes('FIXTURE_PRIVATE_TEXT_NOT_FOR_RECEIPT')); assert.equal(x.state.writes.length, 0);
      }],
      ['receipt-write-failure', { browserEvidenceFsyncFail: true }, x => {
        assert.equal(x.state.launchCalls, 0); assert.equal(x.state.reads, 0); assert.equal(x.state.writes.length, 0); assert.notEqual(x.exitCode, 0);
      }]
    ]) {
      try { const x = await exercise(entry, suffix, cfg); verify(x); rows.push({ entry, name: suffix, pass: true }); }
      catch (error) { rows.push({ entry, name: suffix, pass: false, error: error.message }); }
    }
  }
  const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
  const result = { scope: 'REAL_EXISTING_TEST_ENTRY_POINTS_FAKE_BROWSER_BACKEND_NO_SERVER_OR_MODEL', preimage, testOracleSha256: hash(fs.readFileSync(__filename)), inputs: [canonical, observer].map(file => ({ path: path.relative(ROOT, file), sha256: hash(sourceBytes(file)) })), passed: rows.filter(x => x.pass).length, failed: rows.filter(x => !x.pass).length, checks: rows };
  fs.writeFileSync(path.join(OUT, 'RESULTS.json'), JSON.stringify(result, null, 2)); console.log(JSON.stringify(result)); process.exitCode = result.failed ? 1 : 0;
})();
