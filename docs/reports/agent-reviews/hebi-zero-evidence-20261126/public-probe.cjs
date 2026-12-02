const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { chromium } = require(path.resolve('var/input-verify/node_modules/playwright-core'));

const [model, build, output] = process.argv.slice(2);
const base = 'https://abandonwareai.kro.kr';
const question = 'Hebi가 뭐냐?';
const requestId = crypto.randomUUID();
const hash = value => value == null ? null : 'hash:' + crypto.createHash('sha256').update(String(value)).digest('hex').slice(0, 12);
const safeHash = value => /^hash:[0-9a-f]{12}$/.test(value || '') ? value : null;
const code = value => /^[a-z_][a-z0-9_.:-]{0,95}$/i.test(value || '') ? value : null;
const number = value => Number.isSafeInteger(value) && value >= 0 ? value : null;
const fields = (row, names) => Object.fromEntries(names.filter(key => row?.[key] != null)
  .map(key => [key, typeof row[key] === 'number' ? number(row[key]) : code(row[key])]));
const publicUrl = value => {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password &&
      !/^(?:localhost|local|\d+(?:\.\d+){3}|\[.*\])$/i.test(url.hostname) &&
      !/\.(?:localhost|local|internal)$/i.test(url.hostname) && url.hostname.includes('.') ? url.href : null;
  } catch { return null; }
};

async function main() {
  if (!/^chatgpt-oauth:[a-z0-9.-]+$/.test(model) || !build || !output) throw Error('INPUT_REQUIRED');
  const receipt = { startedAt: new Date().toISOString(), requestedModel: model, expectedBuild: build,
    sent: 0, requestIdHash: hash(requestId), stages: [], finalFrames: 0 };
  let browser;
  let stage = 'launch';
  try {
    browser = await chromium.launch({ channel: 'msedge', headless: true });
    const page = await browser.newPage({ viewport: { width: 960, height: 980 } });
    const heartbeat = async () => {
      const response = await page.request.get(base + '/api/chat/ui-heartbeat', { timeout: 10000 });
      return response.ok() ? (await response.json()).runtimeRelease?.buildId : null;
    };
    let resolveStream;
    const stream = new Promise(resolve => { resolveStream = resolve; });
    await page.route('**/api/chat/**', async route => {
      const req = route.request();
      const endpoint = new URL(req.url()).pathname;
      if (req.method() !== 'POST' || !['/api/chat/stream', '/api/chat/sync'].includes(endpoint)) return route.continue();
      if (receipt.sent || endpoint !== '/api/chat/stream') return route.abort();
      const body = req.postDataJSON();
      receipt.request = { exact: body.message === question, model: body.model === model ? model : null,
        web: body.useWebSearch === true, rag: body.useRag === true,
        searchMode: body.searchMode === 'FORCE_LIGHT' ? 'FORCE_LIGHT' : null,
        modelSelectionMode: body.modelSelectionMode === 'strict' ? 'strict' : null,
        hasInitialSession: body.sessionId != null };
      if (!receipt.request.exact || body.searchMode !== 'FORCE_LIGHT' || body.useWebSearch !== true ||
          body.useRag !== true || body.model !== model || body.modelSelectionMode !== 'strict') {
        resolveStream(null);
        return route.abort();
      }
      receipt.sent++;
      receipt.sentAt = new Date().toISOString();
      resolveStream(req);
      return route.continue({ headers: { ...req.headers(), 'x-request-id': requestId } });
    });
    stage = 'open';
    receipt.pageHttp = (await page.goto(base + '/chat', { waitUntil: 'domcontentloaded', timeout: 25000 })).status();
    receipt.beforeBuild = await heartbeat();
    if (receipt.beforeBuild !== build || receipt.pageHttp !== 200) throw Error('BUILD_OR_PAGE_MISMATCH');
    stage = 'settings';
    await page.locator('#modelBrowserTrigger').click({ timeout: 12000 });
    await page.locator('#modelBrowser input[type="search"]').first().fill(model.replace(/^chatgpt-oauth:/, ''));
    await page.locator('#modelBrowser .model-choice-select[data-model-id="' + model + '"]').click({ timeout: 15000 });
    await page.locator('#modelBrowserTrigger').click();
    await page.locator('#chatStrategyTrigger').click();
    await page.locator('#modelSelectionMode').selectOption('strict');
    await page.locator('#searchModeSelect').selectOption('FORCE_LIGHT');
    await page.locator('#useRagToggle').check();
    await page.locator('[data-model-close]').first().click();
    stage = 'send';
    await page.getByTestId('chat-message-input').fill(question);
    await page.locator('#sendBtn').click({ timeout: 12000 });
    let timer;
    const req = await Promise.race([stream, new Promise(resolve => { timer = setTimeout(() => resolve(null), 12000); })]);
    clearTimeout(timer);
    if (!req) throw Error('REQUEST_POLICY_OR_TIMEOUT');
    stage = 'stream';
    const response = await req.response();
    receipt.http = response.status();
    receipt.responseRequestIdHash = hash(await response.headerValue('x-request-id'));
    if (receipt.http !== 200) throw Error('STREAM_HTTP');
    const linkedMarkers = new Map();
    const candidateUrls = new Set();
    for (const frame of (await response.text()).split(/\r?\n\r?\n/)) {
      const raw = frame.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => line.slice(5).trim()).join('\n');
      if (!raw || raw === '[DONE]') continue;
      let event;
      try { event = JSON.parse(raw); } catch { continue; }
      const kind = code(event.type || /^event:\s*(\S+)/m.exec(frame)?.[1]);
      const p = event.pipelineSnapshot;
      const signal = event.traceSignal;
      if (p || (kind && !['token', 'delta', 'message'].includes(kind))) {
        if (receipt.stages.length < 80) receipt.stages.push({ kind, status: code(event.statusSignal?.code),
          pipeline: fields(p, ['planId', 'route', 'answerMode', 'failureClass', 'disabledReason']),
          traceTurnHash: hash(p?.traceTurnId),
          counts: fields(p, ['webCount', 'vectorCount', 'finalContextCount', 'rerankedCount']),
          execution: fields(p?.executionMode, ['searchMode', 'queryCount', 'httpAttempts', 'reasonCode']),
          search: fields(p?.agentWebSearch, ['status', 'reasonCode', 'returnedCount', 'afterFilterCount', 'promptReturnedCount']),
          vectors: Array.isArray(p?.vectorRetrievals) ? p.vectorRetrievals.slice(0, 8).map(row =>
            fields(row, ['outcome', 'storeAttempts', 'storeResponses', 'rawMatchCount', 'keptCount', 'skipReason'])) : [],
          promotion: fields(p?.evidence, ['reasonCode', 'candidateCount', 'locatorCount', 'promotedCount', 'citationCount']),
          verification: fields(p?.verification, ['status', 'reasonCode', 'stage', 'outcome']),
          trace: safeHash(signal?.traceIdHash), request: safeHash(signal?.requestIdHash) });
      }
      if (kind !== 'final') continue;
      receipt.finalFrames++;
      const answer = typeof event.data === 'string' ? event.data : '';
      const items = Array.isArray(event.evidence) ? event.evidence : [];
      const text = answer.split(/^\s*(?:#{1,6}\s+)?(?:Sources|출처|참고 자료)\s*[:：]?\s*$/im)[0];
      const citedMarkers = new Set();
      for (const item of items) {
        const url = publicUrl(item.url || item.source);
        if (url) candidateUrls.add(url);
        if (!/^(?:[WVD])?\d{1,6}$/.test(item.marker || '') || !text.includes('[' + item.marker + ']')) continue;
        citedMarkers.add(item.marker);
        if (!url) continue;
        if (linkedMarkers.has(item.marker) && linkedMarkers.get(item.marker) !== url) linkedMarkers.set(item.marker, null);
        else if (!linkedMarkers.has(item.marker)) linkedMarkers.set(item.marker, url);
      }
      receipt.final = { observedModel: code(event.observedModel), reportedModel: code(event.modelUsed),
        observedProvider: code(event.observedProvider), sessionHash: hash(event.sessionId),
        signalRequestHash: safeHash(signal?.requestIdHash), signalTraceHash: safeHash(signal?.traceIdHash),
        signalSessionHash: safeHash(signal?.sessionIdHash), answerChars: answer.length, evidenceCount: items.length,
        topicMentioned: /\bhebi\b|헤비/i.test(text), bodyCitations: citedMarkers.size,
        linkedWebCitations: Array.from(linkedMarkers.values()).filter(Boolean).length };
      if (Number.isSafeInteger(event.sessionId) && Number.isSafeInteger(p?.traceTurnId)) {
        const own = await page.request.get(base + '/api/chat/sessions/' + event.sessionId +
          '/traces/turn_' + p.traceTurnId + '/html?format=json', { timeout: 10000 });
        receipt.ownTurn = { http: own.status() };
        if (own.ok()) {
          const detail = await own.json();
          receipt.ownTurn.pointerMatch = detail.traceTurnId === p.traceTurnId;
          receipt.ownTurn.diagnostics = fields(detail.diagnostics, ['prompt.webCount', 'prompt.ragCount',
            'prompt.citableEvidenceCount', 'rag.evidence.promotion.candidateCount', 'rag.evidence.promotion.promotedCount',
            'rag.evidence.promotion.disabledReason', 'finalAnswer.releaseReason', 'finalAnswer.evidenceReleaseState',
            'finalAnswer.retrievalExecution', 'queryTransformer.reason', 'executionMode.requested', 'executionMode.effective']);
        }
      }
    }
    stage = 'render';
    const assistant = page.locator('.message.assistant').last();
    await assistant.waitFor({ state: 'visible', timeout: 12000 });
    const rail = assistant.locator('.evidence-rail[data-role="evidence"]').first();
    const graph = assistant.locator('xpath=following-sibling::*[1][@data-answer-provenance]');
    const railLinks = rail.locator('a.evidence-link');
    const sourceNodes = graph.locator('[data-role="source-node"]');
    const matchingHrefs = async locator => {
      const matches = new Set();
      for (const anchor of await locator.all()) {
        const href = publicUrl(await anchor.getAttribute('href'));
        if (candidateUrls.has(href) && await anchor.isVisible()) matches.add(href);
      }
      return matches.size;
    };
    receipt.referenceUi = { finalPublicSourceCount: candidateUrls.size };
    if (candidateUrls.size) {
      const references = rail.locator('a.evidence-link:visible')
        .or(graph.locator('[data-role="source-node"]:visible')).first();
      await references.waitFor({ state: 'visible', timeout: 8000 }).catch(() => {});
      receipt.referenceUi.railState = await rail.count() ? code(await rail.getAttribute('data-citation-state')) : null;
      receipt.referenceUi.railLinks = await railLinks.count();
      receipt.referenceUi.matchedRailLinks = await matchingHrefs(railLinks);
      receipt.referenceUi.sourceNodes = await sourceNodes.count();
      receipt.referenceUi.referencePanel = await graph.getByText('참고 자료', { exact: true }).first().isVisible();
      receipt.referenceUi.citationPanel = await graph.getByText('답변 출처', { exact: true }).first().isVisible();
      receipt.referenceUi.matchedInspectorLinks = 0;
      if (await sourceNodes.count() && await sourceNodes.first().isVisible()) {
        const clicked = await sourceNodes.first().click({ timeout: 4000 }).then(() => true, () => false);
        if (clicked) receipt.referenceUi.matchedInspectorLinks = await matchingHrefs(graph.locator('[data-role="inspector"] a[href]'));
      }
    }
    receipt.visibleBoundLinkCount = 0;
    for (const [id, expectedHref] of linkedMarkers) {
      if (!expectedHref) continue;
      const marker = '[' + id + ']';
      const chip = assistant.locator('.answer-citation[data-marker="' + marker + '"]:visible');
      const directLink = assistant.locator('a.answer-citation-link:visible').filter({ hasText: marker });
      const visible = await chip.or(directLink).first().waitFor({ state: 'visible', timeout: 8000 }).then(() => true, () => false);
      let matched = false;
      if (visible) {
        for (const anchor of await directLink.all()) {
          if (await anchor.isVisible() && publicUrl(await anchor.getAttribute('href')) === expectedHref) matched = true;
        }
      }
      if (!matched && visible && await chip.count()) {
        const button = chip.first().locator('[data-role="inline-citation"]');
        const opened = await button.click({ timeout: 5000 }).then(() => true, () => false);
        if (opened) {
          const anchors = chip.first().locator('.citation-popover a');
          for (const anchor of await anchors.all()) {
            if (await anchor.isVisible() && publicUrl(await anchor.getAttribute('href')) === expectedHref) matched = true;
          }
        }
      }
      if (matched) receipt.visibleBoundLinkCount++;
    }
    receipt.visibleBoundLink = receipt.visibleBoundLinkCount > 0;
    receipt.dom = { assistantVisible: await assistant.isVisible(),
      answerChars: (await assistant.innerText()).trim().length,
      citationButtons: await assistant.locator('[data-role="inline-citation"]').count(),
      citationLinks: await assistant.locator('a.answer-citation-link').count() };
    receipt.afterBuild = await heartbeat();
    receipt.complete = receipt.responseRequestIdHash === receipt.requestIdHash &&
      receipt.finalFrames === 1 && receipt.afterBuild === build && receipt.dom.assistantVisible;
    const diag = receipt.ownTurn?.diagnostics;
    const stageFinal = receipt.stages.find(row => row.kind === 'final');
    receipt.referenceVerified = receipt.complete && receipt.ownTurn?.pointerMatch === true &&
      ((receipt.referenceUi.railState === 'searched-but-uncited' && receipt.referenceUi.matchedRailLinks > 0) ||
      (receipt.referenceUi.referencePanel === true && receipt.referenceUi.matchedInspectorLinks > 0));
    receipt.citationLinkVerified = receipt.complete && receipt.final?.topicMentioned === true &&
      receipt.final.observedProvider === 'chatgpt_oauth' &&
      receipt.final.observedModel === model.replace(/^chatgpt-oauth:/, '') &&
      stageFinal?.pipeline?.planId === 'safe_autorun.v1' && receipt.ownTurn?.pointerMatch === true &&
      Number(diag?.['prompt.webCount']) > 0 && Number(diag?.['rag.evidence.promotion.promotedCount']) > 0 &&
      receipt.final.evidenceCount > 0 && receipt.final.linkedWebCitations > 0 && receipt.visibleBoundLink === true;
    receipt.groundingVerified = receipt.citationLinkVerified && diag?.['finalAnswer.releaseReason'] === 'verification_accepted';
  } catch (error) {
    receipt.failure = { stage, reason: /^[A-Z0-9_]+$/.test(error.message) ? error.message : error.name };
  } finally {
    if (browser) await browser.close();
    receipt.finishedAt = new Date().toISOString();
    fs.writeFileSync(output, JSON.stringify(receipt, null, 2));
    console.log(JSON.stringify(receipt));
    if (!receipt.complete) process.exitCode = 1;
  }
}
main().catch(error => { console.error(error.name); process.exitCode = 1; });
