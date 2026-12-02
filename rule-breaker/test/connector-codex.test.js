// node --test test/connector-codex.test.js (runs against dist/; `npm test` builds first)
const test = require('node:test');
const assert = require('node:assert');
const { codexConnector, normalizeCodexInbound } = require('../dist/connectors/codex.connector');

const withNested = (v, fn) => {
  const prev = process.env.RB_NESTED;
  if (v === undefined) delete process.env.RB_NESTED; else process.env.RB_NESTED = v;
  try { return fn(); } finally { if (prev === undefined) delete process.env.RB_NESTED; else process.env.RB_NESTED = prev; }
};

test('codex connector: normalize sets source=codex', () => {
  const t = codexConnector.normalize({ goal: 'triage flaky test', mode: 'live', workdir: 'C:\\x' });
  assert.strictEqual(t.source, 'codex');
  assert.strictEqual(t.goal, 'triage flaky test');
  assert.strictEqual(t.mode, 'live');
  assert.strictEqual(t.workdir, 'C:\\x');
});

test('codex connector: RB_NESTED=1 forces negativeProvider=local (SOL recursion guard)', () => {
  withNested('1', () => {
    const t = normalizeCodexInbound({ goal: 'x', negativeProvider: 'auto' });
    assert.strictEqual(t.negativeProvider, 'local');
    assert.strictEqual(t.source, 'codex');
  });
});

test('codex connector: body.nested=true forces negativeProvider=local without env', () => {
  withNested(undefined, () => {
    const t = normalizeCodexInbound({ goal: 'x', nested: true });
    assert.strictEqual(t.negativeProvider, 'local');
  });
});

test('codex connector: without RB_NESTED negativeProvider is not forced', () => {
  withNested(undefined, () => {
    const t = normalizeCodexInbound({ goal: 'x' });
    assert.strictEqual(t.negativeProvider, undefined);
  });
});

test('codex connector: describeInbound advertises both http and cli', () => {
  const d = codexConnector.describeInbound();
  assert.ok(d.http.includes('POST http://127.0.0.1:18290/connectors/codex/runs'));
  assert.ok(d.cli.includes('--source codex'));
  assert.ok(d.instructionFile.endsWith('AGENTS.rulebreaker.md'));
});
