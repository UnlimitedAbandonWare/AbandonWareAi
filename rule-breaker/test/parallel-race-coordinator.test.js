const test = require('node:test');
const assert = require('node:assert/strict');
const {
  PARALLEL_RACE_DEFAULT_GRACE_MS,
  PARALLEL_RACE_LOCAL_TIMEOUT_CAP_MS,
  ParallelRaceCoordinator,
  extractParallelRaceCounterexamples,
  runParallelLocalAndSol,
} = require('../dist/reasoning/parallel-race-coordinator');

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function severeRisk(id, claim) {
  return {
    id,
    claim: claim || 'When two writers race the cache update is lost',
    severity: 'critical',
    repro: 'node test/cache-race.test.js -> exit 1',
  };
}

test('starts SOL synthesis immediately before the warm local probe and attaches a novel critical counterexample', async () => {
  const events = [];
  const solOutput = { answer: 'primary synthesis', llm: { ok: true, provider: 'codex-oauth', model: 'gpt-6.2-sol' } };
  let localContext;
  const result = await ParallelRaceCoordinator.runParallelLocalAndSol({
    solSynthesis: async (context) => {
      events.push('sol:start');
      assert.equal(context.lane, 'sol');
      await delay(25);
      events.push('sol:end');
      return solOutput;
    },
    localProbe: async (context) => {
      events.push('local:start');
      localContext = context;
      await delay(3);
      return { risks: [severeRisk('L-race')] };
    },
    graceMs: 100,
  });

  assert.deepEqual(events.slice(0, 2), ['sol:start', 'local:start']);
  assert.equal(result.status, 'ok');
  assert.equal(result.localProbe.status, 'attached');
  assert.equal(result.attachedCounterexamples.length, 1);
  assert.equal(result.attachedCounterexamples[0].id, 'L-race');
  assert.equal(result.review.attached, true);
  assert.deepEqual(result.review.counterexamples.map((risk) => risk.id), ['L-race']);
  assert.equal(result.sol.counterexamples.length, 1);
  assert.equal(result.sol.reviewCounterexamples[0].severity, 'critical');
  assert.equal(result.sol.parallelRace.source, 'warm_local_probe');
  assert.equal(solOutput.counterexamples, undefined, 'default attachment copies the SOL result instead of mutating it');
  assert.equal(localContext.signal.aborted, false);
  assert.equal(localContext.controller instanceof AbortController, true);
  assert.equal(localContext.control.controller, localContext.controller);
  assert.equal(localContext.control.signal, localContext.signal);
  assert.equal(events.indexOf('local:start') < events.indexOf('sol:end'), true);
});

test('local probe finishing inside the post-SOL grace window is merged for review', async () => {
  const result = await runParallelLocalAndSol({
    solSynthesis: async () => {
      await delay(12);
      return { answer: 'sol done first' };
    },
    localCounterexampleProbe: async () => {
      await delay(32);
      return {
        parsed: {
          risks: [{
            id: 'L-grace',
            condition: 'When the queue flush overlaps a retry the same row is written twice',
            consequence: 'the merged answer approves a duplicate write',
            severity: 'high',
            repro: 'run overlapping flush fixture and compare duplicate count',
          }],
        },
      };
    },
    graceMs: 120,
  });

  assert.equal(result.localProbe.status, 'attached');
  assert.equal(result.localProbe.withinGrace, true);
  assert.equal(result.attachedCounterexamples.length, 1);
  assert.equal(result.attachedCounterexamples[0].id, 'L-grace');
  assert.match(result.attachedCounterexamples[0].claim, /overlaps a retry/);
  assert.ok(result.timing.graceWaitMs >= 0);
  assert.equal(PARALLEL_RACE_DEFAULT_GRACE_MS, 1500);
  assert.equal(PARALLEL_RACE_LOCAL_TIMEOUT_CAP_MS, 12000);
});

test('existing and duplicate or non-severe local counterexamples are not attached as novel findings', async () => {
  const existing = severeRisk('L-existing', 'When two writers race the cache update is lost');
  const result = await runParallelLocalAndSol({
    existingCounterexamples: [existing],
    solSynthesis: async () => ({ answer: 'ok', counterexamples: [existing] }),
    localProbe: async () => ({
      risks: [
        { ...severeRisk('L-new-id', 'When two writers race the cache update is lost') },
        { id: 'L-low', claim: 'A cosmetic label can be truncated', severity: 'low', repro: 'render fixture' },
      ],
    }),
  });

  assert.equal(result.localProbe.status, 'no_new_high_critical');
  assert.equal(result.attachedCounterexamples.length, 0);
  assert.equal(result.review.attached, false);
  assert.deepEqual(result.mergedCounterexamples.map((risk) => risk.id), ['L-existing']);
  assert.equal(result.sol.counterexamples.length, 1);
});

test('a local probe outside the grace window is aborted without waiting for its long serial completion', async () => {
  const gate = deferred();
  let localSignal;
  const started = Date.now();
  const result = await runParallelLocalAndSol({
    solSynthesis: async () => {
      await delay(5);
      return { answer: 'sol complete' };
    },
    localProbe: async ({ signal }) => {
      localSignal = signal;
      await gate.promise;
      return { risks: [severeRisk('L-late')] };
    },
    graceMs: 25,
    localTimeoutMs: 500,
  });
  const elapsed = Date.now() - started;

  assert.equal(result.localProbe.status, 'aborted_after_grace');
  assert.equal(result.localProbe.aborted, true);
  assert.equal(localSignal.aborted, true);
  assert.equal(result.attachedCounterexamples.length, 0);
  assert.equal(result.sol.counterexamples, undefined);
  assert.ok(elapsed < 250, `coordinator waited for the long local probe: ${elapsed}ms`);
  gate.resolve();
  await delay(0);
});

test('the bounded local probe timeout aborts the child controller and does not add another grace wait', async () => {
  const gate = deferred();
  let localSignal;
  const started = Date.now();
  const result = await runParallelLocalAndSol({
    solSynthesis: async () => {
      await delay(80);
      return { answer: 'sol complete' };
    },
    localProbe: async ({ signal }) => {
      localSignal = signal;
      await gate.promise;
      return { risks: [severeRisk('L-timeout')] };
    },
    graceMs: 120,
    localTimeoutMs: 20,
  });
  const elapsedAfterSol = Date.now() - started;

  assert.equal(result.localProbe.status, 'timeout');
  assert.equal(result.localProbe.abortReason, 'local_probe_timeout');
  assert.equal(result.localProbe.aborted, true);
  assert.equal(localSignal.aborted, true);
  assert.equal(result.timing.graceWaitMs, 0);
  assert.ok(elapsedAfterSol < 240, `timeout path added serial wait: ${elapsedAfterSol}ms`);
  gate.resolve();
  await delay(0);
});

test('a failed local probe is fail-soft for SOL but preserves the failure evidence', async () => {
  const result = await runParallelLocalAndSol({
    solSynthesis: async () => {
      await delay(20);
      return { answer: 'sol survives local failure' };
    },
    localProbe: async () => {
      await delay(3);
      throw new Error('warm_probe_fixture_failure');
    },
    graceMs: 100,
  });

  assert.equal(result.status, 'ok');
  assert.equal(result.sol.answer, 'sol survives local failure');
  assert.equal(result.localProbe.status, 'failed');
  assert.match(result.localProbe.error, /warm_probe_fixture_failure/);
  assert.equal(result.localProbe.aborted, true);
  assert.equal(result.attachedCounterexamples.length, 0);
});

test('local HTTP 401 403 and 429 outcomes are terminal no-retry evidence with exactly one probe invocation', async () => {
  for (const status of [401, 403, 429]) {
    let calls = 0;
    const result = await runParallelLocalAndSol({
      solSynthesis: async () => {
        await delay(15);
        return { answer: `sol ${status}` };
      },
      localProbe: async () => {
        calls += 1;
        throw new Error(`ollama_no_retry:HTTP ${status}`);
      },
      graceMs: 80,
    });

    assert.equal(calls, 1);
    assert.equal(result.status, 'ok');
    assert.equal(result.localProbe.status, 'terminal_no_retry');
    assert.equal(result.localProbe.terminalStatus, status);
    assert.ok(result.noRetryEvents.some((event) => event.lane === 'local' && event.status === status));
  }
});

test('a thrown SOL HTTP 429 is propagated as the exact error and immediately aborts the local child', async () => {
  const authError = new Error('ollama_no_retry:HTTP 429');
  let localSignal;
  const pending = runParallelLocalAndSol({
    solSynthesis: async () => {
      await delay(5);
      throw authError;
    },
    localProbe: async ({ signal }) => {
      localSignal = signal;
      await new Promise(() => {});
    },
    graceMs: 100,
  });

  await assert.rejects(pending, (error) => error === authError);
  assert.equal(localSignal.aborted, true);
});

test('an embedded SOL no-retry result is propagated and skips the local grace wait', async () => {
  let localSignal;
  const result = await runParallelLocalAndSol({
    solSynthesis: async () => ({
      answer: '',
      llm: { ok: false, provider: 'codex-oauth', model: 'gpt-6.2-sol', error: 'ollama_no_retry:HTTP 401' },
    }),
    localProbe: async ({ signal }) => {
      localSignal = signal;
      await new Promise(() => {});
    },
    graceMs: 100,
  });

  assert.equal(result.status, 'terminal_no_retry');
  assert.equal(result.localProbe.status, 'aborted_after_sol_no_retry');
  assert.equal(result.localProbe.aborted, true);
  assert.equal(localSignal.aborted, true);
  assert.equal(result.timing.graceWaitMs, 0);
  assert.ok(result.noRetryEvents.some((event) => event.lane === 'sol' && event.status === 401));
});

test('symbolic codex auth-or-rate no-retry errors are propagated as rate-limit terminal evidence', async () => {
  const result = await runParallelLocalAndSol({
    solSynthesis: async () => ({
      answer: '',
      llm: { ok: false, provider: 'codex-oauth', model: 'gpt-6.2-sol', error: 'codex_auth_or_rate_limit_no_retry' },
    }),
    localProbe: async () => ({ risks: [] }),
  });

  assert.equal(result.status, 'terminal_no_retry');
  assert.ok(result.noRetryEvents.some((event) => event.lane === 'sol' && event.status === 429));
  assert.match(result.noRetryEvents[0].error, /codex_auth_or_rate_limit_no_retry/);
});

test('the local probe is optional and positional invocation remains available on an instance', async () => {
  const coordinator = new ParallelRaceCoordinator();
  const result = await coordinator.runParallelLocalAndSol(async () => ({ answer: 'solo' }));

  assert.equal(result.status, 'ok');
  assert.equal(result.sol.answer, 'solo');
  assert.equal(result.localProbe.status, 'disabled');
  assert.equal(result.localProbe.aborted, false);
  assert.deepEqual(result.attachedCounterexamples, []);
});

test('counterexample extraction accepts direct arrays branch outputs and condition consequence rows', () => {
  const risks = extractParallelRaceCounterexamples({
    parsed: {
      risks: [{
        id: 'C-condition',
        condition: 'When input is empty the writer drops rows',
        consequence: 'the final answer is incomplete',
        severity: 'critical',
        repro: 'node test/cache.test.js empty input -> exit 1',
      }],
    },
  });

  assert.equal(risks.length, 1);
  assert.equal(risks[0].id, 'C-condition');
  assert.equal(risks[0].severity, 'critical');
  assert.match(risks[0].claim, /empty the writer drops rows/);
});
