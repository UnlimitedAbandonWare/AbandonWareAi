'use strict';
// codex_browser_agent -- bounded /chat browser-test orchestrator for Codex.
// Runs the suites in configs/codex-browser-agent-suites.json in order:
//   smoke -> golden -> fault -> fullapp -> gesture -> trace.
// Every generation-bearing suite resolves its model through
// scripts/test_model_policy.py (api-first until the 2026-12-30 cutoff) and the
// child tools record each send to usage.jsonl under --run <this run id>.
// Standard suites are loopback only. A suite that needs more
// generations than the remaining policy budget is NOT_RUN; if every API
// candidate proves dead the run goes BLOCKED_API and later generation suites
// are NOT_RUN (never a quiet local substitute). Evidence:
//   <ledger>/evidence/browser-agent-<ts>.{json,md} (no answer text).
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawnSync } = require('node:child_process');

const ROOT = path.resolve(__dirname, '..');
const POLICY_TOOL = path.join(ROOT, 'scripts', 'test_model_policy.py');
const USAGE_LOG = path.join(ROOT, 'data', 'agent-handoff', 'test-model-policy', 'usage.jsonl');
const DEFAULT_SUITES = path.join(ROOT, 'configs', 'codex-browser-agent-suites.json');
const DEFAULT_LEDGER = path.join(ROOT, 'data', 'agent-handoff', 'codex-browser-agent');
const API_ROUTE = /^(?:chatgpt-oauth:|llmrouter\.)/;
const API_DEAD_SIGNAL = /oauth|stream_required|timeout|blocked_api|local_before_cutoff|unobserved|backend|no_response|provider_not_configured|401|403|429|503/i;
// Explicitly pass the same producer plan that the aggregate will verify.
const GOLDEN_CASES = ['C1', 'C2', 'C5', 'C3', 'C4', 'C6', 'C7', 'C8'];

const ALLOWED_BROWSER_CHANNELS = new Set(['chrome', 'msedge']);
const LOOPBACK_EXPLICIT_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]']);
const LOGIN_PATH_RE = /^\/(?:login|signin|sign-in|auth\/login)(?:\/|$)/i;

function validateVarDescendant(raw, label, requireJson = false) {
  if (typeof raw !== 'string' || !raw.trim()) throw Error('invalid_' + label);
  const parts = raw.replace(/\\/g, '/').split('/');
  if (parts.includes('..')) throw Error('invalid_' + label);
  const varRoot = path.resolve(ROOT, 'var');
  const resolved = path.resolve(ROOT, raw);
  const rel = path.relative(varRoot, resolved);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) throw Error('invalid_' + label);
  if (requireJson && !resolved.toLowerCase().endsWith('.json')) throw Error('invalid_' + label);
  let cur = varRoot;
  for (const seg of rel.split(path.sep)) {
    cur = path.join(cur, seg);
    if (fs.existsSync(cur) && fs.lstatSync(cur).isSymbolicLink()) throw Error('invalid_' + label);
  }
  return resolved;
}

function validateUrlSmokeTarget(raw) {
  if (typeof raw !== 'string' || !raw.trim() || /[\s\\]/.test(raw)) throw Error('invalid_url_smoke');
  const m = raw.match(/^(http):\/\/(\[::1\]|127\.0\.0\.1|localhost):(\d{1,5})(\/[^#]*)?(?:#.*)?$/i);
  if (!m) throw Error('invalid_url_smoke');
  const port = Number(m[3]);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error('invalid_url_smoke');
  let u;
  try { u = new URL(raw); } catch { throw Error('invalid_url_smoke'); }
  if (u.protocol !== 'http:' || u.username || u.password || !LOOPBACK_EXPLICIT_HOSTS.has(u.hostname.toLowerCase())) {
    throw Error('invalid_url_smoke');
  }
  return raw;
}

const SURFACES_CONFIG = path.join(ROOT, 'configs', 'browser-developer-surfaces.json');

function validateCdpUrl(raw) {
  if (typeof raw !== 'string' || !raw.trim() || /[\s\\]/.test(raw)) throw Error('invalid_cdp_url');
  let u;
  try { u = new URL(raw); } catch { throw Error('invalid_cdp_url'); }
  if (u.protocol !== 'http:' || !LOOPBACK_EXPLICIT_HOSTS.has(u.hostname.toLowerCase()) || !u.port
      || u.username || u.password || u.pathname !== '/' || u.search || u.hash) throw Error('invalid_cdp_url');
  return u.origin;
}

function surfaceContracts() {
  const data = JSON.parse(fs.readFileSync(SURFACES_CONFIG, 'utf8'));
  if (data.schema !== 'awx.browser-developer-surfaces.v1' || !data.surfaces) throw Error('invalid_surface_contract');
  return data;
}

function resolveSurface(surfaceId, url) {
  if (surfaceId == null) return null;
  const data = surfaceContracts();
  const row = data.surfaces[surfaceId];
  if (!row) throw Error('unknown_surface');
  const finalPath = new URL(url).pathname;
  if (!Array.isArray(row.paths) || !row.paths.includes(finalPath)) throw Error('surface_url_mismatch');
  return { id: surfaceId, contractVersion: data.contractVersion || 1, ...row };
}

function parseArgs(argv) {
  const a = { base: 'http://127.0.0.1:18180', dryRun: false, only: null,
    maxCalls: null, ledger: DEFAULT_LEDGER, run: null, suites: DEFAULT_SUITES, headful: false,
    offlineSynthetic: false, compareEvidence: null, evidenceStage: 'UNSPECIFIED',
    urlSmoke: null, expectText: null, userDataDir: null, storageState: null, browserChannel: null,
    cdpUrl: null, surface: null, out: null, screenshot: null };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k === '--base') a.base = argv[++i];
    else if (k === '--dry-run') a.dryRun = true;
    else if (k === '--only') a.only = argv[++i];
    else if (k === '--max-calls') a.maxCalls = Number(argv[++i]);
    else if (k === '--ledger') a.ledger = path.resolve(ROOT, argv[++i]);
    else if (k === '--run') a.run = argv[++i];
    else if (k === '--suites') a.suites = path.resolve(ROOT, argv[++i]);
    else if (k === '--headful') a.headful = true;
    else if (k === '--offline-synthetic') a.offlineSynthetic = true;
    else if (k === '--compare-evidence') a.compareEvidence = path.resolve(ROOT, argv[++i]);
    else if (k === '--evidence-stage') a.evidenceStage = argv[++i];
    else if (k === '--url-smoke') a.urlSmoke = argv[++i];
    else if (k === '--expect-text') a.expectText = argv[++i];
    else if (k === '--user-data-dir') a.userDataDir = argv[++i];
    else if (k === '--storage-state') a.storageState = argv[++i];
    else if (k === '--browser-channel') a.browserChannel = argv[++i];
    else if (k === '--cdp-url') a.cdpUrl = argv[++i];
    else if (k === '--surface') a.surface = argv[++i];
    else if (k === '--out') a.out = argv[++i];
    else if (k === '--screenshot') a.screenshot = argv[++i];
    else throw Error('unknown_arg:' + k);
  }
  const url = new URL(a.base);
  if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
      || url.username || url.password || url.pathname !== '/' || url.search || url.hash)
    throw Error('loopback_required');
  a.base = url.origin;
  if (a.urlSmoke != null) a.urlSmoke = validateUrlSmokeTarget(a.urlSmoke);
  if (a.userDataDir != null) a.userDataDir = validateVarDescendant(a.userDataDir, 'user_data_dir');
  if (a.storageState != null) a.storageState = validateVarDescendant(a.storageState, 'storage_state', true);
  if (a.cdpUrl != null) a.cdpUrl = validateCdpUrl(a.cdpUrl);
  if (a.out != null) a.out = validateVarDescendant(a.out, 'out', true);
  if (a.screenshot != null) {
    a.screenshot = validateVarDescendant(a.screenshot, 'screenshot');
    if (!/\.(?:png|jpe?g|webp)$/i.test(a.screenshot)) throw Error('invalid_screenshot');
  }
  if ([a.userDataDir, a.storageState, a.cdpUrl].filter(Boolean).length > 1) throw Error('session_option_conflict');
  if (a.surface != null) {
    if (!/^[a-z0-9][a-z0-9._-]{0,48}$/.test(a.surface)) throw Error('invalid_surface');
    if (a.urlSmoke != null) a.surfaceContract = resolveSurface(a.surface, a.urlSmoke);
  }
  if (a.browserChannel != null && !ALLOWED_BROWSER_CHANNELS.has(a.browserChannel)) throw Error('invalid_browser_channel');
  if (a.maxCalls != null && (!Number.isInteger(a.maxCalls) || a.maxCalls < 0 || a.maxCalls > 25))
    throw Error('invalid_max_calls');
  if (a.run != null && !/^[A-Za-z0-9_.:-]{1,80}$/.test(a.run)) throw Error('invalid_run');
  if (a.offlineSynthetic && a.only && a.only !== 'fault') throw Error('offline_synthetic_requires_fault');
  if (!['candidate', 'source', 'UNSPECIFIED'].includes(a.evidenceStage)) throw Error('invalid_evidence_stage');
  return a;
}

function sha(value) { return crypto.createHash('sha256').update(value).digest('hex'); }
function fileIdentity(file, root = ROOT) {
  return { path: path.relative(root, file).replace(/\\/g, '/'),
    sha256: fs.existsSync(file) && fs.statSync(file).isFile() ? sha(fs.readFileSync(file)) : null };
}
function observations(rows, expected) {
  if (!Array.isArray(rows) || !rows.length) return 'NOT_RUN';
  if (rows.some(r => r.verdict === 'FAIL')) return 'FAIL';
  if (rows.some(r => /^BLOCKED/.test(r.verdict))) return 'BLOCKED';
  if (rows.length !== expected || rows.some(r => r.verdict !== 'PASS')) return 'PARTIAL';
  return 'PASS';
}
function aggregate(suites) {
  if (!suites.length) return 'NOT_RUN';
  if (suites.some(s => s.verdict === 'FAIL')) return 'FAIL';
  if (suites.some(s => /^BLOCKED/.test(s.verdict))) return 'BLOCKED';
  if (suites.every(s => s.verdict === 'PLANNED')) return 'PLANNED';
  return suites.every(s => s.verdict === 'PASS') ? 'PASS' : 'PARTIAL';
}

function exactObservations(rows, expected, identity) {
  const keys = rows.map(identity);
  return expected.length > 0 && keys.length === expected.length && new Set(keys).size === keys.length
    && keys.every(key => expected.includes(key));
}

// Read only regular PNGs belonging to this run's shot directory. Inspect path
// components before reading bytes so a reparse target is never used as evidence.
function verifyScreenshot(cell, shotDir) {
  if (!cell.screenshotCaptured) return { state: 'NOT_CAPTURED' };
  if (typeof cell.screenshot !== 'string' || !cell.screenshot) return { state: 'PATH_MISSING' };
  if (!/^[a-f0-9]{64}$/.test(cell.screenshotSha256 || '')) return { state: 'SHA_MISSING_OR_INVALID' };
  const root = path.resolve(shotDir), file = path.resolve(cell.screenshot);
  const relative = path.relative(root, file);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative) || !file.toLowerCase().endsWith('.png'))
    return { state: 'OUTSIDE_RUN_OR_NOT_PNG' };
  try {
    const parsed = path.parse(file);
    let current = parsed.root;
    for (const part of file.slice(parsed.root.length).split(path.sep)) {
      current = path.join(current, part);
      const stat = fs.lstatSync(current);
      if (stat.isSymbolicLink()) return { state: 'REPARSE_PATH' };
      if (current !== file && !stat.isDirectory()) return { state: 'NOT_REGULAR_PATH' };
    }
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || stat.size > 32 * 1024 * 1024) return { state: 'NOT_REGULAR_PNG' };
    const bytes = fs.readFileSync(file), digest = sha(bytes);
    if (digest !== cell.screenshotSha256) return { state: 'SHA_MISMATCH' };
    const signature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
    if (bytes.length < 45 || !bytes.subarray(0, 8).equals(signature)
        || bytes.readUInt32BE(8) !== 13 || bytes.toString('ascii', 12, 16) !== 'IHDR'
        || !bytes.readUInt32BE(16) || !bytes.readUInt32BE(20)
        || !bytes.subarray(-12).equals(Buffer.from([0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130])))
      return { state: 'INVALID_PNG' };
    return { state: 'VALID', sha256: digest, bytes: bytes.length,
      width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
  } catch (error) {
    return { state: error.code === 'ENOENT' ? 'FILE_MISSING' : 'FILE_UNREADABLE' };
  }
}

// Static assets are served only when declared by the template.
// No request is forwarded to a product service, model, audio or external host.
function offlineAssets() {
  const template = path.join(ROOT, 'main/resources/templates/chat-ui.html');
  const files = new Map([['/chat-ui', template]]);
  const html = fs.readFileSync(template, 'utf8');
  for (const match of html.matchAll(/(?:src|href)=["'](\/[^"']+\.(?:js|css|svg)(?:\?[^"']*)?)["']/g)) {
    const pathname = new URL(match[1], 'http://fixture.invalid').pathname;
    if (pathname.includes('..')) throw Error('invalid_fixture_asset');
    files.set(pathname, path.join(ROOT, 'main/resources/static', pathname));
  }
  return files;
}

async function routeOffline(ctx, origin, scenario, failures) {
  const files = offlineAssets();
  const seen = new Map();
  const state = { cancelled: false, acknowledged: false };
  if (typeof ctx.routeWebSocket !== 'function') throw Error('offline_websocket_interception_unavailable');
  await ctx.routeWebSocket('**/*', ws => {
    failures.push('unexpected_fixture_websocket:' + sha(ws.url()));
    ws.close();
  });
  await ctx.route('**/*', async route => {
    const req = route.request(), u = new URL(req.url()), method = req.method();
    const json = value => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(value) });
    if (u.origin === origin) {
      if (method === 'POST' && u.pathname === '/api/chat/stream') return route.continue();
      if (scenario === 'cancel-late' && method === 'POST'
          && ['/api/chat/ack', '/api/chat/cancel'].includes(u.pathname)) {
        let payload;
        try { payload = req.postDataJSON(); } catch { /* rejected below */ }
        if (payload && Number(payload.sessionId) === 424242 && payload.runToken === 'synthetic-run') {
          if (u.pathname === '/api/chat/ack' && ['ready', 'final', 'recovery'].includes(payload.phase)) {
            state.acknowledged = true; return json({ acknowledged: true, fixture: true });
          }
          if (u.pathname === '/api/chat/cancel') { state.cancelled = true; return route.continue(); }
        }
      }
      if (method === 'HEAD' && u.pathname === '/api/chat/ui-heartbeat')
        return route.fulfill({ status: 200, body: '' });
      if (method === 'GET') {
        if (scenario === 'cancel-late' && u.pathname === '/api/chat/sessions/424242'
            && u.searchParams.get('restoreProbe') === 'true')
          return json({ id: 424242, found: true, messages: [], turnTraces: [], fixture: true });
        if (scenario === 'cancel-late' && u.pathname === '/api/chat/state' && u.searchParams.get('sessionId') === '424242')
          return json({ sessionId: 424242, runToken: 'synthetic-run', terminal: state.cancelled,
            runStatus: state.cancelled ? 'cancelled' : 'running', persisted: false, attachable: false, fixture: true });
        if (u.pathname === '/api/chat/models') return json([{ id: 'chatgpt-oauth:fixture-only',
          modelId: 'chatgpt-oauth:fixture-only', provider: 'fixture', selectable: true, defaultChoice: true }]);
        if (u.pathname === '/api/chat/sessions') return json([]);
        if (u.pathname === '/api/settings/preferences') return json({ revision: 0, hash: null,
          defaultsVersion: 'offline-fixture-v1', overrides: {},
          effective: { model: 'chatgpt-oauth:fixture-only', modelSelectionMode: 'strict',
            executionMode: 'AUTO', searchMode: 'AUTO', useRag: false }, factoryDefaults: {}, sources: {} });
        if (u.pathname === '/api/chat/ui-heartbeat') return json({ status: 'fixture' });
        if (u.pathname === '/demo/nova/config') return json({ enabled: false });
        if (u.pathname === '/agent/db-context/pipeline-health') return json({ status: 'fixture' });
        if (u.pathname === '/favicon.ico') return route.fulfill({ status: 204, body: '' });
        const file = files.get(u.pathname);
        if (file && fs.existsSync(file) && fs.statSync(file).isFile()) {
          const body = fs.readFileSync(file);
          seen.set(u.pathname, { ...fileIdentity(file), responseSha256: sha(body), source: 'fixture-local-file' });
          return route.fulfill({ status: 200, contentType: u.pathname === '/chat-ui' ? 'text/html; charset=utf-8'
            : file.endsWith('.css') ? 'text/css'
            : file.endsWith('.svg') ? 'image/svg+xml' : 'text/javascript', body });
        }
      }
    }
    const knownPaths = { '/api/diagnostics/debug/events/page': 'trace-event-page',
      '/api/chat/sessions/424242': 'fixture-session-detail', '/api/assist/bootstrap': 'assist-bootstrap' };
    failures.push('unexpected_fixture_request:' + method + ':' + (knownPaths[u.pathname] || sha(u.origin + u.pathname)));
    return route.abort('blockedbyclient');
  });
  return { assets: seen, state };
}

function defaultDeps() {
  return {
    spawn: (file, args, extra) => spawnSync(file, args, Object.assign(
      { encoding: 'utf8', cwd: ROOT, timeout: 600000, windowsHide: true }, extra || {})),
    getCatalog: async base => {
      const resp = await fetch(base + '/api/chat/models', { signal: AbortSignal.timeout(10000) });
      if (!resp.ok) throw Error('MODEL_CATALOG_HTTP_' + resp.status);
      return resp.json();
    },
    policy: args => {
      const out = spawnSync('python', ['-B', POLICY_TOOL].concat(args),
        { encoding: 'utf8', cwd: ROOT, timeout: 20000 });
      const line = (out.stdout || '').trim().split('\n').filter(Boolean).pop();
      if (!line) return { verdict: 'POLICY_TOOL_EMPTY' };
      try { return JSON.parse(line); } catch { return { verdict: 'POLICY_TOOL_PARSE' }; }
    },
    usageRows: runId => {
      if (!fs.existsSync(USAGE_LOG)) return [];
      return fs.readFileSync(USAGE_LOG, 'utf8').split('\n').filter(Boolean)
        .map(l => { try { return JSON.parse(l); } catch { return null; } })
        .filter(r => r && r.run === runId && r.kind === 'generation');
    },
    exists: p => fs.existsSync(path.resolve(ROOT, p)),
    now: () => Date.now(),
    faultDriver: (suite, opts) => faultSuiteDriver(suite, opts),
    env: process.env,
  };
}

// ---------- fault suite (0 generations, synthetic stream fixture) ----------
function installFaultDomObserver(markers) {
  const selector = '[data-message-role="assistant"],.message.assistant';
  const watched = selector + ',.chat-failure-notice,[role="alert"],[role="status"],[aria-live]';
  const t = () => performance.timeOrigin + performance.now();
  const observation = { submittedAt: null, firstVisibleAt: null, errorVisibleAt: null,
    stopEnabledAt: null, stopClickedAt: null, stoppedAt: null, composerRestoredAt: null,
    initialStillVisible: false, lateMarkers: [] };
  window.__awxFaultObservation = observation;

  const visible = el => Boolean(el?.getClientRects().length && getComputedStyle(el).visibility === 'visible');
  function scanForLate(text) {
    for (const marker of markers.late) {
      if (text?.includes(marker) && !observation.lateMarkers.includes(marker)) observation.lateMarkers.push(marker);
    }
  }
  function sample(records) {
    if (observation.submittedAt === null) return;
    for (const record of records) {
      const target = record.target.nodeType === 3 ? record.target.parentElement : record.target;
      // A text node can be detached before this callback. Only the synthetic
      // markers are retained, never the removed text or notification body.
      if (record.type === 'characterData') scanForLate(record.oldValue);
      const inOutput = target?.closest?.(watched);
      for (const node of [...(record.addedNodes || []), ...(record.removedNodes || [])]) {
        if (inOutput || node.matches?.(watched)) scanForLate(node.textContent);
        else for (const output of node.querySelectorAll?.(watched) || []) scanForLate(output.textContent);
      }
    }
    const assistants = [...document.querySelectorAll(selector)];
    for (const assistant of assistants) scanForLate(assistant.textContent);
    const rendered = assistants.filter(visible);
    const stop = document.querySelector('#stopBtn');
    observation.initialStillVisible = rendered.some(el => el.innerText.includes(markers.initial));
    if (observation.initialStillVisible) observation.firstVisibleAt ??= t();
    if (visible(stop) && !stop.disabled) observation.stopEnabledAt ??= t();
    if (rendered.some(el => el.dataset.state === 'error' && el.innerText.trim())
        && visible(document.querySelector('.chat-failure-notice'))) observation.errorVisibleAt ??= t();
    if (rendered.some(el => el.dataset.streamCancelState === 'stopped')) observation.stoppedAt ??= t();
    const input = document.querySelector('#messageInput');
    if ((observation.errorVisibleAt || observation.stoppedAt) && visible(input) && !input.disabled
        && (!visible(stop) || stop.disabled)) observation.composerRestoredAt ??= t();
  }
  const observer = new MutationObserver(sample);
  observer.observe(document.documentElement, { subtree: true, childList: true, attributes: true,
    characterData: true, characterDataOldValue: true });
  document.addEventListener('click', event => {
    if (event.target.closest('#sendBtn')) observation.submittedAt ??= t();
    if (event.target.closest('#stopBtn')) observation.stopClickedAt ??= t();
  }, true);
}

function watchFaultTransport(page, origin) {
  const watched = new Map();
  const transport = { streams: [], readyAcks: [], cancels: [] };
  const now = () => performance.timeOrigin + performance.now();
  page.on('request', req => {
    const url = new URL(req.url());
    if (url.origin !== origin || req.method() !== 'POST') return;
    let field;
    if (url.pathname === '/api/chat/stream') field = 'streams';
    else if (url.pathname === '/api/chat/cancel' || url.pathname === '/api/chat/ack') {
      let payload;
      try { payload = req.postDataJSON(); } catch { return; }
      if (Number(payload?.sessionId) !== 424242 || payload.runToken !== 'synthetic-run') return;
      if (url.pathname === '/api/chat/cancel') field = 'cancels';
      else if (payload.phase === 'ready') field = 'readyAcks';
    }
    if (!field) return;
    const row = { requestedAt: now(), status: null, completedAt: null, failure: null };
    watched.set(req, { field, row });
    transport[field].push(row);
  });
  page.on('response', res => {
    const entry = watched.get(res.request());
    if (!entry) return;
    entry.row.status = res.status();
    if (entry.field === 'cancels') {
      entry.row.confirmed = res.json().then(body => body?.cancelled === true, () => false);
    }
    if (entry.field === 'streams') entry.row.sse = /^text\/event-stream\b/i.test(res.headers()['content-type'] || '');
  });
  page.on('requestfinished', req => {
    const row = watched.get(req)?.row;
    if (row) {
      const { startTime, responseEnd } = req.timing();
      row.completedAt = responseEnd >= 0 && startTime > 0 ? startTime + responseEnd : now();
    }
  });
  page.on('requestfailed', req => {
    const row = watched.get(req)?.row;
    if (!row) return;
    const error = req.failure()?.errorText;
    row.failure = /^net::ERR_[A-Z_]+$/.test(error) ? error : 'request_failed';
    row.completedAt = now();
  });
  return transport;
}

function faultLifecycleReasons(scenario, dom, transport, fixture) {
  const reasons = [];
  const [stream] = transport.streams;
  const [serverStream] = fixture.streams;
  const cancelled = scenario === 'cancel-late';
  if (transport.streams.length !== 1 || fixture.streams.length !== 1) reasons.push('stream_request_count');
  if (stream?.status !== 200 || serverStream?.status !== 200) reasons.push('stream_http_status');
  if (!stream?.sse) reasons.push('stream_response_not_sse');
  if (!stream?.completedAt || !serverStream?.closedAt) reasons.push('stream_termination_not_observed');
  if (stream?.failure && !(stream.failure === 'net::ERR_ABORTED' && (dom.errorVisibleAt || dom.stoppedAt)))
    reasons.push('unexpected_stream_transport_failure:' + stream.failure);
  const frames = serverStream?.frames.map(frame => frame.type).join(',');
  const expected = cancelled ? 'session,token' : 'error';
  const wroteLate = serverStream?.late?.disposition === 'written-to-stream';
  if (serverStream?.late?.disposition !== (wroteLate ? 'written-to-stream' : 'closed-before-late'))
    reasons.push('late_fixture_attempt_not_observed');
  if (frames !== expected + (wroteLate ? (cancelled ? ',final' : ',token,final') : ''))
    reasons.push('fixture_sse_frame_order');
  if (!dom.submittedAt || !dom.composerRestoredAt) reasons.push('composer_restoration_not_observed');
  if (dom.lateMarkers.length) reasons.push('late_content_observed:' + dom.lateMarkers.length);
  if (!cancelled && !dom.errorVisibleAt) reasons.push('no_error_surface');
  if (cancelled) {
    const [ack] = transport.readyAcks;
    const [cancel] = transport.cancels;
    if (transport.readyAcks.length !== 1 || ack?.status !== 200 || ack.failure
        || transport.cancels.length !== 1 || cancel?.status !== 200 || !cancel.completedAt || cancel.failure
        || cancel?.confirmed !== true || fixture.cancels.length !== 1) reasons.push('fixture_cancel_not_observed');
    const ordered = [dom.submittedAt, dom.firstVisibleAt, dom.stopClickedAt, cancel?.requestedAt,
      cancel?.completedAt, dom.stoppedAt,
      dom.composerRestoredAt];
    if (!dom.stopEnabledAt || dom.stopEnabledAt > dom.stopClickedAt || !dom.initialStillVisible
        || !ack?.completedAt || ack.completedAt > dom.stopClickedAt
        || ordered.some((value, i) => !value || (i > 0 && value < ordered[i - 1])))
      reasons.push('cancel_ui_lifecycle_incomplete');
  }
  return reasons;
}

async function exerciseFault(page, fixture, origin, scenario, offline, transport) {
  const { FAULT_MARKERS: markers } = require('./chat_ui_browser_fault_fixture.js');
  await page.goto(origin + '/chat-ui', { waitUntil: 'domcontentloaded' });
  const input = page.locator('#messageInput');
  await input.waitFor({ timeout: 15000 });
  if (offline) {
    await page.waitForFunction(() => document.querySelector('#modelSelect')?.dataset.awxSettingsReady === 'ready',
      null, { timeout: 5000 });
  }
  await page.evaluate(installFaultDomObserver, { initial: markers.initial,
    late: [markers.errorLateToken, markers.errorLateFinal, markers.cancelLateFinal] });
  await input.fill('browser-agent fault probe');
  await page.locator('#sendBtn').click();
  const waitForDom = (field) => page.waitForFunction(key => window.__awxFaultObservation[key], field, { timeout: 5000 });
  if (scenario === 'cancel-late') {
    await waitForDom('firstVisibleAt');
    if (!transport.readyAcks.some(ack => ack.completedAt)) {
      await page.waitForEvent('requestfinished', { timeout: 5000,
        predicate: () => transport.readyAcks.some(ack => ack.completedAt) });
    }
    await page.locator('#stopBtn').click({ timeout: 5000 });
  }
  await waitForDom('composerRestoredAt');
  await fixture.waitForObservation();
  if (!transport.streams.every(stream => stream.completedAt)) {
    await Promise.race(['requestfinished', 'requestfailed'].map(event => page.waitForEvent(event, { timeout: 5000,
      predicate: () => transport.streams.every(stream => stream.completedAt) })));
  }
}

async function faultSuiteDriver(suite, opts) {
  let chromium;
  let automationVersion = 'NOT_OBSERVED';
  for (const module of ['playwright', 'playwright-core', path.join(ROOT, 'var/input-verify/node_modules/playwright-core')]) {
    try { ({ chromium } = require(module)); automationVersion = require(module + '/package.json').version; break; }
    catch { /* installed candidates only */ }
  }
  if (!chromium) return { verdict: 'NOT_RUN', reasons: ['PLAYWRIGHT_MISSING'], cells: [] };
  const browser = await chromium.launch({ channel: opts.offlineSynthetic ? 'chrome' : 'msedge',
    headless: true, args: ['--disable-gpu'], timeout: 15000 });
  const browserVersion = browser.version();
  const scenarios = suite.scenarios || ['error-late'];
  const cells = [];
  try {
    for (const scenario of scenarios) cells.push(await runFaultCell(browser, scenario, opts));
  } finally {
    await browser.close();
  }
  return { verdict: observations(cells, scenarios.length),
    cells, generations: 0, browserVersion, automationVersion };
}

async function runFaultCell(browser, scenario, opts) {
  const { createFaultFixture } = require('./chat_ui_browser_fault_fixture.js');
  const targetPort = opts.offlineSynthetic ? null : Number(new URL(opts.base).port) || 18180;
  const fixture = createFaultFixture({ targetPort, scenario, lateDelayMs: 75 });
  await new Promise((resolve, reject) => {
    fixture.once('error', reject);
    fixture.listen(0, '127.0.0.1', resolve);
  });
  const origin = 'http://127.0.0.1:' + fixture.address().port;
  const fixtureFailures = [], pageErrors = [], reasons = [];
  const startedAt = performance.now();
  let ctx, page, offline, transport, dom, screenshotSha256;
  const screenshot = path.join(opts.shotDir, 'fault-' + scenario + '.png');
  try {
    ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
    if (opts.offlineSynthetic) offline = await routeOffline(ctx, origin, scenario, fixtureFailures);
    page = await ctx.newPage();
    page.on('pageerror', error => pageErrors.push(error.name || 'Error'));
    transport = watchFaultTransport(page, origin);
    await exerciseFault(page, fixture, origin, scenario, offline, transport);
    for (const cancel of transport.cancels) cancel.confirmed = await cancel.confirmed;
  } catch (error) {
    reasons.push('driver:' + String(error.message || error).split('\n')[0].slice(0, 120));
  }
  try {
    if (page) {
      dom = await page.evaluate(() => window.__awxFaultObservation);
      await page.screenshot({ path: screenshot, timeout: 5000 });
      const bytes = fs.readFileSync(screenshot);
      if (bytes.length) screenshotSha256 = sha(bytes);
    }
  } catch { /* explicit missing artifact below */ }
  finally {
    if (ctx) await ctx.close();
    fixture.closeAllConnections();
    await new Promise(resolve => fixture.close(resolve));
  }
  if (!screenshotSha256) reasons.push('screenshot_not_captured');
  const fixtureLifecycle = { ...fixture.observation, acknowledged: offline?.state.acknowledged ?? null,
    cancelled: offline?.state.cancelled ?? null };
  if (dom) reasons.push(...faultLifecycleReasons(scenario, dom, transport, fixtureLifecycle));
  if (offline && scenario === 'cancel-late' && (!offline.state.acknowledged || !offline.state.cancelled))
    reasons.push('fixture_cancel_not_observed');
  reasons.push(...fixtureFailures, ...pageErrors.map(name => 'page_error:' + name));
  const elapsed = (to, from = dom?.submittedAt) => to && from ? Math.round(to - from) : null;
  const timing = { firstVisibleMs: elapsed(dom?.firstVisibleAt), errorVisibleMs: elapsed(dom?.errorVisibleAt),
    cancelConfirmedMs: elapsed(dom?.stoppedAt, dom?.stopClickedAt), totalMs: Math.round(performance.now() - startedAt) };
  return { scenario, verdict: reasons.length ? 'FAIL' : 'PASS', reasons, observed: Boolean(dom?.submittedAt),
    ms: timing.totalMs, timing, screenshot, screenshotCaptured: Boolean(screenshotSha256), screenshotSha256,
    dataSource: offline ? 'offline-synthetic' : 'live-loopback-fixture',
    assets: offline ? [...offline.assets.values()] : [], fixtureLifecycle, dom, transport, pageErrors };
}

// ---------- suite runners ----------------------------------------------------
function lastJson(stdout) {
  for (const line of (stdout || '').trim().split('\n').reverse()) {
    try { const value = JSON.parse(line); if (value && typeof value === 'object' && !Array.isArray(value)) return value; }
    catch { /* child tools can emit a human-readable summary after JSON */ }
  }
  return null;
}

function spawnTool(deps, toolRel, args, extra, suite, ctx) {
  const opts = Object.assign({ timeout: (suite && suite.timeoutMs) || 600000 }, extra || {});
  const out = deps.spawn('node', [path.join(ROOT, toolRel)].concat(args), opts);
  const timedOut = !!(out.error && (out.error.code === 'ETIMEDOUT' || out.signal === 'SIGTERM'));
  if (timedOut && ctx) ctx.lastSpawnTimeoutMs = opts.timeout;
  return { status: out.status == null ? 1 : out.status, timedOut,
    stdout: out.stdout || '', stderr: String(out.stderr || '').slice(0, 400), json: lastJson(out.stdout) };
}

async function runSuite(suite, ctx) {
  const { deps, opts, run, shotDir, ledgerDir } = ctx;
  ctx.lastSpawnTimeoutMs = 0;
  const toolRel = suite.tool;
  if (!deps.exists(toolRel)) {
    return { id: suite.id, verdict: 'NOT_RUN', reasons: ['tool_missing:' + toolRel], generations: 0 };
  }
  const res = await dispatchSuite(suite, ctx);
  if (ctx.lastSpawnTimeoutMs && res.verdict === 'FAIL')
    res.reasons = (res.reasons || []).concat(['suite_timeout:' + ctx.lastSpawnTimeoutMs]);
  return res;
}

async function dispatchSuite(suite, ctx) {
  const { deps, opts, run, shotDir, ledgerDir } = ctx;
  const toolRel = suite.tool;
  switch (suite.id) {
    case 'smoke': {
      const promptFile = path.join(ledgerDir, 'smoke-prompts.json');
      fs.writeFileSync(promptFile, JSON.stringify(suite.prompts || []));
      const sends = Math.min(suite.estGenerations, ctx.remaining());
      const r = spawnTool(deps, toolRel, ['--prompts', promptFile, '--driver', 'browser',
        '--base', opts.base, '--run', run, '--max-calls', String(sends)]
        .concat(opts.headful ? ['--headful'] : []), null, suite, ctx);
      const j = r.json || {};
      const items = (Array.isArray(j.items) ? j.items : []).map(i => ({ index: i.index,
        selected: i.selected, observed: i.observed, complete: i.complete, answerPresent: i.answerPresent,
        http: i.http, ms: i.ms, result: i.result, purpose: i.purpose }));
      const expected = (suite.prompts || []).map((_p, index) => index);
      const complete = exactObservations(items, expected, i => Number.isInteger(i.index) ? i.index : null);
      const contradiction = items.some(i => i.result === 'OK' && (!Number.isInteger(i.http)
        || i.http < 200 || i.http >= 300 || i.complete === false || i.answerPresent === false));
      const callsValid = Number.isInteger(j.calls) && j.calls >= expected.length && j.calls <= sends;
      const verdict = j.verdict === 'ALL_OK' ? 'PASS'
        : j.verdict === 'NOT_RUN' ? 'NOT_RUN' : 'FAIL';
      const checked = verdict !== 'PASS' ? verdict : !items.length ? 'NOT_RUN'
        : contradiction || items.some(i => i.result !== 'OK') ? 'FAIL'
        : !complete ? 'PARTIAL' : !callsValid ? 'FAIL' : 'PASS';
      return { id: suite.id, verdict: r.status !== 0 && checked === 'PASS' ? 'FAIL' : checked, generations: j.calls || 0, items,
        observationPlan: { expectedIndices: expected, reported: items.length, complete },
        reasons: (j.verdict && verdict === 'FAIL' ? [j.verdict] : (j.reason ? [j.reason] : []))
          .concat(!r.json ? ['result_json_missing'] : !Array.isArray(j.items) ? ['observation_list_missing']
            : !items.length ? ['zero_observations'] : [])
          .concat(r.status !== 0 ? ['tool_exit_' + r.status] : [])
          .concat(contradiction ? ['contradictory_observation'] : [])
          .concat(items.length && !complete ? ['incomplete_or_duplicate_observations'] : [])
          .concat(verdict === 'PASS' && complete && !callsValid ? ['reported_calls_inconsistent'] : []),
        report: j.report, apiDead: items.length > 0 && items.every(i =>
          i.result && i.result !== 'OK' && API_DEAD_SIGNAL.test(String(i.result) + ' ' + String(i.http))) };
    }
    case 'golden': {
      const sends = Math.min(10, ctx.remaining());
      const r = spawnTool(deps, toolRel, ['--base', opts.base, '--purpose', 'quality',
        '--run', run, '--max-sends', String(sends), '--repeat', '1', '--only', GOLDEN_CASES.join(',')], null, suite, ctx);
      const j = r.json || {};
      const rows = (Array.isArray(j.results) ? j.results : []).map(x => ({ id: x.id, round: x.round, verdict: x.verdict,
        requestedModel: x.requestedModel, observedModel: x.observedModel,
        reasons: x.reasons || [] }));
      const blocked = rows.filter(x => x.verdict === 'BLOCKED').length;
      const expected = GOLDEN_CASES.map(id => id + ':1');
      const complete = exactObservations(rows, expected, x => Number.isInteger(x.round) ? x.id + ':' + x.round : null);
      const observed = observations(rows, expected.length);
      const verdict = r.status !== 0 && !blocked ? 'FAIL' : observed === 'PASS' && !complete ? 'PARTIAL' : observed;
      const sendsDone = j.sends || 0;
      return { id: suite.id, verdict, generations: sendsDone, rows,
        observationPlan: { expectedCases: expected, reported: rows.length, complete },
        reasons: rows.flatMap(x => (x.reasons || []).map(rr => x.id + ':' + rr)).slice(0, 12)
          .concat(!r.json ? ['result_json_missing'] : !Array.isArray(j.results) ? ['observation_list_missing']
            : !rows.length ? ['zero_observations'] : verdict === 'BLOCKED' ? ['blocked_observations']
            : verdict === 'PARTIAL' ? ['unobserved_results'] : [])
          .concat(rows.length && !complete ? ['incomplete_or_duplicate_observations'] : []),
        output: j.output,
        apiDead: sendsDone > 0 && rows.length > 0 && rows.every(x => x.verdict !== 'PASS')
          && rows.some(x => (x.reasons || []).some(rr => API_DEAD_SIGNAL.test(rr))) };
    }
    case 'fault': {
      const out = await deps.faultDriver(suite, { base: opts.base, shotDir, offlineSynthetic: !!opts.offlineSynthetic });
      const cells = out.cells || [];
      const expectedScenarios = suite.scenarios || ['error-late'];
      const complete = cells.every(c => c.observed === true)
        && JSON.stringify(cells.map(c => c.scenario).sort()) === JSON.stringify(expectedScenarios.slice().sort());
      const screenshotFailed = cells.some(c => c.verdict === 'PASS' && (!c.screenshotCaptured || !c.screenshotSha256));
      const verdict = out.verdict !== 'PASS' ? out.verdict : screenshotFailed ? 'FAIL'
        : !complete && cells.length ? 'PARTIAL' : observations(cells, expectedScenarios.length);
      return { id: suite.id, verdict, generations: 0,
        cells, browserVersion: out.browserVersion || 'NOT_OBSERVED',
        automationVersion: out.automationVersion || 'NOT_OBSERVED',
        reasons: (out.reasons || []).concat(screenshotFailed ? ['screenshot_not_captured'] : [])
          .concat(!cells.length ? ['zero_observations'] : !complete ? ['incomplete_scenarios'] : []) };
    }
    case 'fullapp': {
      const user = process.env.DEMO1_TEST_USER, pass = process.env.DEMO1_TEST_PASS,
        cap = process.env.DEMO1_ADMIN_TOKEN;
      if (!user || !pass || !cap)
        return { id: suite.id, verdict: 'NOT_RUN', generations: 0,
          reasons: ['credentials_not_provisioned:need DEMO1_TEST_USER/DEMO1_TEST_PASS/DEMO1_ADMIN_TOKEN'] };
      const fixture = JSON.stringify({ username: user, password: pass, capability: cap });
      const r = spawnTool(deps, toolRel, [opts.base, '--model-purpose', 'regression', '--run', run],
        { input: fixture }, suite, ctx);
      const j = r.json || {};
      const verdict = r.status !== 0 ? 'FAIL' : Number.isInteger(j.fullApplicationBrowserChecks)
        && j.fullApplicationBrowserChecks > 0 ? 'PASS' : 'NOT_RUN';
      return { id: suite.id, verdict, generations: 0,
        reasons: r.status !== 0 ? ['phase2_exit_' + r.status] : verdict === 'NOT_RUN'
          ? [j.fullApplicationBrowserChecks === 0 ? 'zero_observations' : 'check_count_missing'] : [],
        checks: j.fullApplicationBrowserChecks, modelPolicy: j.modelPolicy || null };
    }
    case 'gesture': {
      const testRel = suite.tests || 'scripts/chat_auth_model_matrix_browser_tests.js';
      if (!deps.exists(testRel))
        return { id: suite.id, verdict: 'NOT_RUN', reasons: ['matrix_tests_missing'], generations: 0 };
      const gate = deps.spawn('node', [path.join(ROOT, testRel)], { encoding: 'utf8', cwd: ROOT });
      if (gate.status !== 0)
        return { id: suite.id, verdict: 'NOT_RUN',
          reasons: ['devin matrix not ready: tests_exit_' + gate.status], generations: 0 };
      const sends = Math.min(suite.estGenerations, ctx.remaining());
      const r = spawnTool(deps, toolRel, ['--live', '--tier', 'smoke', '--max-gen', String(sends),
        '--purpose', 'smoke', '--run', run, '--base', opts.base], null, suite, ctx);
      const j = r.json || {};
      const s = j.summary;
      const valid = s && ['cells', 'pass', 'fail', 'blocked', 'not_observed'].every(k => Number.isInteger(s[k]) && s[k] >= 0)
        && (s.fixtureCells == null || Number.isInteger(s.fixtureCells) && s.fixtureCells >= 0);
      const verdict = j.verdict === 'NOT_RUN' ? 'NOT_RUN' : j.verdict !== 'DONE' ? 'FAIL'
        : !valid || !s.cells ? 'NOT_RUN' : s.fail ? 'FAIL' : s.blocked ? 'BLOCKED'
        : s.not_observed || s.pass !== s.cells + (s.fixtureCells || 0) ? 'PARTIAL' : r.status !== 0 ? 'FAIL' : 'PASS';
      return { id: suite.id, verdict, generations: 0,
        summary: j.summary, report: j.report,
        reasons: (j.reason ? [j.reason] : []).concat(!valid ? ['summary_missing_or_invalid']
          : !s.cells ? ['zero_observations'] : s.blocked ? ['blocked_observations']
          : s.not_observed ? ['unobserved_cells'] : verdict === 'PARTIAL' ? ['incomplete_cells'] : []),
        apiDead: j.summary && j.summary.blocked > 0 && j.summary.pass === 0 };
    }
    case 'trace': {
      const outJson = path.join(ledgerDir, 'trace-probe-' + run + '.json');
      const shot = path.join(shotDir, 'trace-dock.png');
      const r = spawnTool(deps, toolRel, (suite.args || [])
        .concat(['--base-url', opts.base, '--screenshot', shot, '--out', outJson]), null, suite, ctx);
      if (r.status === 3) return { id: suite.id, verdict: 'NOT_RUN',
        reasons: ['trace_dock_testids_absent'], generations: 0 };
      if (r.status === 5) return { id: suite.id, verdict: 'NOT_RUN',
        reasons: ['PLAYWRIGHT_MISSING'], generations: 0 };
      const j = r.json || {};
      const checked = j.acceptance && j.acceptance.scope === 'trace-dock-only'
        && j.acceptance.individualChecks === 'PASS' && j.acceptance.assetEvidence === 'PASS';
      return { id: suite.id, verdict: r.status !== 0 ? 'FAIL' : j.verdict === 'PASS'
        && j.evidenceVerdict === 'PASS' && checked ? 'PASS' : j.evidenceVerdict === 'FAIL' ? 'FAIL' : 'NOT_RUN',
        checks: checked ? 1 : 0, generations: 0,
        reasons: r.status !== 0 ? ['probe_exit_' + r.status] : !r.json ? ['result_json_missing']
          : !checked ? ['trace_observations_missing'] : j.evidenceVerdict !== 'PASS' ? ['trace_evidence_not_complete'] : [], out: outJson };
    }
    default:
      return { id: suite.id, verdict: 'NOT_RUN', reasons: ['unknown_suite'], generations: 0 };
  }
}

// ---------- chat-ui smoke ---------------------------------------------------
// Read-only observable /chat fallback, activated only by
// `--chat-ui-smoke <exact-url>`. Dispatches before suite config is read.
// Exact allowlisted URL only, fresh context with serviceWorkers blocked, all
// non-GET/HEAD routes aborted before navigation, never submits a generation,
// never uses credentials. Receipt is one JSON line; blocked requests are a
// count only -- no raw text, cookies, headers or error bodies.
const CHAT_UI_SMOKE_URLS = new Set(['https://abandonwareai.kro.kr/chat',
  'http://127.0.0.1:18180/chat']);
const CHAT_UI_SMOKE_TEXT = 'chat-ui smoke synthetic probe';

async function chatUiSmoke(argv) {
  const emit = value => console.log(JSON.stringify(value));
  if (argv.length !== 2 || argv[0] !== '--chat-ui-smoke') {
    emit({ verdict: 'FAIL', check: 'chat-ui', reason: 'usage' });
    return 2;
  }
  const url = argv[1];
  if (!CHAT_UI_SMOKE_URLS.has(url)) {
    emit({ verdict: 'FAIL', check: 'chat-ui', reason: 'url_not_allowed' });
    return 2;
  }
  let chromium;
  try { chromium = require('./chat_rag_golden_browser.js').loadChromium(); }
  catch { emit({ verdict: 'FAIL', check: 'chat-ui', url, reason: 'playwright_missing' }); return 5; }
  let browser;
  try {
    browser = await chromium.launch({ channel: 'msedge', headless: true,
      args: ['--disable-gpu'], timeout: 15000 });
  } catch { emit({ verdict: 'FAIL', check: 'chat-ui', url, reason: 'browser_launch_failed' }); return 1; }
  let blockedRequests = 0;
  try {
    const ctx = await browser.newContext({ serviceWorkers: 'block' });
    await ctx.route('**/*', route => {
      const method = route.request().method();
      if (method === 'GET' || method === 'HEAD') return route.continue();
      blockedRequests += 1;
      return route.abort('blockedbyclient');
    });
    const page = await ctx.newPage();
    page.setDefaultTimeout(10000);
    const fail = (reason, extra) => {
      emit(Object.assign({ verdict: 'FAIL', check: 'chat-ui', url, blockedRequests, reason }, extra));
      return 1;
    };
    const resp = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 }).catch(() => null);
    if (!resp) return fail('navigation_failed');
    const httpStatus = resp.status();
    if (httpStatus !== 200) return fail('http_status_not_200', { httpStatus });
    if (page.url() !== url) return fail('final_url_mismatch', { httpStatus });
    const input = page.locator('#messageInput');
    try { await input.waitFor({ timeout: 15000 }); }
    catch { return fail('composer_missing', { httpStatus }); }
    if (!await input.isEditable().catch(() => false))
      return fail('composer_not_editable', { httpStatus });
    const sendVisible = await page.locator('#sendBtn').isVisible().catch(() => false);
    if (!sendVisible) return fail('send_not_visible', { httpStatus });
    try {
      await input.click();
      await input.fill(CHAT_UI_SMOKE_TEXT);
      if (await input.inputValue() !== CHAT_UI_SMOKE_TEXT)
        return fail('composer_fill_mismatch', { httpStatus });
      await input.fill('');
      if (await input.inputValue() !== '') return fail('composer_clear_failed', { httpStatus });
    } catch { return fail('composer_interaction_failed', { httpStatus }); }
    emit({ verdict: 'PASS', check: 'chat-ui', url, httpStatus,
      composerInteraction: true, sendVisible, blockedRequests });
    return 0;
  } catch {
    emit({ verdict: 'FAIL', check: 'chat-ui', url, blockedRequests, reason: 'check_failed' });
    return 1;
  } finally {
    await browser.close().catch(() => {});
  }
}

// ---------- plan / orchestrate ------------------------------------------------
async function runAgent(opts, deps) {
  deps = deps || defaultDeps();
  let cfg;
  try { cfg = JSON.parse(fs.readFileSync(opts.suites, 'utf8')); }
  catch (error) {
    if (error.code === 'ENOENT') throw Error('SUITE_CONFIG_MISSING: ' + opts.suites);
    throw error;
  }
  const run = opts.run || ('cba-' + Date.now().toString(36));
  const maxGens = opts.offlineSynthetic ? 0
    : Math.min(cfg.maxApiGenerationsPerRun || 25, opts.maxCalls == null ? 25 : opts.maxCalls);
  const ledgerDir = opts.ledger;
  const evDir = path.join(ledgerDir, 'evidence');
  const shotDir = path.join(evDir, 'shots-' + run);
  fs.mkdirSync(shotDir, { recursive: true });
  const onlyList = opts.only ? String(opts.only).split(',').map(s => s.trim()).filter(Boolean)
    : opts.offlineSynthetic ? ['fault'] : null;
  const wanted = onlyList ? cfg.suites.filter(s => onlyList.includes(s.id)) : cfg.suites;

  const result = { tool: 'codex_browser_agent', schema: 'awx.codex-browser-agent.v1',
    run, base: opts.base, dryRun: !!opts.dryRun, at: new Date().toISOString(),
    mode: opts.offlineSynthetic ? 'offline-synthetic' : 'local-live',
    stage: opts.evidenceStage || 'UNSPECIFIED', maxGenerations: maxGens, preflight: {}, suites: [] };
  if (onlyList && (wanted.length !== onlyList.length || opts.offlineSynthetic && onlyList.some(s => s !== 'fault'))) {
    result.verdict = 'USAGE'; result.reason = 'unknown_or_disallowed_suite:' + opts.only;
    return finish(result, evDir);
  }
  const inputFiles = [__filename, opts.suites, ...wanted.map(s => path.resolve(ROOT, s.tool))];
  if (opts.offlineSynthetic) inputFiles.push(...offlineAssets().values());
  const snapshotInputs = () => [...new Set(inputFiles)].sort().map(f => fileIdentity(f));
  const inputsBefore = snapshotInputs();
  result.conditions = { mode: result.mode, stage: result.stage, suites: wanted,
    base: opts.offlineSynthetic ? 'EPHEMERAL_LOCAL_FIXTURE' : opts.base,
    faultViewport: { width: 1440, height: 1000 }, node: process.version, platform: process.platform,
    arch: process.arch, execution: { dryRun: !!opts.dryRun, headful: !!opts.headful,
      maxGenerations: maxGens }, inputs: inputsBefore, inputScope: opts.offlineSynthetic
      ? 'runner-fixture-template-and-explicit-assets' : 'runner-and-tools-only:served-assets-NOT_RUN' };

  // Preflight: catalog + policy resolves + budget (0 generations).
  let catalog = [];
  let remaining = 0;
  let apiBlockedAtStart = false;
  if (opts.offlineSynthetic) {
    Object.assign(result.preflight, { catalog: 'NOT_APPLICABLE', policy: 'NOT_APPLICABLE',
      budget: 'NOT_APPLICABLE', modelObserved: 'NOT_APPLICABLE' });
  } else {
  try { catalog = await deps.getCatalog(opts.base); }
  catch (e) { result.preflight.catalog = 'ERR:' + String(e.message || e).slice(0, 80); }
  const selectable = Array.isArray(catalog) ? catalog.filter(m => m.selectable !== false) : [];
  const apiSelectable = selectable.filter(m => API_ROUTE.test(m.id || ''));
  result.preflight.apiSelectable = apiSelectable.map(m => m.id);
  result.preflight.selectableCount = selectable.length;
  const purposes = [...new Set(cfg.suites.filter(s => s.purpose && s.purpose !== 'none')
    .map(s => s.purpose === 'auto' ? 'smoke' : s.purpose))];
  result.preflight.resolved = {};
  for (const p of purposes) {
    const r = deps.policy(['resolve', '--purpose', p, '--base', opts.base, '--run', run]);
    result.preflight.resolved[p] = { verdict: r.verdict, selected: r.selected,
      alternates: (r.alternates || []).slice(0, 4) };
  }
  const cap = deps.policy(['budget', '--run', run]);
  const alreadyUsed = cap.used || 0;
  remaining = Math.max(0, Math.min(cap.remaining == null ? maxGens : cap.remaining, maxGens - alreadyUsed));
  result.preflight.budget = { limit: maxGens, usedBefore: alreadyUsed, remaining };
  apiBlockedAtStart = apiSelectable.length === 0;
  }

  const ctx = { deps, opts, run, shotDir, ledgerDir, remaining: () => remaining };

  for (const suite of wanted) {
    const row = { id: suite.id, title: suite.title, tool: suite.tool,
      purpose: suite.purpose, estGenerations: suite.estGenerations };
    if (apiBlockedAtStart && suite.estGenerations > 0) {
      Object.assign(row, { verdict: 'NOT_RUN', reasons: ['api_blocked:no_selectable_api_model'] });
      result.suites.push(row); continue;
    }
    if (suite.estGenerations > remaining) {
      Object.assign(row, { verdict: 'NOT_RUN',
        reasons: ['budget_insufficient:need_' + suite.estGenerations + '_left_' + remaining] });
      result.suites.push(row); continue;
    }
    if (ctx.apiDead && suite.estGenerations > 0) {
      Object.assign(row, { verdict: 'NOT_RUN', reasons: ['api_blocked:all_candidates_failed'] });
      result.suites.push(row); continue;
    }
    if (opts.dryRun) { row.verdict = 'PLANNED'; result.suites.push(row); continue; }
    const t0 = deps.now();
    const rowsBefore = opts.offlineSynthetic ? 0 : deps.usageRows(run).length;
    let out;
    try { out = await runSuite(suite, ctx); }
    catch (e) { out = { verdict: 'FAIL', reasons: ['runner:' + String(e.message || e).split('\n')[0].slice(0, 120)] }; }
    out.ms = deps.now() - t0;
    // Generation count is the usage-ledger delta under this run id (authoritative;
    // child tools record every send with --run <run>).
    out.generations = opts.offlineSynthetic ? 0 : Math.max(0, deps.usageRows(run).length - rowsBefore);
    Object.assign(row, out);
    if (out.generations) remaining -= out.generations;
    if (out.apiDead) ctx.apiDead = true;
    result.suites.push(row);
  }

  const used = opts.offlineSynthetic ? [] : deps.usageRows(run);
  result.generations = { run, used: used.length, limit: maxGens,
    perModel: used.reduce((m, r) => { m[r.model] = (m[r.model] || 0) + 1; return m; }, {}),
    codes: used.reduce((m, r) => { m[String(r.code)] = (m[String(r.code)] || 0) + 1; return m; }, {}) };
  result.publicSends = 0;
  const observedVerdict = aggregate(result.suites);
  result.verdict = observedVerdict === 'FAIL' ? 'FAIL'
    : apiBlockedAtStart && result.suites.some(s => s.estGenerations > 0) ? 'BLOCKED_API' : observedVerdict;
  const inputsAfter = snapshotInputs();
  const missing = inputsBefore.some(i => !i.sha256) || inputsAfter.some(i => !i.sha256);
  const drift = JSON.stringify(inputsBefore) !== JSON.stringify(inputsAfter);
  result.inputCurrentness = missing ? 'MISSING' : drift ? 'DRIFT' : 'MATCH_DECLARED_INPUTS_ONLY';
  if (missing || drift) { result.verdict = 'FAIL'; result.reason = 'input_' + result.inputCurrentness.toLowerCase(); }
  result.conditions.browserVersions = result.suites.filter(s => s.browserVersion).map(s => s.browserVersion);
  result.conditions.automationVersions = result.suites.filter(s => s.automationVersion).map(s => s.automationVersion);
  result.conditions.conditionHash = sha(JSON.stringify(result.conditions));
  result.history = compareHistorical(opts.compareEvidence, result);
  result.acceptance = { scope: result.mode, officialSimulator: 'NOT_RUN', physicalGlasses: 'NOT_RUN',
    sourceApplied: 'NOT_ASSERTED', liveModel: opts.offlineSynthetic ? 'NOT_RUN' : 'SUITE_SPECIFIC' };
  return finish(result, evDir);
}

function compareHistorical(file, current) {
  if (!file) return { state: 'NO_REFERENCE', reusedExecution: false };
  let prior;
  try { prior = JSON.parse(fs.readFileSync(file, 'utf8')); }
  catch { return { state: 'REFERENCE_UNREADABLE', reusedExecution: false }; }
  const priorConditions = prior.conditions;
  const validHash = priorConditions && priorConditions.conditionHash
    === sha(JSON.stringify(Object.fromEntries(Object.entries(priorConditions).filter(([k]) => k !== 'conditionHash'))));
  if (!validHash || !current.conditions || current.stage === 'UNSPECIFIED')
    return { state: 'REFERENCE_INCOMPLETE', reusedExecution: false };
  const same = priorConditions.conditionHash === current.conditions.conditionHash;
  if (same && prior.verdict === 'PASS') {
    if (typeof prior.run !== 'string' || !/^[A-Za-z0-9_.:-]{1,80}$/.test(prior.run))
      return { state: 'REFERENCE_INCOMPLETE', reusedExecution: false };
    const root = path.join(path.dirname(file), 'shots-' + prior.run);
    const cells = (prior.suites || []).flatMap(s => s.cells || []);
    for (const cell of cells) {
      if (verifyScreenshot(cell, root).state !== 'VALID')
        return { state: 'REFERENCE_ARTIFACT_INVALID', reusedExecution: false };
    }
  }
  return { state: same ? 'MATCH_RECORDED_INPUTS_ONLY' : 'CONDITIONS_DIFFER',
    priorVerdict: prior.verdict, reusedExecution: false,
    scope: 'input-currentness-only;not-a-new-PASS;not-source-or-device-proof' };
}

function finish(result, evDir) {
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const jsonPath = path.join(evDir, 'browser-agent-' + stamp + '.json');
  const mdPath = path.join(evDir, 'browser-agent-' + stamp + '.md');
  result.evidence = { json: jsonPath, md: mdPath };
  const shotDir = path.join(evDir, 'shots-' + result.run);
  for (const suite of result.suites.filter(s => s.id === 'fault')) {
    const imagePaths = new Set();
    for (const cell of suite.cells || []) {
      cell.screenshotVerification = verifyScreenshot(cell, shotDir);
      if (cell.screenshotVerification.state === 'VALID') {
        const resolved = path.resolve(cell.screenshot);
        const key = process.platform === 'win32' ? resolved.toLowerCase() : resolved;
        if (imagePaths.has(key)) cell.screenshotVerification = { state: 'DUPLICATE_PATH' };
        else imagePaths.add(key);
      }
      cell.screenshotVerified = cell.screenshotVerification.state === 'VALID';
      if (cell.verdict === 'PASS' && !cell.screenshotVerified) {
        cell.verdict = 'FAIL';
        cell.reasons = (cell.reasons || []).concat(['current_screenshot_' + cell.screenshotVerification.state.toLowerCase()]);
        suite.verdict = 'FAIL';
        suite.reasons = (suite.reasons || []).concat(['current_screenshot_invalid:' + cell.scenario]);
        result.verdict = 'FAIL';
      }
    }
  }
  result.artifactVerificationAt = new Date().toISOString();
  result.counts = { plannedSuites: result.suites.length,
    plannedOnlySuites: result.suites.filter(s => s.verdict === 'PLANNED').length,
    reportedRows: result.suites.reduce((n, s) => n + (Array.isArray(s.cells) ? s.cells.length
      : Array.isArray(s.items) ? s.items.length : Array.isArray(s.rows) ? s.rows.length
      : s.summary ? (s.summary.pass || 0) + (s.summary.fail || 0) : Number.isInteger(s.checks) ? s.checks : 0), 0),
    observedFaultCells: result.suites.flatMap(s => s.cells || []).filter(c => c.observed === true).length,
    failedSuites: result.suites.filter(s => s.verdict === 'FAIL').length,
    blockedSuites: result.suites.filter(s => /^BLOCKED/.test(s.verdict)).length,
    screenshotsDeclared: result.suites.flatMap(s => s.cells || []).filter(c => c.screenshotCaptured).length,
    screenshotsCaptured: result.suites.flatMap(s => s.cells || []).filter(c => c.screenshotVerified).length };
  fs.mkdirSync(evDir, { recursive: true });
  fs.writeFileSync(jsonPath, JSON.stringify(result, null, 2));
  const lines = ['# browser-agent ' + stamp, '',
    'run=' + result.run + ' base=' + result.base + ' verdict=' + result.verdict +
    (result.generations ? ' generations=' + result.generations.used + '/' + result.generations.limit : '') +
    ' publicSends=' + result.publicSends, '',
    'mode=' + result.mode + ' stage=' + result.stage + ' inputCurrentness=' + result.inputCurrentness,
    'historicalReference=' + (result.history ? result.history.state : 'NOT_RUN') + ' (no execution reused)', '',
    '| suite | verdict | est_gen | gen | purpose | reasons |', '|---|---|---|---|---|---|'];
  for (const s of result.suites)
    lines.push('| ' + s.id + ' | ' + s.verdict + ' | ' + s.estGenerations + ' | ' +
      (s.generations == null ? 0 : s.generations) + ' | ' + s.purpose + ' | ' +
      ((s.reasons || []).join(';') || '-') + ' |');
  fs.writeFileSync(mdPath, lines.join('\n') + '\n');
  return result;
}

async function urlSmoke(opts) {
  const emit = value => console.log(JSON.stringify(value));
  const targetUrl = opts.urlSmoke;
  const targetSha256 = sha(targetUrl);
  let chromium;
  try { chromium = require('./chat_rag_golden_browser.js').loadChromium(); }
  catch {
    for (const mod of ['playwright', 'playwright-core', path.join(ROOT, 'var/input-verify/node_modules/playwright-core')]) {
      try { ({ chromium } = require(mod)); break; } catch { /* next */ }
    }
  }
  if (!chromium) {
    emit({ verdict: 'FAIL', check: 'local-url', targetSha256, reason: 'playwright_missing', generations: 0 });
    return 5;
  }
  const channels = opts.browserChannel
    ? [opts.browserChannel]
    : ['chrome', 'msedge'];
  const sessionMode = opts.cdpUrl ? 'cdp' : opts.userDataDir ? 'persistent-profile' : opts.storageState ? 'storage-state' : 'anonymous';
  let browser = null;
  let ctx = null;
  let usedChannel = null;
  if (opts.cdpUrl) {
    try {
      browser = await chromium.connectOverCDP({ endpointURL: opts.cdpUrl, timeout: 20000 });
      ctx = browser.contexts()[0] || await browser.newContext({ serviceWorkers: 'block' });
      usedChannel = opts.browserChannel || 'chrome';
    } catch { ctx = null; }
  } else {
    for (const ch of channels) {
      try {
        if (opts.userDataDir) {
          fs.mkdirSync(opts.userDataDir, { recursive: true });
          ctx = await chromium.launchPersistentContext(opts.userDataDir, {
            channel: ch, headless: !opts.headful, args: ['--disable-gpu'], serviceWorkers: 'block', timeout: 20000,
          });
        } else {
          browser = await chromium.launch({ channel: ch, headless: !opts.headful, args: ['--disable-gpu'], timeout: 20000 });
          ctx = await browser.newContext(opts.storageState
            ? { storageState: opts.storageState, serviceWorkers: 'block' }
            : { serviceWorkers: 'block' });
        }
        usedChannel = ch;
        break;
      } catch { /* try next channel */ }
    }
  }
  if (!ctx) {
    emit({ verdict: 'FAIL', check: 'local-url', targetSha256, reason: 'browser_launch_failed', generations: 0 });
    return 1;
  }
  let consoleErrorCount = 0;
  let pageErrorCount = 0;
  try {
    const page = (typeof ctx.pages === 'function' && ctx.pages()[0]) || await ctx.newPage();
    page.on('console', m => { if (m.type() === 'error') consoleErrorCount += 1; });
    page.on('pageerror', () => { pageErrorCount += 1; });
    const resp = await page.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 25000 }).catch(() => null);
    if (!resp) {
      emit({ verdict: 'FAIL', check: 'local-url', targetSha256, reason: 'navigation_failed', generations: 0 });
      return 1;
    }
    const httpStatus = resp.status();
    const expectedOrigin = new URL(targetUrl).origin;
    const finalParsed = new URL(page.url());
    const finalPath = finalParsed.pathname;
    const originMatched = finalParsed.origin === expectedOrigin;
    const surface = opts.surfaceContract || null;
    const expectedPath = surface && Array.isArray(surface.paths) ? surface.paths[0] : new URL(targetUrl).pathname;
    const authRequired = Boolean(surface && surface.auth && surface.auth.required);
    const selectorResults = {};
    if (surface) {
      for (const selector of surface.requiredSelectors || []) {
        const attached = await page.locator(selector).count().catch(() => 0) > 0;
        const visible = attached ? await page.locator(selector).first().isVisible().catch(() => false) : false;
        selectorResults[selector] = { attached, visible };
      }
    }
    const ready = { selector: surface && surface.ready ? surface.ready.selector : null, text: surface && surface.ready ? surface.ready.text ?? null : null, exact: Boolean(surface && surface.ready && surface.ready.exact), met: null };
    if (ready.selector) {
      try {
        const el = page.locator(ready.selector).first();
        await el.waitFor({ state: 'visible', timeout: surface.ready.timeoutMs || 5000 });
        const text = (await el.innerText().catch(() => '')).trim();
        ready.observedText = text.slice(0, 160);
        ready.met = ready.text == null ? true : ready.exact ? text === ready.text : text.includes(ready.text);
      } catch {
        ready.met = false;
      }
    }
    const cookies = await ctx.cookies(targetUrl).catch(() => []);
    const localStorageCount = await page.evaluate(() => window.localStorage.length).catch(() => 0);
    const sessionStorageCount = await page.evaluate(() => window.sessionStorage.length).catch(() => 0);
    const sessionEvidence = {
      sessionCookieCount: Array.isArray(cookies) ? cookies.length : 0,
      localStorageCount: Number.isInteger(localStorageCount) ? localStorageCount : 0,
      sessionStorageCount: Number.isInteger(sessionStorageCount) ? sessionStorageCount : 0,
    };
    const sessionEvidencePresent = sessionEvidence.sessionCookieCount > 0
      || sessionEvidence.localStorageCount > 0 || sessionEvidence.sessionStorageCount > 0;
    const authState = !originMatched
      ? 'PERMISSION_REQUIRED'
      : (httpStatus === 401 || httpStatus === 403 || LOGIN_PATH_RE.test(finalPath))
        ? 'REAUTH_REQUIRED'
        : httpStatus === 429
          ? 'AUTH_HOLD'
          : httpStatus === 200 && finalPath === expectedPath
            ? (sessionMode !== 'anonymous' && sessionEvidencePresent
              ? 'REUSE_VALID'
              : (authRequired ? 'SESSION_UNVERIFIED' : 'ANONYMOUS_LOOPBACK'))
            : 'SESSION_UNVERIFIED';
    const bodyText = await page.evaluate(() => (document.body && document.body.innerText || '').trim()).catch(() => '');
    const domVisible = bodyText.length > 0;
    const expectedTextFound = opts.expectText != null ? bodyText.includes(opts.expectText) : null;
    const missingSelectors = Object.entries(selectorResults).filter(([, v]) => !v.visible).map(([k]) => k);
    const pathMatched = surface ? surface.paths.includes(finalPath) : finalPath === expectedPath;
    const forbiddenFinalPathMatched = Boolean(surface && surface.forbiddenFinalPath && finalPath === surface.forbiddenFinalPath);
    const contractChecks = {
      pass: Boolean(!surface || (pathMatched && missingSelectors.length === 0 && ready.met !== false && !forbiddenFinalPathMatched)),
      surface: surface ? surface.id : null,
      selectors: selectorResults,
      missingSelectors,
      ready,
      pathMatched,
      forbiddenFinalPathMatched,
    };
    let screenshotPath = null;
    if (opts.screenshot) {
      await page.screenshot({ path: opts.screenshot, fullPage: true }).catch(() => null);
      screenshotPath = path.relative(ROOT, opts.screenshot).replace(/\\/g, '/');
    }
    const acceptableAuth = authState === 'REUSE_VALID' || (!authRequired && authState === 'ANONYMOUS_LOOPBACK');
    const pass = originMatched && httpStatus === 200 && acceptableAuth && domVisible
      && consoleErrorCount === 0 && pageErrorCount === 0
      && (expectedTextFound === null || expectedTextFound === true)
      && contractChecks.pass;
    const result = {
      verdict: pass ? 'PASS' : 'FAIL',
      check: 'local-url',
      targetSha256,
      httpStatus,
      finalPath,
      originMatched,
      authState,
      domVisible,
      expectedTextFound,
      consoleErrorCount,
      pageErrorCount,
      channel: usedChannel,
      surface: surface ? surface.id : null,
      contractVersion: surface ? surface.contractVersion : null,
      contractChecks,
      sessionMode,
      sessionEvidence,
      screenshot: screenshotPath,
      profileDirConfigured: sessionMode !== 'anonymous',
      profileReused: Boolean(sessionMode !== 'anonymous' && authState === 'REUSE_VALID'),
      generations: 0,
    };
    emit(result);
    if (opts.out) {
      fs.mkdirSync(path.dirname(opts.out), { recursive: true });
      fs.writeFileSync(opts.out, JSON.stringify(result, null, 2) + '\n', 'utf8');
    }
    return pass ? 0 : 1;
  } finally {
    if (browser) await browser.close().catch(() => {});
    else if (ctx) await ctx.close().catch(() => {});
  }
}

async function main() {
  const argv = process.argv.slice(2);
  if (argv[0] === '--chat-ui-smoke') return chatUiSmoke(argv);
  let opts;
  try { opts = parseArgs(argv); }
  catch (e) { console.log(JSON.stringify({ verdict: 'USAGE', reason: e.message })); return 2; }
  if (opts.urlSmoke) return urlSmoke(opts);
  try {
    const result = await runAgent(opts);
    console.log(JSON.stringify({ verdict: result.verdict, run: result.run,
      generations: result.generations, evidence: result.evidence,
      suites: result.suites.map(s => ({ id: s.id, verdict: s.verdict, gen: s.generations || 0,
        reasons: s.reasons || [] })) }));
    if (result.verdict === 'BLOCKED_API') return 3;
    if (result.verdict === 'FAIL') return 1;
    if (result.verdict === 'USAGE') return 2;
    if (result.verdict === 'BLOCKED' || result.verdict === 'PARTIAL' || result.verdict === 'NOT_RUN') return 4;
    return 0;
  } catch (e) {
    console.log(JSON.stringify({ verdict: 'ERROR', reason: String(e.message || e).split('\n')[0].slice(0, 160) }));
    return 1;
  }
}

module.exports = { parseArgs, runAgent, defaultDeps, API_ROUTE, compareHistorical, faultSuiteDriver, routeOffline, chatUiSmoke, urlSmoke, installFaultDomObserver, faultLifecycleReasons };
if (require.main === module) {
  main().then(code => { process.exitCode = code; })
    .catch(e => { console.error(e.name + ': ' + e.message); process.exitCode = 1; });
}
