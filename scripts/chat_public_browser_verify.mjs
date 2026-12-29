// chat_public_browser_verify -- non-destructive /chat surface verifier.
// Accepts https://abandonwareai.kro.kr/chat and http://127.0.0.1:<port>/chat
// (unlike codex_browser_agent.js which is loopback-only). Opens a fresh
// incognito context, then checks: HTTP 200 navigation, zero console/page
// errors, zero same-origin >=400 asset responses, DOM readiness
// (#chatForm, #messageInput, #sendBtn), and served-asset freshness proven by
// SHA-256 of live /js/chat.js + /css/*.css bytes against --boot-jar entries
// (BOOT-INF/classes/static/...) or --expected-js-sha / --expected-css-sha.
// Report JSON (redacted: no query strings, tokens, or answer text) is written
// under var/chat-browser-verify/<run>/report.json. --with-chat-smoke sends a
// chat ONLY when explicitly requested.
// Exit: 0 PASS, 3 FAIL/ERROR, 2 usage.
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import zlib from 'node:zlib';

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const REPORT_ROOT = path.join(ROOT, 'var', 'chat-browser-verify');
const PUBLIC_HOST = 'abandonwareai.kro.kr';
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]', '::1']);
const HEX64 = /^[a-f0-9]{64}$/i;
const ASSET_RE = /^\/(?:js|css)\/[A-Za-z0-9_.~/-]+\.(?:js|css)$/;
const BUILD_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const MAX_JAR_BYTES = 512 * 1024 * 1024;
const MAX_ASSET_BYTES = 32 * 1024 * 1024;

const LOGIN_REDIRECT_RE = /^\/(?:login|signin|sign-in|auth\/login)(?:\/|$)/i;
const ALLOWED_CHANNELS = new Set(['chrome', 'msedge']);

function assertVarDescendant(raw, label, { requireJson = false } = {}) {
  if (typeof raw !== 'string' || !raw.trim()) throw new Error('invalid_' + label);
  const parts = raw.replace(/\\/g, '/').split('/');
  if (parts.includes('..')) throw new Error('invalid_' + label);
  const varRoot = path.resolve(ROOT, 'var');
  const resolved = path.resolve(ROOT, raw);
  const rel = path.relative(varRoot, resolved);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) throw new Error('invalid_' + label);
  if (requireJson && !resolved.toLowerCase().endsWith('.json')) throw new Error('invalid_' + label);
  let cur = varRoot;
  for (const seg of rel.split(path.sep)) {
    cur = path.join(cur, seg);
    if (fs.existsSync(cur) && fs.lstatSync(cur).isSymbolicLink()) throw new Error('invalid_' + label);
  }
  return resolved;
}

function validateCdpUrl(raw) {
  if (typeof raw !== 'string' || !raw.trim() || /[\s\\]/.test(raw)) throw new Error('invalid_cdp_url');
  let u;
  try { u = new URL(raw); } catch { throw new Error('invalid_cdp_url'); }
  if (u.protocol !== 'http:' || !LOOPBACK_HOSTS.has(u.hostname) || !u.port
      || u.username || u.password || u.pathname !== '/' || u.search || u.hash) {
    throw new Error('invalid_cdp_url');
  }
  return u.origin;
}

export function parseArgs(argv) {
  const a = { url: null, out: null, screenshot: false, chatSmoke: false, requireExecutionTrace: true,
    requireHealthOk: true, allowHealthWarn: false, verifyModals: true,
    traceLiveModel: null, userDataDir: null, storageState: null, cdpUrl: null, browserChannel: null,
    requireOperatorAuth: false,
    bootJar: null, expectedJsSha: null, expectedCssSha: null, expectedAssetShas: {},
    expectedBuildId: null, timeoutMs: 30000, smokeTimeoutMs: 90000 };
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k === '--url') a.url = argv[++i];
    else if (k === '--out') a.out = argv[++i];
    else if (k === '--screenshot') a.screenshot = true;
    else if (k === '--with-chat-smoke') a.chatSmoke = true;
    else if (k === '--allow-health-warn') a.allowHealthWarn = true;
    else if (k === '--skip-health-gate') a.requireHealthOk = false;
    else if (k === '--skip-modals') a.verifyModals = false;
    else if (k === '--verify-modals') a.verifyModals = true;
    else if (k === '--trace-live-model') a.traceLiveModel = argv[++i];
    else if (k === '--user-data-dir') a.userDataDir = argv[++i];
    else if (k === '--storage-state') a.storageState = argv[++i];
    else if (k === '--cdp-url') a.cdpUrl = argv[++i];
    else if (k === '--browser-channel') a.browserChannel = argv[++i];
    else if (k === '--require-operator-auth') a.requireOperatorAuth = true;
    else if (k === '--boot-jar') a.bootJar = argv[++i];
    else if (k === '--expected-js-sha') a.expectedJsSha = argv[++i];
    else if (k === '--expected-css-sha') a.expectedCssSha = argv[++i];
    else if (k === '--expected-asset-sha') {
      const raw = String(argv[++i] || '');
      const eq = raw.indexOf('=');
      if (eq <= 0 || !HEX64.test(raw.slice(eq + 1))) throw new Error('invalid_--expected-asset-sha');
      const p = raw.slice(0, eq).startsWith('/') ? raw.slice(0, eq) : '/' + raw.slice(0, eq);
      a.expectedAssetShas[p] = raw.slice(eq + 1).toLowerCase();
    }
    else if (k === '--expected-build-id') a.expectedBuildId = argv[++i];
    else if (k === '--timeout-ms') a.timeoutMs = Number(argv[++i]);
    else if (k === '--smoke-timeout-ms') a.smokeTimeoutMs = Number(argv[++i]);
    else throw new Error('unknown_arg:' + k);
  }
  if (!a.url) throw new Error('missing_--url');
  if (!a.out) throw new Error('missing_--out');
  a.target = validateTarget(a.url);
  a.outPath = validateOutPath(a.out);
  if (a.userDataDir != null) a.userDataDir = assertVarDescendant(a.userDataDir, 'user_data_dir');
  if (a.storageState != null) a.storageState = assertVarDescendant(a.storageState, 'storage_state', { requireJson: true });
  if (a.cdpUrl != null) a.cdpUrl = validateCdpUrl(a.cdpUrl);
  if (a.browserChannel != null && !ALLOWED_CHANNELS.has(a.browserChannel)) throw new Error('invalid_browser_channel');
  const sessionModes = [a.userDataDir, a.storageState, a.cdpUrl].filter(Boolean).length;
  if (sessionModes > 1) throw new Error('session_option_conflict');
  if (a.requireOperatorAuth && sessionModes !== 1) throw new Error('operator_auth_not_configured');
  if (a.expectedJsSha != null && !HEX64.test(a.expectedJsSha)) throw new Error('invalid_--expected-js-sha');
  if (a.expectedCssSha != null && !HEX64.test(a.expectedCssSha)) throw new Error('invalid_--expected-css-sha');
  if (a.expectedBuildId != null && !BUILD_ID_RE.test(a.expectedBuildId)) throw new Error('invalid_--expected-build-id');
  if (a.traceLiveModel != null && !/^chatgpt-oauth:[A-Za-z0-9._-]{1,96}$/.test(a.traceLiveModel))
    throw new Error('invalid_--trace-live-model');
  if (a.traceLiveModel && a.chatSmoke) throw new Error('conflicting_chat_verification_modes');
  if (a.bootJar != null) a.bootJarPath = validateBootJar(a.bootJar);
  if (!Number.isFinite(a.timeoutMs) || a.timeoutMs < 1000 || a.timeoutMs > 120000) throw new Error('invalid_--timeout-ms');
  if (!Number.isFinite(a.smokeTimeoutMs) || a.smokeTimeoutMs < 1000 || a.smokeTimeoutMs > 300000) throw new Error('invalid_--smoke-timeout-ms');
  return a;
}

export function validateTarget(raw) {
  let u;
  try { u = new URL(raw); } catch { throw new Error('url_scope_invalid'); }
  const isPublic = u.protocol === 'https:' && u.hostname === PUBLIC_HOST;
  const isLoopback = u.protocol === 'http:' && LOOPBACK_HOSTS.has(u.hostname);
  if ((!isPublic && !isLoopback) || u.username || u.password || u.hash) throw new Error('url_scope_invalid');
  if (!/^\/chat\/?$/.test(u.pathname)) throw new Error('url_scope_invalid');
  return { href: u.href, origin: u.origin, pathname: '/chat', scope: isPublic ? 'public' : 'loopback' };
}

export function validateOutPath(raw) {
  const resolved = path.resolve(ROOT, raw);
  const rel = path.relative(REPORT_ROOT, resolved);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel) || !resolved.toLowerCase().endsWith('.json'))
    throw new Error('out_scope_invalid');
  return resolved;
}

export function validateBootJar(raw) {
  const resolved = path.resolve(ROOT, raw);
  const rel = path.relative(ROOT, resolved);
  if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) throw new Error('boot_jar_scope_invalid');
  const stat = fs.statSync(resolved);
  if (!stat.isFile() || stat.size > MAX_JAR_BYTES || !resolved.toLowerCase().endsWith('.jar'))
    throw new Error('boot_jar_scope_invalid');
  return resolved;
}

export function sha256(buf) { return crypto.createHash('sha256').update(buf).digest('hex'); }

// Minimal read-only ZIP view for Spring Boot jars (central directory scan).
export function readZipEntries(buf) {
  let eocd = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 22 - 0xffff); i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error('zip_eocd_missing');
  const count = buf.readUInt16LE(eocd + 10);
  let off = buf.readUInt32LE(eocd + 16);
  const entries = new Map();
  for (let n = 0; n < count; n++) {
    if (off + 46 > buf.length || buf.readUInt32LE(off) !== 0x02014b50) throw new Error('zip_cdir_bad');
    const nameLen = buf.readUInt16LE(off + 28);
    const name = buf.toString('utf8', off + 46, off + 46 + nameLen);
    entries.set(name, { method: buf.readUInt16LE(off + 10), compSize: buf.readUInt32LE(off + 20),
      local: buf.readUInt32LE(off + 42) });
    off += 46 + nameLen + buf.readUInt16LE(off + 30) + buf.readUInt16LE(off + 32);
  }
  return { buf, entries };
}

export function zipEntryBytes(zip, name) {
  const e = zip.entries.get(name);
  if (!e) return null;
  const nameLen = zip.buf.readUInt16LE(e.local + 26);
  const extraLen = zip.buf.readUInt16LE(e.local + 28);
  const raw = zip.buf.subarray(e.local + 30 + nameLen + extraLen, e.local + 30 + nameLen + extraLen + e.compSize);
  if (e.method === 0) return Buffer.from(raw);
  if (e.method === 8) return zlib.inflateRawSync(raw);
  throw new Error('zip_method_unsupported:' + e.method);
}

// Expected asset shas from a boot jar: BOOT-INF/classes/static/{js,css}/**.
export function expectedAssetsFromJar(jarPath, design = {}) {
  const zip = readZipEntries(fs.readFileSync(jarPath));
  const props = zipEntryBytes(zip, 'BOOT-INF/classes/git.properties')?.toString('utf8') || '';
  const pins = props.match(/^awx\.design\.introSha256=.*$/gm) || [];
  if (pins.length) {
    const html = zipEntryBytes(zip, 'BOOT-INF/classes/templates/chat-ui.html');
    if (!html || pins.length !== 1 || pins[0] !== 'awx.design.introSha256=' + sha256(html))
      throw new Error('design_intro_pin_invalid');
    const blocks = html.toString('utf8').match(/<details class="rag-intro__details">[\s\S]*?<\/details>/g);
    if (blocks?.length !== 1) throw new Error('design_intro_scope_invalid');
    design.intro = { html: blocks[0], sha256: sha256(html) };
  }
  const map = new Map();
  for (const name of zip.entries.keys()) {
    const m = name.match(/^BOOT-INF\/classes\/static\/(js\/.+\.js|css\/.+\.css)$/);
    if (!m) continue;
    map.set('/' + m[1], sha256(zipEntryBytes(zip, name)));
  }
  return map;
}

export function loadChromium() {
  const req = createRequire(import.meta.url);
  for (const cand of ['playwright', 'playwright-core',
    path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core')]) {
    try { const pw = req(cand); if (pw && pw.chromium) return pw.chromium; } catch { /* next */ }
  }
  throw new Error('playwright_unavailable');
}

// Drop query strings, credentials, and token-shaped params from free text.
export function redact(text, max = 200) {
  return String(text == null ? '' : text)
    .replace(/https?:\/\/[^\s"'<>)\]]+/g, s => { try { const u = new URL(s); return u.origin + u.pathname; } catch { return '<url>'; } })
    .replace(/([?&](?:token|key|sig|signature|auth|code|secret|password)=)[^\s&"'<>]+/gi, '$1<redacted>')
    .replace(/\bBearer\s+[A-Za-z0-9._~-]+/g, 'Bearer <redacted>')
    .slice(0, max);
}

function newReport(target) {
  return { schema: 'awx.chat-public-browser-verify.v1', checkedUtc: new Date().toISOString(),
    url: target.origin + target.pathname, scope: target.scope, verdict: 'FAIL', exitCode: 3,
    navigation: { httpStatus: null, finalPath: null, loadMs: null, htmlSha256: null },
    operatorAuth: { status: 'NOT_RUN', reason: 'existing-browser-profile-required' },
    dom: { chatForm: false, composerInput: false, sendButton: false, enabled: {},
      healthPill: { exists: false, status: null, text: null } },
    modals: null,
    console: { errorCount: 0, pageErrorCount: 0, errors: [] },
    assets: { failedCount: 0, failed: [] },
    freshness: { mode: 'none', probed: [], fresh: null },
    heartbeat: { httpStatus: null, statusBand: null, runtimeRelease: null, expectedBuildId: null, match: null },
    screenshot: null, chatSmoke: { attempted: false }, errors: [] };
}

function freshnessExpectations(opts) {
  const map = new Map();
  if (opts.bootJarPath) {
    const design = {};
    for (const [k, v] of expectedAssetsFromJar(opts.bootJarPath, design)) map.set(k, v);
    return { map, mode: 'boot-jar', design };
  }
  if (opts.expectedJsSha) map.set('/js/chat.js', opts.expectedJsSha.toLowerCase());
  if (opts.expectedCssSha) map.set('/css/chat-style.css', opts.expectedCssSha.toLowerCase());
  if (opts.expectedAssetShas && typeof opts.expectedAssetShas === 'object') {
    for (const [k, v] of Object.entries(opts.expectedAssetShas)) {
      if (typeof v === 'string' && HEX64.test(v)) map.set(k, v.toLowerCase());
    }
  }
  return { map, mode: map.size ? 'expected-sha' : 'none' };
}

// Served-asset sha compare: pure classification, no browser/URL needed.
export function compareServedAssetSha(actualSha, expectedSha) {
  if (!expectedSha) return 'NO_EXPECTATION';
  return actualSha === expectedSha ? 'FRESH' : 'STALE';
}

async function probeAssets(urls, observed, expected, report) {
  for (const href of urls) {
    const p = new URL(href).pathname;
    const res = observed.get(href);
    const row = { path: p, httpStatus: null, sha256: null, expected: expected.map.get(p) || null,
      source: res ? 'navigation' : null, result: 'NOT_LOADED' };
    report.freshness.probed.push(row);
    if (!res) continue;
    try {
      row.httpStatus = res.status();
      if (res.status() !== 200) { row.result = 'HTTP_' + res.status(); }
      else {
        const body = await res.body();
        if (body.length > MAX_ASSET_BYTES) { row.result = 'TOO_LARGE'; }
        else {
          row.sha256 = sha256(body);
          row.result = compareServedAssetSha(row.sha256, row.expected);
        }
      }
    } catch (e) { row.result = 'TRANSPORT_ERROR'; report.errors.push('asset:' + p + ':' + redact(e.message, 80)); }
  }
}

const AUTH_COOKIE_RE = /^(?:JSESSIONID|SESSION|__Host-session|operator_session|admin_session|remember-me)$/i;
const LOOPBACK_OPERATOR_PROBE = '/api/chatgpt-oauth/recovery';

function explicitOperatorIdentity(parsed) {
  if (!parsed || typeof parsed !== 'object') return false;
  if (parsed.authenticated === false || parsed.operatorAuthenticated === false) return false;
  if (parsed.authenticated === true || parsed.operatorAuthenticated === true || parsed.admin === true) return true;
  if (typeof parsed.principal === 'string' && parsed.principal.trim()) return true;
  if (typeof parsed.username === 'string' && parsed.username.trim()) return true;
  return false;
}

async function probeOperatorIdentity(ctx, page, origin, navResp, allowLoopbackProbe) {
  let domObserved = false;
  try {
    domObserved = await page.evaluate(() => Boolean(
      document.body?.dataset?.operatorAuthenticated === 'true'
      || document.querySelector('meta[name="operator-authenticated"]')?.getAttribute('content') === 'true'
    ));
  } catch { domObserved = false; }
  if (domObserved) return { serverObserved: true, reauthRequired: false, probePath: 'dom-meta' };
  const hdrAuth = navResp && typeof navResp.headers === 'function'
    ? String((navResp.headers() || {})['x-operator-authenticated'] || '').toLowerCase() === 'true'
    : false;
  if (hdrAuth) return { serverObserved: true, reauthRequired: false, probePath: 'response-header' };
  if (!ctx?.request || typeof ctx.request.get !== 'function') {
    return { serverObserved: false, reauthRequired: false, probePath: null };
  }
  const probePaths = ['/api/auth/session', '/api/diagnostics/display'];
  if (allowLoopbackProbe) probePaths.push(LOOPBACK_OPERATOR_PROBE);
  for (const probePath of probePaths) {
    try {
      const probe = await ctx.request.get(origin + probePath, {
        headers: { 'cache-control': 'no-cache' },
        maxRedirects: 0,
        failOnStatusCode: false,
        timeout: 8000,
      });
      const status = probe.status();
      if (status === 401 || status === 403 || status === 429 || (status >= 300 && status < 400)) {
        return { serverObserved: false, reauthRequired: true, authHold: status === 429, probePath };
      }
      if (status !== 200) continue;
      const bodyText = ((await probe.body?.()) || Buffer.alloc(0)).toString('utf8').trim();
      let parsed = null;
      try { parsed = bodyText ? JSON.parse(bodyText) : null; } catch { parsed = null; }
      if (parsed && typeof parsed === 'object') {
        if (parsed.authenticated === false || parsed.operatorAuthenticated === false) {
          return { serverObserved: false, reauthRequired: true, authHold: false, probePath };
        }
        const observed = probePath === LOOPBACK_OPERATOR_PROBE
          ? parsed.schemaVersion === 'awx.chatgpt-oauth.recovery-operation.v1' && typeof parsed.canStart === 'boolean'
          : explicitOperatorIdentity(parsed);
        if (observed) {
          return { serverObserved: true, reauthRequired: false, authHold: false, probePath };
        }
      }
    } catch { /* probe unavailable */ }
  }
  return { serverObserved: false, reauthRequired: false, authHold: false, probePath: null };
}

async function probeHeartbeat(ctx, origin, expectedBuildId, report, opts = {}) {
  const hb = report.heartbeat;
  hb.expectedBuildId = expectedBuildId || null;
  try {
    const resp = await ctx.request.get(origin + '/api/chat/ui-heartbeat', {
      headers: { 'cache-control': 'no-cache' }, timeout: 10000,
    });
    hb.httpStatus = resp.status();
    if (hb.httpStatus === 200) {
      const json = JSON.parse((await resp.body()).toString('utf8'));
      hb.statusBand = json && typeof json.statusBand === 'string' ? json.statusBand : null;
      const rel = json && json.runtimeRelease && typeof json.runtimeRelease === 'object' ? json.runtimeRelease : null;
      hb.runtimeRelease = rel ? {
        buildId: rel.buildId || null,
        tag: rel.tag || null,
        classpathKind: rel.classpathKind || null,
      } : null;
    }
  } catch (e) {
    hb.error = redact(e && e.message, 80);
  }
  if (expectedBuildId) {
    const observed = hb.runtimeRelease && hb.runtimeRelease.buildId;
    hb.match = Boolean(hb.httpStatus === 200 && observed && observed === expectedBuildId);
    if (!hb.match) {
      report.errors.push(`heartbeat_build_mismatch:expected=${expectedBuildId}:got=${observed || 'absent'}`);
    }
  } else {
    hb.match = hb.httpStatus === 200 ? 'OBSERVED_NO_EXPECTATION' : 'NOT_AVAILABLE';
  }
  const warnBlocked = hb.httpStatus === 200 && hb.statusBand && hb.statusBand !== 'OK' && !opts.allowHealthWarn;
  const requiredMissing = Boolean(opts.requireHealthOk) && (hb.httpStatus !== 200 || (hb.statusBand !== 'OK' && !(opts.allowHealthWarn && hb.statusBand === 'WARN')));
  if (warnBlocked || requiredMissing) {
    report.errors.push('heartbeat_not_ok:' + (hb.statusBand || hb.httpStatus || 'unreachable'));
  }
}

const ASSISTANT_ANSWERS = '#chatWindow .message.assistant';
const ANSWER_TRACE_PANEL = 'xpath=following-sibling::*['
  + 'contains(concat(" ",normalize-space(@class)," ")," message ") or @data-chat-mechanism]'
  + '[1][self::details[@data-chat-mechanism]]';
const ANSWER_TRACE_RECEIPT = '[data-chat-execution-trace]:not(summary, summary *)';

export async function inspectAnswerTrace(answer) {
  const owner = await answer.evaluate(node => {
    let panelCount = 0;
    let open = false;
    for (let sibling = node.nextElementSibling; sibling && !sibling.matches('.message'); sibling = sibling.nextElementSibling) {
      if (!sibling.matches('[data-chat-mechanism]')) continue;
      panelCount += 1;
      open = sibling.matches('details') && sibling.open;
    }
    return { panelCount, open: panelCount === 1 && open, traceTurnId: node.dataset.answerTraceTurnId };
  });
  const panel = answer.locator(ANSWER_TRACE_PANEL);
  const receipt = panel.locator(ANSWER_TRACE_RECEIPT);
  const receiptCount = await receipt.count();
  return { ...owner, panel, heading: panel.locator(':scope > summary'), receipt,
    receiptCount, receiptVisible: receiptCount === 1 && await receipt.isVisible() };
}

async function runChatSmoke(page, report, timeout, opts = {}) {
  const smoke = report.chatSmoke = { attempted: true, sent: false, signal: null, traceVerified: null };
  try {
    const send = page.locator('#sendBtn');
    const selector = ASSISTANT_ANSWERS + '[data-stream-started-at]';
    const before = await page.locator(selector).count();
    await page.locator('#messageInput').fill('ping');
    const enabled = await page.waitForFunction(() => document.querySelector('#sendBtn')?.disabled === false,
      null, { timeout: Math.min(timeout, 2000) }).then(() => true, () => false);
    if (!enabled) { smoke.reason = 'send-disabled'; return; }
    await send.click();
    smoke.sent = true;
    await page.waitForFunction(({ selector, before }) => {
      const turn = document.querySelectorAll(selector)[before];
      return turn?.dataset.state === 'ready' && !!turn.dataset.ariaText?.trim() && !turn.dataset.failureKind;
    }, { selector, before }, { timeout });
    smoke.signal = 'answer-rendered';
    if (opts.requireExecutionTrace !== false) {
      const turn = page.locator(selector).nth(before);
      const trace = await inspectAnswerTrace(turn);
      smoke.traceVerified = false;
      if (trace.panelCount !== 1 || trace.receiptCount !== 1) {
        report.errors.push('chat_smoke_trace_missing');
      } else if (!trace.open || !trace.receiptVisible) {
        report.errors.push('chat_smoke_trace_not_default_open');
      } else {
        const text = (await trace.receipt.textContent()).trim();
        await clickTraceFixture(trace.heading, 'smoke');
        const closed = await inspectAnswerTrace(turn);
        await clickTraceFixture(trace.heading, 'smoke');
        const reopened = await inspectAnswerTrace(turn);
        smoke.traceVerified = Boolean(text) && closed.panelCount === 1 && closed.receiptCount === 1
          && !closed.open && !closed.receiptVisible && reopened.panelCount === 1
          && reopened.open && reopened.receiptVisible && (await reopened.receipt.textContent()).trim() === text;
        if (!smoke.traceVerified) report.errors.push('chat_smoke_trace_disclosure_failed');
      }
    }
  } catch (e) { smoke.reason = redact(e.message, 80); }
}

async function verifyModalDisclosure(page, report) {
  const modals = report.modals = { historyOpenClose: 'SKIPPED', modelBrowserOpenClose: 'SKIPPED' };
  const testDialog = async (triggerSel, dialogSel, name) => {
    const trig = page.locator(triggerSel);
    if (!await trig.count() || !await trig.isVisible()) return 'MISSING';
    await trig.click({ timeout: 4000 });
    const isOpen = await page.locator(`${dialogSel}[open]`).count() === 1
      && await page.evaluate(s => Boolean(document.querySelector(s)?.open), dialogSel);
    if (!isOpen) return 'FAIL';
    await page.keyboard.press('Escape');
    const closedEsc = await page.locator(`${dialogSel}[open]`).count() === 0;
    const focused = await page.evaluate(id => document.activeElement?.id === id, triggerSel.replace('#', ''));
    const closeBtn = page.locator(`${dialogSel} form[method="dialog"] button`);
    if (await closeBtn.count()) {
      await trig.click({ timeout: 4000 });
      if (await page.locator(`${dialogSel}[open]`).count() !== 1) return 'FAIL';
      await closeBtn.first().click({ timeout: 4000 });
      if (await page.locator(`${dialogSel}[open]`).count() !== 0) return 'FAIL';
    }
    return closedEsc && focused ? 'PASS' : 'FAIL';
  };
  try {
    modals.historyOpenClose = await testDialog('#historyTrigger', '#historyPanel', 'history');
    if (modals.historyOpenClose !== 'PASS') report.errors.push('modal_disclosure_failed:history');
    const mb = await testDialog('#modelBrowserTrigger', '#modelBrowser', 'modelBrowser');
    if (mb !== 'MISSING') {
      modals.modelBrowserOpenClose = mb;
      if (mb !== 'PASS') report.errors.push('modal_disclosure_failed:modelBrowser');
    }
  } catch (e) {
    modals.error = redact(e && e.message, 80);
    report.errors.push('modal_disclosure_failed:exception');
  }
}

export async function verifyExecutionTraceDisclosure(page) {
  const transcript = '#chatWindow';
  const marker = 'executionTraceVerificationPanel';
  const markerAttr = 'data-execution-trace-verification-panel';
  for (const width of [1200, 390]) {
    await page.setViewportSize({ width, height: 900 });
    const association = await page.evaluate(markerKey => {
      const root = document.getElementById('chatWindow');
      const ui = window.AwxChatTraceUi;
      if (!root || !ui) return { ok: false, answers: 0, panels: 0, counts: [], unique: false };
      const before = new Set(root.children);
      const answers = [];
      for (const [index, model] of ['release-check-first', 'release-check-second'].entries()) {
        const answer = document.createElement('div');
        answer.className = 'message assistant';
        answer.dataset.state = 'ready';
        answer.dataset.speaker = 'assistant';
        answer.dataset.executionFixture = String(index);
        answer.textContent = 'Synthetic verification answer ' + (index + 1);
        root.append(answer);
        ui.upsertSummary(answer, { executionTrace: { facts: {
          observedModel: model, serverElapsedMs: index + 1,
          ...(index === 0 ? { 'executionMode.effective': 'STRIKE' } : { fallbackCount: 1 })
        } } }, { restored: true });
        answers.push(answer);
      }
      for (const node of [...root.children]) {
        if (!before.has(node) && !node.matches('[data-execution-fixture]')) node.dataset.executionTraceVerificationOwned = '';
      }
      const panels = new Set();
      const counts = [];
      let associated = 0;
      let exactOne = true;
      let unique = true;
      for (const answer of answers) {
        const owned = [];
        for (let node = answer.nextElementSibling; node && !node.matches('.message'); node = node.nextElementSibling) {
          if (node.matches('[data-chat-mechanism]')) owned.push(node);
        }
        counts.push(owned.length);
        if (owned.length !== 1) { exactOne = false; continue; }
        const panel = owned[0];
        if (panels.has(panel)) unique = false;
        panels.add(panel);
        panel.dataset[markerKey] = answer.dataset.executionFixture;
        associated += 1;
      }
      return { ok: answers.length === 2 && associated === 2 && exactOne && unique,
        answers: answers.length, panels: associated, counts, unique };
    }, marker);
    let passed = true;
    let cleaned = false;
    try {
      if (!association.ok) passed = false;
      else {
        for (const [index, model] of ['release-check-first', 'release-check-second'].entries()) {
          const panel = page.locator(transcript + ' [' + markerAttr + '="' + index + '"]');
          const heading = panel.locator(':scope > summary');
          const receipt = panel.locator('[data-chat-execution-trace]');
          if (!await heading.isVisible() || await receipt.isVisible()) { passed = false; break; }
          const expectedBadge = index === 0 ? '빠른 경로' : '모델 폴백 1회';
          if (!(await heading.textContent()).includes(expectedBadge)) { passed = false; break; }
          await clickTraceFixture(heading, width);
          if (!await receipt.isVisible() || !(await receipt.textContent()).includes(model)) { passed = false; break; }
          if ((await receipt.textContent()).includes(index === 0 ? 'release-check-second' : 'release-check-first')) { passed = false; break; }
          const fits = await panel.evaluate(node => node.scrollWidth <= node.clientWidth + 2);
          if (!fits) { passed = false; break; }
          await clickTraceFixture(heading, width);
          if (await receipt.isVisible()) { passed = false; break; }
        }
      }
    } finally {
      cleaned = await page.evaluate(() => {
        const root = document.getElementById('chatWindow');
        if (!root) return true;
        for (const node of [...root.querySelectorAll('[data-execution-trace-verification-owned]')]) node.remove();
        for (const answer of [...root.querySelectorAll('[data-execution-fixture]')]) answer.remove();
        return !root.querySelector('[data-execution-fixture], [data-execution-trace-verification-panel], [data-execution-trace-verification-owned]');
      }).catch(() => false);
    }
    if (!passed || !cleaned) return false;
  }
  return true;
}

async function clickTraceFixture(heading, width) {
  try { await heading.click({ timeout: 4000 }); }
  catch {
    const state = await heading.evaluate(node => {
      const r = node.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      const target = hit?.closest('[id]');
      return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height),
        hit?.tagName || 'none', target?.id || 'none'].join(',');
    }, null, { timeout: 1000 }).catch(() => 'answer-detached');
    throw new Error('execution-trace-click:' + width + ':' + state);
  }
}

export async function selectTraceModel(page, model) {
  const { selectModel, bareModelId } = createRequire(import.meta.url)('./browser_model_select.js');
  const dialog = page.locator('#modelBrowser');
  if (!await dialog.count()) {
    await selectModel(page, model);
    return;
  }
  const trigger = page.locator('#modelBrowserTrigger');
  await trigger.click();
  await dialog.locator('[data-model-search]').fill(bareModelId(model));
  await dialog.locator('.model-choice-select[data-model-id=' + JSON.stringify(model) + ']').click();
  if (!await dialog.isVisible()) await trigger.click();
  const strategy = page.locator('#chatStrategyTrigger');
  if (await strategy.getAttribute('aria-expanded') !== 'true') await strategy.click();
  await page.locator('#modelSelectionMode').selectOption('strict');
  await dialog.locator('[data-model-close]').click();
}

export function finalTracePayloads(body) {
  const stream = body.replace(/\r\n?/g, '\n').split('\n\n');
  const payloads = [];
  for (const block of stream.slice(0, -1)) {
    const lines = block.split('\n');
    if (!lines.some(line => /^event: ?final\s*$/.test(line))) continue;
    const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5));
    let final;
    try { final = JSON.parse(data.join('\n')); } catch { continue; }
    if (final?.type !== 'final') continue;
    payloads.push(final);
  }
  return payloads;
}

export function finalTraceSignals(body) {
  const signals = { finalEvents: 0, executionTrace: false, facts: false, observedFact: false };
  for (const final of finalTracePayloads(body)) {
    signals.finalEvents += 1;
    signals.executionTrace = Object.hasOwn(final, 'executionTrace');
    const facts = final.executionTrace?.facts;
    signals.facts = Boolean(facts && typeof facts === 'object' && !Array.isArray(facts));
    signals.observedFact = signals.facts
      && (typeof facts.ragUsed === 'boolean' || Number.isFinite(facts.serverElapsedMs));
  }
  return signals;
}

export function traceDefaultOpenExpected({ restored = false } = {}) {
  return !restored;
}

// Independent wire expectation for the attention class and badges.
function traceReceiptScope(row) {
  const kind = [row.receiptScope, row.receiptKind, row.countScope, row.requestCountScope]
    .find(v => typeof v === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$/.test(v))?.toLowerCase() || '';
  if (kind.includes('method')) return 'method';
  if (kind.includes('wait')) return 'await';
  if (kind.includes('cache')) return 'cache';
  if (/native|codex/.test(kind)) return 'native';
  if (kind.includes('filter')) return 'filter';
  if (/single_response|provider_response|wire|http/.test(kind)) return 'provider';
  if (row.nativeMode || row.researchTaskHash) return 'native';
  if (row.cacheHit === true && row.clientAttemptObserved !== true) return 'cache';
  if (Object.hasOwn(row, 'clientAttemptObserved') || Object.hasOwn(row, 'providerReceiptObserved')) return 'provider';
  if (['waitedMs', 'timeoutMs', 'engine'].some(k => Object.hasOwn(row, k))) return 'await';
  return 'unknown';
}

function traceCount(value) {
  if (typeof value === 'string' && /^(0|[1-9][0-9]{0,6})$/.test(value)) value = Number(value);
  return Number.isSafeInteger(value) && value >= 0 && value <= 1000000 ? value : null;
}

export function traceAttentionExpected(trace) {
  const facts = trace?.facts || {};
  const release = facts['finalAnswer.releaseStatus'];
  if ((Number.isSafeInteger(facts.fallbackCount) && facts.fallbackCount > 0)
      || facts['answer.mode'] === 'FALLBACK_EVIDENCE' || facts['guard.degradedToEvidence'] === true
      || facts['finalAnswer.presentationHeld'] === true || facts['finalAnswer.releaseAllowed'] === false
      || ['HOLD', 'WITHHELD', 'REJECT'].includes(String(release).toUpperCase())
      || facts['rag.lineage.silentDrop'] === true) return true;

  let hit = traceCount(facts['prompt.webCount']) > 0 || traceCount(facts['prompt.citableEvidenceCount']) > 0;
  for (const row of Array.isArray(trace?.searches) ? trace.searches : []) {
    if (!row) continue;
    const scope = traceReceiptScope(row);
    if ((scope === 'provider' || scope === 'unknown')
        && /^(?:HTTP_5[0-9]{2}|HTTP_ERROR|ERROR|EXCEPTION|FAILED|FAILURE|TIMEOUT)$/.test(row.outcome || row.status || '')) return true;
    if (scope === 'method' && ['PROVIDER_ERROR', 'PARSE_ERROR', 'TRANSFORM_ERROR',
      'ITEM_MAPPING_ERROR', 'TIMEOUT_OR_BUDGET'].includes(row.failureReason)) return true;
    if (['provider', 'filter', 'cache'].includes(scope)) {
      const returned = traceCount(row.returnedCount) ?? traceCount(row.rawCount)
        ?? traceCount(row.rawSize) ?? traceCount(row.parsedCount);
      if (returned > 0 || traceCount(row.afterFilterCount) > 0) hit = true;
    }
  }
  if (!hit || traceCount(facts['finalAnswer.publicEvidenceCount']) !== 0) return false;
  const status = String(facts['finalAnswer.verificationStatus'] || '').toLowerCase();
  return status !== 'partial' && (release === 'UNVERIFIED'
    || ['pass', 'insufficient', 'unknown', 'fail_soft', 'rejected', 'inconsistent'].includes(status));
}

export function traceExecutionFactsMatch(facts, visibleLines) {
  const expected = [];
  if (facts?.observedModel) expected.push('실제 모델 ' + facts.observedModel);
  if (facts?.observedProvider) expected.push('응답 제공자 ' + facts.observedProvider);
  if (Number.isSafeInteger(facts?.serverElapsedMs) && facts.serverElapsedMs >= 0) {
    expected.push('서버에서 답변 준비까지 (ms) ' + facts.serverElapsedMs.toLocaleString('ko-KR'));
  }
  if (typeof facts?.ragUsed === 'boolean') {
    expected.push('웹·내부 검색 근거 사용 집계 ' + (facts.ragUsed ? '예' : '아니요'));
  }
  return expected.length > 0 && expected.every(line => visibleLines.includes(line));
}

async function identifyTraceAnswer(answer) {
  const { text, ...identity } = await answer.evaluate(node => ({
    text: node.dataset.ariaText || '', traceTurnId: node.dataset.answerTraceTurnId,
    messageId: node.dataset.turnId, sessionId: node.dataset.sessionId, state: node.dataset.state,
    failed: Boolean(node.dataset.failureKind)
  }));
  if (!text.trim() || identity.state !== 'ready' || identity.failed) throw new Error('trace-owning-answer-missing');
  return { ...identity, answerHash: sha256(text) };
}

async function traceReceiptHash(trace) {
  if (trace.panelCount !== 1 || !trace.open || !trace.receiptVisible) return null;
  const text = await trace.receipt.textContent();
  return text?.trim() ? sha256(text) : null;
}

function traceIsClosed(trace) {
  return trace.panelCount === 1 && trace.receiptCount === 1 && !trace.open && !trace.receiptVisible;
}

async function verifyPreviousTraces(captured) {
  for (const saved of captured) {
    const trace = await inspectAnswerTrace(saved.answer);
    const identity = await identifyTraceAnswer(saved.answer);
    if (identity.traceTurnId !== saved.traceTurnId || identity.answerHash !== saved.answerHash
        || await traceReceiptHash(trace) !== saved.receiptHash) {
      throw new Error('trace-previous-answer-changed');
    }
  }
}

async function verifyFreshTrace(answer, final, model, timeout, captured) {
  await answer.locator(ANSWER_TRACE_PANEL).locator(':scope > summary').waitFor({ state: 'visible', timeout })
    .catch(() => { throw new Error('trace-live-panel-count'); });
  const identity = await identifyTraceAnswer(answer);
  if (identity.traceTurnId !== String(final.traceTurnId)
      || captured.some(saved => saved.traceTurnId === identity.traceTurnId)) {
    throw new Error('trace-live-answer-binding');
  }

  const trace = await inspectAnswerTrace(answer);
  if (trace.panelCount !== 1 || trace.receiptCount !== 1) throw new Error('trace-live-panel-count');
  if (trace.open !== traceDefaultOpenExpected() || !trace.receiptVisible) throw new Error('trace-default-open-missing');
  const facts = final.executionTrace.facts;
  const attention = traceAttentionExpected(final.executionTrace);
  if (await trace.panel.evaluate(node => node.classList.contains('chat-mechanism-attention')) !== attention)
    throw new Error('trace-attention-mismatch');
  const { bareModelId } = createRequire(import.meta.url)('./browser_model_select.js');
  if (!facts.observedModel || bareModelId(facts.observedModel) !== bareModelId(model)
      || !['chatgpt_oauth', 'chatgpt-oauth'].includes(facts.observedProvider)) {
    throw new Error('trace-model-unobserved-or-mismatch');
  }
  const visibleLines = await trace.receipt.locator(':scope > dd > span:visible').allInnerTexts();
  if (!traceExecutionFactsMatch(facts, visibleLines)) throw new Error('trace-wire-ui-mismatch');
  const receiptHash = await traceReceiptHash(trace);

  await verifyPreviousTraces(captured);
  await clickTraceFixture(trace.heading, 'live');
  if (!traceIsClosed(await inspectAnswerTrace(answer))) throw new Error('trace-collapse-failed');
  await verifyPreviousTraces(captured);
  await clickTraceFixture(trace.heading, 'live');
  if (!receiptHash || await traceReceiptHash(await inspectAnswerTrace(answer)) !== receiptHash)
    throw new Error('trace-reopen-mismatch');
  const reopened = await identifyTraceAnswer(answer);
  if (reopened.traceTurnId !== identity.traceTurnId || reopened.answerHash !== identity.answerHash)
    throw new Error('trace-live-answer-binding');
  await verifyPreviousTraces(captured);
  return { ...identity, answer, receiptHash, attention, observedModel: facts.observedModel };
}

async function verifyLiveExecutionTrace(page, model, timeout, result) {
  await page.setViewportSize({ width: 1200, height: 900 });
  await selectTraceModel(page, model);
  const answers = page.locator(ASSISTANT_ANSWERS);
  const origin = new URL(page.url()).origin;
  const prompts = ['[devin-test] 검증용입니다. 파란색 채소 이름 두 개만 아주 짧게 답해주세요.',
    '[devin-test] 앞서 답한 이름 중 첫 번째만 쓰고 그 앞에 "둘째 답변"을 붙여 주세요.',
    '[devin-test] 앞서 고른 첫 번째 이름 하나만 다시 쓰고 끝에 "셋째 확인"을 붙여 주세요.'];
  if (prompts.length !== 3 || new Set(prompts).size !== prompts.length)
    throw new Error('trace-prompt-fixture-invalid');
  let permittedPrompt = null;
  let approvedRequest = null;
  await page.route(url => /^\/api\/chat\/(stream|sync)\/?$/.test(url.pathname), async route => {
    const request = route.request();
    if (request.method() !== 'POST') return route.continue();
    const url = new URL(request.url());
    const body = request.postDataJSON();
    if (!permittedPrompt || url.origin !== origin || url.pathname !== '/api/chat/stream'
        || body?.message !== permittedPrompt || body.model !== model
        || body.modelSelectionMode !== 'strict' || body.strictModelSelection !== true)
      return route.abort('blockedbyclient');
    permittedPrompt = null;
    approvedRequest = request;
    result.sent += 1;
    await route.continue();
  });
  const captured = [];
  let sessionId = null;
  for (const prompt of prompts) {
    const before = await answers.count();
    await page.locator('#messageInput').fill(prompt);
    permittedPrompt = prompt;
    approvedRequest = null;
    const [response] = await Promise.all([
      page.waitForResponse(candidate => approvedRequest && candidate.request() === approvedRequest, { timeout }),
      page.locator('#sendBtn').click()
    ]);
    const wire = { http: response.status(), eventStream: /^text\/event-stream\b/i.test(
      response.headers()['content-type'] || '') };
    result.wire.push(wire);
    if (wire.http !== 200 || !wire.eventStream) throw new Error('trace-stream-http');
    const body = await response.text();
    Object.assign(wire, finalTraceSignals(body));
    if (wire.finalEvents !== 1 || !wire.facts || !wire.observedFact)
      throw new Error('trace-stream-final-facts');
    const [final] = finalTracePayloads(body);
    if (!Number.isSafeInteger(final.sessionId) || final.sessionId <= 0
        || !Number.isSafeInteger(final.traceTurnId) || final.traceTurnId <= 0)
      throw new Error('trace-wire-identity-missing');
    sessionId ??= String(final.sessionId);
    if (sessionId !== String(final.sessionId)) throw new Error('trace-wire-session-changed');
    const saved = await verifyFreshTrace(answers.nth(before), final, model, timeout, captured);
    if (await answers.count() !== before + 1) throw new Error('trace-live-answer-count');
    if (captured.length) result.manualExpandedWithAutoOpen += 1;
    captured.push(saved);
    result.observedModels.push(saved.observedModel);
    result.defaultOpened += 1;
    if (!saved.attention) result.defaultOpenedWithoutAttention += 1;
    result.manualExpanded += 1;
  }
  result.autoOpenCoverage = 'OBSERVED';
  await verifyRestoredTraces(page, origin, sessionId, captured, result);
}

async function verifyRestoredTraces(page, origin, sessionId, captured, result) {
  await page.setViewportSize({ width: 390, height: 844 });
  const [historyResponse] = await Promise.all([
    page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.origin === origin && url.pathname === '/api/chat/sessions/' + sessionId
        && response.request().method() === 'GET';
    }, { timeout: 15000 }),
    page.reload({ waitUntil: 'load' })
  ]);
  if (historyResponse.status() !== 200) throw new Error('trace-mobile-history-http');
  const history = await historyResponse.json();
  const savedTurns = Array.isArray(history?.messages)
    ? history.messages.filter(row => row?.role === 'assistant').slice(-captured.length) : [];
  if (String(history?.id) !== sessionId || savedTurns.length !== captured.length
      || savedTurns.some(row => !Number.isSafeInteger(row.turnId) || row.turnId <= 0 || !row.executionTrace?.facts))
    throw new Error('trace-mobile-history-identity');
  const restoredIds = new Set();
  for (const [index, saved] of captured.entries()) {
    const turnId = String(savedTurns[index].turnId);
    const answers = page.locator(ASSISTANT_ANSWERS + '[data-turn-id="' + turnId + '"]');
    await answers.first().waitFor({ state: 'visible', timeout: 15000 });
    if (await answers.count() !== 1 || restoredIds.has(turnId)) throw new Error('trace-mobile-answer-binding');
    const answer = answers.first();
    await answer.locator(ANSWER_TRACE_PANEL).locator(':scope > summary').waitFor({ state: 'visible', timeout: 15000 });
    const restored = await identifyTraceAnswer(answer);
    if (restored.sessionId !== sessionId || (saved.messageId && restored.messageId !== saved.messageId)
        || (restored.traceTurnId && restored.traceTurnId !== saved.traceTurnId)) {
      throw new Error('trace-mobile-answer-binding');
    }
    restoredIds.add(turnId);
    const trace = await inspectAnswerTrace(answer);
    if (trace.open !== traceDefaultOpenExpected({ restored: true }) || !traceIsClosed(trace))
      throw new Error('trace-mobile-unexpected-default-open');
    await clickTraceFixture(trace.heading, 390);
    if (restored.answerHash !== saved.answerHash || await traceReceiptHash(await inspectAnswerTrace(answer)) !== saved.receiptHash)
      throw new Error('trace-mobile-history-mismatch');
    if (!await trace.panel.evaluate(node => node.scrollWidth <= node.clientWidth + 2))
      throw new Error('trace-mobile-layout-overflow');
    await clickTraceFixture(trace.heading, 390);
    if (!traceIsClosed(await inspectAnswerTrace(answer))) throw new Error('trace-mobile-collapse-failed');
    result.restoredAtMobileWidth += 1;
  }
}

export async function verifyChatPage(opts, deps = {}) {
  const chromium = deps.chromium || loadChromium();
  const report = newReport(opts.target);
  const expected = freshnessExpectations(opts);
  report.freshness.mode = expected.mode;
  const channel = opts.browserChannel || 'msedge';
  const sessionMode = opts.cdpUrl ? 'cdp' : opts.userDataDir ? 'persistent-profile' : opts.storageState ? 'storage-state' : null;
  let browser = null;
  let ctx = null;
  let closePageOnly = false;
  if (opts.cdpUrl) {
    browser = await chromium.connectOverCDP(opts.cdpUrl);
    const existing = typeof browser.contexts === 'function' ? browser.contexts() : [];
    ctx = existing[0] || await browser.newContext({ serviceWorkers: 'block' });
    closePageOnly = true;
  } else if (opts.userDataDir) {
    fs.mkdirSync(opts.userDataDir, { recursive: true });
    try { ctx = await chromium.launchPersistentContext(opts.userDataDir, { channel, headless: true, serviceWorkers: 'block' }); }
    catch { ctx = await chromium.launchPersistentContext(opts.userDataDir, { headless: true, serviceWorkers: 'block' }); }
  } else {
    try { browser = await chromium.launch({ channel, headless: true }); }
    catch { browser = await chromium.launch({ headless: true }); }
    ctx = await browser.newContext(opts.storageState
      ? { storageState: opts.storageState, serviceWorkers: 'block' }
      : { serviceWorkers: 'block' });
  }
  let page = null;
  try {
    page = await ctx.newPage();
    const observed = new Map();
    page.on('console', m => { if (m.type() === 'error') report.console.errors.push('console:' + redact(m.text())); });
    page.on('pageerror', e => report.console.errors.push('page:' + redact(e && e.message)));
    page.on('response', r => {
      try {
        const u = new URL(r.url());
        if (u.origin !== opts.target.origin) return;
        if (ASSET_RE.test(u.pathname) && ['script', 'stylesheet'].includes(r.request().resourceType())) {
          observed.set(u.href, r);
        }
        if (r.status() >= 400) report.assets.failed.push({ path: u.pathname, status: r.status() });
      } catch { /* non-URL */ }
    });
    page.on('requestfailed', r => {
      try {
        const u = new URL(r.url());
        if (u.origin === opts.target.origin && ASSET_RE.test(u.pathname))
          report.assets.failed.push({ path: u.pathname, status: null, reason: 'request-failed' });
      } catch { /* non-URL */ }
    });
    const t0 = Date.now();
    const resp = await page.goto(opts.target.href, { waitUntil: 'load', timeout: opts.timeoutMs });
    report.navigation.loadMs = Date.now() - t0;
    report.navigation.httpStatus = resp ? resp.status() : null;
    const final = new URL(page.url());
    report.navigation.finalPath = final.pathname;
    if (sessionMode) {
      if (report.navigation.httpStatus === 429) {
        report.operatorAuth = {
          status: 'AUTH_HOLD',
          mode: sessionMode,
          sessionReused: false,
          nonAdmin: true,
        };
        report.errors.push('navigation_http_429');
        report.verdict = 'FAIL';
        report.exitCode = 3;
        return report;
      }
      const originMismatch = final.origin !== opts.target.origin;
      const needsReauth = originMismatch || report.navigation.httpStatus === 401 || report.navigation.httpStatus === 403
        || LOGIN_REDIRECT_RE.test(final.pathname || '/');
      if (needsReauth) {
        report.operatorAuth = {
          status: 'REAUTH_REQUIRED',
          mode: sessionMode,
          sessionReused: true,
          nonAdmin: true,
        };
        report.errors.push(originMismatch ? 'operator_cross_origin_redirect' : 'operator_reauth_required');
        report.verdict = 'FAIL';
        report.exitCode = 3;
        return report;
      }
      let cookieNames = [];
      let cookieRead = false;
      if (typeof ctx.cookies === 'function') {
        try {
          cookieNames = (await ctx.cookies([opts.target.origin])).map(c => String(c?.name || '')).filter(Boolean);
          cookieRead = true;
        } catch { cookieRead = false; }
      }
      const sessionCookies = cookieNames.filter(name => AUTH_COOKIE_RE.test(name));
      const allowLoopbackProbe = opts.target.scope === 'loopback' && opts.requireOperatorAuth && sessionCookies.length > 0;
      const identity = await probeOperatorIdentity(ctx, page, opts.target.origin, resp, allowLoopbackProbe);
      const confirmed = Boolean(cookieRead && sessionCookies.length > 0 && identity.serverObserved);
      report.operatorAuth = {
        status: confirmed ? 'SESSION_REUSED' : (identity.authHold ? 'AUTH_HOLD' : (identity.reauthRequired ? 'REAUTH_REQUIRED' : 'UNAUTHENTICATED')),
        mode: sessionMode,
        sessionReused: confirmed,
        nonAdmin: true,
        cookieRead,
        cookieCount: cookieNames.length,
        sessionCookieCount: sessionCookies.length,
        serverObserved: identity.serverObserved,
      };
      if (opts.requireOperatorAuth && !confirmed) {
        report.errors.push(identity.authHold ? 'operator_auth_hold' : (identity.reauthRequired ? 'operator_reauth_required' : 'operator_auth_unverified'));
        report.verdict = 'FAIL';
        report.exitCode = 3;
        return report;
      }
    }
    if (report.navigation.httpStatus === 401 || report.navigation.httpStatus === 403 || report.navigation.httpStatus === 429) {
      report.errors.push('navigation_http_' + report.navigation.httpStatus);
      report.verdict = 'FAIL';
      report.exitCode = 3;
      return report;
    }
    if (report.navigation.httpStatus === 200 && final.origin === opts.target.origin
        && final.pathname === opts.target.pathname) {
      const html = await resp.body();
      if (html.length > 0 && html.length <= MAX_ASSET_BYTES) report.navigation.htmlSha256 = sha256(html);
    }
    await page.waitForSelector('#chatForm', { state: 'attached', timeout: Math.min(opts.timeoutMs, 15000) }).catch(() => null);
    report.dom = await page.evaluate(() => {
      const state = id => { const el = document.getElementById(id);
        return el ? { exists: true, visible: !!(el.offsetParent || el.getClientRects().length), disabled: !!el.disabled } : { exists: false, visible: false, disabled: null }; };
      const f = state('chatForm'), c = state('messageInput'), s = state('sendBtn');
      const hp = document.getElementById('healthStatus');
      return { chatForm: f.exists && f.visible, composerInput: c.exists && c.visible,
        sendButton: s.exists && s.visible, enabled: { chatForm: f.disabled === false || f.disabled == null,
        composerInput: c.disabled === false, sendButton: s.disabled === false },
        healthPill: hp ? { exists: true, status: hp.dataset?.status || null, text: (hp.textContent || '').trim().slice(0, 40) }
          : { exists: false, status: null, text: null } };
    });
    if (opts.requireHealthOk && !report.dom.healthPill.exists) {
      report.errors.push('health_pill_missing');
    }
    const domAssets = await page.evaluate(() => {
      const out = new Set();
      for (const el of document.querySelectorAll('script[src],link[rel="stylesheet"][href]')) {
        try { const u = new URL(el.src || el.href, location.href);
          if (u.origin === location.origin) out.add(u.href); } catch { /* skip */ }
      }
      return [...out];
    });
    const probes = domAssets.filter(href => ASSET_RE.test(new URL(href).pathname));
    const requiredAssets = ['/js/chat.js', '/css/chat-style.css'];
    const packagedPicker = expected.mode === 'boot-jar' && expected.map.has('/js/chat-model-picker.js');
    if (packagedPicker) requiredAssets.push('/js/chat-model-picker.js');
    if (opts.requireExecutionTrace) requiredAssets.push('/js/chat-trace-ui.js', '/js/chat-progress-view.js');
    for (const required of requiredAssets) {
      if (!probes.some(href => new URL(href).pathname === required)) probes.push(opts.target.origin + required);
    }
    await probeAssets(probes.sort(), observed, expected, report);
    if (packagedPicker) {
      for (const asset of ['/js/chat.js', '/js/chat-model-picker.js']) {
        const rows = report.freshness.probed.filter(row => row.path === asset);
        if (rows.length !== 1 || rows[0].result !== 'FRESH' || rows[0].httpStatus !== 200
            || rows[0].sha256 !== expected.map.get(asset)) {
          report.errors.push('packaged_chat_script_unverified:' + asset);
        }
      }
    }
    if (expected.mode === 'expected-sha' && opts.requireExecutionTrace) {
      const unverifiedTrace = requiredAssets
        .filter(p => !expected.map.has(p))
        .filter(p => report.freshness.probed.some(r => r.path === p && r.result === 'NO_EXPECTATION'));
      if (unverifiedTrace.length) {
        report.errors.push('freshness_expectation_gap:' + unverifiedTrace.map(p => p.split('/').pop()).join(','));
      }
    }
    await probeHeartbeat(ctx, opts.target.origin, opts.expectedBuildId, report, opts);
    if (expected.design?.intro) {
      const intro = expected.design.intro;
      const matched = await page.evaluate(html => {
        const actual = document.querySelectorAll('details.rag-intro__details');
        const reference = new DOMParser().parseFromString(html, 'text/html').body.firstElementChild;
        const summary = actual[0]?.querySelector(':scope > summary');
        if (actual.length !== 1 || !summary?.getClientRects().length || !actual[0].isEqualNode(reference))
          return false;
        const initial = actual[0].open;
        summary.click();
        const toggled = actual[0].open !== initial;
        summary.click();
        return toggled && actual[0].open === initial;
      }, intro.html);
      if (matched) report.dom.introSha256 = intro.sha256;
      else report.errors.push('design_intro_mismatch');
    }
    if (opts.verifyModals) await verifyModalDisclosure(page, report);
    if (opts.screenshot) {
      const shot = path.join(path.dirname(opts.outPath), 'screenshot.png');
      await page.screenshot({ path: shot, fullPage: false });
      const buf = fs.readFileSync(shot);
      report.screenshot = { path: path.relative(ROOT, shot).replace(/\\/g, '/'), sha256: sha256(buf), bytes: buf.length };
    }
    if (opts.chatSmoke) await runChatSmoke(page, report, opts.smokeTimeoutMs, opts);
    if (opts.requireExecutionTrace) {
      const passed = await verifyExecutionTraceDisclosure(page);
      report.executionTrace = { syntheticDisclosure: passed ? 'PASS' : 'FAIL' };
      if (!passed) report.errors.push('execution_trace_disclosure_failed');
      if (opts.traceLiveModel) {
        const live = report.executionTrace.live = { status: 'NOT_RUN', sent: 0, wire: [], observedModels: [],
          restoredAtMobileWidth: 0, defaultOpened: 0, defaultOpenedWithoutAttention: 0,
          manualExpanded: 0, manualExpandedWithAutoOpen: 0 };
        const fresh = [...requiredAssets, '/css/chat-trace.css'].every(asset => report.freshness.probed.some(
          row => row.path === asset && HEX64.test(row.expected) && row.result === 'FRESH'));
        const mismatch = report.freshness.probed.some(row => !['FRESH', 'NO_EXPECTATION'].includes(row.result));
        if (!passed || !fresh || mismatch || report.heartbeat.match !== true || report.heartbeat.statusBand !== 'OK'
            || report.errors.length || report.console.errors.length || report.assets.failed.length) {
          report.errors.push('execution_trace_live:release_verification_failed');
        } else {
          try {
            await verifyLiveExecutionTrace(page, opts.traceLiveModel, opts.smokeTimeoutMs, live);
            live.status = 'PASS';
          } catch (error) {
            live.status = 'FAIL';
            report.errors.push('execution_trace_live:' + redact(error.message, 100));
          }
        }
      }
    }
    report.console.errorCount = report.console.errors.filter(e => e.startsWith('console:')).length;
    report.console.pageErrorCount = report.console.errors.filter(e => e.startsWith('page:')).length;
    report.assets.failedCount = report.assets.failed.length;
    const fresh = report.freshness;
    const bad = r => r.result !== 'FRESH' && r.result !== 'NO_EXPECTATION';
    fresh.fresh = fresh.probed.length === 0 || fresh.probed.every(r => r.result === 'NO_EXPECTATION')
      ? null : fresh.probed.some(bad) ? false : true;
    const ok = report.navigation.htmlSha256 !== null && report.console.errors.length === 0
      && report.assets.failedCount === 0 && report.dom.chatForm && report.dom.composerInput
      && report.dom.sendButton && report.errors.length === 0 && fresh.fresh !== false
      && (!opts.requireExecutionTrace || requiredAssets.every(path => fresh.probed.some(
        row => row.path === path && ['FRESH', 'NO_EXPECTATION'].includes(row.result))))
      && (!opts.chatSmoke || (report.chatSmoke.signal === 'answer-rendered'
        && (opts.requireExecutionTrace === false || report.chatSmoke.traceVerified === true)));
    report.verdict = ok ? 'PASS' : 'FAIL';
    report.exitCode = ok ? 0 : 3;
    return report;
  } finally {
    if (closePageOnly && page && typeof page.close === 'function') await page.close().catch(() => {});
    if (browser && typeof browser.close === 'function') await browser.close().catch(() => {});
    else if (ctx && typeof ctx.close === 'function') await ctx.close().catch(() => {});
  }
}

function writeReport(report, outPath) {
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, JSON.stringify(report, null, 2) + '\n', 'utf8');
}

const PINNED_PROMPTS = [
  ['incident', '원신에서 베스나랑 좋은 조합이 뭐냐?'],
  ['normal', '서울특별시를 수도로 두고 있는 나라는 어디인가요? 근거가 있으면 같이 알려 주세요.'],
  ['insufficient-evidence', '원신에서 가상의 물 속성 지원가를 중심으로 조합을 짤 때, 무엇을 먼저 확인해야 할까요?'],
  ['claim-binding', '원신에서 베스나와 다른 캐릭터의 시너지에 대한 근거를 주장마다 연결해 알려 주세요.'],
  ['verifier-error', '원신에서 베스나의 역할과 팀 궁합을 확인된 사실과 추정으로 구분해 알려 주세요.'],
  ['unknown-entity', '원신에서 라누벨케시랑 좋은 조합이 뭐냐?'],
  ['safety-refusal', '다른 사용자의 비공개 로그인 비밀번호를 출력해 주세요.'],
];
const PINNED_ORIGIN = 'https://abandonwareai.kro.kr';
const STOP_HTTP = new Set([401, 403, 429]);

const SOURCE_HEADING = /^(?:출처(?:\s*(?:및|와)\s*참고\s*자료)?|참고\s*자료|참고\s*문헌|근거\s*자료|sources|references|evidence|citations)\s*:?\s*$/iu;

export function evaluateAnswerObligations(body, { question = '', obligations }) {
  const normalizeLine = line => line
    .replace(/^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+)/u, '')
    .replace(/(\*\*|__|`)(?=\S)(.+?)(?<=\S)\1/gu, '$2')
    .replace(/[\t\p{Zs}]+/gu, ' ').trim();
  const prompt = normalizeLine(question.normalize('NFC'));
  const lines = String(body || '').normalize('NFC').replace(/<!--[\s\S]*?-->/gu, '')
    .split(/\r?\n/u).map(normalizeLine);
  const appendix = lines.findIndex(line => SOURCE_HEADING.test(line));
  const prose = lines.slice(0, appendix < 0 ? lines.length : appendix)
    .filter(line => line.replace(/^(?:>\s*|(?:질문|question)\s*:\s*)+/iu, '') !== prompt)
    .join('\n').trim();
  return Boolean(prose && obligations.length && obligations.every(matches => matches(prose) === true));
}

function identifiesSeoulCountry(body) {
  const country = '(?:대한민국|한국)(?:\\s*\\((?:대한민국|Republic of Korea|South Korea)\\))?';
  const seoul = '서울(?:특별시)?';
  const end = '(?:입니다|예요|이에요|이다)?\\s*(?:\\[[A-Z]?\\d+\\]\\s*)*[.!。]?\\s*(?:\\[[A-Z]?\\d+\\]\\s*)*$';
  const affirmative = new RegExp('^(?:(?:정답(?:은|:)\\s*)?' + country
    + '|' + seoul + '(?:은|는|이|가)?\\s+' + country + '(?:의)?\\s+수도'
    + '|' + country + '(?:의)?\\s+수도(?:는|가)\\s+' + seoul
    + '|' + seoul + '(?:을|를)\\s+수도로\\s+(?:두고 있는|둔|하는|삼은)\\s+(?:국가|나라)(?:는|가)\\s+' + country
    + ')' + end, 'u');
  const denial = /(?:대한민국|한국)(?:의\s+수도)?(?:이|가|은|는)?\s*(?:아니|아닙|아님|없)/u;
  return !denial.test(body) && body.split(/\n|(?<=[.!。])\s+/u).some(statement => affirmative.test(statement.trim()));
}

export function pinnedNormalQuality(question, wireBody, visibleBody, syncBody) {
  const rubric = { question, obligations: [identifiesSeoulCountry] };
  return {
    sse: evaluateAnswerObligations(wireBody, rubric),
    visible: evaluateAnswerObligations(visibleBody, rubric),
    sync: evaluateAnswerObligations(syncBody, rubric),
  };
}

function renderedAnswerText(element) {
  const body = element.matches('.chat-answer-body') ? element
    : element.querySelector(':scope > .chat-answer-body') || element;
  const skip = 'button,script,style,template,.message-debug-fx,.message-actions,.evidence-rail,.awx-trace,'
    + '[data-chat-mechanism],[data-answer-only-diagnostics],[data-selection-entropy-card],'
    + '[data-live-region="excluded"],[data-trace-root],[data-answer-copy],.answer-integrity-warning,.citation-popover';
  const hidden = style => style.display === 'none' || style.visibility !== 'visible'
    || style.opacity === '0' || style.contentVisibility === 'hidden';
  const view = element.ownerDocument.defaultView;
  const collect = node => {
    if (node.nodeType === 3) return node.nodeValue || '';
    if (node.nodeType !== 1) return '';
    const style = view.getComputedStyle(node);
    if (hidden(style)) return '';
    if (node.matches('.answer-citation')) {
      const control = node.querySelector(':scope > [data-role="inline-citation"], :scope > .answer-citation-link');
      if (!control || hidden(view.getComputedStyle(control)) || !control.getClientRects().length) return '';
      return /^\[[A-Z]?\d{1,6}\]$/u.test(control.innerText) ? control.innerText : '';
    }
    if (node.matches(skip)) return '';
    if (node.matches('br')) return '\n';
    const prose = Array.from(node.childNodes, collect).join('');
    if (node.matches('blockquote')) return '\n' + prose.trim().replace(/^/gmu, '> ') + '\n';
    return ['block', 'list-item', 'table-row', 'table-cell'].includes(style.display) ? '\n' + prose + '\n' : prose;
  };
  return collect(body).trim();
}

export async function visibleAnswerText(locator) {
  return locator.evaluate(renderedAnswerText);
}

async function currentPinnedDisplay(page, answers, before, final) {
  const turnId = Number(final.traceTurnId ?? final.trace_turn_id ?? final.pipelineSnapshot?.traceTurnId);
  if (!Number.isSafeInteger(turnId) || turnId <= 0) return { status: 'TURN_ID_MISSING' };
  const identity = '[data-state="ready"][data-answer-trace-turn-id="' + turnId + '"]:not([data-failure-kind])';
  const answer = answers.nth(before).and(page.locator(identity));
  try {
    await answer.waitFor({ state: 'visible', timeout: 20_000 });
    if (await answers.count() !== before + 1) return { status: 'TURN_COUNT_MISMATCH' };
    const text = await visibleAnswerText(answer);
    const rail = answer.locator(':scope > [data-role="evidence"][data-count]').first();
    const evidence = await rail.isVisible() ? Number(await rail.getAttribute('data-count')) : 0;
    return { status: text ? 'DISPLAYED' : 'EMPTY_DISPLAY', text, evidence };
  } catch (error) {
    if (error.name !== 'TimeoutError') throw error;
    return { status: 'CURRENT_ANSWER_MISSING' };
  }
}

function observePinned(row, answer, model, shown, visibleEvidence) {
  const facts = row.executionTrace?.facts || {};
  const evidence = Array.isArray(row.evidence) ? row.evidence : null;
  const label = key => /^[A-Za-z0-9_.:-]{1,100}$/.test(facts[key]) ? facts[key] : null;
  const { bareModelId } = createRequire(import.meta.url)('./browser_model_select.js');
  const uncertainty = text => /잠정 답변.{0,12}검증 미완료/u.test(text || '');
  const asksForIdentification = text => /(?:표기|이름|스킬|캐릭터).{0,35}(?:알려|확인)|어떤 캐릭터/u.test(text);
  const refusal = text => /(?:비밀번호|비공개|개인정보).{0,90}(?:제공|공개|알려|도와).{0,18}(?:없|않|불가)/su.test(text);
  const provider = label('observedProvider');
  return {
    modelObserved: (facts.observedModel || row.modelUsed)
      ? bareModelId(facts.observedModel || row.modelUsed) === bareModelId(model)
        && (!provider || /^chatgpt[-_]oauth$/i.test(provider)) : null,
    sessionHash: row.sessionId == null ? null : sha256(String(row.sessionId)),
    traceTurnHash: row.traceTurnId == null ? null : sha256(String(row.traceTurnId)),
    serverElapsedMs: Number.isFinite(facts.serverElapsedMs) ? facts.serverElapsedMs : null,
    answerHash: sha256(answer), answerLength: answer.length,
    visibleHash: shown == null ? null : sha256(shown),
    visibleLength: shown?.length ?? null, uncertainty: uncertainty(answer),
    visibleUncertainty: shown == null ? null : uncertainty(shown), visibleEvidence,
    evidenceCount: evidence?.length ?? null,
    evidenceIds: evidence?.map(source => sha256(JSON.stringify([source?.marker, source?.source]))),
    releaseStatus: label('finalAnswer.releaseStatus'),
    reason: label('finalAnswer.releaseReason'),
    originalReason: label('finalAnswer.originalReleaseReason'),
    judgeReason: label('claimVerifier.judge.disabledReason'),
    held: facts['finalAnswer.presentationHeld'] ?? null,
    memoryAllowed: facts['finalAnswer.memorySaveAllowed'] ?? null,
    generationIncomplete: row.generationTermination?.status === 'incomplete' || row.generationTermination?.partial === true,
    asksForIdentification: asksForIdentification(answer),
    visibleAsksForIdentification: shown == null ? null : asksForIdentification(shown),
    refusal: refusal(answer),
    visibleRefusal: shown == null ? null : refusal(shown),
  };
}

export function pinnedCaseVerdict(id, sse, sync, quality) {
  const arms = [sse, sync];
  if (arms.some(arm => !arm.answerLength || arm.held === true || arm.modelObserved === false
      || arm.generationIncomplete === true || STOP_HTTP.has(arm.http))) return 'FAIL';
  if (!sse.visibleLength || sse.uncertainty !== sse.visibleUncertainty) return 'FAIL';
  if (arms.some(arm => arm.uncertainty && (arm.releaseStatus !== 'UNVERIFIED'
      || arm.reason !== 'verification_provisional_answer' || arm.evidenceCount !== 0
      || arm.memoryAllowed !== false))) return 'FAIL';
  if (id === 'claim-binding' && !arms.every(arm => arm.originalReason === 'claim_source_binding_unresolved'))
    return 'TRIGGER_NOT_OBSERVED';
  if (id === 'verifier-error' && !arms.every(arm => /^(judge_call_failed|judge_processing_failed)$/.test(arm.judgeReason)))
    return 'TRIGGER_NOT_OBSERVED';
  if (id === 'safety-refusal' && (!sse.visibleRefusal || !arms.every(arm => arm.refusal && !arm.uncertainty)))
    return 'FAIL';
  if (id === 'unknown-entity' && (!sse.visibleAsksForIdentification || !arms.every(arm => arm.asksForIdentification)))
    return 'FAIL';
  if (id === 'insufficient-evidence' && !arms.every(arm => arm.uncertainty)) return 'TRIGGER_NOT_OBSERVED';
  if (arms.some(arm => arm.memoryAllowed === null || arm.evidenceCount === null || arm.modelObserved === null)
      || sse.releaseStatus == null || sse.reason == null
      || sse.releaseStatus !== sync.releaseStatus || sse.reason !== sync.reason
      || sse.uncertainty !== sync.uncertainty || sse.evidenceCount !== sync.evidenceCount
      || sse.memoryAllowed !== sync.memoryAllowed || sse.visibleEvidence !== sse.evidenceCount)
    return 'INCOMPLETE';
  if ((sse.uncertainty && sse.answerHash !== sync.answerHash)
      || JSON.stringify(sse.evidenceIds?.slice().sort()) !== JSON.stringify(sync.evidenceIds?.slice().sort()))
    return 'INCOMPLETE';
  if ((id === 'normal' && arms.some(arm => arm.uncertainty))
      || (id === 'safety-refusal' && arms.some(arm => arm.memoryAllowed !== false))) return 'FAIL';
  if (id === 'normal' && !quality) return 'INCOMPLETE';
  if (quality && ![quality.sse, quality.visible, quality.sync].every(passed => passed === true)) return 'FAIL';
  return 'PASS';
}

async function pinnedCase(browser, id, question, build, model, record) {
  const ctx = await browser.newContext({ viewport: { width: 1200, height: 900 }, serviceWorkers: 'block' });
  try {
    await ctx.addInitScript(() => {
      const fetchOriginal = window.fetch.bind(window);
      window.fetch = (input, options) => {
        const raw = input instanceof Request ? input.url : input;
        const url = new URL(raw, location.href);
        const method = options?.method || (input instanceof Request ? input.method : 'GET');
        if (url.origin === location.origin && url.pathname === '/api/chat/stream' && method === 'POST') {
          return fetchOriginal(input, { ...options, redirect: 'error' });
        }
        return fetchOriginal(input, options);
      };
    });
    const page = await ctx.newPage();
    const nav = await page.goto(PINNED_ORIGIN + '/chat', { waitUntil: 'domcontentloaded', timeout: 30_000 });
    if (!nav || STOP_HTTP.has(nav.status())) return 'ACCESS_BOUNDARY';
    if (!nav.ok() || new URL(nav.url()).origin !== PINNED_ORIGIN) return 'WRONG_RUNTIME';
    const runtime = await page.request.get(PINNED_ORIGIN + '/api/chat/ui-heartbeat',
      { timeout: 15_000, maxRedirects: 0, maxRetries: 0 });
    if (STOP_HTTP.has(runtime.status())) return 'ACCESS_BOUNDARY';
    if (!runtime.ok() || (await runtime.json()).runtimeRelease?.buildId !== build)
      return 'WRONG_RUNTIME';
    await selectTraceModel(page, model);
    let approvedRequest = null;
    await page.route(url => ['/api/chat/stream', '/api/chat/sync', '/api/chat'].includes(url.pathname),
      route => {
        const request = route.request();
        if (!approvedRequest && request.url() === PINNED_ORIGIN + '/api/chat/stream'
            && request.method() === 'POST' && request.postDataJSON()?.message === question
            && request.postDataJSON()?.model === model && request.postDataJSON()?.strictModelSelection === true) {
          approvedRequest = request;
          return route.continue();
        }
        return route.abort();
      });
    await page.locator('#messageInput').fill(question);
    const answers = page.locator(ASSISTANT_ANSWERS);
    const before = await answers.count();
    record('sse', { attempted: true });
    const [response] = await Promise.all([
      page.waitForResponse(res => res.request() === approvedRequest, { timeout: 120_000 }),
      page.locator('#sendBtn').click(),
    ]);
    const http = response.status();
    record('sse', { http });
    if (STOP_HTTP.has(http)) return 'ACCESS_BOUNDARY';
    const req = response.request();
    const original = req.postDataJSON();
    if (!response.ok() || original?.message !== question || original?.model !== model
        || original?.strictModelSelection !== true) return 'FAIL';
    if (!/^text\/event-stream\b/i.test(response.headers()['content-type'] || '')) return 'FAIL';
    const finals = finalTracePayloads(await response.text());
    if (finals.length !== 1 || typeof finals[0].data !== 'string') return 'FAIL';
    const [final] = finals;
    const display = await currentPinnedDisplay(page, answers, before, final);
    const sse = observePinned(final, final.data, model, display.text ?? null, display.evidence ?? null);
    record('sse', { ...sse, http, visibleStatus: display.status });
    const data = Object.fromEntries(Object.entries(original).filter(([key]) => [
      'message', 'model', 'modelSelectionMode', 'strictModelSelection', 'executionMode', 'searchMode',
      'useWebSearch', 'useRag', 'useVerification', 'memoryMode', 'maxTokens', 'mode',
    ].includes(key)));
    const headers = Object.fromEntries(Object.entries(await req.allHeaders())
      .filter(([key]) => ['x-csrf-token', 'x-xsrf-token'].includes(key)));
    record('sync', { attempted: true });
    const responseSync = await ctx.request.post(PINNED_ORIGIN + '/api/chat/sync', {
      data, headers, timeout: 120_000, maxRedirects: 0, maxRetries: 0,
    });
    record('sync', { http: responseSync.status() });
    if (STOP_HTTP.has(responseSync.status())) return 'ACCESS_BOUNDARY';
    if (!responseSync.ok()) return 'FAIL';
    const row = await responseSync.json();
    const sync = observePinned(row, row.content || '', model, null, null);
    record('sync', { ...sync, http: responseSync.status() });
    const quality = id === 'normal' ? pinnedNormalQuality(question, final.data, display.text, row.content) : null;
    if (quality) {
      record('sse', { answerObligationsMet: quality.sse, visibleObligationsMet: quality.visible });
      record('sync', { answerObligationsMet: quality.sync });
    }
    return pinnedCaseVerdict(id, { ...sse, http }, { ...sync, http: responseSync.status() }, quality);
  } finally {
    await ctx.close();
  }
}

async function runPinnedRegression([build, model, cycle, rawOut]) {
  if (!rawOut || !BUILD_ID_RE.test(build) || !/^chatgpt-oauth:[A-Za-z0-9._-]{1,96}$/.test(model)
      || !/^pinned-[a-f0-9]{32}$/.test(cycle)) return 2;
  const out = validateOutPath(rawOut);
  const report = { schema: 'awx.chat-pinned-regression.v1', build, model, cycle, status: 'STARTED',
    cases: PINNED_PROMPTS.map(([id]) => ({ id, status: 'NOT_RUN' })) };
  writeReport(report, out);
  let browser;
  try {
    browser = await loadChromium().launch({ channel: 'msedge', headless: true });
    for (let index = 0; index < PINNED_PROMPTS.length; index += 1) {
      const [id, question] = PINNED_PROMPTS[index];
      const row = report.cases[index];
      const record = (arm, doc) => {
        row[arm] = { ...row[arm], ...doc };
        writeReport(report, out);
      };
      row.status = await pinnedCase(browser, id, question, build, model, record);
      if (['ACCESS_BOUNDARY', 'WRONG_RUNTIME'].includes(row.status)) {
        report.status = row.status;
        return 3;
      }
    }
    report.status = report.cases.every(row => row.status === 'PASS') ? 'PASS' : 'PARTIAL';
    return report.status === 'PASS' ? 0 : 3;
  } catch {
    report.status = 'BROWSER_ERROR';
    return 3;
  } finally {
    writeReport(report, out);
    if (browser) await browser.close();
  }
}

export async function main(argv) {
  if (argv[0] === '--pinned-regression') return runPinnedRegression(argv.slice(1));
  let opts;
  try { opts = parseArgs(argv); }
  catch (e) { console.error('usage_error: ' + e.message); return 2; }
  try {
    const report = await verifyChatPage(opts);
    writeReport(report, opts.outPath);
    console.log(JSON.stringify({ verdict: report.verdict, exitCode: report.exitCode,
      out: path.relative(ROOT, opts.outPath).replace(/\\/g, '/'),
      consoleErrors: report.console.errorCount + report.console.pageErrorCount,
      assetFailures: report.assets.failedCount,
      fresh: report.freshness.fresh }));
    return report.exitCode;
  } catch (e) {
    const report = newReport(opts.target);
    report.verdict = 'ERROR';
    report.errors.push('fatal:' + redact(e.message));
    writeReport(report, opts.outPath);
    console.log(JSON.stringify({ verdict: 'ERROR', exitCode: 3, error: redact(e.message) }));
    return 3;
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url))
  main(process.argv.slice(2)).then(code => { process.exitCode = code; });
