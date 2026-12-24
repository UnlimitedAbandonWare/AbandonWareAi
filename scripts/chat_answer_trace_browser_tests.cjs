'use strict';
// node scripts/chat_answer_trace_browser_tests.cjs <isolated-port> [edges]
// Only the page and assets reach the server. All conversations use synthetic SSE.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const verifier = import(pathToFileURL(path.resolve('scripts/chat_public_browser_verify.mjs')));
const crypto = require('node:crypto');
const hash = body => crypto.createHash('sha256').update(body).digest('hex');
const port = Number(process.argv[2]);
assert.ok(Number.isInteger(port) && port > 1024 && port < 65536);
const origin = 'http://127.0.0.1:' + port;
const out = fs.mkdtempSync(path.resolve('var', 'chat-disclosure-'));
const questions = ['벡터 검색과 키워드 검색의 차이를 한 문장으로 설명해 주세요.', '방금 설명을 표로 정리해 주세요.'];
const settings = { model: 'fixture:demo', modelSelectionMode: 'preferred' };
const searchFailures = ['TIMEOUT', 'HTTP_ERROR', 'EXCEPTION'];
const answer = '벡터 검색은 의미가 비슷한 문서를, 키워드 검색은 입력한 단어가 일치하는 문서를 찾습니다.';
const frame = event => 'event: ' + event.type + '\ndata: ' + JSON.stringify(event) + '\n\n';

function payload(sessionId, index, kind) {
  const traceTurnId = 17 + index;
  // Public model IDs are limited to 80 characters by AnswerExecutionTrace.
  const model = kind === 'long' ? 'fixture-' + 'LongModel'.repeat(8) : index ? 'fixture-beta' : 'fixture-alpha';
  const web = kind === 'search' || kind === 'long';
  const facts = { observedModel: model, observedProvider: 'fixture',
    'rag.dynamic.route': web ? 'WEB_SEARCH_RAG' : 'DIRECT_ANSWER',
    'rag.dynamic.routeReason': web ? 'explicit_web_lookup' : 'no_external_evidence_needed',
    'finalAnswer.publicEvidenceCount': web ? 1 : 0, 'finalAnswer.verificationStatus': 'pass' };
  const executionTrace = { facts };
  const event = { type: 'final', sessionId, traceTurnId, data: answer, observedModel: model,
    observedProvider: 'fixture', evidence: [], executionTrace };
  if (web) {
    facts['prompt.citableEvidenceCount'] = 3;
    executionTrace.searches = [{ provider: 'naver', outcome: 'OK', clientAttemptObserved: true,
      providerReceiptObserved: true, returnedCount: 8, afterFilterCount: 7, providerAttemptId: 'hash:111111111111' }];
    event.data = '| 방식 | 기준 |\n|---|---|\n| 벡터 검색 | 의미 [W1] |\n| 키워드 검색 | 단어 [W1] |';
    event.evidence = [{ marker: 'W1', source: 'https://example.org/one', title: '두 검색 방식의 비교', snippet: '검색 기준 비교' }];
    if (kind === 'long') {
      event.data = (answer + '\n\n').repeat(24) + event.data;
      for (let n = 2; n <= 8; n++) event.evidence.push({ marker: 'W' + n,
        source: 'https://example.org/' + n, title: '문서 ' + n });
      facts['finalAnswer.publicEvidenceCount'] = event.evidence.length;
    }
  }
  if (['skip', 'skipBoth'].includes(kind)) facts['chat.subsystem.legacyWebState'] = 'SKIPPED_BY_POLICY';
  if (['skipCodex', 'skipBoth'].includes(kind)) facts['chat.subsystem.codexWebState'] = 'SKIPPED_BY_POLICY';
  if (kind === 'held') facts['finalAnswer.presentationHeld'] = true;
  if (kind === 'fallback') facts.fallbackCount = 1;
  if (searchFailures.includes(kind)) executionTrace.searches = [{ provider: 'brave', outcome: kind,
    clientAttemptObserved: true, providerReceiptObserved: kind === 'HTTP_ERROR',
    ...(kind === 'HTTP_ERROR' ? { httpStatus: 502 } : {}) }];
  if (kind === 'zero' || kind === 'filtered') {
    facts['rag.dynamic.route'] = 'WEB_SEARCH_RAG';
    facts['rag.dynamic.routeReason'] = 'explicit_web_lookup';
    facts['finalAnswer.verificationStatus'] = 'partial';
    executionTrace.searches = [{ provider: 'naver', outcome: 'OK', clientAttemptObserved: true,
      providerReceiptObserved: true, returnedCount: kind === 'zero' ? 0 : 4, afterFilterCount: 0,
      providerAttemptId: 'hash:222222222222' }];
  }
  if (kind === 'ephemeral') event.answerPersistence = 'EPHEMERAL';
  if (kind === 'incomplete') event.generationTermination = { status: 'incomplete',
    reason: 'chatgpt_oauth_response_incomplete', partial: true, hasText: true };
  if (kind === 'failure') return { type: 'error', code: 'model_unavailable', data: 'model_unavailable' };
  return event;
}

async function intercept(page, sid, report) {
  const messages = [], assets = [], api = report.api = [];
  const fixture = { kind: 'skip', turns: 0 };
  page.on('pageerror', e => report.errors.push(e.name + '-' + hash(e.message)));
  page.on('console', e => { if (e.type() === 'error') report.errors.push(hash(e.text())); });
  page.on('response', response => {
    const p = new URL(response.url()).pathname;
    if (/^\/(js|css)\/chat[\w-]*\.(css|js)$/.test(p)) assets.push(response.body().then(body => {
      report.assets[p] = hash(body);
    }));
  });
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url()), p = url.pathname;
    if (url.origin !== origin) return route.abort();
    if (url.searchParams.has('debug') || url.searchParams.has('inspector')) report.errors.push('diagnostic-query');
    if (request.method() === 'GET' && (/^\/(js|css|assets|demo|fonts|images)\//.test(p)
        || p === '/' || p === '/chat')) return route.continue();
    api.push(p);
    if (p === '/api/chat/stream') {
      const index = fixture.turns++;
      const question = questions[index % 2];
      assert.equal(request.postDataJSON().message, question);
      if (fixture.paused) return fixture.paused(route);
      if (fixture.beforeFinal) await fixture.beforeFinal();
      const final = payload(sid, index, fixture.kind);
      const session = { type: 'session', sessionId: sid, data: 'synthetic-run-' + index };
      if (final.type === 'final' && !final.generationTermination && !final.answerPersistence) {
        messages.push({ role: 'user', content: question, turnId: 100 + index * 2 },
          { role: 'assistant', content: final.data, turnId: 101 + index * 2,
            executionTrace: final.executionTrace, model: final.observedModel, evidence: final.evidence });
      }
      const late = fixture.kind === 'search' ? frame(final) + frame({ type: 'token', data: 'LATE_TOKEN' }) : '';
      return route.fulfill({ contentType: 'text/event-stream;charset=UTF-8', body: frame(session) + frame(final) + late });
    }
    let json = {};
    if (p === '/api/chat/models') json = [{ id: settings.model, modelId: 'demo', provider: 'fixture',
      selectable: true, configured: true, runtimeVerified: true, defaultChoice: true }];
    if (p === '/api/settings/preferences') json = { ownerScopeId: 'a'.repeat(64), revision: 1,
      overrides: settings, effective: settings, factoryDefaults: settings, sources: { model: 'USER' },
      hash: null, defaultsVersion: 'fixture' };
    if (p === '/api/chat/ack') json = { acknowledged: true };
    if (p === '/api/chat/state' && fixture.paused) json = {
      sessionId: sid, runToken: 'synthetic-stop', terminal: !!fixture.cancelled,
      runStatus: fixture.cancelled ? 'cancelled' : 'running'
    };
    if (p === '/api/chat/cancel' && fixture.paused) {
      fixture.cancelled = request.postDataJSON().runToken === 'synthetic-stop';
      json = { cancelled: fixture.cancelled };
    }
    if (p === '/api/chat/sessions') json = messages.length ? [{ id: sid, title: '합성 대화' }] : [];
    if (p === '/api/chat/sessions/' + sid) json = { id: sid, title: '합성 대화', settings, messages, turnTraces: [] };
    return route.fulfill({ json });
  });
  await page.goto(origin + '/');
  assert.equal(new URL(page.url()).pathname, '/chat');
  await page.locator('#chatWindow').waitFor();
  assert.equal(await page.locator('.message.assistant, details[data-chat-mechanism]').count(), 0);
  await Promise.all(assets);
  for (const file of ['/js/chat-progress-view.js', '/js/chat.js', '/js/chat-mechanism-map.js',
    '/js/chat-mechanism-projection.js', '/js/chat-trace-ui.js', '/css/chat-trace.css', '/css/chat-workspace.css']) {
    assert.equal(report.assets[file], hash(fs.readFileSync('main/resources/static' + file)), file);
  }
  return fixture;
}

async function send(page, fixture, kind) {
  const index = fixture.turns;
  fixture.kind = kind;
  await page.locator('#messageInput').fill(questions[index % 2]);
  const [response] = await Promise.all([page.waitForResponse(r => new URL(r.url()).pathname === '/api/chat/stream'),
    page.locator('#sendBtn').click()]);
  const wire = (await response.text()).split('\n').filter(v => v.startsWith('data: ')).map(v => JSON.parse(v.slice(6)));
  const final = wire[1];
  if (kind === 'failure') {
    await page.locator('.message.assistant[data-state="error"]').last().waitFor();
    assert.equal(await page.locator('details[data-chat-mechanism]').count(), 0);
    return;
  }
  assert.equal(final.type, 'final');
  const bubble = page.locator('.message.assistant[data-answer-trace-turn-id="' + final.traceTurnId + '"]');
  await bubble.waitFor();
  const { inspectAnswerTrace } = await verifier;
  if (kind === 'incomplete' || kind === 'ephemeral') {
    assert.equal(await bubble.getAttribute('data-state'), kind === 'incomplete' ? 'error' : 'ready');
    assert.equal((await inspectAnswerTrace(bubble)).panelCount, 0);
    return;
  }
  assert.equal(await bubble.getAttribute('data-answer-trace-session-id'), String(final.sessionId));
  assert.equal(await bubble.getAttribute('data-state'), 'ready');
  if (fixture.failSummary) {
    assert.match(await bubble.innerText(), /벡터 검색/);
    await page.locator('.answer-provenance').last().waitFor();
    return;
  }
  const { panel, panelCount, open, receiptVisible } = await inspectAnswerTrace(bubble);
  assert.equal(panelCount, 1);
  assert.ok(open && receiptVisible);
  assert.equal(await panel.evaluate(e => e.contains(document.activeElement)), false);
  assert.ok((await panel.locator('[data-chat-execution-trace]').innerText()).includes('실제 모델 ' + final.observedModel));
  assert.equal(await panel.evaluate(e => e.classList.contains('chat-mechanism-attention')),
    ['held', 'fallback', ...searchFailures].includes(kind));
  if (searchFailures.includes(kind)) assert.match(await panel.locator('summary').innerText(), /검색 호출 실패/);
  assert.ok(!(await bubble.innerText()).includes('LATE_TOKEN'));
  await panel.evaluate(e => Promise.all(e.getAnimations({subtree:true}).filter(a =>
    Number.isFinite(a.effect.getTiming().iterations)).map(a => a.finished.catch(() => {}))));
  return { panel, bubble, final };
}

async function toggle(panel, key, open) {
  const heading = panel.locator(':scope > summary');
  if (key) await heading.press(key);
  else await heading.click();
  assert.equal(await panel.evaluate(e => e.open), open);
  assert.equal(await panel.locator('[data-chat-execution-trace]').isVisible(), open);
}

async function checkTurns(page, fixture, report) {
  const first = await send(page, fixture, 'skip');
  const panel = first.panel;
  const node = panel.locator('[data-node-id="plan"]');
  const pos = await node.boundingBox(), body = await first.bubble.boundingBox();
  const webNode = await panel.locator('[data-node-id="web"]').boundingBox();
  const viewport = await page.locator('#chatWindow').boundingBox();
  report.bounds = { pos, webNode, body, viewport };
  await page.screenshot({ path: path.join(out, report.width + '-first.png') });
  assert.ok(body.y >= viewport.y - 1 && pos.y + pos.height <= viewport.y + viewport.height + 1, 'first answer and map visible');
  assert.ok(webNode.y + webNode.height <= viewport.y + viewport.height + 1, 'web search status in first viewport');
  const map = panel.getByRole('region', { name: '답변 실행 지도', exact: true });
  assert.equal(await map.count(), 1);
  report.accessibleMapNames = ((await panel.ariaSnapshot()).match(/답변 실행 지도/g) || []).length;
  assert.equal(report.accessibleMapNames, 1, 'name the region once without repeating its visible label');
  assert.equal(await panel.locator('[role="log"], [role="alert"], [role="status"], [aria-live]').count(), 0);
  assert.equal(await panel.locator('details[open]').count(), 0);
  assert.match(await panel.innerText(), /직접 답변/);
  report.web = await panel.locator('[data-node-id="web"]').innerText();
  assert.ok(await panel.locator('[data-node-id="web"]').isVisible());
  assert.match(report.web, /(?:기존|일반) 웹 검색 생략/);
  if (report.width === 1200) {
    const flow = panel.locator('.chat-mechanism-summary-flow');
    assert.ok(await flow.isVisible());
    assert.match(await flow.innerText(), /(?:기존|일반) 웹 검색 생략/);
  }
  await toggle(panel, 'Enter', false);
  await page.screenshot({ path: path.join(out, report.width + '-closed.png') });
  await first.bubble.evaluate((el, final) => {
    window.AwxChatTraceUi.upsertSummary(el, { executionTrace: final.executionTrace, traceEvidence: final.evidence });
    document.dispatchEvent(new CustomEvent('brain-state:answer', { detail: { evidenceCount: 0 } }));
  }, first.final);
  assert.equal(await panel.evaluate(e => e.open), false);
  const next = await send(page, fixture, 'search');
  assert.equal(await panel.evaluate(e => e.open), false);
  const nextHeading = await next.panel.locator(':scope > summary').boundingBox();
  const nextBody = await next.bubble.boundingBox();
  report.follow = { nextHeading, nextBody, viewport };
  await page.screenshot({ path: path.join(out, report.width + '-second.png') });
  assert.ok(nextBody.y >= viewport.y - 1, 'keep the short answer in view');
  assert.ok(nextHeading.y + nextHeading.height <= viewport.y + viewport.height + 1, 'follow the next summary');
  assert.doesNotMatch(await next.panel.innerText(), /fixture-alpha/);
  const text = await next.panel.innerText();
  const { searches, facts } = next.final.executionTrace;
  report.wire = [searches[0].returnedCount, searches[0].afterFilterCount, facts['prompt.citableEvidenceCount'],
    next.final.evidence.length, next.final.data.match(/\[W1\]/g).length];
  assert.deepEqual(report.wire, [8, 7, 3, 1, 2]);
  assert.match(text, /반환 8건 · 필터 후 7건/);
  await next.panel.locator('[data-node-id="sources"]').click();
  report.sources = await next.panel.locator('[data-inspector-observed]').innerText();
  assert.match(report.sources, /프롬프트 3 · 공개 1 · 본문 2/);
  await next.panel.locator('[data-inspector-observed]').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, report.width + '-sources.png') });
  const jump = next.panel.locator('[data-mechanism-provenance-jump]');
  await jump.click();
  assert.equal(await page.evaluate(() => !!document.activeElement.closest('.answer-provenance')), true);
  await toggle(panel, 'Space', true);
  assert.doesNotMatch(await panel.innerText(), /fixture-beta|반환 8건/);
  assert.equal(await next.panel.evaluate(e => e.open), true);
  await toggle(next.panel, null, false);
  await toggle(next.panel, null, true);
  await page.reload();
  for (const [i, model] of ['fixture-alpha', 'fixture-beta'].entries()) {
    const bubble = page.locator('.message.assistant[data-session-id="' + first.final.sessionId + '"][data-turn-id="' + (101 + 2 * i) + '"]');
    await bubble.waitFor();
    const { panel: restored, panelCount, open, receiptVisible } = await (await verifier).inspectAnswerTrace(bubble);
    assert.equal(panelCount, 1);
    assert.ok(!open && !receiptVisible);
    await toggle(restored, 'Enter', true);
    assert.ok((await restored.innerText()).includes(model));
    assert.ok(!(await restored.innerText()).includes(i ? 'fixture-alpha' : 'fixture-beta'));
  }
  report.restored = 2;
}

async function edgeCases(page, fixture, report) {
  if (report.width === 320) {
    const {panel, bubble} = await send(page, fixture, 'long');
    assert.ok((await bubble.innerText()).length > 800);
    assert.equal(await panel.evaluate(e => e.previousElementSibling.matches('.answer-provenance')), true);
    for (const open of [true, false]) {
      if (!open) await toggle(panel, 'Enter', false);
      if (open) await panel.locator('summary').scrollIntoViewIfNeeded();
      const overflow = await panel.evaluate(e => [document.documentElement, document.querySelector('#chatWindow'), e,
        ...e.querySelectorAll('summary, .chat-mechanism-node__state, .chat-mechanism-flow-pill, dd > span')]
        .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
        .map(el => [el.className, el.scrollWidth - el.clientWidth]));
      report[open ? 'longOpen' : 'longClosed'] = overflow;
      await page.screenshot({ path: path.join(out, 'long-' + open + '.png') });
      assert.deepEqual(overflow, []);
    }
    // Deliver the next final only after the reader scrolls up during generation.
    const log = page.locator('#chatWindow');
    fixture.beforeFinal = async () => {
      report.readingTop = await log.evaluate(async el => {
        el.scrollTop = 120;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        return el.scrollTop;
      });
    };
    await send(page, fixture, 'unknown');
    report.completedTop = await log.evaluate(el => el.scrollTop);
    assert.equal(report.readingTop, 120);
    assert.equal(report.completedTop, report.readingTop);
    assert.equal(await panel.evaluate(e => e.open), false);
  } else if (report.width === 390) {
    for (const kind of ['held', 'fallback', ...searchFailures, 'zero', 'filtered', 'unknown', 'skipBoth', 'skipCodex']) {
      const {panel} = await send(page, fixture, kind);
      const web = await panel.locator('[data-node-id="web"]').innerText();
      if (kind === 'unknown') assert.match(web, /웹 검색 미관측/);
      if (kind === 'skipBoth') assert.match(web, /(?:^|\n)웹 검색 생략$/);
      if (kind === 'skipCodex') assert.match(web, /Codex 웹 검색 생략/);
      if (kind === 'zero') assert.match(await panel.innerText(), /반환 0건 · 필터 후 0건/);
      if (kind === 'filtered') assert.match(await panel.innerText(), /반환 4건 · 필터 후 0건/);
      if (searchFailures.includes(kind)) (report.warnings ??= []).push(kind);
      await toggle(panel, 'Enter', false);
    }
  } else {
    await send(page, fixture, 'failure');
    await send(page, fixture, 'incomplete');
    await send(page, fixture, 'ephemeral');
    assert.equal(await page.locator('details[data-chat-mechanism]').count(), 0);
    await checkInterrupted(page, fixture, report);
  }
  report.edgeCases = fixture.turns;
}

async function checkInterrupted(page, fixture, report) {
  // Hold the response until the user's stop has completed. A late final must be ignored.
  let release;
  const pending = new Promise(resolve => { fixture.paused = route => {
    resolve(route);
    return new Promise(done => { release = done; });
  }; });
  await page.locator('#messageInput').fill(questions[fixture.turns % 2]);
  await Promise.all([page.waitForRequest(r => new URL(r.url()).pathname === '/api/chat/stream'),
    page.locator('#sendBtn').click()]);
  const route = await pending;
  try {
    await page.locator('#stopBtn').click();
    await page.locator('#stopBtn').waitFor({ state: 'hidden' });
    assert.ok(fixture.cancelled);
    await route.fulfill({ contentType: 'text/event-stream', body: frame(payload(999001, 8, 'skip')) });
  } finally {
    fixture.paused = null;
    release();
  }
  assert.equal(await page.locator('details[data-chat-mechanism]').count(), 0);
  const before = report.api.filter(p => p === '/api/chat/ack').length;
  await page.evaluate(() => {
    const ui = window.AwxChatTraceUi, original = ui.upsertSummary;
    ui.upsertSummary = function (node, fields, ...args) {
      if (!fields.executionTrace) return original.call(this, node, fields, ...args);
      ui.upsertSummary = original;
      window.testSummaryFailure = true;
      throw new Error('synthetic summary failure');
    };
  });
  fixture.failSummary = true;
  await send(page, fixture, 'search');
  assert.equal(await page.evaluate(() => window.testSummaryFailure), true);
  fixture.failSummary = false;
  await send(page, fixture, 'unknown');
  assert.equal(await page.locator('[data-answer-trace-session-id="999001"]').count(), 0);
  assert.equal(report.api.filter(p => p === '/api/chat/ack').length - before, 4);
  report.stoppedAndRecovered = true;
}

async function main() {
  let pw;
  try { pw = require('playwright-core'); } catch { pw = require(path.resolve('var/input-verify/node_modules/playwright-core')); }
  const browser = await pw.chromium.launch({ channel: 'msedge', headless: true });
  const results = [];
  console.log(out);
  try {
    for (const width of [1200, 390, 320]) {
      const page = await browser.newPage({ viewport: { width, height: width === 1200 ? 900 : 844 }, serviceWorkers: 'block' });
      page.setDefaultTimeout(7000);
      const report = { width, errors: [], assets: {}, version: browser.version() };
      results.push(report);
      try {
        const fixture = await intercept(page, 420000 + width, report);
        if (process.argv[3] === 'edges') await edgeCases(page, fixture, report);
        else {
          await checkTurns(page, fixture, report);
          assert.equal(report.api.filter(p => p === '/api/chat/ack').length, 4);
        }
        assert.equal(report.api.filter(p => p === '/api/chat/stream').length, fixture.turns);
        assert.equal(await page.locator('.awx-trace-panel:visible').count(), 0);
        assert.ok(!report.api.some(p => /diagnostic|snapshot|inspector|search|trace/i.test(p)));
        assert.deepEqual(report.errors, []);
        report.passed = true;
      } catch (e) {
        await page.screenshot({ path: path.join(out, width + '-error.png') });
        console.error(width, e.stack.slice(0, 550));
        process.exitCode = 1;
      } finally {
        fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(results, null, 2));
        await page.close();
      }
    }
  } finally { await browser.close(); }
}
main().catch(e => { console.error(e.message); process.exitCode = 1; });
