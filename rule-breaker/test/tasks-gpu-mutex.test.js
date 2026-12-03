const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { TasksService } = require('../dist/tasks/tasks.service');
const { OllamaProvider } = require('../dist/llm/ollama.provider');

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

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
