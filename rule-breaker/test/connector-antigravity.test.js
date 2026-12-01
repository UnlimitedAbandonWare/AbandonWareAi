// node --test test/connector-antigravity.test.js  (runs against dist/; `npm test` builds first)
const test = require('node:test');
const assert = require('node:assert');
const { antigravityConnector } = require('../dist/connectors/antigravity.connector');

test('antigravity normalize: source is antigravity', () => {
  const t = antigravityConnector.normalize({ goal: 'fix the flaky test' });
  assert.strictEqual(t.source, 'antigravity');
  assert.strictEqual(t.goal, 'fix the flaky test');
  assert.strictEqual(t.requester, 'antigravity');
});

test('antigravity normalize: mode defaults to dry', () => {
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g' }).mode, 'dry');
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g', mode: 'bogus' }).mode, 'dry');
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g', mode: 'live' }).mode, 'live');
});

test('antigravity normalize: maxIterations clamps to upper bound 4', () => {
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g', maxIterations: 99 }).maxIterations, 4);
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g', maxIterations: 2 }).maxIterations, 2);
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g', maxIterations: 0 }).maxIterations, 1);
  assert.strictEqual(antigravityConnector.normalize({ goal: 'g' }).maxIterations, undefined);
});

test('antigravity describeInbound: http, cli and instruction file are advertised', () => {
  const d = antigravityConnector.describeInbound();
  assert.ok(d.http.includes('/connectors/antigravity/runs'));
  assert.ok(d.cli.includes('--source antigravity'));
  assert.strictEqual(d.instructionFile, 'integrations/antigravity/rule-breaker.md');
});
