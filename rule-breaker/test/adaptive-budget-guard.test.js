const test = require('node:test');
const assert = require('node:assert/strict');
const {
  AdaptiveBudgetGuard,
  deriveChildDeadline,
  terminalStatusFromError,
} = require('../dist/reasoning/adaptive-budget-guard');

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test('child deadline inherits the parent deadline and clamps any shorter local cap', () => {
  const now = 1_000;
  assert.equal(deriveChildDeadline(1_100, { now: () => now, timeoutMs: 500 }), 1_100);
  assert.equal(deriveChildDeadline(1_100, { now: () => now, timeoutMs: 50 }), 1_050);
  assert.equal(deriveChildDeadline(1_100, { now: () => now, reserveMs: 10 }), 1_090);
  assert.throws(() => deriveChildDeadline(Infinity, { now: () => now }), /parent_deadline_must_be_finite/);
});

test('runStage passes the inherited parent deadline to the child operation exactly once', async () => {
  const parentDeadline = Date.now() + 500;
  const guard = new AdaptiveBudgetGuard({ parentDeadline });
  let seen;
  const outcome = await guard.runStage('grounding', async (context) => {
    seen = context;
    return { answer: 1 };
  });
  assert.equal(outcome.status, 'ok');
  assert.equal(seen.parentDeadline, parentDeadline);
  assert.equal(seen.deadline, parentDeadline);
  assert.ok(seen.remainingMs > 0 && seen.remainingMs <= 500);
  assert.equal(outcome.attempts, 1);
  assert.equal(outcome.retries, 0);
  assert.deepEqual(outcome.value, { answer: 1 });
});

test('HTTP 401, 403 and 429 are terminal zero-retry failures and never invoke fallback', async () => {
  for (const status of [401, 403, 429]) {
    const guard = new AdaptiveBudgetGuard({ parentDeadline: Date.now() + 500 });
    let calls = 0;
    let fallbackCalls = 0;
    const outcome = await guard.runStage('negative', async () => {
      calls += 1;
      throw new Error('ollama_no_retry:HTTP ' + status);
    }, {
      fallback: async () => {
        fallbackCalls += 1;
        return 'fallback';
      },
    });
    assert.equal(calls, 1);
    assert.equal(fallbackCalls, 0);
    assert.equal(outcome.status, 'terminal_no_retry');
    assert.equal(outcome.terminalStatus, status);
    assert.equal(outcome.attempts, 1);
    assert.equal(outcome.retries, 0);
  }
  assert.equal(terminalStatusFromError({ status: 403 }), 403);
});

test('timeout is classified as degraded_timeout rather than a generic error and does not fallback', async () => {
  const guard = new AdaptiveBudgetGuard({ parentDeadline: Date.now() + 35 });
  let fallbackCalls = 0;
  const outcome = await guard.runStage('positive', () => new Promise(() => {}), {
    timeoutMs: 10_000,
    fallback: async () => {
      fallbackCalls += 1;
      return 'fallback';
    },
  });
  assert.equal(outcome.status, 'degraded_timeout');
  assert.equal(outcome.degraded, true);
  assert.equal(outcome.degradedReason, 'timeout');
  assert.equal(outcome.error, 'run_budget_exceeded');
  assert.equal(outcome.attempts, 1);
  assert.equal(outcome.retries, 0);
  assert.equal(fallbackCalls, 0);
});

test('an already expired parent budget skips execution before the first attempt', async () => {
  const guard = new AdaptiveBudgetGuard({ parentDeadline: Date.now() - 1 });
  let calls = 0;
  const outcome = await guard.runStage('constraint-check', async () => {
    calls += 1;
    return 'should-not-run';
  });
  assert.equal(outcome.status, 'skipped_budget_exceeded');
  assert.equal(outcome.attempts, 0);
  assert.equal(calls, 0);
});

test('non-terminal failure uses at most one fallback and never recursive fallback-to-fallback', async () => {
  const guard = new AdaptiveBudgetGuard({ parentDeadline: Date.now() + 500 });
  let primaryCalls = 0;
  let fallbackCalls = 0;
  const outcome = await guard.runStage('constraint-check', async () => {
    primaryCalls += 1;
    throw new Error('provider_unavailable');
  }, {
    fallback: async () => {
      fallbackCalls += 1;
      throw new Error('fallback_failed');
    },
  });
  assert.equal(primaryCalls, 1);
  assert.equal(fallbackCalls, 1);
  assert.equal(outcome.status, 'error');
  assert.equal(outcome.error, 'fallback_failed');
  assert.equal(outcome.attempts, 2);
  assert.equal(outcome.retries, 0);
  assert.equal(outcome.fallbackUsed, true);
});

test('read-only branches run in bounded parallel while same-GPU branches remain serialized', async () => {
  const guard = new AdaptiveBudgetGuard({ parentDeadline: Date.now() + 1_000 });
  let activeTotal = 0;
  let maxActiveTotal = 0;
  const activeByGpu = new Map();
  const sameGpuOverlaps = [];
  const events = [];
  const branch = (name, gpu, ms) => ({
    name,
    readOnly: true,
    gpuKey: gpu,
    run: async () => {
      activeTotal += 1;
      maxActiveTotal = Math.max(maxActiveTotal, activeTotal);
      const laneActive = (activeByGpu.get(gpu) || 0) + 1;
      activeByGpu.set(gpu, laneActive);
      if (laneActive > 1) sameGpuOverlaps.push(name);
      events.push('start:' + name);
      await delay(ms);
      events.push('end:' + name);
      activeByGpu.set(gpu, laneActive - 1);
      activeTotal -= 1;
      return name;
    },
  });
  const branches = [
    branch('grounding', 'gpu0', 60),
    branch('positive', 'gpu0', 20),
    branch('constraint-check', 'gpu1', 20),
    branch('constraint-followup', 'gpu1', 20),
    branch('independent-read', undefined, 20),
  ];
  const results = await guard.runReadOnlyBranches(branches, { maxConcurrency: 2, maxConcurrencyCap: 2 });
  assert.deepEqual(results.map((result) => result.name), branches.map((item) => item.name));
  assert.deepEqual(results.map((result) => result.status), branches.map(() => 'ok'));
  assert.ok(maxActiveTotal <= 2, 'maxConcurrency was exceeded: ' + maxActiveTotal);
  assert.deepEqual(sameGpuOverlaps, []);
  assert.ok(
    events.indexOf('start:constraint-check') < events.indexOf('end:grounding'),
    'independent GPU lanes did not overlap: ' + events.join(','),
  );
  assert.ok(results.every((result) => result.retries === 0));
});
