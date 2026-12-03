#!/usr/bin/env node
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const STATIC = path.join(ROOT, 'main', 'resources', 'static');
const MODEL = 'chatgpt-oauth:gpt-6.2-sol';
const MODEL_ID = 'gpt-6.2-sol';
const LIVE_MODEL_PRIORITY = [
  MODEL,
  'chatgpt-oauth:gpt-5.6-terra',
  'llmrouter.gemini-pro',
  'llmrouter.openai-economy',
  'llmrouter.gemini-cue'
];
const QUESTION = '안녕하세요. 테스트 확인용으로 짧게 한 문장으로만 답해 주세요.';
const ANSWER = '전송 검증용 응답입니다.';
const SESSION = 1717;
const STREAM = '/api/chat/stream';
const ACK = '/api/chat/ack';
const SESSIONS = '/api/chat/sessions';
const INPUT = '#messageInput';
const SEND = '#sendBtn';
const EMPTY = '#chatEmptyState';
const NOTICE = '#chatAccessNotice';
const FAILURE = '#chatWindow .message.assistant .chat-failure-notice';
const TRACE = '#chatWindow details[data-chat-mechanism]:has([data-chat-execution-trace])';
const WAIT = 10_000;
const STOP_HTTP = new Set([401, 403, 429]);
const ASSETS = ['chat.js', 'chat-mechanism-map.js', 'chat-progress-view.js',
  'chat-settings-bridge.js', 'chat-model-picker.js', 'chat-mobile-continuity.js'];
const VIEWPORTS = {
  pc: { viewport: { width: 1280, height: 800 } },
  mobile: { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }
};
const USAGE = 'Usage: node scripts/chat_send_e2e_a1_a10_verify.mjs --url <url> [--live-a1] '
  + '[--out <report.json>] [--screenshots-dir <dir>] [--pc-only | --mobile-only]';

function parseArgs(args) {
  const values = new Map();
  for (let i = 0; i < args.length; i++) {
    const flag = args[i];
    assert(!values.has(flag), `Duplicate option ${flag}`);
    if (['--live-a1', '--pc-only', '--mobile-only'].includes(flag)) {
      values.set(flag, true);
    } else {
      assert(['--url', '--out', '--screenshots-dir'].includes(flag), `Unknown option ${flag}`);
      assert(args[i + 1] && !args[i + 1].startsWith('--'), `Missing value for ${flag}`);
      values.set(flag, args[++i]);
    }
  }
  assert(values.has('--url'), '--url is required');
  assert(!(values.has('--pc-only') && values.has('--mobile-only')), 'Choose at most one viewport filter');
  const url = new URL(values.get('--url'));
  assert(['http:', 'https:'].includes(url.protocol) && !url.username && !url.password, 'Expected an HTTP(S) URL');
  if (url.pathname === '/') url.pathname = '/chat';
  return {
    url, live: values.has('--live-a1'), out: values.get('--out'), screenshots: values.get('--screenshots-dir'),
    viewports: Object.keys(VIEWPORTS).filter(name => !values.has(name === 'pc' ? '--mobile-only' : '--pc-only'))
  };
}

async function launchBrowser() {
  const require = createRequire(import.meta.url);
  let chromium;
  try { ({ chromium } = require(path.join(ROOT, 'var', 'input-verify', 'node_modules', 'playwright-core'))); }
  catch { ({ chromium } = require('playwright')); }
  try { return await chromium.launch({ channel: 'msedge', headless: true }); }
  catch { return chromium.launch({ channel: 'chrome', headless: true }); }
}

const sha256 = value => createHash('sha256').update(value).digest('hex');
const localFiles = new Map();

function localFile(file) {
  if (!localFiles.has(file)) localFiles.set(file, readFile(file));
  return localFiles.get(file);
}

async function assetParity(origin) {
  const assets = await Promise.all(ASSETS.map(async file => {
    const entry = { path: `/js/${file}`, status: null, workspaceSha256: null, servedSha256: null, match: false };
    const [workspace, served] = await Promise.allSettled([
      localFile(path.join(STATIC, 'js', file)),
      fetch(new URL(entry.path, origin), { cache: 'no-store', redirect: 'manual', signal: AbortSignal.timeout(WAIT) })
        .then(async response => ({ status: response.status, bytes: response.ok ? await response.arrayBuffer() : null }))
    ]);
    if (workspace.status === 'fulfilled') entry.workspaceSha256 = sha256(workspace.value);
    if (served.status === 'fulfilled') {
      entry.status = served.value.status;
      if (served.value.bytes) entry.servedSha256 = sha256(Buffer.from(served.value.bytes));
    }
    entry.match = entry.workspaceSha256 !== null && entry.servedSha256 === entry.workspaceSha256;
    return entry;
  }));
  return { pass: assets.every(asset => asset.match), assets };
}

const modelSetting = { model: MODEL, modelSelectionMode: 'strict' };
const preferences = {
  ownerScopeId: 'a'.repeat(64),
  overrides: modelSetting, effective: modelSetting, factoryDefaults: modelSetting,
  sources: { model: 'USER', modelSelectionMode: 'USER' }, revision: 1, hash: null, defaultsVersion: 'fixture'
};
const catalog = [{ id: MODEL, modelId: MODEL_ID, provider: 'chatgpt_oauth', endpointId: 'chatgpt-oauth',
  selectable: true, configured: true, runtimeVerified: true }];
const mimeTypes = { '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon', '.woff2': 'font/woff2' };

function sessionDetail(id, title, question, answer, latestRunState) {
  const messages = [{ turnId: id * 10, role: 'user', content: question }];
  if (answer) messages.push({ turnId: id * 10 + 1, role: 'assistant', content: answer });
  return { id, title, messages, modelUsed: MODEL, settings: modelSetting, turnTraces: [], latestRunState };
}

function eventFrame(type, fields) {
  return `event: ${type}\ndata: ${JSON.stringify({ type, ...fields })}\n\n`;
}

function sse(route, mode) {
  const start = eventFrame('session', { sessionId: SESSION, data: 'verification-fixture-run' })
    + eventFrame('token', { data: '전송 검증용' });
  const final = eventFrame('final', {
    sessionId: SESSION, traceTurnId: 17172, data: ANSWER, modelUsed: MODEL_ID, observedModel: MODEL_ID, ragUsed: false,
    executionTrace: { facts: { observedModel: MODEL_ID, observedProvider: 'chatgpt_oauth', serverElapsedMs: 25, ragUsed: false } }
  });
  return route.fulfill({ status: 200, contentType: 'text/event-stream; charset=utf-8',
    body: start + (mode === 'partial' ? '' : final) });
}

async function installFixture(page, target, fixture) {
  const pageHtml = await localFile(path.join(ROOT, 'main', 'resources', 'templates', 'chat-ui.html'));
  await page.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const { pathname } = url;
    const method = request.method();
    if (url.origin !== target.origin) return route.abort();
    if (request.resourceType() === 'document' && pathname === target.pathname) {
      return route.fulfill({ contentType: 'text/html; charset=utf-8', body: pageHtml });
    }
    if (pathname === '/api/chat/models' && method === 'GET') return route.fulfill({ json: catalog });
    if (pathname === '/api/settings/preferences') {
      if (method === 'GET') fixture.settingsGets.push(fixture.settingsStatus);
      return fixture.settingsStatus === 503 ? route.fulfill({ status: 503, json: { error: 'fixture_unavailable' } })
        : route.fulfill({ json: preferences });
    }
    if (pathname === SESSIONS && method === 'GET') {
      const rows = [...fixture.sessions.values()].map(({ id, title }) => ({ id, title }));
      return route.fulfill({ json: rows });
    }
    if (pathname.startsWith(`${SESSIONS}/`) && method === 'GET') {
      const session = fixture.sessions.get(Number(pathname.slice(SESSIONS.length + 1)));
      return route.fulfill({ status: session ? 200 : 404, json: session ?? { error: 'SESSION_NOT_FOUND' } });
    }
    if (pathname === STREAM && method === 'POST') {
      if (fixture.releaseStream) await fixture.releaseStream;
      if (fixture.streamMode === 'http500') return route.fulfill({ status: 500, json: { error: 'fixture_failure' } });
      return sse(route, fixture.streamMode);
    }
    if (pathname === ACK && method === 'POST') return route.fulfill({ json: { acknowledged: true } });
    if (pathname === '/api/chat/ui-heartbeat') return route.fulfill({ status: 200 });
    if (pathname.startsWith('/api/')) return route.fulfill({ status: 404, json: { error: 'fixture_endpoint_unavailable' } });
    const disk = path.resolve(STATIC, `.${pathname}`);
    if (!disk.startsWith(`${STATIC}${path.sep}`)) return route.abort();
    const body = await localFile(disk).catch(() => null);
    return body ? route.fulfill({ contentType: mimeTypes[path.extname(disk)] ?? 'application/octet-stream', body })
      : route.fulfill({ status: 404 });
  });
}

// Keep browser diagnostics useful without retaining message bodies, console arguments or headers.
function diagnostic(message, type) {
  const httpStatus = /status of (\d{3})(?:\b|$)/.exec(message)?.[1];
  return { type, ...(httpStatus ? { httpStatus: Number(httpStatus) } : {}), messageSha256: sha256(message) };
}

function observe(page, target, result) {
  const wire = { stream: [], acks: [], ackReads: [], detailGets: [], navigations: 0, statuses: new Set() };
  const endpoint = (request, pathname, method) => {
    const url = new URL(request.url());
    return url.origin === target.origin && url.pathname === pathname && request.method() === method;
  };
  page.on('framenavigated', frame => { if (frame === page.mainFrame()) wire.navigations++; });
  page.on('console', message => {
    if (message.type() === 'error') result.consoleErrors.push(diagnostic(message.text(), 'console.error'));
  });
  page.on('pageerror', error => result.pageerrors.push(diagnostic(error.message, error.name)));
  page.on('request', request => { if (endpoint(request, STREAM, 'POST')) wire.stream.push(request); });
  page.on('response', response => {
    const request = response.request();
    const url = new URL(response.url());
    if (url.origin !== target.origin) return;
    const status = response.status();
    if (url.pathname.startsWith('/api/') && STOP_HTTP.has(status)) wire.statuses.add(status);
    if (request.method() === 'GET' && /^\/api\/chat\/sessions\/\d+$/.test(url.pathname)) {
      wire.detailGets.push({ id: Number(url.pathname.split('/').at(-1)), probe: url.searchParams.get('restoreProbe') === 'true', status });
    }
    if (endpoint(request, ACK, 'POST')) {
      const ack = { status, acknowledged: false };
      wire.acks.push(ack);
      wire.ackReads.push(response.json().then(
        body => { ack.acknowledged = body?.acknowledged === true; }, () => {}));
    }
  });
  return wire;
}

function press(page, viewport, selector) {
  const control = page.locator(selector);
  return viewport === 'mobile' ? control.tap() : control.click();
}

async function ready(page) {
  await page.waitForFunction(() => {
    const model = document.querySelector('#modelSelect');
    return model?.dataset.awxModelCatalogHydrated === 'true' && model.dataset.awxSettingsReady === 'ready';
  });
}

async function send(page, viewport, text = QUESTION) {
  await page.locator(INPUT).fill(text);
  assert(await page.locator(SEND).isEnabled(), 'Composer cannot send the draft');
  await press(page, viewport, SEND);
}

async function transcript(page, expected, timeout = WAIT) {
  await page.waitForFunction(rows => {
    const bubbles = Array.from(document.querySelectorAll('#chatWindow .message[data-message-role]'));
    return bubbles.length === rows.length && rows.every(([role, text], index) => {
      const { messageRole, ariaText, state } = bubbles[index].dataset;
      return messageRole === role && (role !== 'assistant' || state === 'ready')
        && (text === null ? Boolean(ariaText?.trim()) : ariaText === text);
    });
  }, expected, { timeout });
}

async function assistantReady(page, expected) {
  await page.waitForFunction(text => {
    const assistant = Array.from(document.querySelectorAll('#chatWindow .message.assistant')).at(-1);
    return assistant?.dataset.state === 'ready' && Boolean(assistant.dataset.ariaText?.trim())
      && (text === null || assistant.dataset.ariaText === text) && document.querySelector('#stopBtn').disabled;
  }, expected);
}

async function startFrames(page) {
  await page.evaluate(() => {
    window.__sendFrameSample = new Promise(resolve => {
      const start = performance.now();
      let previous = start, ticks = 0, maxGapMs = 0;
      function frame(now) {
        maxGapMs = Math.max(maxGapMs, now - previous);
        previous = now;
        ticks++;
        if (now - start >= 1000) resolve({ ticks, maxGapMs: Math.round(maxGapMs) });
        else requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    });
  });
}

async function immediateSendUi(page, question) {
  await page.waitForFunction(text => {
    const bubble = Array.from(document.querySelectorAll('#chatWindow .message.user')).at(-1);
    const empty = document.querySelector('#chatEmptyState');
    const emptyHidden = !empty || empty.hidden || empty.getClientRects().length === 0;
    return bubble?.dataset.ariaText === text && bubble.getClientRects().length > 0 && emptyHidden;
  }, question, { timeout: 1500 });
}

async function openHistory(page, viewport) {
  if (!await page.locator('#historyPanel').isVisible()) await press(page, viewport, '#historyTrigger');
  await page.locator('#historyPanel').waitFor({ state: 'visible' });
}

async function chooseSession(page, viewport, id) {
  await openHistory(page, viewport);
  await press(page, viewport, `#historyPanel [data-session-list-row][data-session-id="${id}"]`);
}

async function toggleTrace(page, required) {
  const panel = page.locator(TRACE).last();
  if (!required && !await panel.count()) return false;
  const summary = panel.locator(':scope > summary');
  await summary.waitFor({ state: 'visible' });
  if (await panel.evaluate(node => node.open)) await summary.click();
  await summary.click();
  assert(await panel.evaluate(node => node.open), 'Execution trace did not expand');
  await panel.locator('[data-chat-execution-trace]').waitFor({ state: 'visible' });
  await summary.click();
  assert(!(await panel.evaluate(node => node.open)), 'Execution trace did not collapse');
  return true;
}

async function setupFailure(page) {
  await page.addInitScript(() => {
    const createElement = Document.prototype.createElement;
    Document.prototype.createElement = function (tagName, ...args) {
      if (window.__failNextSend && tagName === 'div') {
        const stack = new Error().stack || '';
        if (stack.includes('appendMessage') && stack.includes('sendMessageUnlocked')) {
          window.__failNextSend = false;
          window.__sendSetupFailureHits = (window.__sendSetupFailureHits || 0) + 1;
          throw new DOMException('Verification fixture: user bubble creation failed', 'InvalidStateError');
        }
      }
      return createElement.call(this, tagName, ...args);
    };
  });
}

async function triggerSetupFailure(page, viewport) {
  await page.evaluate(() => { window.__failNextSend = true; });
  await send(page, viewport);
  await page.locator(NOTICE).waitFor({ state: 'visible' });
  assert.match(await page.locator(NOTICE).innerText(), /질문을 전송하지 못했습니다/);
  assert.equal(await page.evaluate(() => window.__sendSetupFailureHits), 1, 'Pre-stream fault did not fire');
}

const cases = {
  async A2({ page, wire, release }) {
    await page.locator(INPUT).fill(QUESTION);
    await page.locator(INPUT).evaluate(input => {
      input.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }));
      const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, isComposing: true });
      Object.defineProperty(enter, 'keyCode', { value: 229 });
      input.dispatchEvent(enter);
      input.dispatchEvent(new CompositionEvent('compositionend', { data: '요', bubbles: true }));
    });
    assert.equal(await page.locator(INPUT).inputValue(), QUESTION, 'IME Enter cleared the draft');
    assert.equal(wire.stream.length, 0, 'IME Enter started a stream');
    await page.locator(INPUT).press('Enter');
    await page.locator(SEND).evaluate(button => { for (let i = 0; i < 5; i++) button.click(); });
    release();
    await transcript(page, [['user', QUESTION], ['assistant', ANSWER]]);
    await assistantReady(page, ANSWER);
    assert.equal(wire.stream.length, 1, 'Expected one POST after real Enter and the click burst');
  },
  async A3({ page, viewport, wire }) {
    await triggerSetupFailure(page, viewport);
    assert.equal(wire.stream.length, 0);
    assert.equal(await page.locator(INPUT).inputValue(), QUESTION);
    assert(await page.locator(INPUT).isEnabled() && await page.locator(SEND).isEnabled(), 'Retry is locked');
  },
  async A4({ page, viewport, fixture, wire }) {
    const notice = page.locator(NOTICE);
    const retry = notice.locator('[data-action="settings-retry"]');
    await retry.waitFor({ state: 'visible' });
    assert.equal(await retry.innerText(), '설정 다시 확인');
    const text = await notice.innerText();
    assert.match(text, /개인 설정을 확인하지 못했습니다/);
    assert.doesNotMatch(text, /oauth|로그인/i);
    await page.locator(INPUT).fill(QUESTION);
    assert(await page.locator(SEND).isDisabled(), 'Settings failure left sending enabled');
    fixture.settingsStatus = 200;
    await press(page, viewport, `${NOTICE} [data-action="settings-retry"]`);
    await ready(page);
    assert(fixture.settingsGets.includes(503) && fixture.settingsGets.at(-1) === 200, 'Settings GET did not recover');
    await notice.waitFor({ state: 'hidden' });
    await send(page, viewport);
    await assistantReady(page, ANSWER);
    assert.equal(wire.stream.length, 1);
  },
  async A5({ page, viewport, wire }) {
    await send(page, viewport);
    const failure = page.locator(FAILURE);
    await failure.waitFor({ state: 'visible' });
    assert.match(await failure.innerText(), /실행 확인|새로고침|응답|연결/);
    assert(await page.locator(SEND).isDisabled(), 'Unconfirmed interrupted send left composer resend enabled');
    const checkBtn = page.locator(`${NOTICE} [data-action="check-unconfirmed-run"]`);
    await checkBtn.waitFor({ state: 'visible' });
    await press(page, viewport, `${NOTICE} [data-action="check-unconfirmed-run"]`);
    await page.locator('#historyPanel[open]').waitFor({ state: 'visible' });
    assert.equal(wire.stream.length, 1, 'Interrupted stream triggered another POST');
  },
  async A6({ page, viewport, fixture, wire }) {
    await send(page, viewport);
    await page.locator(FAILURE).waitFor({ state: 'visible' });
    const error = page.locator('#chatWindow .message.assistant[data-state="error"]');
    assert.match(await error.innerText(), /서버|오류|응답/);
    assert.equal(await page.locator(INPUT).inputValue(), QUESTION);
    assert(await page.locator(SEND).isEnabled(), 'Draft cannot be retried');
    assert.equal(wire.stream.length, 1, 'HTTP 500 triggered automatic resubmit');
    fixture.streamMode = 'complete';
    await press(page, viewport, SEND);
    await assistantReady(page, ANSWER);
    assert.equal(wire.stream.length, 2, 'Expected one manual retry');
    const firstKey = wire.stream[0]?.headers()?.['idempotency-key'];
    const secondKey = wire.stream[1]?.headers()?.['idempotency-key'];
    assert(firstKey && firstKey === secondKey, 'Manual retry did not reuse the original Idempotency-Key');
  },
  async A7({ page, wire }) {
    const cancelled = page.locator('[data-restored-run-status="cancelled"]');
    await cancelled.waitFor({ state: 'visible' });
    assert.match(await cancelled.innerText(), /취소되었습니다/);
    await transcript(page, [['user', QUESTION]]);
    assert(wire.detailGets.some(get => get.id === SESSION && get.probe && get.status === 200));
    assert.equal(wire.stream.length, 0, 'Cancelled restore started a stream');
  },
  async A8({ page, viewport, wire, result }) {
    await page.locator(INPUT).fill(QUESTION);
    await startFrames(page);
    await press(page, viewport, SEND);
    await immediateSendUi(page, QUESTION);
    await assistantReady(page, ANSWER);
    assert(await page.locator('.composer-dock').isVisible() && await page.locator(SEND).isVisible());
    assert(await page.evaluate(() => {
      const rect = document.querySelector('#sendBtn').getBoundingClientRect();
      return document.documentElement.scrollWidth <= innerWidth + 2 && rect.left >= 0 && rect.right <= innerWidth + 2;
    }), 'Composer or send button overflows viewport');
    result.frames = await page.evaluate(() => window.__sendFrameSample);
    assert(result.frames.ticks >= 3 && result.frames.maxGapMs <= 1500, 'Main thread stalled during send');
    assert.equal(wire.stream.length, 1);
  },
  async A9({ page, viewport, fixture, wire }) {
    const [first, second] = fixture.sessions.values();
    for (const session of [first, second, first]) {
      await chooseSession(page, viewport, session.id);
      await transcript(page, session.messages.map(({ role, content }) => [role, content]));
    }
    await triggerSetupFailure(page, viewport);
    await openHistory(page, viewport);
    await press(page, viewport, '#newChatBtn');
    await transcript(page, []);
    await page.locator(NOTICE).waitFor({ state: 'hidden' });
    await page.locator(EMPTY).waitFor({ state: 'visible' });
    assert.equal(wire.stream.length, 0);
  },
  async A10({ page, viewport, wire, result }) {
    await send(page, viewport);
    await assistantReady(page, ANSWER);
    result.traceToggled = await toggleTrace(page, true);
    await press(page, viewport, '#chatWindow [data-answer-copy]');
    await page.waitForFunction(() => {
      const btn = document.querySelector('#chatWindow [data-answer-copy]');
      return Boolean(btn && (btn.value || btn.textContent || '').includes('복사됨'));
    });
    assert.equal(await page.evaluate(() => window.__copiedAnswer), ANSWER);
    assert(await page.locator(INPUT).isEnabled(), 'Composer remains locked after final');
    assert.equal(wire.stream.length, 1);
  }
};

async function prepareFixture(page, name) {
  const fixture = { sessions: new Map(), settingsStatus: name === 'A4' ? 503 : 200, settingsGets: [],
    streamMode: ({ A5: 'partial', A6: 'http500' })[name] ?? 'complete' };
  if (name === 'A3' || name === 'A9') await setupFailure(page);
  if (name === 'A7') {
    fixture.sessions.set(SESSION, sessionDetail(SESSION, '취소된 대화', QUESTION, null,
      { currentRun: true, runStatus: 'cancelled', running: false }));
    await page.addInitScript(id => sessionStorage.setItem('chat.currentSessionId', String(id)), SESSION);
  }
  if (name === 'A9') {
    fixture.sessions.set(1718, sessionDetail(1718, '첫 번째 대화', '첫 번째 질문', '첫 번째 답변'));
    fixture.sessions.set(1719, sessionDetail(1719, '두 번째 대화', '두 번째 질문', '두 번째 답변'));
  }
  if (name === 'A10') {
    await page.addInitScript(() => Object.defineProperty(navigator, 'clipboard', {
      configurable: true, value: { async writeText(value) { window.__copiedAnswer = value; } }
    }));
  }
  return fixture;
}

function finalFrames(body) {
  return body.replace(/\r\n?/g, '\n').split('\n\n').slice(0, -1).flatMap(frame => {
    const lines = frame.split('\n');
    if (!lines.some(line => /^event:\s*final\s*$/.test(line))) return [];
    const value = JSON.parse(lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n'));
    return value?.type === 'final' ? [value] : [];
  });
}

async function bounded(task, timeout, reason) {
  const abort = new AbortController();
  try {
    return await Promise.race([task, delay(timeout, null, { signal: abort.signal }).then(() => { throw new Error(reason); })]);
  } finally { abort.abort(); }
}

async function resolveLiveModel(origin) {
  const res = await fetch(new URL('/api/chat/models', origin), { cache: 'no-store', signal: AbortSignal.timeout(WAIT) });
  assert.equal(res.status, 200, 'Live model catalog unavailable');
  const rows = await res.json();
  const findSelectable = id => Array.isArray(rows) ? rows.find(row => row?.id === id && row.selectable) : null;
  for (const id of LIVE_MODEL_PRIORITY) {
    const candidate = findSelectable(id);
    if (candidate) return candidate;
  }
  throw new Error(`No policy regression model selectable on ${origin}`);
}

async function liveA1({ page, viewport, wire, result, screenshot, target }) {
  const chosen = await resolveLiveModel(target.origin);
  const chosenId = chosen.id;
  const chosenModelId = chosen.modelId || chosenId;
  let forwarded = false;
  await page.route(url => url.origin === target.origin && url.pathname === STREAM, route => {
    const request = route.request();
    if (request.method() !== 'POST') return route.continue();
    const payload = request.postDataJSON();
    if (forwarded || payload?.message !== QUESTION || payload?.model !== chosenId || payload?.attach === true) return route.abort();
    forwarded = true;
    return route.continue();
  });
  await ready(page);
  await press(page, viewport, '#modelBrowserTrigger');
  const searchBox = page.locator('#modelBrowser [data-model-search]');
  await searchBox.waitFor({ state: 'visible' });
  await searchBox.fill(chosenModelId);
  const choiceSelector = `#modelBrowser .model-choice-select[data-model-id="${chosenId}"]`;
  await page.locator(choiceSelector).waitFor({ state: 'visible' });
  await press(page, viewport, choiceSelector);
  if (await page.locator('#modelSelectionMode').inputValue() !== 'strict') {
    if (!(await page.locator('#modelBrowser[open]').count())) {
      await press(page, viewport, '#modelBrowserTrigger');
    }
    if (await page.locator('#chatStrategyPanel').isHidden()) {
      await press(page, viewport, '#chatStrategyTrigger');
      await page.locator('#modelSelectionMode').waitFor({ state: 'visible' });
    }
    await page.locator('#modelSelectionMode').selectOption('strict');
  }
  if (await page.locator('#modelBrowser[open]').count()) {
    await press(page, viewport, '#modelBrowser [data-model-close]');
  }
  assert.equal(await page.locator('#modelSelect').inputValue(), chosenId);
  result.requestedModel = chosenId;
  await page.locator(INPUT).fill(QUESTION);
  await startFrames(page);
  const responseReady = page.waitForResponse(response => new URL(response.url()).pathname === STREAM
    && response.request().method() === 'POST', { timeout: 90_000 });
  // Claim the waiter immediately so a failed gesture does not leave a rejected promise behind.
  responseReady.catch(() => {});
  await press(page, viewport, SEND);
  await immediateSendUi(page, QUESTION);
  assert.equal(wire.navigations, 1, 'Unexpected navigation during send');
  const final = await bounded((async () => {
    const response = await responseReady;
    result.streamHttpStatus = response.status();
    assert.equal(response.status(), 200, 'Stream request failed');
    assert.match(response.headers()['content-type'] ?? '', /^text\/event-stream\b/i);
    await page.waitForFunction(() => {
      const assistant = Array.from(document.querySelectorAll('#chatWindow .message.assistant')).at(-1);
      if (!assistant) return false;
      return assistant.dataset.state === 'ready' || assistant.dataset.state === 'error'
        || Boolean(document.querySelector('#chatWindow .message.assistant .chat-failure-notice'));
    }, { timeout: 90_000 });
    try {
      const frames = finalFrames(await response.text());
      assert.equal(frames.length, 1, 'Expected one complete final SSE frame');
      const [frame] = frames;
      assert(typeof frame.data === 'string' && frame.data.trim() && !frame.generationTermination, 'Assistant generation did not finish cleanly');
      return frame;
    } catch (error) {
      if (!/Network\.getResponseBody|Protocol error/i.test(String(error?.message || ''))) throw error;
      const failureCount = await page.locator(FAILURE).count();
      const domState = await page.evaluate(() => {
        const assistant = Array.from(document.querySelectorAll('#chatWindow .message.assistant')).at(-1);
        const traceText = document.querySelector('#chatWindow [data-chat-execution-trace]')?.textContent || '';
        return {
          state: assistant?.dataset?.state || null,
          ariaText: assistant?.dataset?.ariaText || '',
          sessionId: Number(assistant?.dataset?.sessionId || sessionStorage.getItem('chat.currentSessionId') || 0),
          traceText
        };
      });
      if (failureCount > 0 || domState.state === 'error') {
        throw new Error(`Assistant ended in failure state (${domState.state})`);
      }
      assert.equal(domState.state, 'ready', 'Assistant did not reach ready state');
      assert(typeof domState.ariaText === 'string' && domState.ariaText.trim(), 'Assistant text is empty after stream cancel');
      assert(Number.isSafeInteger(domState.sessionId) && domState.sessionId > 0, 'Session ID missing after stream cancel');
      const detail = await page.evaluate(async id => {
        const r = await fetch(`/api/chat/sessions/${id}`, { credentials: 'same-origin', cache: 'no-store' });
        return r.ok ? r.json() : null;
      }, domState.sessionId);
      assert(detail && Array.isArray(detail.messages)
        && detail.messages.some(m => m?.role === 'user')
        && detail.messages.some(m => m?.role === 'assistant' && String(m?.content || '').trim()),
        'Saved session detail missing user/assistant messages');
      const traceObserved = detail.turnTraces?.at(-1)?.facts?.observedModel || detail.modelUsed || null;
      return {
        sessionId: domState.sessionId,
        data: domState.ariaText,
        observedModel: traceObserved,
        executionTrace: { facts: { observedModel: traceObserved } }
      };
    }
  })(), 90_000, 'Assistant stream exceeded 90 seconds');
  const observed = final.executionTrace?.facts?.observedModel ?? final.observedModel;
  result.observedModel = typeof observed === 'string' && /^[\w.:/@+-]{1,100}$/.test(observed) ? observed : null;
  assert(Number.isSafeInteger(final.sessionId) && final.sessionId > 0, 'Final SSE has no session ID');
  result.sessionId = final.sessionId;
  await transcript(page, [['user', QUESTION], ['assistant', null]]);
  await assistantReady(page, null);
  assert.equal(await page.locator(FAILURE).count(), 0, 'Final answer displays a failure notice');
  await Promise.all(wire.ackReads);
  assert(wire.acks.every(ack => ack.status === 200 && ack.acknowledged), 'An observed ACK failed');
  result.ackObserved = wire.acks.some(ack => ack.status === 200 && ack.acknowledged);
  result.frames = await page.evaluate(() => window.__sendFrameSample);
  assert(result.frames.maxGapMs <= 1500, 'Main thread stalled during send');
  result.traceToggled = await toggleTrace(page, true);
  await screenshot('answered');
  assert.equal(wire.navigations, 1, 'Unexpected reload before explicit reload');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await transcript(page, [['user', QUESTION], ['assistant', null]]);
  assert(wire.detailGets.some(get => get.id === final.sessionId && get.probe && get.status === 200), 'Reload did not fetch the saved transcript');
  result.reloadRestored = true;
  await screenshot('reload');
  await openHistory(page, viewport);
  await press(page, viewport, '#newChatBtn');
  await transcript(page, []);
  const detailCount = wire.detailGets.length;
  await chooseSession(page, viewport, final.sessionId);
  await transcript(page, [['user', QUESTION], ['assistant', null]]);
  assert(wire.detailGets.slice(detailCount).some(get => get.id === final.sessionId && !get.probe && get.status === 200), 'History click did not reopen the saved session');
  result.historyReopenRestored = true;
  await screenshot('history-reopen');
  assert.equal(wire.stream.length, 1, 'Expected exactly one stream POST across send and restore');
  assert.equal(wire.navigations, 2, 'Expected only the initial load and explicit reload');
  assert([chosenId, chosenModelId].includes(result.observedModel), `Requested model ${chosenId} was unobserved or mismatched: ${result.observedModel}`);
}

async function runCase(browser, options, viewport, name, stopLive) {
  const result = { status: 'FAIL', consoleErrors: [], pageerrors: [], screenshots: [] };
  const live = name === 'A1';
  if (live) Object.assign(result, { sessionId: null, requestedModel: null, observedModel: null,
    ackObserved: false, reloadRestored: false, historyReopenRestored: false });
  const context = await browser.newContext({ ...VIEWPORTS[viewport], serviceWorkers: 'block' });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(WAIT);
    const wire = observe(page, options.url, result);
    const screenshot = async label => {
      if (!options.screenshots) return;
      const file = path.join(options.screenshots, `${viewport}-${name}-${label}.png`);
      await page.screenshot({ path: file, timeout: WAIT });
      result.screenshots.push(file);
    };
    let release;
    try {
      const fixture = live ? null : await prepareFixture(page, name);
      if (name === 'A2') fixture.releaseStream = new Promise(resolve => { release = resolve; });
      if (!live) await installFixture(page, options.url, fixture);
      const response = await page.goto(options.url.href, { waitUntil: 'domcontentloaded', timeout: 30_000 });
      assert.equal(response?.status(), 200, 'Chat document did not load');
      if (name !== 'A4') await ready(page);
      const args = { page, viewport, wire, result, fixture, screenshot, release, target: options.url };
      await (live ? liveA1(args) : cases[name](args));
      if (!live) assert.equal(wire.navigations, 1, 'Unexpected reload or page navigation');
      assert.equal(result.pageerrors.length, 0, 'Uncaught page errors');
      result.status = 'PASS';
    } catch (error) {
      result.error = error instanceof assert.AssertionError || !live ? error.message.split('\n')[0]
        : diagnostic(error.message, error.name);
      await screenshot('failure').catch(() => {});
    } finally {
      release?.();
      result.streamPosts = wire.stream.length;
      result.documentNavigations = wire.navigations;
      if (live) {
        await bounded(Promise.all(wire.ackReads), WAIT, 'ACK response body timed out').catch(() => {});
        result.ackObserved = wire.acks.length > 0;
        result.acks = wire.acks;
        result.stopHttpStatuses = [...wire.statuses];
        if (wire.statuses.size) stopLive.value = true;
      }
    }
  } finally { await context.close(); }
  return result;
}

async function main(options) {
  const report = { url: `${options.url.origin}${options.url.pathname}`, liveA1: options.live, assetParity: null, viewports: {} };
  let browser;
  try {
    report.assetParity = await assetParity(options.url.origin);
    if (options.live && !options.screenshots) options.screenshots = await mkdtemp(path.join(tmpdir(), 'chat-send-a1-'));
    if (options.screenshots) await mkdir(options.screenshots, { recursive: true });
    browser = await launchBrowser();
    const stopLive = { value: false };
    for (const viewport of options.viewports) {
      const checks = report.viewports[viewport] = {};
      checks.A1 = options.live && !stopLive.value ? await runCase(browser, options, viewport, 'A1', stopLive)
        : { status: options.live ? 'BLOCKED' : 'SKIP', reason: options.live ? 'prior_live_http_stop' : 'live_a1_not_requested' };
      for (const name of Object.keys(cases)) checks[name] = await runCase(browser, options, viewport, name, stopLive);
    }
  } catch (error) {
    report.error = diagnostic(error.message, error.name);
  } finally { await browser?.close(); }
  const results = Object.values(report.viewports).flatMap(Object.values);
  report.pass = !report.error && report.assetParity?.pass === true
    && results.length === options.viewports.length * 10 && results.every(check => ['PASS', 'SKIP'].includes(check.status));
  const json = `${JSON.stringify(report, null, 2)}\n`;
  if (options.out) {
    await mkdir(path.dirname(path.resolve(options.out)), { recursive: true });
    await writeFile(options.out, json, 'utf8');
  } else process.stdout.write(json);
  process.exitCode = report.pass ? 0 : 1;
}

if (process.argv.slice(2).includes('--help')) console.log(USAGE);
else {
  let options;
  try { options = parseArgs(process.argv.slice(2)); }
  catch (error) { console.error(`${error.message}\n${USAGE}`); process.exitCode = 2; }
  if (options) await main(options);
}
