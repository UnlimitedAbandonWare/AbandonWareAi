const { after, before, test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const js = path.resolve('main/resources/static/js');
const chat = readFileSync(path.join(js, 'chat.js'), 'utf8');
const model = 'fixture';
const base = 'https://chat-fixture.example.org/';
const alpha = { marker: 'W1', kind: 'WEB', title: 'First observation', source: 'https://example.org/alpha' };
const beta = { marker: 'W1', kind: 'WEB', title: 'Second observation', source: 'https://example.org/beta' };

function loadEvidenceState() {
  const names = ['normalizedAnswerMode', 'finalAnswerMode', 'projectExecutionTraceForEvidence',
    'evidenceTraceFacts', 'boundedEvidenceCount', 'hasPositiveEvidenceCount', 'successfulRetrievalCount',
    'evidenceRetrievalRows', 'allExecutedRetrievalsZero', 'webRetrievalReturnedHits',
    'finalVerificationIncompleteWithZeroPublicCitations', 'emptyEvidenceState'];
  const context = vm.createContext({ UNKNOWN_ANSWER_MODES: new Set(['unknown', 'none', 'null', 'undefined', '-']) });
  for (const name of names) {
    const start = new RegExp('\n(?:const|function) ' + name + '\\b').exec(chat);
    assert.ok(start, name);
    const rest = chat.slice(start.index + 1);
    const next = /\n(?:const|function|async function|let|class) /g.exec(rest);
    vm.runInContext(next ? rest.slice(0, next.index) : rest, context);
  }
  return context;
}

test('T07 C03 provider-neutral hits require a positive effective count live and restored', () => {
  const ui = loadEvidenceState();
  const row = { provider: 'naver', outcome: 'OK', returnedCount: 8, afterFilterCount: 7,
    clientAttemptObserved: true, providerReceiptObserved: true };
  assert.equal(ui.webRetrievalReturnedHits({ pipeline: { agentWebSearch: { providers: [row] } } }), true, 'live Naver');
  assert.equal(ui.webRetrievalReturnedHits({ executionTrace: ui.projectExecutionTraceForEvidence({ searches: [row] }) }),
    true, 'restored Naver');
});

test('T07 keeps true zero, filtered zero, errors and unobserved counts separate from hits', () => {
  const ui = loadEvidenceState();
  const context = row => ({ executionTrace: { searches: [{ provider: 'brave', ...row }] } });
  for (const outcome of ['TRUE_ZERO', 'FILTER_ZERO', 'FAIL_SOFT', 'UNKNOWN']) {
    const observed = context({ outcome, returnedCount: outcome === 'TRUE_ZERO' ? 0 : 8, afterFilterCount: 0 });
    assert.equal(ui.webRetrievalReturnedHits(observed), false, outcome);
    assert.equal(ui.allExecutedRetrievalsZero(observed), ['TRUE_ZERO', 'FILTER_ZERO'].includes(outcome), outcome);
  }
  assert.equal(ui.webRetrievalReturnedHits(context({ outcome: 'OK' })), false);
  assert.equal(ui.allExecutedRetrievalsZero(context({ outcome: 'OK' })), false);
});

test('T08 C03 claim pass with explicit terminal zero reports incomplete source linking', () => {
  const { emptyEvidenceState } = loadEvidenceState();
  const facts = { 'prompt.webCount': 7, 'finalAnswer.publicEvidenceCount': 0,
    'finalAnswer.verificationStatus': 'pass', 'finalAnswer.releaseStatus': 'UNVERIFIED',
    'finalAnswer.releaseReason': 'evidence_unverified_release', 'finalAnswer.evidenceReleaseState': 'metadata_incomplete',
    'rag.evidence.promotion.disabledReason': 'citation_gate_blocked' };
  const context = { answerMode: 'RAG', model, executionTrace: { facts } };
  assert.equal(emptyEvidenceState(context).badgeLabel, '검색 자료 확보 · 출처 연결 미완료');
});

let browser;
before(async () => {
  let chromium;
  try { ({ chromium } = require('playwright')); }
  catch (error) {
    if (error.code !== 'MODULE_NOT_FOUND') throw error;
    ({ chromium } = require('../../../var/input-verify/node_modules/playwright-core'));
  }
  browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || undefined,
    channel: process.env.CHROME_PATH ? undefined : 'msedge',
    headless: true,
  });
});
after(async () => browser?.close());

async function fixture(viewport, check) {
  const context = await browser.newContext({ viewport });
  try {
    const navigations = [];
    await context.route('**/*', route => {
      const url = route.request().url();
      if (url === base) return route.fulfill({ contentType: 'text/html', body:
        '<meta name="viewport" content="width=device-width, initial-scale=1"><div data-admin-diagnostics></div>'
        + '<input data-chat-trace-toggle type="checkbox" checked><main><div id="a"></div><div id="b"></div></main>' });
      if (url === alpha.source) {
        navigations.push(url);
        return route.fulfill({ contentType: 'text/html', body: '<p>Synthetic approved source</p>' });
      }
      return route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    async function open(reload = false) {
      if (reload) await page.reload();
      else await page.goto(base);
      for (const file of ['vendor/chat/marked-18.0.14.min.js', 'vendor/chat/dompurify-3.4.15.min.js',
        'chat-answer-renderer.js', 'chat-evidence-graph.js', 'chat-trace-ui.js']) {
        await page.addScriptTag({ path: path.join(js, file) });
      }
    }
    await open();
    await check(page, open, navigations);
  } finally {
    await context.close();
  }
}

test('T09 terminal empty revokes only the matching answer and late pending data cannot repopulate it', async () => {
  await fixture({ width: 1024, height: 800 }, async page => {
    const result = await page.evaluate(({ alpha, beta }) => {
      const graph = window.ChatEvidenceGraph;
      const a = document.getElementById('a');
      const b = document.getElementById('b');
      const body = 'Observation [W1].';
      window.ChatAnswerRenderer.render(a, body);
      window.ChatAnswerRenderer.render(b, body);
      const packet = (sessionId, evidence, generation) => ({
        sessionId, evidence, answerText: body, traceTurnId: generation,
        identity: { sessionId, generation, runToken: String(generation) }, isCurrent: () => true
      });
      graph.finalize(b, packet(2, [beta], 2));
      graph.finalize(a, packet(1, [], 1));
      graph.finalize(a, packet(1, [alpha], 1));
      return [graph.view(a).sources.length, graph.view(b).sources[0]?.url,
        a.querySelectorAll('.answer-citation').length, b.querySelectorAll('.answer-citation').length];
    }, { alpha, beta });
    assert.deepEqual(result, [0, beta.source, 0, 1]);
  });
});

test('T10 Korean emphasis, escapes and code preserve copying and link safety', async () => {
  await fixture({ width: 1024, height: 800 }, async page => {
    const markdown = '본문 **관측 결과**입니다. **넓은 강조**가 아니라 ** 넓은 강조 ** 다음.\n\n'
      + '담당은 **이름(English Name)**야. 다른 문장 **하라 유미(Hara Yumi)**야.\n\n'
      + '`**코드**` · \\*이스케이프\\* · **미완성\n\n'
      + '**중첩 *강조* 유지**\n\n[실행](javascript:alert(1)) ![그림](https://assets.example.org/p.png)';
    const result = await page.evaluate(async markdown => {
      let copied;
      Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: text => { copied = text; } } });
      const target = document.getElementById('a');
      const { mode } = window.ChatAnswerRenderer.render(target, markdown);
      target.querySelector('[data-answer-copy]')?.click();
      await Promise.resolve();
      return { mode, copied, strong: [...target.querySelectorAll('strong')].map(x => x.textContent),
        code: target.querySelector('code')?.textContent, plain: target.textContent,
        unsafe: target.querySelectorAll('a[href^="javascript"], img, script').length };
    }, markdown);
    assert.equal(result.mode, 'markdown');
    assert.equal(result.copied, markdown);
    assert.ok(result.strong.includes('관측 결과'));
    assert.ok(result.strong.includes('넓은 강조'));
    assert.ok(result.strong.includes('이름(English Name)'));
    assert.ok(result.strong.includes('하라 유미(Hara Yumi)'));
    assert.ok(result.strong.includes('중첩 강조 유지'));
    assert.equal(result.code, '**코드**');
    assert.match(result.plain, /\*이스케이프\*/);
    assert.match(result.plain, /\*\*미완성/);
    assert.doesNotMatch(result.plain, /\*\*이름|\*\*하라/);
    assert.equal(result.unsafe, 0);
  });
});

test('Markdown literal citation markers stay plain on finalization and restore', async () => {
  await fixture({ width: 1024, height: 800 }, async (page, open) => {
    const check = async restored => page.evaluate(({ alpha, restored }) => {
      const graph = window.ChatEvidenceGraph;
      const examples = [
        ['a', 'Literal \\[W1] and [W1\\].'],
        ['b', 'Literal \\[W1] and cited \\\\[W1].']
      ];
      return examples.map(([id, answerText]) => {
        const answer = document.getElementById(id);
        answer.dataset.sessionId = '1';
        answer.dataset.turnId = id === 'a' ? '5' : '6';
        const turnId = Number(answer.dataset.turnId);
        window.ChatAnswerRenderer.render(answer, answerText);
        const packet = { sessionId: 1, turnId, evidence: [alpha], answerText };
        if (restored) graph.restore(answer, packet);
        else graph.finalize(answer, {
          ...packet, traceTurnId: turnId,
          identity: { sessionId: 1, generation: turnId, runToken: String(turnId) },
          isCurrent: () => true
        });
        return {
          markersVisible: answer.querySelector('p').textContent.includes('[W1]'),
          cited: graph.view(answer).sources[0]?.cited,
          chips: answer.querySelectorAll('.answer-citation').length
        };
      });
    }, { alpha, restored });
    const expected = [
      { markersVisible: true, cited: false, chips: 0 },
      { markersVisible: true, cited: true, chips: 1 }
    ];
    assert.deepEqual(await check(false), expected);
    await open(true);
    assert.deepEqual(await check(true), expected);
  });
});

for (const width of [390, 1280]) {
  test('T12 reload, keyboard expansion and approved-source click in a ' + width + 'px fixture', async () => {
    await fixture({ width, height: 820 }, async (page, open, navigations) => {
      await open(true);
      await page.evaluate(source => {
        const answer = document.getElementById('a');
        answer.dataset.sessionId = '1';
        answer.dataset.turnId = '5';
        const answerText = 'First observation [W1]. Confirmed again [W1].';
        window.ChatAnswerRenderer.render(answer, answerText);
        window.ChatEvidenceGraph.restore(answer, { sessionId: 1, turnId: 5, evidence: [source], answerText });
        window.AwxChatTraceUi.upsertSummary(answer, {
          executionTrace: { facts: { 'finalAnswer.publicEvidenceCount': 1 } }, traceEvidence: [source]
        }, { restored: true });
      }, alpha);
      assert.equal(await page.locator('#a .answer-citation').count(), 2);
      assert.match(await page.locator('.awx-trace-overview').textContent(), /최종 공개 출처: 1 · 본문 인용 횟수: 2/);
      await page.locator('.awx-trace-panel > summary').press('Enter');
      assert.equal(await page.locator('.awx-trace-panel').evaluate(node => node.open), true);
      await page.locator('#a [data-role="inline-citation"]').first().press('Enter');
      const sourceLink = page.locator('#a .citation-popover:popover-open .citation-popover-actions a');
      assert.equal(await sourceLink.getAttribute('href'), alpha.source);
      const opened = page.context().waitForEvent('page', { timeout: 5000 });
      await sourceLink.click();
      const destination = await opened;
      await destination.waitForURL(alpha.source);
      assert.deepEqual(navigations, [alpha.source]);
    });
  });
}
