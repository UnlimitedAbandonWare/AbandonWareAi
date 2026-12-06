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

const benchmarkSince = '2026-12-01T00:00:00Z';
const benchmarkRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-kpi-'));
const benchmarkSvc = new MetricsService({ dataPath: (...parts) => path.join(benchmarkRoot, ...parts) });
fs.mkdirSync(path.join(benchmarkRoot, 'runs'));
fs.mkdirSync(path.join(benchmarkRoot, 'metrics'));
test.after(() => fs.rmSync(benchmarkRoot, { recursive: true, force: true }));
const benchmarkRuns = [
  ['local', 'accepted', [100, 2], [[T('pass', true)], []]],
  ['mid', 'accepted', [200, 2], [[{ kind: 'test', ok: true }], []]],
  ['high', 'accepted', [300, 1], [[]]],
  ['local', 'error', [400, 1], [[]]],
  ['mid', 'error', [500, 0], []],
  ['high', 'running', [600, 0], []],
].map(([tier, status, [duration, count], evidence], index) => {
  const iterations = Array.from({ length: count }, (_, n) => ({
    ...it(n + 1, [], evidence[n], count > 1 ? ['test_failed(check): exit 1'] : []),
    modelTier: tier,
  }));
  return {
    ...run(`benchmark-${index}`, status, benchmarkSince, iterations, {}),
    modelTier: tier,
    finishedAt: status === 'running' ? undefined : new Date(Date.parse(benchmarkSince) + duration).toISOString(),
  };
});
benchmarkRuns[0].iterations[0].verdict.confirmedRisks = ['R1'];
benchmarkRuns[0].iterations[0].verdict.discountedRisks = ['R2', 'R3'];
benchmarkRuns[0].iterations[0].verdict.reframeRequired = true;
benchmarkRuns[0].iterations[0].reverse = {};
benchmarkRuns[0].escalations = [{ fromTier: 'mid', toTier: 'local', reason: 'fixture', ts: benchmarkSince }];
benchmarkRuns[0].solVerified = true;
benchmarkRuns[1].solVerified = 'local_fallback_only';
benchmarkRuns[1].failureCategory = 'gpu_resource_block';
benchmarkRuns[2].solVerified = false;
benchmarkRuns[2].failureCategory = 'budget_exceeded';
benchmarkRuns[3].error = 'run_cancelled';
benchmarkRuns[3].failureCategory = 'provider_rate_limited';
benchmarkRuns[3].iterations[0].negative.llm.error = 'http_429_no_retry';
benchmarkRuns[4].error = 'interrupted';
benchmarkRuns[4].failureCategory = 'provider_auth_denied';
for (const r of benchmarkRuns) {
  fs.writeFileSync(path.join(benchmarkRoot, 'runs', `${r.runId}.json`), JSON.stringify(r));
}
const reverseCall = { runId: benchmarkRuns[0].runId, type: 'branch',
  data: { n: 1, branch: 'reverse', model: 'hermes4:14b-q5', provider: 'ollama', promptTokens: 7, completionTokens: 3 } };
benchmarkSvc.maxEventLogBytes = 1;
benchmarkSvc.emit(reverseCall);
benchmarkSvc.emit(reverseCall); // overlap across the active and rotated logs

test('d19: all eight KPI dimensions preserve denominators, historical baseline and evidence gaps', () => {
  const k = benchmarkSvc.kpiReport({ sinceIso: benchmarkSince, runSource: 'harness' });
  assert.equal(Object.keys(k).length, 8);
  for (const result of Object.values(k)) {
    assert.ok('numerator' in result && 'denominator' in result && 'baseline' in result);
    assert.ok('source' in result && 'observationWindow' in result);
  }
  assert.equal(k.telegramReplySuccessRate.source, 'NOT_OBSERVED');
  assert.equal(k.telegramReplySuccessRate.denominator, null);
  assert.equal(k.telegramReplySuccessRate.baseline.rate, 0.153);
  assert.equal(k.telegramReplySuccessRate.baseline.sendStartedAmbiguous.rate, 0.035);
  assert.equal(k.requestStallAndAckLatency.source, 'NOT_OBSERVED');
  assert.equal(k.requestStallAndAckLatency.baseline.rate, 0.659);
  assert.equal(k.requestStallAndAckLatency.ackLatency.p95Ms, null);
  assert.equal(k.totalTurnaroundTime.source, 'harness');
  assert.equal(k.totalTurnaroundTime.observationWindow.sinceIso, benchmarkSince);
  assert.equal(k.totalTurnaroundTime.denominator, 5);
  assert.equal(k.totalTurnaroundTime.p50Ms, 300);
  assert.equal(k.totalTurnaroundTime.p95Ms, 500);
  assert.equal(k.totalTurnaroundTime.byModelTier.local.meanMs, 250);
  assert.equal(k.totalTurnaroundTime.byModelTier.mid.meanMs, 350);
  assert.equal(k.totalTurnaroundTime.byModelTier.high.meanMs, 300);
  assert.equal(k.verifiedProblemResolutionRate.rate, 0.5);
  assert.equal(k.verifiedProblemResolutionRate.dryOrAdvisoryCompletion.rate, 0.333);
  assert.equal(k.counterexampleDefectCatchRate.rate, 0.167);
  assert.equal(k.counterexampleDefectCatchRate.overGuardDiscountRate.rate, 0.667);
  assert.equal(k.modelTierEfficiency.reworkRate.rate, 0.333);
  assert.equal(k.modelTierEfficiency.reframeActivationCount, 1);
  assert.equal(k.modelTierEfficiency.recordedReverseCalls, 1);
  assert.equal(k.modelTierEfficiency.byModelTier.local.escalations, 1);
  assert.equal(k.modelTierEfficiency.byModelTier.local.reworkRate.rate, 0.5);
  assert.equal(k.modelTierEfficiency.byModelTier.local.averageIterations, 1.5);
  assert.deepStrictEqual(k.modelTierEfficiency.byModelTier.mid.tokens, { prompt: 127, completion: 51 });
  assert.deepStrictEqual(k.modelTierEfficiency.byModelTier.high.tokens, { prompt: 180, completion: 54 });
  assert.equal(k.modelTierEfficiency.byModelTier.high.calls, 6);
  for (const key of ['provider_rate_limited', 'provider_auth_denied', 'gpu_resource_block', 'budget_exceeded']) {
    assert.equal(k.agentCollaborationHealth[key], 1);
  }
  assert.deepStrictEqual(k.agentCollaborationHealth.solVerified,
    { true: 1, false: 1, local_fallback_only: 1, not_run: 3 });
  assert.equal(k.agentCollaborationHealth.retryAmplification.source, 'NOT_OBSERVED');
  assert.equal(k.agentCollaborationHealth.retryAmplification.rate, null);
  assert.equal(k.agentCollaborationHealth.retryAmplification.zeroRetryVerified, null);
  assert.equal(k.faultAndRestartRecoveryRate.rate, 0.8);
  assert.equal(k.faultAndRestartRecoveryRate.finished, 5);
  assert.equal(k.faultAndRestartRecoveryRate.cancelled, 1);
  assert.equal(k.faultAndRestartRecoveryRate.restartInterrupted, 1);
  assert.equal(k.faultAndRestartRecoveryRate.atomicPersistenceRecovery.source, 'NOT_OBSERVED');
  assert.equal(k.faultAndRestartRecoveryRate.duplicateSendSuppression.source, 'NOT_OBSERVED');
});

test('d19: supplied observations are attributed and empty windows do not imply success', () => {
  const telegramObserved = { sent: 8, queuedOrRunning: 2, deliveryUnknown: 1, totalValid: 12,
    ackLatenciesMs: [60, 20, 40, NaN, -1], turnaroundMs: [25, 50] };
  const k = benchmarkSvc.kpiReport({ sinceIso: benchmarkSince, telegramObserved: { ...telegramObserved, source: 'live' },
    operationalObserved: { source: 'harness', retryAudit: { fencedFailures: 4, retried: 0 },
      atomicPersistence: { recovered: 2, attempts: 3 } } });
  assert.equal(k.telegramReplySuccessRate.source, 'live');
  assert.equal(k.telegramReplySuccessRate.rate, 0.667);
  assert.equal(k.requestStallAndAckLatency.rate, 0.167);
  assert.equal(k.requestStallAndAckLatency.ackLatency.denominator, 3);
  assert.equal(k.requestStallAndAckLatency.p50Ms, 40);
  assert.equal(k.requestStallAndAckLatency.p95Ms, 60);
  assert.equal(k.totalTurnaroundTime.denominator, 7);
  assert.equal(k.totalTurnaroundTime.telegram.denominator, 2);
  assert.equal(k.totalTurnaroundTime.byModelTier.high.denominator, 1);
  assert.equal(k.faultAndRestartRecoveryRate.duplicateSendSuppression.numerator, 1);
  assert.equal(k.faultAndRestartRecoveryRate.atomicPersistenceRecovery.rate, 0.667);
  assert.equal(k.agentCollaborationHealth.retryAmplification.rate, 0);
  assert.equal(k.agentCollaborationHealth.retryAmplification.source, 'harness');
  assert.equal(k.agentCollaborationHealth.retryAmplification.zeroRetryVerified, true);
  const replayed = benchmarkSvc.kpiReport({ operationalObserved: { retryAudit: { fencedFailures: 2, retried: 1 } } });
  assert.equal(replayed.agentCollaborationHealth.retryAmplification.rate, 0.5);
  assert.equal(replayed.agentCollaborationHealth.retryAmplification.zeroRetryVerified, false);
  const empty = benchmarkSvc.kpiReport({ sinceIso: '9999-01-01', telegramObserved,
    telegramBaseline: { sent: 1, receivedStuck: 2, sendStartedAmbiguous: 0, total: 4 } });
  assert.equal(empty.telegramReplySuccessRate.source, 'harness');
  assert.equal(empty.telegramReplySuccessRate.baseline.rate, 0.25);
  assert.equal(empty.totalTurnaroundTime.source, 'harness');
  assert.equal(empty.totalTurnaroundTime.byModelTier.local.p95Ms, null);
  assert.equal(empty.verifiedProblemResolutionRate.rate, null);
});

test('d19: agent mix is deterministic and requires repeated causes for earlier reverse', () => {
  const k = benchmarkSvc.kpiReport({ sinceIso: benchmarkSince, runSource: 'harness' });
  assert.deepStrictEqual(benchmarkSvc.recommendAgentMix(k).map((r) => r.action),
    ['tighten_qualifying_evidence', 'isolate_provider_lane']);
  const efficiency = k.modelTierEfficiency;
  efficiency.reworkRate.rate = 0.5;
  assert.deepStrictEqual(benchmarkSvc.recommendAgentMix(k).map((r) => r.action),
    ['tighten_qualifying_evidence', 'activate_reverse_earlier', 'isolate_provider_lane']);
  efficiency.repeatedCauseRunCount = 0;
  assert.equal(benchmarkSvc.recommendAgentMix(k).some((r) => r.action === 'activate_reverse_earlier'), false);
  assert.deepStrictEqual(benchmarkSvc.recommendAgentMix(benchmarkSvc.kpiReport({ sinceIso: '9999-01-01' })), []);
});
