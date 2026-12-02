'use strict';
// Exercises the actual runOnce function. Only the browser/process/network/write
// boundaries are substituted; no browser, policy process or live request runs.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { createRequire } = require('node:module');

const sourceFile = process.env.DEMO1_PLAYWRIGHT_SOURCE ||
  path.resolve(__dirname, '../../../scripts/chat_practice_browser.js');
const root = process.env.DEMO1_PLAYWRIGHT_ROOT || path.resolve(__dirname, '../../..');
const localCore = path.join(root, 'var', 'input-verify', 'node_modules', 'playwright-core');
const rootCore = path.join(root, 'node_modules', 'playwright-core');
const rootFull = path.join(root, 'node_modules', 'playwright');
const appData = path.join(root, 'fixture-appdata');
const openclawCore = path.join(appData, 'npm', 'node_modules', 'openclaw', 'node_modules', 'playwright-core');

function missing(id) {
  return Object.assign(new Error('Cannot find module: ' + id), { code: 'MODULE_NOT_FOUND' });
}

async function exercise(entries, { env = { APPDATA: appData }, host = false } = {}) {
  const state = { resolves: [], loads: [], stats: [], launches: [], closes: 0, network: 0, policy: 0, reports: [] };
  const registry = new Map(entries.map(([id, value]) => [id, value]));
  const hostRequire = createRequire(path.join(root, 'scripts', 'chat_practice_browser.js'));
  const browser = {
    newContext: async () => ({ newPage: async () => ({ route: async () => {} }) }),
    close: async () => { state.closes++; },
  };
  const good = { chromium: { launch: async options => { state.launches.push(options); return browser; } } };
  function load(id) {
    state.loads.push(id);
    if (host) {
      const actual = hostRequire(id);
      assert.equal(typeof actual.chromium?.launch, 'function');
      return good; // Stop at the real package's browser launch boundary.
    }
    const value = registry.get(id);
    if (value?.loadError) throw value.loadError;
    if (value === 'good') return good;
    if (value !== undefined) return value;
    throw missing(id);
  }
  function stubRequire(id) {
    if (id === 'node:fs') return {
      mkdirSync: () => {},
      writeFileSync: (target, body) => state.reports.push({ target, body }),
      lstatSync: target => {
        state.stats.push(target);
        if (host) return fs.lstatSync(target);
        const value = registry.get(target);
        if (value?.statError) throw value.statError;
        if (registry.has(target)) return {};
        throw Object.assign(new Error('entry absent'), { code: 'ENOENT' });
      },
    };
    if (id === 'node:child_process') return { spawnSync: () => { state.policy++; throw Error('POLICY_FORBIDDEN'); } };
    if (id.startsWith('node:')) return require(id);
    return load(id);
  }
  stubRequire.resolve = id => {
    state.resolves.push(id);
    if (host) return hostRequire.resolve(id);
    const value = registry.get(id);
    if (value?.resolveError) throw value.resolveError;
    if (value !== undefined) return id;
    throw missing(id);
  };
  stubRequire.resolve.paths = id => host ? hostRequire.resolve.paths(id) : [path.join(root, 'node_modules')];
  stubRequire.main = {};
  const module = { exports: {} };
  const context = {
    require: stubRequire, module, exports: module.exports,
    __dirname: path.join(root, 'scripts'), __filename: sourceFile,
    process: { env, argv: [] }, URL, AbortSignal, Buffer,
    setTimeout, clearTimeout,
    fetch: async () => { state.network++; throw Error('NETWORK_FORBIDDEN'); },
    console: { log() {}, error() {} },
  };
  vm.runInNewContext(fs.readFileSync(sourceFile, 'utf8') + `
    planItems = () => ({ verdict: 'PLANNED', mode: 'dependency-only',
      items: [{ index: 0, verdict: 'NOT_RUN', promptSummary: 'dependency-only' }] });
    module.exports.testRun = runOnce;
  `, context, { filename: sourceFile, timeout: 3000 });
  try {
    state.result = await module.exports.testRun({ run: 'dependency-only', prompt: 'dependency-only',
      base: 'http://127.0.0.1:18180', driver: 'browser', maxCalls: 1, headful: false, public: false });
  } catch (error) { state.error = error; }
  assert.equal(state.network, 0);
  assert.equal(state.policy, 0);
  return state;
}

for (const [label, id] of [
  ['existing local MRBD core', localCore],
  ['root playwright-core', rootCore],
  ['root playwright', rootFull],
  ['existing OpenClaw core', openclawCore],
  ['standard playwright-core', 'playwright-core'],
  ['standard playwright', 'playwright'],
]) {
  test('browser driver can use ' + label + ' without a generation', async () => {
    const s = await exercise([[id, 'good']]);
    assert.equal(s.error, undefined);
    assert.equal(s.launches.length, 1, 'installed module must reach the browser boundary');
    assert.equal(s.launches[0].channel, 'msedge');
    assert.equal(s.launches[0].headless, true);
    assert.equal(s.closes, 1);
    assert.equal(s.result.calls, 0);
    assert.equal(s.result.verdict, 'MIXED', 'dependency discovery is not a successful chat run');
  });
}

test('MRBD local core takes priority over another installed package', async () => {
  const s = await exercise([[localCore, 'good'], ['playwright', 'good']]);
  assert.equal(s.loads[0], localCore);
  assert.equal(s.launches.length, 1);
});

test('all entry modules absent remains NOT_RUN and never launches', async () => {
  const s = await exercise([]);
  assert.equal(s.error, undefined);
  assert.equal(s.result.verdict, 'NOT_RUN');
  assert.equal(s.result.reason, 'PLAYWRIGHT_MISSING');
  assert.equal(s.launches.length, 0);
  assert.equal(s.reports.length, 0);
});

test('permission denial stops lookup instead of trying another installation', async () => {
  const denied = Object.assign(new Error('denied fixture'), { code: 'EACCES' });
  const s = await exercise([[localCore, { resolveError: denied }], ['playwright', 'good']]);
  assert.equal(s.error?.code, 'EACCES');
  assert.equal(s.resolves.length, 1);
  assert.equal(s.launches.length, 0);
});

test('broken installed package is not misclassified as an absent entry module', async () => {
  const broken = Object.assign(new Error('nested dependency absent'), { code: 'MODULE_NOT_FOUND' });
  const s = await exercise([[localCore, { loadError: broken }], ['playwright', 'good']]);
  assert.equal(s.error, broken);
  assert.equal(s.loads.length, 1);
  assert.equal(s.launches.length, 0);
});

test('invalid installed package export stops rather than selecting another package', async () => {
  const s = await exercise([[localCore, {}], ['playwright', 'good']]);
  assert.equal(s.error?.message, 'PLAYWRIGHT_INVALID_EXPORT');
  assert.equal(s.launches.length, 0);
});

test('broken main resolution with package metadata stops lookup', async () => {
  const broken = Object.assign(new Error('invalid package main'), {
    code: 'MODULE_NOT_FOUND', path: path.join(localCore, 'package.json'),
  });
  const s = await exercise([[localCore, { resolveError: broken }], ['playwright', 'good']]);
  assert.equal(s.error, broken);
  assert.equal(s.resolves.length, 1);
  assert.equal(s.launches.length, 0);
});

test('an installed directory without an entry is not an absent installation', async () => {
  const broken = missing(localCore);
  const s = await exercise([[localCore, { resolveError: broken }], ['playwright', 'good']]);
  assert.equal(s.error, broken);
  assert.equal(s.resolves.length, 1);
  assert.equal(s.launches.length, 0);
});

test('denied entry metadata stops lookup instead of trying another installation', async () => {
  const denied = Object.assign(new Error('denied metadata fixture'), { code: 'EACCES' });
  const s = await exercise([[localCore, { resolveError: missing(localCore), statError: denied }],
    ['playwright', 'good']]);
  assert.equal(s.error, denied);
  assert.equal(s.resolves.length, 1);
  assert.equal(s.launches.length, 0);
});

test('missing APPDATA does not create a relative OpenClaw search path', async () => {
  const relative = path.join('npm', 'node_modules', 'openclaw', 'node_modules', 'playwright-core');
  const s = await exercise([[relative, 'good']], { env: {} });
  assert.equal(s.result.verdict, 'NOT_RUN');
  assert.equal(s.resolves.includes(relative), false);
  assert.equal(s.launches.length, 0);
});

test('actual installed MRBD core loads through the production browser driver', async () => {
  const s = await exercise([], { env: {}, host: true });
  assert.equal(s.error, undefined);
  assert.equal(s.launches.length, 1, 'real dependency must load before the substituted launch boundary');
  assert.ok(s.loads[0].startsWith(localCore));
  assert.equal(s.result.calls, 0);
});
