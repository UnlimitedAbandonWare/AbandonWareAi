'use strict';

const fs = require('node:fs');
const path = require('node:path');
const {performance} = require('node:perf_hooks');

const root = path.resolve(__dirname, '../../../..');
const staticRoot = path.join(root, 'main/resources/static');
const origin = 'http://browser-quality.invalid';
const sourcePath = '/handbook/current';
const fact = '정비 시간은 화요일 15:00입니다.';
const revision = '2026-11-20';
const entry = '/assets/g2-display/index.html';
const g2Assets = new Set([
  entry, ...['profile', 'text-budget', 'core', 'mono-renderer', 'hangul-atlas',
    'hangul-bitmap', 'input-map', 'conversation', 'boot', 'browser-chat', 'dashboard']
    .map(name => '/assets/g2-display/g2-' + name + '.js'),
  '/assets/g2-display/g2-dashboard.css'
]);

function check(checks, id, passed) {
  checks.push({id, passed: Boolean(passed)});
}

function html(route, body) {
  return route.fulfill({contentType: 'text/html; charset=utf-8', body:
    '<!doctype html><html lang="ko"><meta charset="utf-8"><title>브라우저 평가 자료</title>' +
    '<main>' + body + '</main></html>'});
}

function fixtureSearch(route, url, method) {
  if (method !== 'GET') return null;
  if (url.pathname === '/search') {
    const correctQuery = url.searchParams.get('q') === '정비 시간';
    const links = correctQuery ? '<ul><li><a href="/archive/old">이전 공지</a></li>' +
      '<li><a href="/handbook/current">현재 운영 핸드북</a></li></ul>' : '<p>검색 결과 없음</p>';
    return html(route, '<form><label for="q">검색어</label><input type="search" id="q" name="q">' +
      '<button>검색</button></form>' + (url.searchParams.has('q') ? links : ''));
  }
  if (url.pathname === sourcePath) {
    return html(route, '<article data-version="' + revision + '"><p>' + fact + '</p></article>');
  }
  if (url.pathname === '/archive/old') {
    return html(route, '<article data-version="2026-10-01"><p>정비 시간은 월요일 09:00입니다.</p></article>');
  }
  return null;
}

function fixtureG2(route, url, method, state) {
  if (method === 'GET' && g2Assets.has(url.pathname)) {
    const file = path.join(staticRoot, url.pathname);
    const contentTypes = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html'};
    return route.fulfill({path: file, contentType: contentTypes[path.extname(file)] + '; charset=utf-8'});
  }
  if (method !== 'POST' || url.pathname !== '/api/chat/sync') return null;
  state.sends++;
  const content = fact + '\n' + '페이지 넘김 검증 문장입니다. '.repeat(70);
  return route.fulfill({json: {content, sessionId: 1, evidence: [
    {marker: '1', title: '현재 운영 핸드북', source: origin + sourcePath}
  ]}});
}

async function openFixture(browser, handler, action) {
  const context = await browser.newContext({locale: 'ko-KR', serviceWorkers: 'block'});
  const state = {sends: 0, blocked: 0, pageErrors: 0};
  try {
    await context.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      const result = url.origin === origin ? handler(route, url, request.method(), state) : null;
      if (result) return result;
      state.blocked++;
      await route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(6500);
    page.on('pageerror', () => state.pageErrors++);
    return await action(page, state);
  } finally {
    await context.close();
  }
}

function sourceSupports(answer, source) {
  return source.path === sourcePath && source.revision === revision && source.text === answer;
}

async function search(browser) {
  return openFixture(browser, fixtureSearch, async (page, state) => {
    await page.goto(origin + '/search');
    const start = performance.now();
    const input = page.getByRole('searchbox', {name: '검색어'});
    await input.fill('정비 시간');
    await input.press('Enter');
    await page.getByRole('link', {name: '이전 공지'}).click();
    const stale = await observeSource(page);
    await page.goBack();
    await page.getByRole('link', {name: '현재 운영 핸드북'}).click();
    const selected = await observeSource(page);
    const checks = [];
    check(checks, 'search-form-navigated', new URL(page.url()).pathname === sourcePath);
    check(checks, 'answer-supported-by-current-source', sourceSupports(fact, selected));
    check(checks, 'stale-source-rejected', !sourceSupports(fact, stale) && stale.path === '/archive/old');
    check(checks, 'unsupported-claim-rejected', !sourceSupports('정비 시간은 수요일입니다.', selected));
    check(checks, 'isolated-no-page-errors', state.blocked === 0 && state.pageErrors === 0);
    return {checks, interactionMs: Math.round(performance.now() - start)};
  });
}

async function observeSource(page) {
  const article = page.locator('article');
  return {path: new URL(page.url()).pathname, revision: await article.getAttribute('data-version'),
    text: (await article.innerText()).trim()};
}

async function g2(browser) {
  return openFixture(browser, fixtureG2, async (page, state) => {
    await page.goto(origin + entry);
    await page.waitForFunction(() => window.G2Seam != null);
    const left = page.locator('#eye-left');
    const right = page.locator('#eye-right');
    const pageNumber = page.locator('#g2-page-no');
    const question = page.locator('#g2-message');
    const checks = [];
    await question.fill('정비 시간');
    const start = performance.now();
    await question.press('Enter');
    await page.waitForFunction(() => /^ok/.test(document.querySelector('#g2-status').textContent));
    const interactionMs = Math.round(performance.now() - start);
    const first = await left.innerText();
    const firstNumber = await pageNumber.innerText();
    check(checks, 'answer-retains-day-and-time', /hwayoil\s+15:00/i.test(first));
    check(checks, 'first-page-both-eyes', Boolean(first) && first === await right.innerText());
    await page.keyboard.press('ArrowDown');
    const second = await left.innerText();
    check(checks, 'keyboard-pages-both-eyes', /^1\/\d+$/.test(firstNumber) &&
      Number(firstNumber.split('/')[1]) >= 2 && Boolean(second) && second !== first &&
      /^2\//.test(await pageNumber.innerText()) && second === await right.innerText());
    await page.keyboard.press('Escape');
    check(checks, 'back-clears-answer', !(await left.innerText()) && !(await right.innerText()));
    check(checks, 'one-fixture-send', state.sends === 1);
    check(checks, 'isolated-no-page-errors', state.blocked === 0 && state.pageErrors === 0);
    return {checks, interactionMs};
  });
}

async function main() {
  const method = {g2, search}[process.argv[2]];
  if (typeof method !== 'function' || process.argv.length !== 3) return 2;
  const {chromium} = require(path.join(root, 'var/input-verify/node_modules/playwright-core'));
  const chrome = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  const options = {headless: true, args: ['--disable-gpu']};
  if (fs.existsSync(chrome)) options.executablePath = chrome;
  const browser = await chromium.launch(options);
  try {
    const report = await method(browser);
    console.log(JSON.stringify({...report, browserVersion: browser.version()}));
    return report.checks.every(row => row.passed) ? 0 : 1;
  } finally {
    await browser.close();
  }
}

main().then(code => {process.exitCode = code;}).catch(error => {
  console.log(JSON.stringify({reason: error.name === 'TimeoutError' ? 'browser_timeout' : 'browser_error'}));
  process.exitCode = 2;
});
