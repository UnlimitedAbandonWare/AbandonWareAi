'use strict';

const assert = require('node:assert/strict');
const path = require('node:path');
const dabark = require('./preview-dabark.cjs');
const {createBridge} = require('./preview-g2-live.cjs');
const {checkG2, checkDabark} = require('./preview_steps.cjs');

const root = path.resolve(__dirname, '../../../..');
const staticRoot = path.join(root, 'main/resources/static');
const g2Base = '/assets/g2-display/';
const g2Assets = new Set(['index.html', ...[
  'profile', 'text-budget', 'core', 'mono-renderer', 'hangul-atlas', 'hangul-bitmap',
  'input-map', 'conversation', 'boot', 'browser-chat', 'dashboard'
].map(name => `g2-${name}.js`), 'g2-dashboard.css'].map(name => g2Base + name));

const g2 = {
  origin: 'https://g2-preview.invalid',
  entry: `${g2Base}index.html`,
  fixture(route, url, method, state, _staticRoot, live) {
    if (method === 'GET' && g2Assets.has(url.pathname)) {
      const contentTypes = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html'};
      const contentType = contentTypes[path.extname(url.pathname)];
      return route.fulfill({path: path.join(staticRoot, url.pathname), contentType: `${contentType}; charset=utf-8`});
    }
    if (method !== 'POST' || url.pathname !== '/api/chat/sync') return null;
    if (live && !url.search) return live(route, state);
    if (live) return null;
    state.chat++;
    const content = '정비 시간은 화요일 15:00입니다.\n' + '페이지 넘김 검증 문장입니다. '.repeat(70);
    return route.fulfill({json: {content, sessionId: 1}});
  }
};
const fixtures = {g2, dabark};

async function open(browser, name, liveMode) {
  const fixture = fixtures[name];
  const context = await browser.newContext({
    locale: 'ko-KR', offline: true, serviceWorkers: 'block',
    ...(name === 'dabark' ? {viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true} : {})
  });
  const page = await context.newPage();
  const state = {chat: 0, transcriptions: 0, camera: 0, blocked: 0, errors: 0};
  const live = liveMode && name === 'g2' ? createBridge(page) : null;
  await context.routeWebSocket('**/*', socket => socket.close());
  await context.route('**/*', async route => {
    try {
      const request = route.request();
      const url = new URL(request.url());
      const result = url.origin === fixture.origin && fixture.fixture(route, url, request.method(), state, staticRoot, live);
      if (result) return await result;
      state.blocked++;
    } catch {
      state.errors++;
    }
    return route.abort();
  });
  await fixture.setup?.(context);
  await context.addInitScript(({origin, text, live}) => {
    if (location.origin !== origin || !location.pathname.endsWith('/index.html')) return;
    let completedAnswer;
    if (live) {
      for (const key of ['previewSessionId', 'turns', 'page']) localStorage.removeItem('awx.g2.' + key);
      completedAnswer = document.createElement('pre');
      completedAnswer.id = 'g2-preview-answer';
      completedAnswer.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere;color:inherit;margin:8px 0';
      const fetchOriginal = window.fetch.bind(window);
      window.fetch = async (input, options) => {
        if (input === '/api/chat/sync') completedAnswer.textContent = '';
        const response = await fetchOriginal(input, options);
        if (input === '/api/chat/sync' && response.ok) {
          const data = await response.clone().json();
          if (!options?.signal?.aborted) completedAnswer.textContent = data.content;
        }
        return response;
      };
      document.addEventListener('keydown', event => {
        if (event.key === 'Escape') completedAnswer.textContent = '';
      });
    }
    document.addEventListener('DOMContentLoaded', () => {
      const banner = document.createElement('p');
      banner.id = 'preview-mode';
      banner.textContent = text;
      banner.style.cssText = 'box-sizing:border-box;margin:0;padding:8px 12px;background:#193831;color:white;font:14px system-ui';
      if (live) {
        const label = document.createElement('label');
        label.textContent = ' · 웹 검색 ';
        const select = document.createElement('select');
        select.id = 'g2-preview-search';
        select.append(new Option('끄기', 'OFF'), new Option('자동', 'AUTO'), new Option('켜기', 'FORCE_LIGHT'));
        label.append(select);
        banner.append(label);
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = '서버 응답';
        details.open = true;
        details.style.cssText = 'max-width:70em;margin:12px 8px;padding:8px;background:#193831;color:white;font:14px system-ui';
        details.append(summary, completedAnswer);
        document.body.append(details);
      }
      document.body.prepend(banner);
    }, {once: true});
  }, {origin: fixture.origin, live: Boolean(live), text: name === 'dabark' ? '다바크 로컬 프리뷰 · 합성 음성 · F5로 소스 다시 읽기'
    : (live ? 'G2 로컬 프리뷰 · Luna · Enter 제출 · ↑↓ 페이지 · Esc 초기화'
      : 'Even Realities G2 로컬 프리뷰 · Enter 제출 · ↑↓ 페이지 · Esc 초기화')});
  page.on('pageerror', () => state.errors++);
  page.setDefaultTimeout(6500);
  assert.equal((await page.goto(fixture.origin + fixture.entry)).status(), 200);
  await page.locator('#preview-mode').waitFor();
  return {page, state, context};
}

module.exports = {root, fixtures, open, checkG2, checkDabark};
