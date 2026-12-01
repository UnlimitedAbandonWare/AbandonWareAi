#!/usr/bin/env node
'use strict';
// Replay only pinned public fixtures through the actual 600x600 lens renderer.
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const crypto = require('node:crypto');
const {createRequire} = require('node:module');
const {spawnSync} = require('node:child_process');
const {pathToFileURL} = require('node:url');
const ROOT = path.resolve(__dirname, '..');
const STATIC = path.join(ROOT, 'main/resources/static');
const OUTPUT = path.join(ROOT, 'output/answer-quality');
const INDEX = '/assets/display/meta/index.html';
const hash = data => crypto.createHash('sha256').update(data).digest('hex');

function allowedRequest(url, method, origin, assets) {
  try {const parsed = new URL(url); return method === 'GET' && parsed.origin === origin &&
    !parsed.username && !parsed.password && assets.has(parsed.pathname);}
  catch {return false;}
}

function analyze(observed) {
  if (!observed.complete) return {status: 'NOT_RUN', reasonCodes: ['render_incomplete'], score: null};
  const reasons = [];
  if (observed.target !== 'lens' || observed.renderTarget !== 'lens') reasons.push('wrong_render_target');
  if (observed.staleFrames > 0) reasons.push('stale_frame');
  if (!observed.coverage?.length || observed.coverage.some(ms => ms < observed.temporalMinimumMs)) reasons.push('temporal_content_loss');
  if (Object.values(observed.criticalCoverage || {}).some(ms => ms < observed.temporalMinimumMs)) reasons.push('critical_span_loss');
  if (observed.stateChecks && Object.values(observed.stateChecks).some(value => value !== true)) reasons.push('state_integrity');
  return {status: reasons.length ? 'FAIL' : 'PASS', reasonCodes: reasons, score: null};
}

function suiteExit(observations, expectedCount, errors) {
  if (observations.length !== expectedCount || observations.some(o => !o.complete)) return 4;
  return errors || observations.some(o => !o.expectationMatched) ? 1 : 0;
}

function loadAssets() {
  const html = fs.readFileSync(path.join(STATIC, INDEX), 'utf8');
  const assets = new Map([[INDEX, path.join(STATIC, INDEX)]]);
  for (const match of html.matchAll(/<script[^>]+src="([^"]+)"/g)) {
    const route = new URL(match[1], 'http://fixture.invalid' + INDEX).pathname;
    const file = path.resolve(STATIC, '.' + route);
    if (!file.startsWith(STATIC + path.sep)) throw Error('asset_escape');
    assets.set(route, file);
  }
  return assets;
}

async function fixtureServer(assets) {
  const blocked = [];
  const server = http.createServer((request, response) => {
    const route = new URL(request.url, 'http://127.0.0.1').pathname;
    if (request.method !== 'GET' || !assets.has(route)) {
      blocked.push({method: request.method, path: route}); response.writeHead(403).end(); return;
    }
    response.setHeader('Content-Type', route.endsWith('.html') ? 'text/html; charset=utf-8' : 'text/javascript; charset=utf-8');
    response.end(fs.readFileSync(assets.get(route)));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  return {server, blocked, origin: 'http://127.0.0.1:' + server.address().port};
}

function loadBrowser() {
  const local = createRequire(path.join(ROOT, 'var/input-verify/package.json'));
  return {chromium: local('playwright-core').chromium, version: local('playwright-core/package.json').version};
}

// Runs inside the real browser document; only the receipt callback is a local spy.
async function observeInPage({caseRow, candidate}) {
  await document.fonts.ready;
  const answer = document.querySelector('#nova-answer');
  const panel = document.querySelector('#nova-focus');
  const receipts = [], diagnostics = [], timeline = [], stateChecks = {};
  let complete = false, staleFrames = 0, doneAt = null, previousAt = null, previousVisible = new Set();
  const full = candidate.actualOutput;
  const projected = window.NovaFocusFlow.publicText(window.NovaFocusFlow.urlFreeText(full), true);
  const graphemes = Array.from(new Intl.Segmenter('ko', {granularity: 'grapheme'}).segment(projected));
  const offsets = graphemes.map(g => g.index), coverage = graphemes.map(() => 0);
  const criticalCoverage = Object.fromEntries(caseRow.display.criticalSpans.map(text => [text, 0]));
  const start = performance.now();
  let firstRowOffset = 0, lastText = '', stage = 0;
  let previousRowOffsets = [], rolloverPending = false, nextFirstOffset = 0;
  const snap = {active: true, phase: 'PRESENTING', serverInstanceId: 'SYNTH-SERVER',
    activationId: caseRow.caseId, turnId: caseRow.caseId + '-TURN', stateVersion: 1,
    answerVersion: 1, renderTarget: 'lens', draftText: '', questionText: caseRow.question,
    answerText: full, answerComplete: true, idleRemainingMs: 60000, renderReceiptTicket: 'a'.repeat(64),
    presentation: {sequentialTextEnabled: true, charIntervalMs: 50, maxVisibleLines: 6,
      autoFadeEnabled: false, tailHoldMs: 2000, fadeMs: 200}};
  const projection = window.NovaFocus.createProjection({host: window, document, target: 'lens', panel,
    status: document.querySelector('#nova-status'), draft: document.querySelector('#nova-draft'),
    question: document.querySelector('#nova-question'), answer,
    receipt: async (name, detail) => {receipts.push({name, turnId: detail.turnId, answerVersion: detail.answerVersion});},
    diagnostic: (name) => {diagnostics.push(name); if (name === 'presentation_done') {complete = true; doneAt = performance.now();}}});
  if (caseRow.display.scenario === 'partial-final') {
    projection.update({...snap, answerText: full.slice(0, 8), answerComplete: false, answerPrefixStable: true});
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    projection.update({...snap, stateVersion: 2}); stateChecks.partialFinal = true;
  } else projection.update(snap);
  const minimum = caseRow.display.minimumVisibleMs;
  while (performance.now() - start < 90000) {
    await new Promise(resolve => requestAnimationFrame(resolve));
    const now = performance.now(), delta = previousAt == null ? 0 : Math.min(50, now - previousAt);
    const bounds = answer.getBoundingClientRect(), visible = new Set();
    const rows = Array.from(answer.children), visibleTexts = [];
    if (rows.length > 1 && rows[0].textContent === '' && !rolloverPending) {
      rolloverPending = true;
      nextFirstOffset = previousRowOffsets[1] ?? firstRowOffset;
    } else if (rolloverPending && rows[0]?.textContent) {
      firstRowOffset = nextFirstOffset;
      rolloverPending = false;
    }
    const rowOffsets = [];
    let searchOffset = firstRowOffset;
    for (let rowIndex = 0; rowIndex < rows.length; rowIndex++) {
      const row = rows[rowIndex], text = row.textContent;
      if (!text) continue;
      const index = projected.indexOf(text, rowIndex === 1 && rolloverPending ? nextFirstOffset : searchOffset);
      if (index < 0) {if (text.includes('STALE-SYNTH')) staleFrames++; continue;}
      rowOffsets[rowIndex] = index;
      if (rowIndex === 0) firstRowOffset = index;
      searchOffset = index + text.length;
      const node = row.firstChild, style = getComputedStyle(row), rowBounds = row.getBoundingClientRect();
      if (!node || panel.hidden || Number(getComputedStyle(answer).opacity) < .95 || Number(style.opacity) < .95) continue;
      let visibleText = '';
      for (const segment of new Intl.Segmenter('ko', {granularity: 'grapheme'}).segment(text)) {
        const range = document.createRange(); range.setStart(node, segment.index); range.setEnd(node, segment.index + segment.segment.length);
        const rect = range.getBoundingClientRect();
        // Range boxes include font leading beyond the line box. Vertical clipping
        // follows the transformed rendered row; horizontal coverage stays glyph-based.
        if (rect.width > 0 && rect.height > 0 && rect.left >= bounds.left - .5 && rect.right <= bounds.right + .5 &&
            rowBounds.top >= bounds.top - .5 && rowBounds.bottom <= bounds.bottom + .5 &&
            rowBounds.top >= 0 && rowBounds.bottom <= 600) {
          const g = offsets.indexOf(index + segment.index);
          if (g >= 0) visible.add(g);
          visibleText += segment.segment;
        }
      }
      visibleTexts.push(visibleText);
    }
    const text = visibleTexts.join('');
    previousRowOffsets = rowOffsets;
    const observedTurnId = document.querySelector('#nova-question').dataset.turnId || null;
    if (text && observedTurnId !== snap.turnId) staleFrames++;
    for (const g of visible) if (previousVisible.has(g)) coverage[g] += delta;
    for (const critical of Object.keys(criticalCoverage)) if (text.includes(critical) && lastText.includes(critical)) criticalCoverage[critical] += delta;
    if (text !== lastText || visible.values().next().value !== previousVisible.values().next().value)
      timeline.push({atMs: Math.round(now - start), text, turnId: observedTurnId,
        inputAnswerVersion: 1, graphemeOffsets: Array.from(visible), opacity: Number(getComputedStyle(answer).opacity)});
    previousAt = now; previousVisible = visible; lastText = text;
    if (stage === 0 && text.length > 10) {
      stage = 1;
      if (caseRow.display.scenario === 'stale-turn') {
        projection.update({...snap, stateVersion: 0, turnId: 'STALE', answerText: 'STALE-SYNTH'});
        stateChecks.staleRejected = !answer.textContent.includes('STALE-SYNTH');
      }
      if (caseRow.display.scenario === 'reconnect') {
        projection.update(snap, false); projection.update({...snap, stateVersion: 2}, true, 'CONNECTED');
        stateChecks.reconnected = projection.isActive();
      }
      if (caseRow.display.scenario === 'stop') {
        projection.togglePause(); const before = answer.textContent;
        const until = performance.now() + 150;
        while (performance.now() < until) await new Promise(resolve => requestAnimationFrame(resolve));
        stateChecks.pauseStable = before === answer.textContent; projection.togglePause();
      }
    }
    if (complete && now - doneAt >= minimum + 80) break;
  }
  const finalViewport = answer.textContent;
  if (caseRow.display.scenario === 'close') {
    // The lens receiver's pagehide owner calls dispose (receiver.js), not the
    // Fold-only dismiss keepalive behavior.
    projection.dispose(); projection.update({...snap, stateVersion: 2});
    await new Promise(resolve => requestAnimationFrame(resolve));
    stateChecks.closedLateFinalHidden = panel.hidden;
  }
  const result = {caseId: caseRow.caseId, candidateId: candidate.candidateId, dataClass: 'synthetic_public',
    complete, target: 'lens', renderTarget: 'lens', generationMode: 'fixture', judgeMode: 'mock',
    observationLayer: 'browser_render', deviceObserved: false, fullAnswer: full, projectedAnswer: projected,
    finalViewport, coverage: coverage.filter((_, i) => /\S/u.test(graphemes[i].segment)), criticalCoverage,
    temporalMinimumMs: minimum, timeline, staleFrames, stateChecks, receipts, elapsedMs: performance.now() - start,
    font: getComputedStyle(answer).fontFamily, viewport: [innerWidth, innerHeight],
    correlation: {serverInstanceId: snap.serverInstanceId, activationId: snap.activationId, turnId: snap.turnId, answerVersion: 1}};
  window.__aqProjection = projection;
  return result;
}

function parseArgs(argv) {
  const options = {mode: 'fixture', surface: 'display', dataset: path.join(ROOT, 'docs/evaluation/answer-quality/cases.synthetic.jsonl')};
  const known = new Set(['mode', 'surface', 'dataset', 'run', 'out']);
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i].replace(/^--/, '');
    if (!known.has(key) || !argv[i + 1]) throw Error('invalid_arguments');
    options[key] = argv[i + 1];
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(options.run || '')) throw Error('invalid_run');
  return options;
}

async function main(argv) {
  const options = parseArgs(argv);
  if (options.mode !== 'fixture') {console.log(JSON.stringify({status: 'HOLD', reasonCode: 'product_spec_unverified'})); return 5;}
  if (options.surface !== 'display') throw Error('display_surface_required');
  const validation = spawnSync('python', ['-X', 'utf8', '-B', path.join(ROOT, 'scripts/answer_quality_eval.py'),
    'validate', '--dataset', options.dataset], {cwd: ROOT, encoding: 'utf8', timeout: 15000});
  if (validation.status !== 0) throw Error('dataset_validation_failed');
  const cases = fs.readFileSync(options.dataset, 'utf8').trim().split(/\r?\n/).map(JSON.parse).filter(row => row.surface === 'display');
  const expectationsPath = path.join(path.dirname(options.dataset), 'expected-runs.json');
  const expectations = JSON.parse(fs.readFileSync(expectationsPath, 'utf8')).browser;
  if (!expectations || expectations.observations !== 24) throw Error('browser_expectations_missing');
  const out = path.resolve(options.out || path.join(OUTPUT, options.run));
  if (path.dirname(out) !== OUTPUT || path.basename(out) !== options.run || fs.existsSync(out)) throw Error('output_invalid_or_exists');
  for (let current = path.dirname(out); current !== path.dirname(current); current = path.dirname(current)) {
    if (fs.existsSync(current) && fs.lstatSync(current).isSymbolicLink()) throw Error('output_link_rejected');
  }
  const runnerHash = hash(fs.readFileSync(__filename));
  const assets = loadAssets(), service = await fixtureServer(assets), dependency = loadBrowser();
  let browser;
  const observations = [], blocked = [], errors = [];
  fs.mkdirSync(out, {recursive: true});
  try {
    browser = await dependency.chromium.launch({headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'});
    for (const caseRow of cases) for (const candidate of caseRow.candidates) {
      const context = await browser.newContext({viewport: {width: 600, height: 600}, deviceScaleFactor: 1,
        locale: 'ko-KR', serviceWorkers: 'block'});
      try {
        await context.route('**/*', async route => {
          if (allowedRequest(route.request().url(), route.request().method(), service.origin, assets)) await route.continue();
          else {blocked.push({method: route.request().method(), path: new URL(route.request().url()).pathname}); await route.abort();}
        });
        const page = await context.newPage();
        page.on('pageerror', () => errors.push('browser_page_error'));
        await page.goto(service.origin + INDEX + '?static=1');
        await page.waitForFunction(() => !!window.NovaFocus && !!window.NovaFocusFlow);
        const observed = await page.evaluate(observeInPage, {caseRow, candidate});
        observed.verdict = analyze(observed);
        observed.expectedStatus = expectations.failures.includes(caseRow.caseId + ':' + candidate.candidateId) ? 'FAIL' : 'PASS';
        observed.expectationMatched = observed.verdict.status === observed.expectedStatus;
        const name = caseRow.caseId + '-' + candidate.candidateId + '.png';
        await page.screenshot({path: path.join(out, name)});
        await page.evaluate(() => window.__aqProjection?.dispose());
        observed.screenshot = name; observations.push(observed);
        console.log(JSON.stringify({caseId: observed.caseId, candidateId: observed.candidateId,
          renderStatus: observed.verdict.status, reasons: observed.verdict.reasonCodes, complete: observed.complete}));
      } finally {await context.close();}
    }
    const result = {schemaVersion: 'demo1.answer-quality.browser.v1', runId: options.run,
      observations, browserVersion: browser.version(), playwrightVersion: dependency.version,
      rendererAssets: Object.fromEntries([...assets].map(([route, file]) => [route, hash(fs.readFileSync(file))])),
      runnerHash, expectationsHash: hash(fs.readFileSync(expectationsPath)),
      blockedRequests: blocked, serverBlockedRequests: service.blocked, pageErrors: errors,
      deviceObserved: false, generationMode: 'fixture', judgeMode: 'mock', observationLayer: 'browser_render'};
    fs.writeFileSync(path.join(out, 'browser-result.json'), JSON.stringify(result, null, 2), {flag: 'wx'});
    const files = Object.fromEntries(fs.readdirSync(out).map(name => [name, hash(fs.readFileSync(path.join(out, name)))]));
    fs.writeFileSync(path.join(out, 'manifest.json'), JSON.stringify({schemaVersion: 'demo1.answer-quality.browser-manifest.v1', files}, null, 2), {flag: 'wx'});
    return suiteExit(observations, expectations.observations, errors.length + blocked.length + service.blocked.length);
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => service.server.close(resolve));
  }
}

module.exports = {allowedRequest, analyze, suiteExit, fixtureServer, loadAssets, loadBrowser, observeInPage, main};
if (require.main === module) main(process.argv.slice(2)).then(code => {process.exitCode = code;}).catch(() => {
  console.log(JSON.stringify({status: 'ERROR', reasonCode: 'browser_runner_failed'})); process.exitCode = 2;
});
