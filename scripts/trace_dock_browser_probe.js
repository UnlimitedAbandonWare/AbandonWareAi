#!/usr/bin/env node
// Trace-dock browser probe. Reuses an already installed Playwright.
// Expected interval and call caps come from arguments. Before the three
// test ids exist, exit 3 and do not launch a browser or install anything.
const fs = require('node:fs');
const path = require('node:path');

const TESTIDS = ['trace-dock-toggle', 'trace-dock-current', 'trace-dock-history'];

function arg(name) {
  const index = process.argv.indexOf(name);
  if (index >= 0 && process.argv[index + 1] && !process.argv[index + 1].startsWith('--')) {
    return process.argv[index + 1];
  }
  return '';
}

function help() {
  console.log(`usage: node scripts/trace_dock_browser_probe.js [--root .]
  Before dock test ids exist: exit 3 (pre-implementation). No browser.
  After they exist, also pass --base-url http://127.0.0.1:<port> --interval-ms N
  --tolerance-ms N --max-calls N --observe-ms N --hidden-wait-ms N --hidden-max-calls N
  --screenshot <png> --out <json> [--task <id>]
  Target /chat, viewport 600x600. Live-loopback data; test channel is not offline.
  Counts /events/page, refuses extra /api/chat/stream|sync and EventSource.
  Does not install Playwright. A missing module is exit 5.
  Synthetic visibilitychange is not a real OS tab switch.`);
}

function walk(dir, acc) {
  if (!fs.existsSync(dir)) return;
  for (const name of fs.readdirSync(dir)) {
    if (name === 'node_modules' || name === 'build') continue;
    const full = path.join(dir, name);
    const stat = fs.statSync(full);
    if (stat.isDirectory()) walk(full, acc);
    else if (/\.(js|html|css)$/i.test(name)) acc.push(full);
  }
}

function presentTestIds(root) {
  const files = [];
  walk(path.join(root, 'main', 'resources'), files);
  const blob = files.map(file => fs.readFileSync(file, 'utf8')).join('\n');
  return TESTIDS.filter(id => blob.includes(id));
}

function loopback(baseUrl) {
  let url;
  try { url = new URL(baseUrl); } catch { return false; }
  return url.protocol === 'http:' && (url.hostname === '127.0.0.1' || url.hostname === 'localhost');
}

// Evidence describes this probe only. Test-channel traffic still reaches live
// loopback assets/APIs; no fixture or offline claim follows from its name.
function evidenceSha(value) {
  return require('node:crypto').createHash('sha256').update(value).digest('hex');
}

function captureConditions(root, baseUrl, task) {
  if (!/^[A-Za-z0-9_.:-]{1,80}$/.test(task)) throw new Error('invalid-task-id');
  const sources = [
    ['main/resources/templates/chat-ui.html', null],
    ['main/resources/static/js/chat-trace-dock.js', '/js/chat-trace-dock.js'],
    ['main/resources/static/js/chat.js', '/js/chat.js']
  ];
  const conditions = {
    task, url: new URL(baseUrl).origin + '/chat', viewport: { width: 600, height: 600 },
    dataSource: { document: 'live-loopback', api: 'live-loopback', offline: false },
    probeSha256: evidenceSha(fs.readFileSync(__filename)),
    sourceHashes: sources.map(([name, servedPath]) => ({ path: name, servedPath,
      sha256: fs.existsSync(path.join(root, name)) ? evidenceSha(fs.readFileSync(path.join(root, name))) : null }))
  };
  conditions.conditionHash = evidenceSha(JSON.stringify(conditions));
  return conditions;
}

function createEvidenceCollector(page, conditions, screenshot) {
  const assets = [], pending = [], origin = new URL(conditions.url).origin;
  let firstFailure = null, screenshotCaptured = false, screenshotAtMs = null, screenshotSha256 = null;
  let consoleErrors = 0, pageErrors = 0, networkFailures = 0, httpErrors = 0;
  const identity = raw => {
    const url = new URL(raw, conditions.url);
    return { url, urlHash: evidenceSha(url.href), cachePinHash: url.searchParams.has('v')
      ? evidenceSha(url.searchParams.get('v')) : null };
  };
  const noteFailure = (kind, details = {}) => {
    if (firstFailure) return;
    firstFailure = { id: evidenceSha(conditions.conditionHash + ':' + screenshot + ':' + kind),
      kind, atMs: Date.now(), conditionHash: conditions.conditionHash, screenshot, ...details };
  };
  const listeners = {
    console: message => {
      if (message.type() !== 'error') return;
      consoleErrors++;
      noteFailure('console', { messageHash: evidenceSha(message.text()) });
    },
    pageerror: error => {
      pageErrors++;
      noteFailure('pageerror', { messageHash: evidenceSha(String(error.message || error.name)) });
    },
    requestfailed: request => {
      networkFailures++;
      noteFailure('network', { urlHash: identity(request.url()).urlHash,
        messageHash: evidenceSha(String((request.failure() || {}).errorText || 'unavailable')) });
    },
    response: response => {
      const { url, urlHash, cachePinHash } = identity(response.url());
      if (url.origin !== origin) return;
      if (response.status() >= 400) { httpErrors++; noteFailure('http', { urlHash, status: response.status() }); }
      const kind = response.request().resourceType();
      if (!['document', 'script', 'stylesheet'].includes(kind)) return;
      const source = conditions.sourceHashes.find(row => row.servedPath === url.pathname);
      const asset = { kind, urlHash, cachePinHash, responseSha256: null,
        sourceSha256: source ? source.sha256 : null, sourcePath: source ? source.path : null,
        templateSourceSha256: kind === 'document' && url.pathname === new URL(conditions.url).pathname
          ? conditions.sourceHashes[0].sha256 : null,
        templateSourceRelation: kind === 'document' ? 'local-template-identity-only' : null,
        state: 'NOT_OBSERVED', references: [] };
      assets.push(asset);
      pending.push((async () => {
        try {
          const body = await response.body();
          asset.responseSha256 = evidenceSha(body);
          asset.state = 'OBSERVED';
          if (kind === 'document') {
            for (const match of body.toString('utf8').matchAll(/(?:src|href)\s*=\s*["']([^"']+)["']/gi)) {
              const ref = identity(match[1].replace(/&amp;/g, '&'));
              if (ref.url.origin === origin && /\.(?:js|css)$/i.test(ref.url.pathname))
                asset.references.push({ urlHash: ref.urlHash, cachePinHash: ref.cachePinHash });
            }
          }
        } catch { asset.state = 'NOT_OBSERVED'; }
      })());
    }
  };
  for (const [event, listener] of Object.entries(listeners)) page.on(event, listener);
  return {
    noteFailure,
    markScreenshot: bytes => {
      screenshotCaptured = true;
      screenshotAtMs = Date.now();
      screenshotSha256 = Buffer.isBuffer(bytes) ? evidenceSha(bytes) : null;
    },
    finish: async () => {
      for (const [event, listener] of Object.entries(listeners)) page.off(event, listener);
      await Promise.all(pending);
      const assetBindings = assets.filter(row => row.kind === 'document').flatMap(document =>
        document.references.map(ref => {
          const responses = assets.filter(row => row.kind !== 'document' && row.urlHash === ref.urlHash);
          const observed = responses.filter(row => row.state === 'OBSERVED');
          const responseSha256s = [...new Set(observed.map(row => row.responseSha256))];
          const source = responses[0];
          const sourceMismatch = observed.some(row => row.sourceSha256 && row.sourceSha256 !== row.responseSha256);
          return { ...ref, documentSha256: document.responseSha256,
            documentTemplateSourceSha256: document.templateSourceSha256,
            state: responses.length && responses.every(row => row.state === 'OBSERVED') ? 'OBSERVED' : 'NOT_OBSERVED',
            responseCount: responses.length, observedResponseCount: observed.length, responseSha256s,
            responseSha256: responseSha256s.length === 1 ? responseSha256s[0] : null,
            sourceSha256: source ? source.sourceSha256 : null,
            sourcePath: source ? source.sourcePath : null,
            sourceMatchesResponse: sourceMismatch ? false : responses.length
              && responses.every(row => row.state === 'OBSERVED' && row.sourceSha256
                && row.sourceSha256 === row.responseSha256) ? true : null };
        }));
      return { consoleErrors, pageErrors, networkFailures, httpErrors, assets, assetBindings,
        firstFailure: firstFailure ? { ...firstFailure, screenshotCaptured, screenshotAtMs,
          screenshotSha256, screenshotRelation: 'same-probe-run' } : null,
        screenshot, screenshotCaptured, screenshotAtMs, screenshotSha256, collectionEnd: 'before-browser-close' };
    }
  };
}

async function finishProbe(report, collector, conditions, root) {
  const individualChecks = report.verdict;
  if (report.problems.length) collector.noteFailure('check', { reasonHash: evidenceSha(report.problems[0]) });
  const evidence = await collector.finish();
  const current = captureConditions(root, conditions.url, conditions.task);
  evidence.sourceStable = conditions.probeSha256 === current.probeSha256
    && conditions.sourceHashes.every((row, index) => row.sha256 && row.sha256 === current.sourceHashes[index].sha256);
  evidence.currentSourceHashes = current.sourceHashes;
  const documents = evidence.assets.filter(row => row.kind === 'document');
  const loadedAssets = evidence.assets.filter(row => row.kind !== 'document');
  evidence.unboundAssetCount = loadedAssets.filter(row => !row.sourceSha256).length;
  evidence.unavailableAssetResponseCount = loadedAssets.filter(row => row.state !== 'OBSERVED').length;
  const assetSourceMismatch = loadedAssets.some(row => row.state === 'OBSERVED'
    && row.sourceSha256 && row.sourceSha256 !== row.responseSha256)
    || evidence.assetBindings.some(row => row.sourceMatchesResponse === false);
  evidence.requiredSourceBindingsComplete = conditions.sourceHashes.filter(row => row.servedPath).every(source =>
    evidence.assetBindings.some(binding => binding.sourcePath === source.path
      && binding.sourceSha256 === source.sha256 && binding.sourceMatchesResponse === true));
  const assetEvidence = assetSourceMismatch ? 'FAIL'
    : !documents.length ? 'NOT_RUN'
    : evidence.unboundAssetCount || evidence.unavailableAssetResponseCount
      || !evidence.requiredSourceBindingsComplete || !evidence.assetBindings.length || documents.some(row => row.state !== 'OBSERVED')
      || evidence.assetBindings.some(row => row.state !== 'OBSERVED' || !row.documentTemplateSourceSha256) ? 'PARTIAL' : 'PASS';
  if (!evidence.sourceStable) report.problems.push('source-drift');
  if (evidence.firstFailure && !report.problems.length) report.problems.push('browser-evidence-failure');
  if (assetSourceMismatch) report.problems.push('asset-source-mismatch');
  if (report.problems.length) { report.verdict = 'FAIL'; report.exitCode = report.exitCode || 2; }
  report.conditions = conditions;
  report.evidence = evidence;
  report.verdictScope = 'trace-dock-checks';
  report.evidenceVerdict = report.problems.length ? 'FAIL'
    : assetEvidence === 'PASS' && evidence.screenshotSha256 ? 'PASS' : 'PARTIAL';
  report.acceptance = { scope: 'trace-dock-only', individualChecks, assetEvidence, combinedScreen: 'NOT_RUN' };
  return report;
}

function persistReport(report) {
  fs.mkdirSync(path.dirname(path.resolve(arg('--out'))), { recursive: true });
  fs.writeFileSync(path.resolve(arg('--out')), JSON.stringify(report, null, 2));
  console.log(JSON.stringify({ verdict: report.verdict, verdictScope: report.verdictScope,
    evidenceVerdict: report.evidenceVerdict, acceptance: report.acceptance,
    exitCode: report.exitCode, problems: report.problems }));
  return report.exitCode;
}

async function main() {
  if (process.argv.includes('--help') || process.argv.includes('-h')) {
    help();
    return 0;
  }
  const root = path.resolve(arg('--root') || '.');
  const present = presentTestIds(root);
  if (present.length === 0) {
    console.log(JSON.stringify({
      verdict: 'PRE_IMPL', exitCode: 3, reason: 'SELECTORS_ABSENT_PRE_PATCH',
      present, playwright: 'not-required'
    }));
    return 3;
  }
  const required = ['--base-url', '--interval-ms', '--tolerance-ms', '--max-calls',
    '--observe-ms', '--hidden-wait-ms', '--hidden-max-calls', '--screenshot', '--out'];
  const missing = required.filter(name => !arg(name));
  if (missing.length) {
    console.log(JSON.stringify({ verdict: 'USAGE', exitCode: 2, missing }));
    return 2;
  }
  const baseUrl = arg('--base-url');
  if (!loopback(baseUrl)) {
    console.log(JSON.stringify({ verdict: 'USAGE', exitCode: 2, reason: 'base-url-must-be-loopback' }));
    return 2;
  }
  const conditions = captureConditions(root, baseUrl, arg('--task') || 'trace-dock');
  let chromium;
  try {
    ({ chromium } = require('playwright'));
  } catch (error) {
    console.log(JSON.stringify({
      verdict: 'NOT_AVAILABLE', exitCode: 5, reason: 'playwright-missing',
      nodePath: process.env.NODE_PATH || ''
    }));
    return 5;
  }
  const intervalMs = Number(arg('--interval-ms'));
  const toleranceMs = Number(arg('--tolerance-ms'));
  const maxCalls = Number(arg('--max-calls'));
  const observeMs = Number(arg('--observe-ms'));
  const hiddenWaitMs = Number(arg('--hidden-wait-ms'));
  const hiddenMaxCalls = Number(arg('--hidden-max-calls'));
  const requests = [];
  const browser = await chromium.launch({ channel: 'msedge', headless: !process.argv.includes('--headed') });
  let collector, page;
  try {
    page = await browser.newPage({ viewport: conditions.viewport });
    collector = createEvidenceCollector(page, conditions, path.resolve(arg('--screenshot')));
    page.on('request', request => {
      const url = new URL(request.url());
      requests.push({
        path: url.pathname,
        search: url.search,
        resourceType: request.resourceType(),
        atMs: Date.now()
      });
    });
    await page.goto(conditions.url, { waitUntil: 'domcontentloaded', timeout: 20000 });
    const found = {};
    for (const id of TESTIDS) {
      found[id] = await page.getByTestId(id).count();
    }
    const toggle = page.getByTestId('trace-dock-toggle');
    if (await toggle.count()) {
      await toggle.click();
    }
    const expanded = await toggle.count()
      ? await toggle.first().getAttribute('aria-expanded')
      : null;
    const started = Date.now();
    await page.waitForTimeout(observeMs);
    const visibleCalls = requests.filter(row => row.path.includes('/events/page') && row.atMs >= started);
    await page.evaluate(() => {
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      document.dispatchEvent(new Event('visibilitychange'));
    });
    const hiddenMark = Date.now();
    await page.waitForTimeout(hiddenWaitMs);
    const hiddenCalls = requests.filter(row => row.path.includes('/events/page') && row.atMs >= hiddenMark);
    const gaps = [];
    for (let i = 1; i < visibleCalls.length; i += 1) {
      gaps.push(visibleCalls[i].atMs - visibleCalls[i - 1].atMs);
    }
    const streamCalls = requests.filter(row => /\/api\/chat\/(stream|sync)/.test(row.path)).length;
    const eventSource = requests.filter(row => row.resourceType === 'eventsource'
      || row.path.includes('/events/stream')).length;
    const limits = visibleCalls.map(row => {
      const params = new URLSearchParams(row.search);
      return params.get('limit');
    });
    fs.mkdirSync(path.dirname(path.resolve(arg('--screenshot'))), { recursive: true });
    collector.markScreenshot(await page.screenshot({ path: path.resolve(arg('--screenshot')) }));
    const problems = [];
    if (TESTIDS.some(id => !found[id])) problems.push('testid-missing');
    if (expanded == null) problems.push('aria-expanded-missing');
    if (streamCalls !== 0) problems.push('generation-call');
    if (eventSource !== 0) problems.push('event-source');
    if (visibleCalls.length > maxCalls) problems.push('max-calls');
    if (hiddenCalls.length > hiddenMaxCalls) problems.push('hidden-calls');
    if (gaps.some(gap => Math.abs(gap - intervalMs) > toleranceMs)) problems.push('interval');
    const report = {
      verdict: problems.length ? 'FAIL' : 'PASS',
      exitCode: problems.length ? 2 : 0,
      found, ariaExpanded: expanded, gaps, limits,
      visiblePageCalls: visibleCalls.length,
      hiddenPageCalls: hiddenCalls.length,
      streamCalls, eventSource, problems,
      screenshot: path.resolve(arg('--screenshot'))
    };
    return persistReport(await finishProbe(report, collector, conditions, root));
  } catch (error) {
    if (!collector) throw error;
    collector.noteFailure('driver', { nameHash: evidenceSha(String(error.name || 'Error')) });
    try {
      fs.mkdirSync(path.dirname(path.resolve(arg('--screenshot'))), { recursive: true });
      collector.markScreenshot(await page.screenshot({ path: path.resolve(arg('--screenshot')) }));
    } catch { /* Screenshot unavailable: preserve screenshotCaptured=false. */ }
    return persistReport(await finishProbe({ verdict: 'ERROR', exitCode: 1, problems: ['driver-error'],
      screenshot: path.resolve(arg('--screenshot')) }, collector, conditions, root));
  } finally {
    await browser.close();
  }
}

main().then(code => { process.exitCode = code; }).catch(error => {
  console.log(JSON.stringify({ verdict: 'ERROR', exitCode: 1, name: error && error.name }));
  process.exitCode = 1;
});
