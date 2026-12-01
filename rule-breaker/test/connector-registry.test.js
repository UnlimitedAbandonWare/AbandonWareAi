// node --test test/connector-registry.test.js (runs against dist/; `npm test` builds first)
// INT-01/INT-02: HTTP 而⑦듃濡ㅻ윭 寃쎌쑀濡?而ㅻ꽖??怨좎쑀 ?숈옉(antigravity ?곹븳, dot hook)怨?
// 以묒꺽 ?쒖떆(body.nested / x-rb-nested ?ㅻ뜑 -> negativeProvider=local)媛 ?곸슜?섎뒗吏 ?뺤씤?쒕떎.
const test = require('node:test');
const assert = require('node:assert');
require('reflect-metadata');
const { Module } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');
const { ConnectorsController } = require('../dist/connectors/connectors.controller');
const { TasksService } = require('../dist/tasks/tasks.service');
const { CONNECTORS } = require('../dist/connectors/connectors');

const submitted = [];
const tasksStub = {
  submit(t) { submitted.push(t); return { runId: 'rb-fixture-1', status: 'queued', task: t }; },
  wait: async (runId) => ({ runId, status: 'queued' }),
};

let app; let base; let prevNested;
test.before(async () => {
  prevNested = process.env.RB_NESTED;
  delete process.env.RB_NESTED;
  class TestModule {}
  Module({ controllers: [ConnectorsController], providers: [{ provide: TasksService, useValue: tasksStub }] })(TestModule);
  app = await NestFactory.create(TestModule, { logger: false });
  await app.listen(0, '127.0.0.1');
  base = `http://127.0.0.1:${app.getHttpServer().address().port}`;
});
test.after(async () => {
  if (prevNested === undefined) delete process.env.RB_NESTED; else process.env.RB_NESTED = prevNested;
  if (app) await app.close();
});

const post = (path, body, headers = {}) =>
  fetch(base + path, { method: 'POST', headers: { 'content-type': 'application/json', ...headers }, body: JSON.stringify(body) });

test('registry: HTTP /connectors/antigravity applies the per-connector maxIterations cap', async () => {
  const r = await post('/connectors/antigravity/runs', { goal: 'fixture', maxIterations: 99 });
  assert.ok(r.ok);
  const t = submitted[submitted.length - 1];
  assert.strictEqual(t.source, 'antigravity');
  assert.strictEqual(t.maxIterations, 4, 'antigravity cap must clamp 99 -> 4 (base() stub leaves 99)');
});

test('registry: HTTP /connectors/dot exposes the outbound delegate hook', async () => {
  const r = await fetch(base + '/connectors');
  const list = await r.json();
  const dot = list.find((c) => c.name === 'dot');
  assert.ok(dot, 'dot connector listed');
  assert.strictEqual(dot.outbound, true, 'dot connector has channelLine delegate (base() stub has none)');
});

test('nested: body.nested=true forces negativeProvider=local and flags the run nested', async () => {
  const r = await post('/connectors/codex/runs', { goal: 'fixture', nested: true });
  assert.ok(r.ok);
  const t = submitted[submitted.length - 1];
  assert.strictEqual(t.negativeProvider, 'local');
  assert.strictEqual(t.nested, true, 'nested flag must reach TasksService.submit for the dedicated lane');
});

test('nested: x-rb-nested:1 header forces negativeProvider=local', async () => {
  const r = await post('/connectors/codex/runs', { goal: 'fixture' }, { 'x-rb-nested': '1' });
  assert.ok(r.ok);
  const t = submitted[submitted.length - 1];
  assert.strictEqual(t.negativeProvider, 'local');
  assert.strictEqual(t.nested, true);
});

test('nested: RB_NESTED env still forces negativeProvider=local via codex normalize', async () => {
  process.env.RB_NESTED = '1';
  try {
    const r = await post('/connectors/codex/runs', { goal: 'fixture' });
    assert.ok(r.ok);
    assert.strictEqual(submitted[submitted.length - 1].negativeProvider, 'local');
    assert.strictEqual(submitted[submitted.length - 1].nested, true, 'env marker must reach the dedicated lane');
  } finally {
    delete process.env.RB_NESTED;
  }
});

test('non-nested codex request keeps negativeProvider unset (SOL negative stays)', async () => {
  const r = await post('/connectors/codex/runs', { goal: 'fixture' });
  assert.ok(r.ok);
  const t = submitted[submitted.length - 1];
  assert.notStrictEqual(t.negativeProvider, 'local');
  assert.notStrictEqual(t.nested, true);
});

test('registry: CONNECTORS contains the real per-connector implementations', () => {
  const byName = Object.fromEntries(CONNECTORS.map((c) => [c.name, c]));
  assert.strictEqual(byName.antigravity.normalize({ goal: 'g', maxIterations: 99 }).maxIterations, 4);
  assert.strictEqual(typeof byName.dot.delegate, 'function');
  assert.strictEqual(byName.codex.normalize({ goal: 'g' }).source, 'codex');
  assert.strictEqual(byName.devin.normalize({ goal: 'g' }).source, 'devin');
});

test('unknown connector still 404s', async () => {
  const r = await post('/connectors/nope/runs', { goal: 'fixture' });
  assert.strictEqual(r.status, 404);
});
