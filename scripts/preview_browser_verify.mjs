import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import {
  ROOT, expectedAssetsFromJar, selectTraceModel, sha256,
} from './chat_public_browser_verify.mjs';

const require = createRequire(import.meta.url);
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const MODEL = 'chatgpt-oauth:gpt-6.2-sol';
const PROMPT = '[devin-test] 공식 Git 문서에서 git status의 목적을 확인하고 한 문장과 출처를 제공해 주세요.';
const RUN_ID = 'private-preview-' + new Date().toISOString().slice(0, 10);
const progress = {};

function loadChromium() {
  for (const dependency of ['playwright', 'playwright-core',
    path.join(ROOT, 'var/input-verify/node_modules/playwright-core')]) {
    try {
      const { chromium } = require(dependency);
      if (chromium) return chromium;
    } catch (error) {
      if (error.code !== 'MODULE_NOT_FOUND') throw error;
    }
  }
  throw new Error('PLAYWRIGHT_UNAVAILABLE');
}

function requireFact(condition, reason) {
  if (!condition) throw new Error(reason);
}

function modelPolicy(...args) {
  const variables = ['SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA'];
  const env = Object.fromEntries(variables.filter(key => process.env[key]).map(key => [key, process.env[key]]));
  const result = spawnSync('python', ['-B', path.join(ROOT, 'scripts/test_model_policy.py'), ...args],
    { cwd: ROOT, env, encoding: 'utf-8', timeout: 15000, windowsHide: true });
  requireFact(result.status === 0, 'MODEL_POLICY_' + args[0].toUpperCase() + '_BLOCKED');
  return JSON.parse(result.stdout);
}

async function signIn(page, base) {
  await page.goto(base + '/chat', { waitUntil: 'domcontentloaded' });
  requireFact(new URL(page.url()).pathname === '/login', 'ANONYMOUS_CHAT_ALLOWED');
  const denied = await page.request.get(base + '/api/chat/models', { maxRedirects: 0 });
  requireFact(denied.status() === 403, 'ANONYMOUS_API_ALLOWED');
  await page.locator('#username').fill('admin');
  await page.locator('#password').fill(process.env.LMS_ADMIN_BOOTSTRAP_PASSWORD);
  await Promise.all([page.waitForURL(url => url.pathname !== '/login'),
    page.getByRole('button', { name: 'Sign in' }).click()]);
}

async function proveAssets(page, base, jar) {
  const scripts = await page.locator('script[src]').evaluateAll(nodes => nodes.map(node => node.src));
  const url = scripts.find(src => new URL(src).origin === base && new URL(src).pathname === '/js/chat.js');
  requireFact(url, 'CHAT_JS_REFERENCE_MISSING');
  const expected = expectedAssetsFromJar(jar).get('/js/chat.js');
  const response = await page.request.get(url);
  const actual = sha256(await response.body());
  requireFact(response.ok() && expected === actual, 'CHAT_JS_ARCHIVE_MISMATCH');
  return actual;
}

export function parseFinal(text) {
  const frames = text.replace(/\r\n/g, '\n').split('\n\n');
  const dataOf = frame => frame.split('\n').filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
  for (const frame of frames.filter(chunk => /^event: ?error$/m.test(chunk))) {
    const raw = dataOf(frame);
    let detail = raw;
    try { detail = JSON.parse(raw)?.data ?? raw; } catch { /* Plain SSE error text. */ }
    const code = /^chatgpt_oauth_http_(401|403|429)$/.exec(detail);
    if (code) throw new Error(`PROVIDER_HTTP_${code[1]}`);
  }
  const finals = frames.filter(chunk => /^event: ?final$/m.test(chunk));
  requireFact(finals.length === 1, 'FINAL_EVENT_COUNT_INVALID');
  return JSON.parse(dataOf(finals[0]));
}

function officialGitStatusPage(value) {
  return typeof value === 'string'
    && /^https:\/\/(?:www\.)?git-scm\.com\/docs\/git-status(?:\/\d+\.\d+(?:\.\d+)?)?\/?(?:[?#][^\s]*)?$/i.test(value);
}

function explainsGitStatus(text) {
  return typeof text === 'string'
    && /\bgit\s+status\b/i.test(text)
    && /working[ -]+(?:tree|directory)|worktree|작업\s*(?:트리|디렉터리|공간)/i.test(text)
    && /\b(?:index|stag(?:e|ed|ing))\b|스테이징|인덱스|스테이지/i.test(text);
}

function officialCitations(final) {
  if (typeof final?.data !== 'string' || !Array.isArray(final.evidence)) return [];
  const prose = final.data.split(/^\s*#{1,6}\s+(?:sources|출처)\s*$/im, 1)[0];
  return final.evidence.flatMap(item => {
    const marker = /^(?:\[([A-Z]\d+)\]|([A-Z]\d+))$/i.exec(item?.marker || '');
    if (!marker || item.kind !== 'WEB' || !officialGitStatusPage(item.source)) return [];
    const id = (marker[1] || marker[2]).toUpperCase();
    const citation = new RegExp(`(?<!\\\\)\\[${id}\\](?:\\(([^\\s)]+)\\))?`, 'gi');
    return Array.from(prose.matchAll(citation), match => match[1]).some(link => !link || link === item.source)
      ? [{ marker: id, href: new URL(item.source).href }] : [];
  });
}

export function verifyOfficialWebAnswer(final, rendered) {
  return explainsGitStatus(final?.data) && explainsGitStatus(rendered?.text)
    && Array.isArray(rendered?.citations) && officialCitations(final).some(expected => rendered.citations.some(
      actual => actual.marker === expected.marker && actual.href === expected.href));
}

async function renderedOfficialCitations(body, final) {
  const citations = [];
  for (const { marker, href } of officialCitations(final)) {
    const inline = body.locator('a.answer-citation-link:visible').filter({ hasText: `[${marker}]` });
    const urls = await inline.evaluateAll(nodes => nodes.map(node => node.href));
    if (urls.includes(href)) { citations.push({ marker, href }); continue; }
    const chip = body.locator(`.answer-citation[data-marker="[${marker}]"]`);
    const control = chip.locator('button[popovertarget]:visible').first();
    if (!await control.isVisible()) continue;
    await control.click();
    const original = chip.locator('.citation-popover:popover-open a.source-original:visible').first();
    if (await original.isVisible() && await original.evaluate(node => node.href) === href) citations.push({ marker, href });
    await control.press('Escape');
  }
  return citations;
}

async function requireSearchPreference(page, base) {
  const settings = await page.goto(base + '/settings', { waitUntil: 'domcontentloaded' });
  requireFact(settings?.ok(), 'SETTINGS_UNAVAILABLE');
  const selected = await page.evaluate(async () => {
    const core = window.AwxSettingsCore;
    if (!core?.readPreferences || !core?.savePreferences) return null;
    const previous = await core.readPreferences(window);
    const applied = await core.savePreferences(window, previous, { searchMode: 'FORCE_LIGHT', useRag: true }, [], false);
    return applied?.effective?.searchMode;
  });
  requireFact(selected === 'FORCE_LIGHT', 'SEARCH_PREFERENCE_UNCONFIRMED');
}

async function verifyAnswer(page, base, buildId, output) {
  const catalog = await page.request.get(base + '/api/chat/models', { maxRedirects: 0 });
  requireFact(catalog.ok(), 'MODEL_CATALOG_UNAVAILABLE');
  const payload = await catalog.json();
  const models = Array.isArray(payload) ? payload : payload.models;
  requireFact(Array.isArray(models), 'MODEL_CATALOG_INVALID');
  const pathToCatalog = path.join(path.dirname(output), 'models-policy.json');
  fs.writeFileSync(pathToCatalog, JSON.stringify(models.map(({ id, modelId, status, selectable, provider, visibility }) =>
    ({ id, modelId, status, selectable, provider, visibility }))));
  requireFact(modelPolicy('resolve', '--purpose', 'quality', '--catalog', pathToCatalog, '--run', RUN_ID).selected === MODEL,
    'SOL62_NOT_SELECTED');
  requireFact(modelPolicy('budget', '--run', RUN_ID).remaining > 0, 'MODEL_BUDGET_EXHAUSTED');
  progress.stage = 'model-selection';
  await page.locator('#modelBrowserTrigger').waitFor({ state: 'visible' });
  await selectTraceModel(page, MODEL);
  progress.stage = 'stream-send';
  let approvedRequest;
  await page.route(url => url.origin === base && /^\/api\/chat\/(stream|sync)$/.test(url.pathname), async route => {
    const request = route.request();
    if (request.method() !== 'POST') return route.continue();
    const body = request.postDataJSON();
    const url = new URL(request.url());
    const matches = { stream: url.pathname === '/api/chat/stream', prompt: body?.message === PROMPT,
      model: body?.model === MODEL, strict: body?.modelSelectionMode === 'strict' && body.strictModelSelection === true };
    if (approvedRequest || !Object.values(matches).every(Boolean)) {
      progress.requestRejected = matches;
      return route.abort();
    }
    approvedRequest = request;
    progress.requestAdmitted = true;
    return route.continue();
  });
  await page.locator('#messageInput').fill(PROMPT);
  const [response] = await Promise.all([
    page.waitForResponse(item => item.request() === approvedRequest, { timeout: 65000 }),
    page.locator('#sendBtn').click(),
  ]);
  progress.stage = 'stream-response';
  let recordedStatus = response.status();
  let final;
  try {
    requireFact(response.ok(), `CHAT_HTTP_${response.status()}`);
    requireFact(response.headers()['x-awx-preview-build'] === buildId, 'ANSWER_BUILD_MISMATCH');
    final = parseFinal(await response.text());
  } catch (error) {
    const code = /^PROVIDER_HTTP_(401|403|429)$/.exec(error.message);
    if (code) recordedStatus = Number(code[1]);
    throw error;
  } finally {
    modelPolicy('record', '--agent', 'codex', '--purpose', 'quality', '--model', MODEL,
      '--run', RUN_ID, '--code', String(recordedStatus));
  }
  const facts = final.executionTrace?.facts;
  requireFact(['gpt-6.2-sol', MODEL].includes(facts?.observedModel)
    && ['chatgpt-oauth', 'chatgpt_oauth'].includes(facts?.observedProvider), 'ACTUAL_MODEL_MISMATCH');
  modelPolicy('check', '--selected', MODEL, '--observed', facts.observedModel, '--provider', facts.observedProvider,
    '--catalog', pathToCatalog);
  requireFact(Number.isSafeInteger(final.traceTurnId) && final.traceTurnId > 0
    && Number.isSafeInteger(final.sessionId) && final.sessionId > 0, 'REQUEST_TRACE_MISSING');
  const requestId = response.headers()['x-request-id'];
  requireFact(/^[a-zA-Z0-9_-]{8,128}$/.test(requestId || ''), 'REQUEST_ID_UNAVAILABLE');
  const trace = { requestId, traceTurnId: final.traceTurnId, sessionId: final.sessionId,
    requestedModel: MODEL, observedModel: facts.observedModel,
    webCount: facts['prompt.webCount'] ?? null, ragCount: facts['prompt.ragCount'] ?? null,
    evidenceCount: facts['prompt.citableEvidenceCount'] ?? null };
  progress.trace = trace;
  const answer = page.locator(`.message.assistant[data-answer-trace-turn-id="${final.traceTurnId}"][data-state="ready"]`);
  await answer.waitFor({ state: 'visible' });
  requireFact((await answer.innerText()).trim().length > 0, 'RENDERED_ANSWER_EMPTY');
  const body = answer.locator('.chat-answer-body');
  const bodyText = await body.innerText();
  const citations = await renderedOfficialCitations(body, final);
  progress.webProof = { terminalExplains: explainsGitStatus(final.data), renderedExplains: explainsGitStatus(bodyText),
    officialCitations: officialCitations(final).length, renderedCitations: citations.length };
  requireFact(verifyOfficialWebAnswer(final, { text: bodyText, citations }), 'OFFICIAL_WEB_ANSWER_UNVERIFIED');
  trace.officialWebCitation = 'PASS';
  const panel = answer.locator('xpath=following-sibling::*[not(contains(@class, "awx-trace-slot")) and not(contains(@class, "answer-provenance"))][1]')
    .filter({ has: page.locator('[data-chat-execution-trace]') });
  const heading = panel.locator(':scope > summary');
  await heading.waitFor({ state: 'visible' });
  if (!await panel.evaluate(node => node.open)) await heading.click();
  await panel.locator('[data-chat-execution-trace]').waitFor({ state: 'visible' });
  await heading.click();
  requireFact(!await panel.locator('[data-chat-execution-trace]').isVisible(), 'TRACE_COLLAPSE_UNCONFIRMED');
  progress.renderedAnswer = 'PASS';
  requireFact(trace.webCount > 0 && trace.evidenceCount > 0, 'CITABLE_EVIDENCE_MISSING');
  return trace;
}

async function verify(port, buildId, jar, uiOnly, output) {
  requireFact(['25080', '25082'].includes(port), 'UNEXPECTED_PREVIEW_PORT');
  requireFact(process.env.LMS_ADMIN_BOOTSTRAP_PASSWORD, 'OWNER_BOOTSTRAP_UNAVAILABLE');
  const base = `http://localhost:${port}`;
  const browser = await loadChromium().launch({ executablePath: CHROME, headless: true });
  try {
    const context = await browser.newContext();
    const page = await context.newPage();
    const cdp = await context.newCDPSession(page);
    const { product } = await cdp.send('Browser.getVersion');
    requireFact(/^(Chrome|HeadlessChrome)\//.test(product), 'CHROME_PRODUCT_UNVERIFIED');
    progress.stage = 'auth';
    await signIn(page, base);
    progress.ownerLogin = 'PASS';
    const response = await page.goto(base + '/chat', { waitUntil: 'domcontentloaded' });
    requireFact(response?.ok() && response.headers()['x-awx-preview-build'] === buildId, 'CHAT_BUILD_MISMATCH');
    await page.locator('#messageInput').waitFor({ state: 'visible' });
    const chatJsSha = await proveAssets(page, base, jar);
    Object.assign(progress, { stage: 'status', buildId, product, chatJsSha,
      commit: response.headers()['x-awx-preview-commit'], target: base });
    const status = await page.goto(base + '/preview', { waitUntil: 'domcontentloaded' });
    requireFact(status?.ok() && await page.getByRole('heading', { name: '개발 확인' }).isVisible(), 'STATUS_PAGE_UNAVAILABLE');
    const statusResponse = await page.request.get(base + '/preview/status', { maxRedirects: 0 });
    requireFact(statusResponse.ok() && (await statusResponse.json()).runningBuild === buildId, 'STATUS_BUILD_MISMATCH');
    progress.ownerStatus = 'PASS';
    let trace = null;
    if (!uiOnly) {
      progress.stage = 'search-preference';
      await requireSearchPreference(page, base);
      await page.goto(base + '/chat', { waitUntil: 'domcontentloaded' });
      trace = await verifyAnswer(page, base, buildId, output);
    }
    return { status: uiOnly ? 'UI_ONLY_PASS' : 'PASS', buildId, product, chatJsSha,
      commit: response.headers()['x-awx-preview-commit'], target: base, trace };
  } finally {
    await browser.close();
  }
}

async function main() {
  const [port, buildId, output, jar, mode] = process.argv.slice(2);
  try {
    const result = await verify(port, buildId, jar, mode === '--ui-only', output);
    fs.writeFileSync(output, JSON.stringify(result), { encoding: 'utf-8', flag: 'w' });
  } catch (error) {
    // Playwright failures can include locators, navigation details and content. Save only an allowlisted code.
    const reason = /^[A-Z_0-9]{3,80}$/.test(error.message) ? error.message : 'CHROME_VERIFICATION_ERROR';
    fs.writeFileSync(output, JSON.stringify({ status: 'FAIL', reason, ...progress }), { encoding: 'utf-8', flag: 'w' });
    process.exitCode = 1;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main();
