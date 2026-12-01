'use strict';

const {performance} = require('node:perf_hooks');
const {loadAssets, loadBrowser} = require('../../../../scripts/answer_quality_browser.js');

const origin = 'http://browser-quality-meta.invalid';
const receiver = '/assets/display/meta/index.html';
const hint = Array.from({length: 12}, (_, n) => '평가 ' + (n + 1) + '번 카드의 확인 문장입니다.').join(' ');

async function observe() {
  const assets = loadAssets();
  const {chromium} = loadBrowser();
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  let blocked = 0;
  let pageErrors = 0;
  let observedPolls = 0;
  try {
    const context = await browser.newContext({viewport: {width: 600, height: 600},
      locale: 'ko-KR', serviceWorkers: 'block'});
    await context.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      const sameOrigin = url.origin === origin;
      if (sameOrigin && request.method() === 'GET' && assets.has(url.pathname)) {
        const type = url.pathname === receiver ? 'text/html' : 'text/javascript';
        return route.fulfill({path: assets.get(url.pathname), contentType: type + '; charset=utf-8'});
      }
      if (sameOrigin && request.method() === 'POST' && url.pathname === '/api/assist/display/lens/text') {
        const input = request.postDataJSON();
        if (input.preview === true && input.token === 'a'.repeat(64)) {
          observedPolls++;
          return route.fulfill({json: {hint, hintId: 'meta-keyboard-fixture', conversation: '',
            focus: {active: false, phase: 'OFF', gesture: {enabled: false}},
            display: {hintTtlMs: 90000, hintTargetChars: 1000, hintPageLines: 2, autoPageMs: 0}}});
        }
      }
      blocked++;
      return route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.on('pageerror', () => pageErrors++);
    await page.goto(origin + receiver + '#view=' + 'a'.repeat(64) + '&preview=1');
    const displayed = page.locator('#hint');
    await page.waitForFunction(() => document.querySelector('#hint')?.textContent.includes('평가 1번'));
    const first = await displayed.innerText();
    const started = performance.now();
    await page.keyboard.press('ArrowRight');
    const second = await displayed.innerText();
    const interactionMs = Math.round(performance.now() - started);
    await page.keyboard.press('ArrowLeft');
    const restored = await displayed.innerText();
    const checks = {
      receiverFetchedPreview: observedPolls > 0,
      nextPageVisible: Boolean(second) && second !== first && await displayed.isVisible(),
      previousPageRestored: restored === first,
      isolated: blocked === 0 && pageErrors === 0
    };
    console.log(JSON.stringify({
      layer: 'fixture_browser', browserVersion: browser.version(),
      viewport: [600, 600], interactionMs, observedPolls, checks
    }));
    return Object.values(checks).every(Boolean) ? 0 : 1;
  } finally {
    await browser.close();
  }
}

observe().then(code => { process.exitCode = code; }).catch(error => {
  console.log(JSON.stringify({reason: error.name === 'TimeoutError' ? 'browser_timeout' : 'browser_error'}));
  process.exitCode = 2;
});
