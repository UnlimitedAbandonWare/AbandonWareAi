'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const aq = require('../answer_quality_browser');
const fs = require('node:fs');
const path = require('node:path');

test('only exact loopback GET fixture assets are admitted', () => {
  const assets = new Map([['/assets/display/meta/index.html', 'fixture']]);
  assert.equal(aq.allowedRequest('http://127.0.0.1:1234/assets/display/meta/index.html?static=1', 'GET', 'http://127.0.0.1:1234', assets), true);
  for (const [url, method] of [['https://example.invalid/x', 'GET'],
    ['http://127.0.0.1:1234/api/assist/display/focus/rendered', 'POST'],
    ['http://127.0.0.1:18180/assets/display/meta/index.html', 'GET'],
    ['http://127.0.0.1:1234/.env', 'GET']]) {
    assert.equal(aq.allowedRequest(url, method, 'http://127.0.0.1:1234', assets), false);
  }
});

test('normal rollover keeps previously seen critical text, final viewport is separate', () => {
  const result = aq.analyze({complete: true, target: 'lens', renderTarget: 'lens', staleFrames: 0,
    coverage: [300, 300, 300], criticalCoverage: {'금지': 240}, finalViewport: '끝', temporalMinimumMs: 120});
  assert.equal(result.status, 'PASS');
});

test('one-frame or clipped critical span and stale intermediate frames fail', () => {
  for (const changes of [{criticalCoverage: {'금지': 16}}, {coverage: [120, 0]}, {staleFrames: 1}]) {
    const result = aq.analyze({complete: true, target: 'lens', renderTarget: 'lens', staleFrames: 0,
      coverage: [200, 200], criticalCoverage: {'금지': 240}, temporalMinimumMs: 120, ...changes});
    assert.equal(result.status, 'FAIL');
  }
});

test('incomplete or fold rendering cannot claim a lens pass', () => {
  assert.equal(aq.analyze({complete: false}).status, 'NOT_RUN');
  assert.equal(aq.analyze({complete: true, target: 'fold', renderTarget: 'fold'}).status, 'FAIL');
});

test('suite exit separates expected quality failures from incomplete and unexpected failures', () => {
  const complete = {complete: true, expectationMatched: true};
  assert.equal(aq.suiteExit([complete], 1, 0), 0);
  assert.equal(aq.suiteExit([{complete: true, expectationMatched: false}], 1, 0), 1);
  assert.equal(aq.suiteExit([{complete: false, expectationMatched: false}], 1, 0), 4);
  assert.equal(aq.suiteExit([complete], 2, 0), 4);
  assert.equal(aq.suiteExit([complete], 1, 1), 1);
});

async function observedFixture(transform) {
  const root = path.resolve(__dirname, '../..');
  const cases = fs.readFileSync(path.join(root, 'docs/evaluation/answer-quality/cases.synthetic.jsonl'), 'utf8').trim().split(/\r?\n/).map(JSON.parse);
  const caseRow = cases.find(row => row.caseId === 'SYNTH-DISPLAY-001');
  const candidate = {...caseRow.candidates[1]};
  if (transform) transform(caseRow, candidate);
  const assets = aq.loadAssets(), service = await aq.fixtureServer(assets);
  let browser;
  try {
    browser = await aq.loadBrowser().chromium.launch({headless: true, executablePath: 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'});
    const context = await browser.newContext({viewport: {width: 600, height: 600}, serviceWorkers: 'block'});
    await context.route('**/*', route => aq.allowedRequest(route.request().url(), route.request().method(), service.origin, assets) ? route.continue() : route.abort());
    const page = await context.newPage();
    await page.goto(service.origin + '/assets/display/meta/index.html?static=1');
    return await page.evaluate(aq.observeInPage, {caseRow, candidate});
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => service.server.close(resolve));
  }
}

test('actual first lens row has temporal coverage despite font-range leading', async () => {
  const observed = await observedFixture();
  assert.equal(aq.analyze(observed).status, 'PASS');
  assert.ok(observed.criticalCoverage['20 mg'] >= 120);
});

test('URL removal does not lose the preceding label or final row', async () => {
  const observed = await observedFixture((row, candidate) => {
    row.display.scenario = 'url-removal';
    candidate.actualOutput += ' 참고 https://example.invalid/synthetic';
  });
  assert.equal(aq.analyze(observed).status, 'PASS');
  assert.ok(observed.finalViewport.includes('참고'));
  assert.ok(!observed.finalViewport.includes('https://'));
});

test('identical rollover text is mapped to successive source graphemes', async () => {
  const observed = await observedFixture((row, candidate) => {
    row.display.scenario = 'rollover';
    candidate.actualOutput += ' 가상 안내 문장을 천천히 읽으세요.'.repeat(14);
  });
  assert.equal(aq.analyze(observed).status, 'PASS');
  assert.ok(observed.coverage.every(ms => ms >= 120));
});
