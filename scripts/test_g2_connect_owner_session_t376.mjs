// T376U d-node-tests: g2-connect 오너-세션 발급 페이지 흐름 검증 (node --test, 무외부의존)
// 대상 파일은 읽기만 한다. 실제 네트워크 호출은 없다(fetch 모의).
// 실행: node --test scripts/test_g2_connect_owner_session_t376.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PAGE_DIR = path.join(ROOT, 'main', 'resources', 'static', 'assets', 'g2-connect');
const ORIGIN = 'https://abandonwareai.kro.kr';
const ISSUE_PATH = '/api/public/g2/owner-token/owner-session/issue';
const STATUS_PATH = '/api/public/g2/owner-token/status';
const FORBIDDEN_POSTS = ['/challenges', '/approvals', '/issue', '/revoke'];
// 서버 계약 토큰 형식: /^awxe_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$/
const MOCK_TOKEN = 'awxe_' + 'a'.repeat(42) + 'A';
const CSRF_NAME = 'X-CSRF-TOKEN';
const CSRF_VALUE = 'node-test-csrf-value';

// ---------- index.html / 스크립트 목록 ----------
function loadPageSources() {
  const html = readFileSync(path.join(PAGE_DIR, 'index.html'), 'utf8');
  const scripts = [];
  for (const m of html.matchAll(/<script\b([^>]*)>/g)) {
    const attrs = m[1];
    if (/type\s*=\s*"module"/.test(attrs)) continue; // module 스크립트는 vm 대상 아님
    const src = /\bsrc\s*=\s*"([^"]+)"/.exec(attrs)?.[1];
    if (src) scripts.push(src);
  }
  const ids = new Map(); // id -> {tag, text, hidden, disabled, href}
  for (const m of html.matchAll(/<([a-zA-Z][a-zA-Z0-9]*)\b[^>]*\bid\s*=\s*"([^"]+)"[^>]*>/g)) {
    const attrs = m[0];
    ids.set(m[2], {
      tag: m[1].toLowerCase(), text: '',
      hidden: /\shidden(?:\s|>|=)/.test(attrs),
      disabled: /\sdisabled(?:\s|>|=)/.test(attrs),
      href: (/\bhref\s*=\s*"([^"]*)"/.exec(attrs) || []) [1] || ''
    });
  }
  for (const m of html.matchAll(/<button\b[^>]*\bid\s*=\s*"([^"]+)"[^>]*>([\s\S]*?)<\/button>/g)) {
    const e = ids.get(m[1]);
    if (e) e.text = m[2].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
  }
  for (const m of html.matchAll(/<a\b[^>]*\bid\s*=\s*"([^"]+)"[^>]*>([\s\S]*?)<\/a>/g)) {
    const e = ids.get(m[1]);
    if (e) e.text = m[2].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim();
  }
  return { html, scripts, ids };
}

// ---------- 최소 DOM 스텁 ----------
class El {
  constructor(id, tag, text) {
    this.id = id; this.tagName = (tag || 'div').toUpperCase();
    this.textContent = text || ''; this.hidden = false; this.disabled = false;
    this.value = ''; this.href = ''; this.title = '';
    this.listeners = Object.create(null);
    this.style = {}; this.dataset = {}; this.children = [];
    this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
  }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  removeEventListener(t, f) {
    const a = this.listeners[t]; if (!a) return;
    const i = a.indexOf(f); if (i >= 0) a.splice(i, 1);
  }
  dispatch(t, ev = {}) {
    if (ev.type === undefined) ev.type = t;
    if (ev.target === undefined) ev.target = this;
    for (const f of (this.listeners[t] || []).slice()) {
      try { f(ev); } catch (e) { /* 리스너 오류는 진단에 남긴다 */ this._lastListenerError = e; }
    }
  }
  click() { this.dispatch('click', { isTrusted: true }); }
  setAttribute(k, v) { this['attr_' + k] = String(v); if (k === 'href') this.href = String(v); }
  getAttribute(k) { return this['attr_' + k] ?? (k === 'href' && this.href ? this.href : null); }
  appendChild(c) { this.children.push(c); return c; }
  remove() {}
  focus() {}
  closest() { return null; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  contains() { return false; }
}

function makeStorage(rec) {
  return {
    _store: new Map(),
    getItem(k) { rec.push(['getItem', k]); return this._store.has(k) ? this._store.get(k) : null; },
    setItem(k, v) { rec.push(['setItem', k, String(v)]); this._store.set(k, String(v)); },
    removeItem(k) { rec.push(['removeItem', k]); this._store.delete(k); },
    clear() { rec.push(['clear']); this._store.clear(); },
    key(i) { return [...this._store.keys()][i] ?? null; },
    get length() { return this._store.size; }
  };
}

// ---------- 부트 환경 ----------
async function boot(t, routes, opts = {}) {
  const { scripts, ids } = loadPageSources();
  const els = new Map();
  for (const [id, meta] of ids) {
    const e = new El(id, meta.tag, meta.text);
    e.hidden = !!meta.hidden; e.disabled = !!meta.disabled; e.href = meta.href || '';
    els.set(id, e);
  }
  const fetchLog = [], consoleLog = [], storageLog = [], navLog = [], clipboardLog = [], loadErrors = [];
  const flushHooks = [];

  const doc = {
    readyState: 'complete', hidden: false, title: '',
    listeners: Object.create(null),
    getElementById: id => els.get(id) || null,
    querySelector: () => null, querySelectorAll: () => [],
    addEventListener(t2, f) { (this.listeners[t2] ||= []).push(f); },
    removeEventListener(t2, f) { const a = this.listeners[t2]; if (a) { const i = a.indexOf(f); if (i >= 0) a.splice(i, 1); } },
    createElement: tag => new El('', tag),
    body: new El('', 'body'), documentElement: new El('', 'html')
  };

  const consoleSpy = {};
  for (const mth of ['log', 'info', 'warn', 'error', 'debug', 'trace'])
    consoleSpy[mth] = (...a) => { consoleLog.push([mth, a.map(String).join(' ')]); };

  const sandbox = {
    document: doc,
    location: {
      origin: ORIGIN,
      href: ORIGIN + '/assets/g2-connect/index.html',
      assign(u) { navLog.push(['assign', String(u)]); },
      replace(u) { navLog.push(['replace', String(u)]); },
      reload() { navLog.push(['reload']); }
    },
    navigator: { clipboard: { writeText: async v => { clipboardLog.push(String(v)); } } },
    localStorage: makeStorage(storageLog), sessionStorage: makeStorage(storageLog),
    console: consoleSpy,
    AbortController, Date,
    Promise, URL, URLSearchParams, Intl, TextEncoder, TextDecoder,
    history: {}, innerWidth: 1280, addEventListener() {}, removeEventListener() {},
    dispatchEvent() { return true; }
  };
  // 페이지가 걸어 두는 장기 타이머(토큰 만료 등)가 node 프로세스를 붙잡지 않도록 추적한다.
  const pendingTimers = new Set(), pendingIntervals = new Set();
  sandbox.setTimeout = (cb, ms, ...a) => { const id = setTimeout(cb, ms, ...a); pendingTimers.add(id); return id; };
  sandbox.clearTimeout = id => { pendingTimers.delete(id); clearTimeout(id); };
  sandbox.setInterval = (cb, ms, ...a) => { const id = setInterval(cb, ms, ...a); pendingIntervals.add(id); return id; };
  sandbox.clearInterval = id => { pendingIntervals.delete(id); clearInterval(id); };
  const cleanup = () => { for (const id of pendingTimers) clearTimeout(id); pendingTimers.clear(); for (const id of pendingIntervals) clearInterval(id); pendingIntervals.clear(); };
  if (t && typeof t.after === 'function') t.after(cleanup);

  sandbox.window = sandbox; sandbox.self = sandbox; sandbox.top = sandbox;

  const ctx = vm.createContext(sandbox);
  // DTO 객체는 페이지 코드의 exact/looseKeys 가 프로토타입을 검사하므로
  // 반드시 vm 렐름의 Object.prototype 으로 만들어야 한다.
  const vParse = vm.runInContext('(function (s) { return JSON.parse(s); })', ctx);
  sandbox.fetch = makeFetch(routes, fetchLog, vParse);
  for (const src of scripts) {
    const file = path.resolve(PAGE_DIR, src.split(/[?#]/, 1)[0]);
    if (!existsSync(file)) { loadErrors.push('missing script ' + src); continue; }
    try { vm.runInContext(readFileSync(file, 'utf8'), ctx, { filename: src }); }
    catch (e) { loadErrors.push(src + ': ' + (e && e.message)); }
  }
  // DOMContentLoaded를 기다리는 코드 대비
  for (const f of (doc.listeners['DOMContentLoaded'] || []).slice()) { try { f({ type: 'DOMContentLoaded' }); } catch {} }

  const flush = async (ms = 0) => { await new Promise(r => setTimeout(r, ms)); for (const h of flushHooks) await h(); };
  await flush(0);

  const dump = () => JSON.stringify({
    loadErrors,
    fetchLog: fetchLog.map(x => x.method + ' ' + x.url),
    buttons: [...els.values()].filter(e => e.tagName === 'BUTTON' && e.listeners.click)
      .map(e => e.id + '|' + e.textContent + (e.disabled ? '|disabled' : '')),
    texts: [...els.values()].map(e => e.id + '=' + e.textContent).filter(s => s.length < 200)
  }, null, 1);

  return { t, els, doc, sandbox, fetchLog, consoleLog, storageLog, navLog, clipboardLog, loadErrors, flush, dump, cleanup };
}

function makeFetch(routes, fetchLog, vParse) {
  return async (url, options = {}) => {
    const u = String(url);
    const method = (options.method || 'GET').toUpperCase();
    fetchLog.push({ url: u, method, headers: options.headers || {} });
    const hit = routes.find(r => u === r.path || u === ORIGIN + r.path);
    if (hit && hit.error) { const e = new Error(hit.error); e.code = 'FETCH_FAIL'; throw e; }
    const headers = Object.assign(
      { 'Content-Type': 'application/json', 'Cache-Control': 'private, no-store', Pragma: 'no-cache' },
      (hit && hit.headers) || {});
    const status = hit ? hit.status : 404; // 계약 외 라우트는 실서버처럼 404 JSON
    const body = hit ? hit.body : { error: 'NOT_FOUND' };
    return {
      status, ok: status >= 200 && status < 300,
      redirected: false, url: u.startsWith('http') ? u : ORIGIN + u,
      headers: { get: n => { const k = Object.keys(headers).find(x => x.toLowerCase() === String(n).toLowerCase()); return k === undefined ? null : headers[k]; } },
      json: async () => vParse(JSON.stringify(body ?? {})),
      text: async () => JSON.stringify(body ?? {})
    };
  };
}

// ---------- 계약 DTO ----------
function statusDto({ ownerSession, issuanceEnabled = true }) {
  return {
    schemaVersion: 'g2-owner-token/v1', serviceOrigin: ORIGIN,
    endpointPath: '/api/chat/sync', scope: 'POST /api/chat/sync',
    tokenTtlSeconds: 604800, requestsPerMinute: 10,
    issuanceEnabled, challenge: null, credential: null,
    csrf: { headerName: CSRF_NAME, value: CSRF_VALUE },
    ownerGate: 'admin-session', ownerSession
  };
}
function issueDto() {
  return {
    schemaVersion: 'g2-owner-token/v1', serviceOrigin: ORIGIN,
    endpointPath: '/api/chat/sync', scope: 'POST /api/chat/sync',
    tokenTtlSeconds: 604800, requestsPerMinute: 10,
    credentialId: 'cred-node-test-1', token: MOCK_TOKEN,
    expiresAtEpochMs: Date.now() + 604800000
  };
}
const jsonHeaders = { 'Content-Type': 'application/json', 'Cache-Control': 'private, no-store', Pragma: 'no-cache' };

// ---------- 후보 버튼 탐색/구동 ----------
const SKIP_RE = /(폐기|지우|중단|숨|취소|revoke|hide|copy|복사|clear)/i;
const PREFER_RE = /(발급|토큰|확인|로그인|준비|issue|token|owner|login|check|start)/i;

function candidates(env) {
  const out = [];
  for (const e of env.els.values()) {
    if (e.disabled || e.hidden || e._tried) continue;
    const hasHandler = Object.keys(e.listeners).length > 0;
    const label = (e.id + ' ' + e.textContent).trim();
    const href = e.href || '';
    if (!hasHandler && !href) continue;
    if (SKIP_RE.test(label) || SKIP_RE.test(e.id)) continue;
    if (/^g2-pc-/.test(e.id)) continue; // PC 승인(고급) 경로는 이 스위트의 대상이 아니다
    let score = 0;
    if (/owner|session|issue/i.test(e.id)) score += 10;
    if (/발급/.test(e.textContent) || /issue/i.test(e.id)) score += 8;
    if (/토큰|token/i.test(label)) score += 4;
    if (/로그인|login/i.test(label) || /\/login/.test(href)) score += 3;
    if (/확인|준비|check|start/i.test(label)) score += 2;
    out.push({ e, score });
  }
  return out.sort((a, b) => b.score - a.score).map(x => x.e);
}

function issueCalls(env) {
  return env.fetchLog.filter(r => r.method === 'POST' && r.url.endsWith('/owner-session/issue'));
}
function forbiddenCalls(env) {
  return env.fetchLog.filter(r => r.method === 'POST' &&
    FORBIDDEN_POSTS.some(p => r.url.endsWith(p)) &&
    !r.url.endsWith('/owner-session/issue'));
}

async function driveToIssue(env, rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    if (issueCalls(env).length) return true;
    const cand = candidates(env).filter(e => (e.listeners.click || []).length || e.href);
    if (!cand.length) return issueCalls(env).length > 0;
    const el = cand[0]; el._tried = true;
    el.click();
    await env.flush(30);
  }
  return issueCalls(env).length > 0;
}

// ---------- 시나리오 라우트 ----------
const routes = (statusBody, statusCode, issue) => [
  { path: STATUS_PATH, status: statusCode, body: statusBody, headers: jsonHeaders },
  { path: ISSUE_PATH, status: issue.status, body: issue.body, headers: issue.headers || jsonHeaders }
];

const baseEnv = async (t, r) => boot(t, r);

// ================= 테스트 =================

test('index.html에 PowerShell/ConfirmManualStart/인라인 토큰 문자열이 없다', () => {
  const { html } = loadPageSources();
  assert.ok(!/powershell/i.test(html), 'index.html still contains "PowerShell"');
  assert.ok(!/ConfirmManualStart/i.test(html), 'index.html still contains "ConfirmManualStart"');
  assert.ok(!/awxe_[A-Za-z0-9_-]{20,}/.test(html), 'index.html embeds a token literal');
});

test('ownerSession=false → 발급 호출 없이 로그인 안내만 노출', async t => {
  const env = await baseEnv(t, routes(statusDto({ ownerSession: false }), 200,
    { status: 200, body: issueDto() }));
  // 상태 확인/발급 유도 버튼을 몇 차례 눌러도 owner-session/issue가 불리면 안 된다
  await driveToIssue(env, 4);
  assert.equal(issueCalls(env).length, 0,
    'ownerSession=false인데 발급 POST 발생: ' + env.dump());
  assert.equal(forbiddenCalls(env).length, 0, '금지 POST 호출: ' + env.dump());
  const loginish = [...env.els.values()].find(e =>
    !e.hidden && (/\/login/.test(e.href || '') || /로그인/.test(e.textContent || '')));
  assert.ok(loginish, '표시된 로그인 안내 요소 없음: ' + env.dump());
});

test('ownerSession=true → 발급 성공: CSRF 헤더·단일 POST·토큰 1회 표시', async t => {
  const env = await baseEnv(t, routes(statusDto({ ownerSession: true }), 200,
    { status: 200, body: issueDto() }));
  const ok = await driveToIssue(env);
  assert.ok(ok, 'owner-session/issue POST 미발생: ' + env.dump());
  const calls = issueCalls(env);
  assert.equal(calls.length, 1, '발급 POST가 1회가 아님: ' + calls.length);
  const sent = calls[0].headers || {};
  const ck = Object.keys(sent).find(k => k.toLowerCase() === CSRF_NAME.toLowerCase());
  assert.ok(ck && sent[ck] === CSRF_VALUE, 'CSRF 헤더 누락/불일치: ' + JSON.stringify(sent));
  // 토큰이 어딘가의 textContent로 한 번은 보여야 함
  const shown = [...env.els.values()].some(e => typeof e.textContent === 'string' && e.textContent.includes(MOCK_TOKEN));
  assert.ok(shown, '발급 토큰 미표시: ' + env.dump());
  // 금지 엔드포인트 미호출
  assert.equal(forbiddenCalls(env).length, 0, '금지 POST 호출: ' + env.dump());
});

test('발급 토큰이 console/localStorage/sessionStorage/location/URL로 새지 않는다', async t => {
  const env = await baseEnv(t, routes(statusDto({ ownerSession: true }), 200,
    { status: 200, body: issueDto() }));
  await driveToIssue(env);
  const sinks = [
    ...env.consoleLog.map(x => 'console.' + x[0] + ': ' + x[1]),
    ...env.storageLog.map(x => 'storage.' + x[0] + ': ' + x.slice(1).join(',')),
    ...env.navLog.map(x => 'nav.' + x[0] + ': ' + x[1]),
    ...env.fetchLog.map(x => 'fetch: ' + x.url),
    'location.href=' + env.sandbox.location.href
  ];
  for (const s of sinks) assert.ok(!s.includes(MOCK_TOKEN), '토큰 누출: ' + s);
});

test('OWNER_LOGIN_REQUIRED(403) → 재시도 없이 로그인 안내, 토큰 미표시', async t => {
  const env = await baseEnv(t, routes(statusDto({ ownerSession: true }), 200,
    { status: 403, body: { error: 'OWNER_LOGIN_REQUIRED' } }));
  await driveToIssue(env);
  assert.equal(issueCalls(env).length, 1, '403 응답에도 재시도 발생: ' + env.dump());
  await env.flush(250);
  assert.equal(issueCalls(env).length, 1, '지연 재시도 발생');
  const loginish = [...env.els.values()].some(e =>
    !e.hidden && (/\/login/.test(e.href || '') || /로그인/.test(e.textContent || '') ||
    /OWNER_LOGIN_REQUIRED/.test(e.textContent || '')));
  assert.ok(loginish, '로그인 안내 미노출: ' + env.dump());
  const shown = [...env.els.values()].some(e => typeof e.textContent === 'string' && e.textContent.includes(MOCK_TOKEN));
  assert.ok(!shown, '403인데 토큰 표시됨');
});

test('RATE_LIMITED(429) → 자동 재시도 없음, 대기 안내 노출', async t => {
  const env = await baseEnv(t, routes(statusDto({ ownerSession: true }), 200,
    { status: 429, body: { error: 'RATE_LIMITED' }, headers: { ...jsonHeaders, 'Retry-After': '30' } }));
  await driveToIssue(env);
  assert.equal(issueCalls(env).length, 1, '429 직후 발급 POST가 1회가 아님: ' + env.dump());
  await env.flush(400);
  assert.equal(issueCalls(env).length, 1, '단기 재시도 발생');
  await env.flush(2400); // 폴링 주기(2s)급 재시도까지 감지
  assert.equal(issueCalls(env).length, 1, '지연 자동 재시도 발생: ' + env.dump());
  const notice = [...env.els.values()].some(e =>
    /(초|분|한도|재시도|기다|잠시|나중|RATE_LIMITED|429|30)/.test(e.textContent || ''));
  assert.ok(notice, '대기 안내 텍스트 미노출: ' + env.dump());
});

test('issuanceEnabled=false → 발급 불가 안내, 발급 POST 없음', async t => {
  const env = await baseEnv(t, routes(statusDto({ ownerSession: true, issuanceEnabled: false }), 200,
    { status: 200, body: issueDto() }));
  await driveToIssue(env, 4);
  assert.equal(issueCalls(env).length, 0, '비활성 상태에서 발급 POST 발생: ' + env.dump());
  const notice = [...env.els.values()].some(e =>
    /(비활성|꺼|꺼져|중지|불가|DISABLED|닫|준비)/.test(e.textContent || ''));
  assert.ok(notice, '비활성 안내 텍스트 미노출: ' + env.dump());
});


// Existing credentials must survive opening/reloading the setup page.
function credentialStatus(state = 'ACTIVE') {
  const dto = statusDto({ ownerSession: true });
  dto.credential = { schemaVersion: 'g2-owner-token/v1', credentialId: 'existing-node-test',
    state, expiresAtEpochMs: Date.now() + 3600000 };
  return dto;
}
test('ACTIVE token: page load makes no issue POST; explicit replacement still works', async t => {
  const env = await baseEnv(t, routes(credentialStatus(), 200, { status: 200, body: issueDto() }));
  await env.flush(30);
  assert.ok(env.sandbox.G2OwnerTokenWorkflow, 'Versioned workflow script must load');
  assert.ok(env.fetchLog.some(x => x.url === STATUS_PATH), 'Status must be checked');
  assert.equal(issueCalls(env).length, 0, 'Page load must preserve the existing credential');
  assert.match(env.els.get('g2-owner-token-readiness').textContent, /기존 토큰/);
  env.els.get('g2-owner-session-issue').click();
  await env.flush(30);
  assert.equal(issueCalls(env).length, 1, 'Explicit replacement must remain available');
});
for (const state of ['EXPIRED', 'REVOKED']) {
  test(state + ' credential allows first automatic issue', async t => {
    const env = await baseEnv(t, routes(credentialStatus(state), 200, { status: 200, body: issueDto() }));
    await env.flush(30);
    assert.ok(env.sandbox.G2OwnerTokenWorkflow);
    assert.equal(issueCalls(env).length, 1);
  });
}
test('unknown credential state never authorizes automatic replacement', async t => {
  const env = await baseEnv(t, routes(credentialStatus('SUSPENDED'), 200, { status: 200, body: issueDto() }));
  await env.flush(30);
  assert.ok(env.fetchLog.some(x => x.url === STATUS_PATH));
  assert.equal(issueCalls(env).length, 0);
});
test('a credential issued by another tab between checks is preserved', async t => {
  let reads = 0;
  const changingStatus = { toJSON() { return ++reads === 1 ? statusDto({ ownerSession: true }) : credentialStatus(); } };
  const env = await baseEnv(t, routes(changingStatus, 200, { status: 200, body: issueDto() }));
  await env.flush(30);
  assert.equal(reads, 2, 'Automatic issuance must recheck status before POST');
  assert.equal(issueCalls(env).length, 0, 'Fresh ACTIVE state must prevent automatic rotation');
});
