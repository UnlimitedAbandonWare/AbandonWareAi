// node --test test/metrics.test.js  (runs against dist/; build first)
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

// temp RB_ROOT with minimal config + fake runs
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-metrics-'));
fs.writeFileSync(path.join(root, 'rb.config.json'), JSON.stringify({
  name: 'rb-test', port: 0, dataDir: 'var',
  loop: {}, agents: { positive: {}, negative: {}, neutral: {} },
  policy: { hardDeny: [], needsUserOk: [], secretEnvNames: [] }, codex: {},
}));
const runsDir = path.join(root, 'var', 'runs');
fs.mkdirSync(runsDir, { recursive: true });
process.env.RB_ROOT = root;

const { MetricsService } = require('../dist/metrics/metrics.service');
const { GpuSamplerService } = require('../dist/metrics/gpu-sampler.service');
const { RbConfigService } = require('../dist/config/rb-config.service');

const br = (branch, provider, model, p, c, parsed) => ({
  branch, temperature: 0.5, parsed,
  llm: { provider, model, content: '', usage: { promptTokens: p, completionTokens: c, estimated: false }, latencyMs: 1, ok: true },
});
const pos = (p = 10, c = 5) => br('positive', 'ollama', 'qwen3.5:9b', p, c, { candidates: [{ id: 'P1' }] });
const neu = (chosen, p = 20, c = 8) => br('neutral', 'ollama', 'qwen3-coder:30b', p, c, { chosen, plan: 'x' });
const neg = (p = 30, c = 9) => br('negative', 'codex-oauth', 'gpt-6.1-sol', p, c, { risks: [] });
const it = (n, chosen, evidence, causes) => ({
  n, positive: pos(), neutral: neu(chosen), negative: neg(),
  verdict: { iteration: n, decision: 'revise', score: 0.5, rationale: [], evidence, confirmedRisks: [], discountedRisks: [], failureCauses: causes },
});
const run = (id, status, started, iterations, gpuPeakMiB) => ({
  runId: id, status, iterations, gpuPeakMiB,
  startedAt: started, finishedAt: started.replace('T10:', 'T11:'),
  task: { id, goal: 'g', mode: 'dry', source: 'cli', createdAt: started },
});
const T = (k, ok) => ({ kind: 'test', ok, summary: 'npm test', exitCode: ok ? 0 : 1 });

fs.writeFileSync(path.join(runsDir, 'r1.json'), JSON.stringify(run('r1', 'accepted', '2026-11-08T10:00:00Z', [
  it(1, ['P1'], [T('a', true)], []),
], { 0: 7800 })));
fs.writeFileSync(path.join(runsDir, 'r2.json'), JSON.stringify(run('r2', 'failed', '2026-11-09T10:00:00Z', [
  it(1, ['P1'], [T('a', false)], ['test_failed(npm): exit 1']),
  it(2, [], [T('a', true)], ['test_failed(npm): exit 1']),
], { 1: 15000 })));
fs.writeFileSync(path.join(runsDir, 'r3.json'), JSON.stringify(run('r3', 'failed', '2026-11-10T10:00:00Z', [
  it(1, [], [], []),
  it(2, [], [], ['parse_error: neutral non-JSON']),
  it(3, [], [T('a', true)], ['parse_error: neutral non-JSON']),
], { 1: 16000 })));

const svc = new MetricsService(new RbConfigService());

test('summary: rates, selfFix, causes, tokens, gpuPeak from runs/*.json', () => {
  const s = svc.summary();
  assert.strictEqual(s.runs, 3);
  assert.strictEqual(s.finished, 3);
  assert.strictEqual(s.completionRate, +(1 / 3).toFixed(3));
  // posTotal=6 iterations, posAdopted=2 (r1i1 + r2i1)
  assert.strictEqual(s.explorationSuccessRate, +(2 / 6).toFixed(3));
  // tests: r1 ok, r2 fail+ok, r3 ok -> 3/4
  assert.strictEqual(s.codeVerificationPassRate, 0.75);
  assert.strictEqual(s.selfFixCount, 3); // (1-1)+(2-1)+(3-1)
  assert.deepStrictEqual(s.failureCauses, { test_failed: 2, parse_error: 2 });
  const tk = s.tokens['positive:ollama:qwen3.5:9b'];
  assert.ok(tk && tk.calls === 6 && tk.prompt === 60 && tk.completion === 30);
  assert.deepStrictEqual(s.gpuPeakMiB, { 0: 7800, 1: 16000 });
});

test('summary: ?since= filters by startedAt', () => {
  const s = svc.summary('2026-11-09');
  assert.strictEqual(s.runs, 2);
  assert.strictEqual(s.completionRate, 0);
});

test('summary: ?bucket=day returns daily trend[]', () => {
  const s = svc.summary(undefined, 'day');
  assert.ok(Array.isArray(s.trend), 'trend must be an array');
  assert.deepStrictEqual(s.trend.map((b) => b.date), ['2026-11-08', '2026-11-09', '2026-11-10']);
  assert.strictEqual(s.trend[0].runs, 1);
  assert.strictEqual(s.trend[0].completionRate, 1);
  assert.strictEqual(s.trend[1].completionRate, 0);
  assert.strictEqual(s.trend[2].selfFixCount, 2);
});

test('emit: rotates events.jsonl over maxEventLogBytes with date suffix', () => {
  const dir = path.join(root, 'var', 'metrics');
  const file = path.join(dir, 'events.jsonl');
  svc.maxEventLogBytes = 64;
  svc.emit({ runId: 'x', type: 'run_start', data: { seq: 1 } });
  svc.emit({ runId: 'x', type: 'run_start', data: { seq: 2 } });
  const rotated = fs.readdirSync(dir).filter((f) => /^events-\d{4}-\d{2}-\d{2}.*\.jsonl$/.test(f));
  assert.strictEqual(rotated.length, 1, 'one rotated file expected');
  assert.ok(fs.readFileSync(path.join(dir, rotated[0]), 'utf8').includes('"seq":1'));
  const cur = fs.readFileSync(file, 'utf8');
  assert.ok(cur.includes('"seq":2') && !cur.includes('"seq":1'));
});

test('gpu sampler: parses csv incl. temperature/power; [] when nvidia-smi missing', async () => {
  const rows = GpuSamplerService.parse('0, NVIDIA GeForce RTX 3060, 7800, 12288, 42, 55, 120.5\n1, NVIDIA GeForce RTX 3090, 20000, 24576, 90, 70, 320.1\n');
  assert.deepStrictEqual(rows[0], { index: 0, name: 'NVIDIA GeForce RTX 3060', usedMiB: 7800, totalMiB: 12288, util: 42, temperature: 55, power: 120.5 });
  assert.strictEqual(rows[1].power, 320.1);
  const noSmi = new GpuSamplerService(null, 'rb-definitely-no-such-binary');
  assert.deepStrictEqual(await noSmi.sample(), []);
});

test('gpu sampler: warn event on 3060>10500 / 3090>22000, edge-triggered', () => {
  const emitted = [];
  const g = new GpuSamplerService({ emit: (e) => emitted.push(e) });
  const over = [{ index: 0, name: 'a', usedMiB: 11000, totalMiB: 12288, util: 1, temperature: 1, power: 1 }, { index: 1, name: 'b', usedMiB: 23000, totalMiB: 24576, util: 1, temperature: 1, power: 1 }];
  g.checkThresholds(over);
  assert.strictEqual(emitted.length, 2);
  assert.strictEqual(emitted[0].type, 'gpu');
  assert.ok(emitted[0].data.warn);
  g.checkThresholds(over); // still over -> no re-emit
  assert.strictEqual(emitted.length, 2);
  g.checkThresholds([{ index: 0, name: 'a', usedMiB: 9000, totalMiB: 12288, util: 0, temperature: 0, power: 0 }]); // 0 recovers
  g.checkThresholds(over); // crossing again -> re-emit index 0
  assert.strictEqual(emitted.length, 3);
});
