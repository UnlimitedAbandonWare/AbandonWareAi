'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('../var/input-verify/node_modules/playwright-core');

const root = path.resolve(__dirname, '../main/resources/static');
const base = process.argv.find(value => value.startsWith('--base='))?.slice(7) || 'http://127.0.0.1:18180';
assert.match(base, /^http:\/\/127\.0\.0\.1:(?:18180|18190|19950)$/);
const home = '/assets/g2-connect/index.html';
const preview = '/assets/g2-display/index.html?mode=browser';
const live = process.argv.includes('--live');
const served = process.argv.includes('--served');
const model = 'gpt-6-luna';
const calls = [];
const statusCodes = [];
const syntheticOwner = 'g2_fixture_owner=fixture; Path=/; HttpOnly; SameSite=Lax';
const types = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css'};
const report = {layer: live ? 'local_same_origin_luna' : 'same_origin_fixture', served, checks: [], calls: 0, turns: []};

function fixtureFinal(call, seq) {
  let answer = '답변 ' + seq;
  if (call.message === '취소할 요청') answer = '취소된 답변';
  if (call.message === '새로고침 후 이어서') answer += ' <img src=x onerror=alert(1)>';
  return 'event: final\ndata: ' + JSON.stringify({
    type: 'final', data: answer, sessionId: call.sessionId ?? 100 + seq,
    observedModel: call.message === '모델 증거 오류' ? 'different-model' : model,
    observedProvider: 'chatgpt_oauth', fallbackCount: 0
  }) + '\n\n';
}

async function registerRoutes(context, signals) {
  await context.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== base) return route.abort();
    if (url.pathname === '/api/chat/stream' && req.method() === 'POST') {
      const input = req.postDataJSON();
      const auth = await req.headerValue('authorization');
      const ownFixtureCookie = !live && (await req.headerValue('cookie') || '').includes('g2_fixture_owner=');
      calls.push({message: input.message, sessionId: input.sessionId,
        surface: await req.headerValue('x-awx-chat-surface'),
        model: input.model, strict: input.strictModelSelection, search: input.searchMode,
        responseLength: input.responseLength, auth: Boolean(auth), ownFixtureCookie});
      if (live) return route.continue();
      const seq = calls.length;
      const headers = {'content-type': 'text/event-stream; charset=utf-8'};
      if (seq === 1) headers['set-cookie'] = syntheticOwner;
      if (input.message === '취소할 요청') {
        signals.started();
        await signals.cancelGate;
      }
      return route.fulfill({status: 200, headers, body: fixtureFinal(input, seq)}).catch(() => {});
    }
    if (req.method() === 'GET'
        && /^\/assets\/(?:g2-display|g2-connect|services)\/[\w.-]+\.(?:html|js|css)$/.test(url.pathname)) {
      if (served) return route.continue();
      return route.fulfill({path: path.join(root, url.pathname), contentType: types[path.extname(url.pathname)] + '; charset=utf-8'});
    }
    if (served && req.method() === 'GET' && url.pathname === '/chat') return route.continue();
    return route.abort();
  });
}

async function openPreview(page) {
  await page.goto(base + home);
  const open = page.getByRole('link', {name: /가상 렌즈 · 대화 기록 열기/});
  assert.equal(await open.getAttribute('href'), preview);
  await open.click();
  await page.waitForURL(base + preview);
  await page.locator('#g2-browser-heading').waitFor({state: 'visible'});
  report.checks.push('connection-home-launch');
}

async function ask(page, message) {
  const field = page.locator('#g2-message');
  const before = await page.locator('#g2-history-entries li').count();
  const started = performance.now();
  await field.fill(message);
  await page.getByRole('button', {name: '보내기', exact: true}).click();
  await page.waitForFunction(count => document.querySelectorAll('#g2-history-entries li').length > count
    || /받지 못|완료하지 못|연결이 바뀌|도달|바쁩|확인하지 못|계속할 수 없|완료되지/.test(
      document.getElementById('g2-status').textContent), before, {timeout: 28000});
  if (await page.locator('#g2-history-entries li').count() === before) throw new Error('turn_not_completed');
  const latest = await page.locator('#g2-latest-answer').textContent();
  const proof = await page.locator('#g2-latest-proof').textContent();
  const left = await page.locator('#eye-left').textContent();
  assert.equal(await page.locator('#eye-right').textContent(), left);
  assert.match(left, /[가-힣]/);
  assert.match(proof, /gpt-6-luna · chatgpt_oauth/);
  report.turns.push({model, provider: 'chatgpt_oauth', browserMs: Math.round(performance.now() - started),
    streamMs: Math.round(Number(proof.match(/· (\d+\.\d+)초/)?.[1]) * 1000)});
  return latest;
}

async function testFixture(page, signals) {
  assert.match(await ask(page, '첫 질문'), /답변 1/);
  assert.match(await ask(page, '다음 질문'), /답변 2/);
  assert.match(await ask(page, '다음 질문'), /답변 3/);
  assert.deepEqual(calls.slice(0, 3).map(x => x.sessionId), [null, 101, 101]);
  assert.deepEqual(calls.slice(0, 3).map(x => x.ownFixtureCookie), [false, true, true]);
  report.checks.push('three-turn-continuity', 'same-question-resubmit', 'browser-owned-cookie-no-reissue', 'both-eyes-and-proof');

  await page.reload();
  await page.locator('#g2-browser-heading').waitFor({state: 'visible'});
  assert.equal(await page.locator('#g2-history-entries li').count(), 3);
  assert.match(await page.locator('#g2-latest-answer').textContent(), /답변 3/);
  await page.locator('#g2-history-entries summary').first().click();
  assert.equal(await page.locator('#g2-history-entries img').count(), 0);
  await ask(page, '새로고침 후 이어서');
  assert.equal(await page.locator('#g2-latest-answer img, #g2-history-entries img, .eye img').count(), 0);
  assert.equal(calls[3].sessionId, 101);
  report.checks.push('tab-reload-and-text-only-history');

  await page.locator('#g2-message').fill('모델 증거 오류');
  await page.getByRole('button', {name: '보내기', exact: true}).click();
  await page.getByText('Luna의 완료 응답을 확인하지 못했습니다.').waitFor();
  assert.equal(await page.locator('#g2-history-entries li').count(), 4);
  report.checks.push('wrong-model-not-logged');

  await page.locator('#g2-message').fill('취소할 요청');
  await page.getByRole('button', {name: '보내기', exact: true}).click();
  await signals.requestStarted;
  await page.getByRole('button', {name: '새 대화', exact: true}).click();
  signals.release();
  await ask(page, '취소 뒤 새 질문');
  assert.equal(calls.at(-1).sessionId, null);
  assert.equal(await page.locator('#g2-history-entries li').count(), 5);
  assert(!await page.getByText('취소할 요청', {exact: true}).count());
  report.checks.push('new-session-keeps-history-and-rejects-late-reply');

  await page.setViewportSize({width: 390, height: 844});
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  report.checks.push('mobile-no-horizontal-overflow');
}

async function testLive(page) {
  assert.match(await ask(page, '프로젝트 별칭은 청록바다야. 별칭만 한 줄로 답해줘.'), /청록바다/);
  assert.match(await ask(page, '방금 정한 프로젝트 별칭만 다시 알려줘.'), /청록바다/);
  assert.match(await ask(page, '그 별칭에 숫자 7을 붙여서 한 줄로만 답해줘.'), /청록바다\s*7/);
  assert(calls.length === 3 && calls[0].sessionId === null);
  assert(Number.isSafeInteger(calls[1].sessionId) && calls[1].sessionId === calls[2].sessionId);
  report.checks.push('three-observed-luna-turns', 'follow-up-memory', 'stable-browser-session', 'no-device-token');
}

async function main() {
  const browser = await chromium.launch({channel: 'msedge', headless: true});
  const context = await browser.newContext({serviceWorkers: 'block', offline: !live && !served});
  const page = await context.newPage();
  page.on('response', response => {
    if (new URL(response.url()).pathname === '/api/chat/stream') statusCodes.push(response.status());
  });
  const signals = {};
  signals.cancelGate = new Promise(resolve => { signals.release = resolve; });
  signals.requestStarted = new Promise(resolve => { signals.started = resolve; });
  try {
    await registerRoutes(context, signals);
    if (served) {
      const response = await page.goto(base + '/chat');
      assert.equal(response?.status(), 200);
      await page.getByLabel('더보기', {exact: true}).click();
      const homepageLink = page.getByRole('link', {name: 'G2 미리보기 · 대화 기록', exact: true});
      assert.equal(await homepageLink.getAttribute('href'), preview);
      await homepageLink.click();
      await page.waitForURL(base + preview);
      report.checks.push('rendered-chat-home-link');
    }
    await openPreview(page);
    if (live) await testLive(page);
    else await testFixture(page, signals);
    assert(calls.every(x => x.model === 'chatgpt-oauth:' + model && x.strict && x.search === 'OFF'
      && x.responseLength === 'brief' && !x.auth));
    assert(calls.every(x => x.surface === 'g2-preview'), 'G2 generation must request the isolated preview scope');
    const png = process.argv.find(value => value.startsWith('--screenshot='))?.slice(13);
    if (png && !live) await page.screenshot({path: png, fullPage: true});
  } finally {
    signals.release();
    report.calls = calls.length;
    report.httpCodes = statusCodes;
    await browser.close();
  }
}

main().then(() => process.stdout.write(JSON.stringify(report) + '\n')).catch(error => {
  report.failure = error.message === 'turn_not_completed' ? error.message : 'browser_acceptance_failed';
  if (!live) process.stderr.write(String(error.stack) + '\n');
  process.stdout.write(JSON.stringify(report) + '\n');
  process.exitCode = 1;
});
