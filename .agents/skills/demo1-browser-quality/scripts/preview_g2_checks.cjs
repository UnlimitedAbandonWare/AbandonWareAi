'use strict';

const assert = require('node:assert/strict');
const {performance} = require('node:perf_hooks');

async function checkG2Live(page, state, capture, step, samples, model) {
  const ask = async (message, expected, searchMode, priorTurns, expectedSource) => {
    const start = performance.now();
    const field = page.locator('#g2-message');
    await field.fill(message);
    const [response] = await Promise.all([
      page.waitForResponse(response => response.url() === new URL('/api/chat/sync', page.url()).href
        && response.request().method() === 'POST', {timeout: 26500}),
      field.press('Enter')
    ]);
    const {sources = [], ...proof} = state.last;
    const sample = {...proof, elapsedMs: Math.round(performance.now() - start)};
    if (expectedSource) sample.expectedSourceObserved = sources.some(source => expectedSource.test(source));
    samples.push(sample);
    assert.equal(response.status(), 200);
    await page.waitForFunction(message => /^ok/.test(document.querySelector('#g2-status').textContent)
      && JSON.parse(localStorage.getItem('awx.g2.turns'))?.at(-1)?.q === window.G2MonoRenderer.sanitizeText(message), message);
    sample.elapsedMs = Math.round(performance.now() - start);
    const {content} = await response.json();
    sample.answerMatches = expected.test(content);
    assert.equal(await page.locator('#g2-preview-answer').textContent(), content);
    const pageCount = Number((await page.locator('#g2-page-no').innerText()).split('/')[1]);
    const lensPages = [];
    let eyesMatch = true;
    for (let i = 0; i < pageCount; i++) {
      const left = await page.locator('#eye-left').textContent();
      lensPages.push(left);
      eyesMatch &&= left === await page.locator('#eye-right').textContent();
      if (i + 1 < pageCount) await page.keyboard.press('ArrowDown');
    }
    sample.renderedMatches = expected.test(lensPages.join(''));
    sample.eyesMatch = eyesMatch;
    assert.equal(sample.model, model);
    assert.equal(sample.searchMode, searchMode);
    assert.equal(sample.priorTurns, priorTurns);
    assert.equal(sample.answerMatches, true);
    assert.equal(sample.renderedMatches, true);
    assert.equal(sample.eyesMatch, true);
    assert.equal(state.blocked, 1);
    assert.equal(state.errors, 0);
    if (expectedSource) assert.equal(sample.expectedSourceObserved, true);
  };
  await step('g2-luna-direct', () => ask('17 + 26? Number only.', /\b43\b/, 'OFF', 0));
  await step('g2-luna-history', async () => {
    await ask('Add 12 to your last answer. Number only.', /\b55\b/, 'OFF', 1);
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#eye-left').innerText(), '');
    assert.equal(await page.locator('#g2-preview-answer').textContent(), '');
  });
  await step('g2-luna-auto-search', async () => {
    await page.locator('#g2-preview-search').selectOption('AUTO');
    await ask('What order do Python dict keys preserve?', /insertion\s+order/i, 'AUTO', 0);
    await page.keyboard.press('Escape');
  });
  await step('g2-luna-grounded-search', async () => {
    await page.locator('#g2-preview-search').selectOption('FORCE_LIGHT');
    try {
      await ask('Search PEP 20. What is The Zen of Python? One sentence.',
        /aphorisms|design principles|guiding principles/i, 'FORCE_LIGHT', 0, /^https?:\/\/peps\.python\.org\/pep-0020\/?$/);
    } finally {
      await capture();
    }
  });
}

module.exports = {checkG2Live};
