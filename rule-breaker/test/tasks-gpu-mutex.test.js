const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { TasksService } = require('../dist/tasks/tasks.service');
const { OllamaProvider } = require('../dist/llm/ollama.provider');
const { SelfFixLoopService } = require('../dist/loop/self-fix-loop.service');
const { RunsController } = require('../dist/tasks/runs.controller');

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test('restart recovers a queued nested run even when the main slot is busy', async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-nested-restart-'));
  const previousConcurrency = process.env.RB_CONCURRENCY;
  process.env.RB_CONCURRENCY = '1';
  const config = (phase) => ({
    cfg: { policy: { hardDeny: [], needsUserOk: [], secretEnvNames: [] } },
    dataPath(...parts) {
      const file = path.join(root, phase, ...parts);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      return file;
    },
  });
  const runPath = (cfg, id) => cfg.dataPath('runs', `${id}.json`);
  const service = (cfg, execute) => new TasksService({ execute,
    persist: (run) => fs.writeFileSync(runPath(cfg, run.runId), JSON.stringify(run)),
  }, cfg);
  const originalCfg = config('original');
  const recoveredCfg = config('restarted');
  const finish = async (run) => { run.status = 'accepted'; return run; };
  const original = service(originalCfg, finish);
  const main = original.submit({ goal: 'main' });
  const nested = original.submit({ goal: 'nested', nested: true });
  for (const id of [main.runId, nested.runId]) {
    fs.copyFileSync(runPath(originalCfg, id), runPath(recoveredCfg, id));
  }

  const mainBarrier = deferred();
  const recovered = service(recoveredCfg, async (run) => {
    if (run.runId === main.runId) await mainBarrier.promise;
    return finish(run);
  });
  t.after(async () => {
    mainBarrier.resolve();
    await new Promise(setImmediate);
    for (const instance of [original, recovered]) clearInterval(instance.sweeper);
    if (previousConcurrency === undefined) delete process.env.RB_CONCURRENCY;
    else process.env.RB_CONCURRENCY = previousConcurrency;
    fs.rmSync(root, { recursive: true, force: true });
  });
  recovered.onModuleInit();
  await new Promise(setImmediate);
  assert.equal(recovered.get(main.runId).status, 'running');
  assert.equal(recovered.get(nested.runId).status, 'accepted');
  assert.equal(recovered.get(nested.runId).task.negativeProvider, 'local');
});

test('one main run and one nested run serialize :11438 and parent can wait for its child', { timeout: 5000 }, async (t) => {
  const before = process.env.RB_GPU_PRECHECK;
  const beforeConcurrency = process.env.RB_CONCURRENCY;
  delete process.env.RB_GPU_PRECHECK;
  process.env.RB_CONCURRENCY = '1';
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tasks-gpu-'));
  t.after(() => {
    if (before === undefined) delete process.env.RB_GPU_PRECHECK;
    else process.env.RB_GPU_PRECHECK = before;
    if (beforeConcurrency === undefined) delete process.env.RB_CONCURRENCY;
    else process.env.RB_CONCURRENCY = beforeConcurrency;
    fs.rmSync(root, { recursive: true, force: true });
  });
  const cfg = {
    root, cfg: { policy: { hardDeny: [], needsUserOk: [], secretEnvNames: [] } },
    dataPath(...parts) {
      const file = path.join(root, ...parts);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      return file;
    },
  };

  const base = 'http://127.0.0.1:11438';
  const notifyParentBody = deferred();
  const notifyChildStarted = deferred();
  const finishParentBody = deferred();
  const calls = [];
  let inflight = 0;
  let maxInFlight = 0;
  t.mock.method(global, 'fetch', async (url, request) => {
    calls.push(url);
    if (url === base + '/api/ps') return { ok: true, json: async () => ({ models: [] }) };
    assert.equal(url, base + '/api/chat');
    const who = JSON.parse(request.body).messages[0].content;
    inflight++;
    maxInFlight = Math.max(maxInFlight, inflight);
    return {
      ok: true,
      async json() {
        if (who === 'parent') {
          notifyParentBody.resolve();
          await finishParentBody.promise;
        }
        inflight--;
        return { message: { content: who } };
      },
    };
  });

  let childId;
  const executeStarts = [];
  const chat = (content) => new OllamaProvider().chat([{ role: 'user', content }], { baseUrl: base, model: 'fixture', temperature: 0.2 });
  const loop = {
    persist: (run) => fs.writeFileSync(cfg.dataPath('runs', run.runId + '.json'), JSON.stringify(run)),
    async execute(run) {
      executeStarts.push(run.task.goal);
      if (run.task.goal === 'child') notifyChildStarted.resolve();
      const response = await chat(run.task.goal);
      assert.equal(response.ok, true, response.error);
      if (run.task.goal === 'parent') {
        // The main task waits here as it would while its sandbox runs a nested request.
        assert.equal((await tasks.wait(childId)).status, 'accepted');
      }
      run.status = 'accepted';
      return run;
    },
  };
  const tasks = new TasksService(loop, cfg);
  const parent = tasks.submit({ goal: 'parent' });
  await notifyParentBody.promise;
  const child = tasks.submit({ goal: 'child', nested: true });
  childId = child.runId;
  assert.equal(tasks.stats().nestedQueued, 1);
  await notifyChildStarted.promise;
  assert.deepEqual(executeStarts, ['parent', 'child'], 'nested execution must start while the main parent slot is occupied');
  assert.equal(tasks.stats().active, 1);
  assert.equal(tasks.stats().nestedActive, 1);
  assert.equal(tasks.stats().gpuSerialized, true);
  assert.deepEqual(calls, [base + '/api/ps', base + '/api/chat']);
  finishParentBody.resolve();

  const done = await Promise.all([tasks.wait(parent.runId), tasks.wait(child.runId)]);
  assert.deepEqual(done.map((r) => r.status), ['accepted', 'accepted']);
  assert.equal(maxInFlight, 1);
  assert.deepEqual(calls, [base + '/api/ps', base + '/api/chat', base + '/api/ps', base + '/api/chat']);
  assert.equal(tasks.stats().active, 0, 'main lane count must be released before waiters resolve');
  assert.equal(tasks.stats().nestedActive, 0, 'nested lane count must be released before waiters resolve');
  assert.equal(tasks.stats().nestedQueued, 0);
});

test('local analysis owner can durably cancel a queued run once', async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-queued-cancel-'));
  const config = {
    cfg: { policy: { hardDeny: [], needsUserOk: [], secretEnvNames: [] } },
    dataPath(...parts) {
      const file = path.join(root, ...parts);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      return file;
    },
  };
  const starts = [];
  const loop = new SelfFixLoopService(config);
  loop.execute = async (run) => { starts.push(run.runId); run.status = 'accepted'; return run; };
  const tasks = new TasksService(loop, config);
  const recovered = new TasksService(loop, config);
  t.after(() => {
    for (const instance of [tasks, recovered]) clearInterval(instance.sweeper);
    fs.rmSync(root, { recursive: true, force: true });
  });
  const controller = new RunsController(tasks);
  const capability = 'a'.repeat(64);
  const other = 'b'.repeat(64);
  const submit = (requestId, key) => controller.createLocalAnalysis({ requestId, goal: 'analyze' }, key);
  const run = submit('1'.repeat(32), capability);
  const legacy = submit('2'.repeat(32));
  assert.equal(submit('1'.repeat(32), other).runId, run.runId);
  assert.equal(submit('2'.repeat(32), other).runId, legacy.runId);
  const waiting = tasks.wait(run.runId);

  assert.throws(() => controller.cancelLocalAnalysis(run.runId, other), { status: 404 });
  assert.throws(() => controller.cancelLocalAnalysis(legacy.runId, other), { status: 404 });
  assert.equal(tasks.get(run.runId).cancelDigest, undefined);
  const healthyPersist = loop.persist.bind(loop);
  loop.persist = () => { throw new Error('synthetic write failure'); };
  assert.throws(() => controller.cancelLocalAnalysis(run.runId, capability), { status: 503 });
  assert.equal(tasks.get(run.runId).status, 'queued');
  loop.persist = healthyPersist;

  const cancelled = controller.cancelLocalAnalysis(run.runId, capability);
  assert.equal(cancelled.reason, 'run_cancelled');
  assert.equal(cancelled.status, 'error');
  assert.deepEqual(controller.cancelLocalAnalysis(run.runId, capability), cancelled);
  assert.equal((await waiting).cancelDigest, undefined);
  assert.equal(tasks.get(run.runId).cancelDigest, undefined);
  const file = config.dataPath('runs', run.runId + '.json');
  const raw = fs.readFileSync(file, 'utf8');
  assert.equal(raw.includes(capability), false);
  assert.equal(JSON.parse(raw).error, 'run_cancelled');
  await tasks.wait(legacy.runId);

  const terminal = submit('3'.repeat(32), capability);
  const terminalStart = deferred();
  const terminalEnd = deferred();
  loop.execute = async (active) => {
    starts.push(active.runId);
    terminalStart.resolve();
    await terminalEnd.promise;
    active.status = 'accepted';
    return active;
  };
  await terminalStart.promise;
  assert.equal(controller.cancelLocalAnalysis(terminal.runId, capability).status, 'cancelling');
  terminalEnd.resolve();
  assert.equal((await tasks.wait(terminal.runId)).error, 'run_cancelled');
  assert.equal(controller.cancelLocalAnalysis(terminal.runId, capability).reason, 'run_cancelled');
  recovered.onModuleInit();
  await new Promise(setImmediate);
  assert.deepEqual(starts, [legacy.runId, terminal.runId]);
  assert.deepEqual(new RunsController(recovered).cancelLocalAnalysis(run.runId, capability), cancelled);
});
