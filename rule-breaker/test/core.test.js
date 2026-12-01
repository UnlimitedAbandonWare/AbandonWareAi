// node --test test/  (runs against dist/; `npm test` builds first)
const test = require('node:test');
const assert = require('node:assert');
process.env.RB_ROOT = require('path').resolve(__dirname, '..');
const { ArbiterService } = require('../dist/arbiter/arbiter.service');
const { SecretGateService } = require('../dist/policy/secret-gate.service');
const { RbConfigService } = require('../dist/config/rb-config.service');
const { extractJson } = require('../dist/llm/json-extract');

const arb = new ArbiterService();
const base = { iteration: 1, maxIterations: 3, acceptScore: 0.75, parseErrors: [], evidence: [] };

test('arbiter: unevidenced risks are discounted, not vetoes', () => {
  const v = arb.judge({ ...base, hasTest: false, pos: { candidates: [{ id: 'P1', idea: 'x' }] }, neu: { chosen: ['P1'], plan: 'do x', files: [{ path: 'a', content: 'b' }] },
    neg: { risks: [{ id: 'N1', claim: 'might be risky', severity: 'critical', evidence: null }] } });
  assert.deepStrictEqual(v.discountedRisks, ['N1']);
  assert.strictEqual(v.decision, 'accept');
});
test('arbiter: evidenced unaddressed critical risk blocks', () => {
  const v = arb.judge({ ...base, hasTest: false, pos: { candidates: [{ id: 'P1', idea: 'x' }] }, neu: { chosen: ['P1'], plan: 'do x' },
    neg: { risks: [{ id: 'N1', claim: 'sql injection', severity: 'critical', evidence: 'repro: q=1 OR 1=1 returns all rows' }] } });
  assert.deepStrictEqual(v.confirmedRisks, ['N1']);
  assert.notStrictEqual(v.decision, 'accept');
});
test('arbiter: failing test never accepts even with unanimous approval', () => {
  const v = arb.judge({ ...base, hasTest: true, evidence: [{ kind: 'test', ok: false, exitCode: 1, summary: 'fail' }], pos: { candidates: [{ id: 'P1', idea: 'x' }] }, neu: { chosen: ['P1'], plan: 'p' }, neg: { risks: [] } });
  assert.strictEqual(v.decision, 'revise');
  assert.ok(v.failureCauses.some((c) => c.startsWith('test_failed')));
});
test('arbiter: passing test + no confirmed risk accepts', () => {
  const v = arb.judge({ ...base, hasTest: true, evidence: [{ kind: 'test', ok: true, exitCode: 0, summary: 'ok' }], pos: { candidates: [{ id: 'P1', idea: 'x' }] }, neu: { chosen: ['P1'], plan: 'p' }, neg: { risks: [] } });
  assert.strictEqual(v.decision, 'accept');
});
test('secret gate: redacts and forces local-only', () => {
  const g = new SecretGateService(new RbConfigService());
  const d = g.evaluate({ id: '1', goal: 'connect with postgres://app:hunter2secret@db:5432/x and DB password=hunter2secret', mode: 'dry', source: 'cli', createdAt: '' });
  assert.ok(d.sensitive && d.localOnly);
  assert.ok(!d.redactedGoal.includes('hunter2secret'));
});
test('secret gate: hard deny blocks destructive commands', () => {
  const g = new SecretGateService(new RbConfigService());
  assert.strictEqual(g.evaluate({ id: '1', goal: 'clean up then git push --force', mode: 'dry', source: 'cli', createdAt: '' }).allowed, false);
  assert.strictEqual(g.checkCommand('npm test').ok, true);
});
test('json extract handles fenced output', () => {
  assert.deepStrictEqual(extractJson('blah ```json\n{"a":1}\n``` tail').value, { a: 1 });
});

// --- rb-13 test-bench: config loading + bench wiring ---
const fs = require('fs');
const path = require('path');
const rbRoot = path.resolve(__dirname, '..');

test('config: rb.config.json loads all three branches', () => {
  const cfg = new RbConfigService().cfg;
  for (const name of ['positive', 'negative', 'neutral']) {
    assert.ok(cfg.agents[name], `agents.${name} missing`);
    assert.ok(cfg.agents[name].model, `agents.${name}.model missing`);
  }
  assert.strictEqual(cfg.agents.positive.provider, 'ollama');
  assert.strictEqual(cfg.agents.neutral.provider, 'ollama');
  assert.strictEqual(cfg.agents.negative.provider, 'codex-oauth');
});
test('config: negative.neverUse bans groq', () => {
  const cfg = new RbConfigService().cfg;
  const never = cfg.agents.negative.neverUse || [];
  assert.ok(never.includes('groq'), 'negative.neverUse must include groq');
});
test('bench: ops/bench-suite.ps1 exists and npm bench script is wired', () => {
  assert.ok(fs.existsSync(path.join(rbRoot, 'ops', 'bench-suite.ps1')), 'ops/bench-suite.ps1 missing');
  const pkg = JSON.parse(fs.readFileSync(path.join(rbRoot, 'package.json'), 'utf8'));
  assert.ok(pkg.scripts && pkg.scripts.bench, 'package.json scripts.bench missing');
});
