// node --test test/tasks.test.js (runs against dist/; `npm run build` first)
// oa-04: queue cap/wait cap, reject-safe pump, restart recovery, secret masking, nested slot.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
process.env.RB_ROOT = path.resolve(__dirname, '..');
const { TasksService } = require('../dist/tasks/tasks.service');

function makeCfg(root) {
  return {
    cfg: { policy: { secretEnvNames: [] } },
    dataPath: (...p) => { const f = path.join(root, ...p); fs.mkdirSync(path.dirname(f), { recursive: true }); return f; },
  };
}
function makeLoop(root, execute) {
  return {
    calls: [],
    persist(run) { const f = path.join(root, 'runs', `${run.runId}.json`); fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, JSON.stringify(run)); },
    execute(run) { this.calls.push(run.runId); return execute(run); },
  };
}
const pending = () => new Promise(() => {});
const waitms = (ms) => new Promise((r) => setTimeout(r, ms));
const withTimeout = (p, ms = 1500) => Promise.race([p.then(() => 'resolved'), waitms(ms).then(() => 'timeout')]);

test('S4: concurrent dispatch reserves each run before starting asynchronous execution', async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-s4-queue-'));
  process.env.RB_CONCURRENCY = '2'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60000';
  const releases = [];
  const loop = makeLoop(dir, (run) => new Promise((resolve) => releases.push(() => resolve(run))));
  const svc = new TasksService(loop, makeCfg(dir));
  t.after(() => { clearInterval(svc.sweeper); fs.rmSync(dir, { recursive: true, force: true }); });
  const a = svc.submit({ goal: 'a' }); const b = svc.submit({ goal: 'b' });
  await new Promise(setImmediate);
  assert.strictEqual(new Set(loop.calls).size, 2, 'each slot must execute a distinct run');
  assert.deepStrictEqual(loop.calls, [a.runId, b.runId]);
  assert.strictEqual(svc.stats().queued, 0, 'reserved jobs are no longer waiting');
  releases.forEach((release) => release());
  await Promise.all([svc.wait(a.runId), svc.wait(b.runId)]);
});

test('S4: recovery masks legacy queued tasks before execution can persist them again', async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-s4-recover-'));
  const cfg = makeCfg(dir);
  const synthetic = 'sk-test-' + 'S4LEGACY'.repeat(4);
  const file = cfg.dataPath('runs', 'rb-legacy-aa.json');
  fs.writeFileSync(file, JSON.stringify({ runId: 'rb-legacy-aa', task: { id: 'a', goal: synthetic }, status: 'queued', iterations: [], startedAt: new Date().toISOString() }));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60000';
  let rawObserved = false;
  const loop = makeLoop(dir, async (run) => { rawObserved = JSON.stringify(run.task).includes(synthetic); return run; });
  const svc = new TasksService(loop, cfg);
  t.after(() => { clearInterval(svc.sweeper); fs.rmSync(dir, { recursive: true, force: true }); });
  svc.onModuleInit();
  await new Promise(setImmediate);
  await svc.wait('rb-legacy-aa');
  assert.strictEqual(rawObserved, false, 'recovery must apply the same masking as submit');
  assert.strictEqual(fs.readFileSync(file, 'utf8').includes(synthetic), false, 'recovered record must remain masked');
});

test('queue cap: overflow returns explicit queue_full, not silent hang', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tq-'));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '2'; process.env.RB_QUEUE_WAIT_MS = '60000';
  const svc = new TasksService(makeLoop(dir, () => pending()), makeCfg(dir));
  svc.submit({ goal: 'a' }); svc.submit({ goal: 'b' });
  const third = svc.submit({ goal: 'c' });
  assert.strictEqual(third.error, 'queue_full');
  assert.strictEqual(third.status, 'error');
  assert.ok(third.finishedAt, 'rejected run must be finished so wait() resolves');
  const w = await withTimeout(svc.wait(third.runId));
  assert.strictEqual(w, 'resolved');
});

test('reject-safe pump: execute() rejection still frees queue and completes waiters', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tq-'));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60000';
  let n = 0;
  const loop = makeLoop(dir, (run) => (++n === 1 ? Promise.reject(new Error('boom')) : Promise.resolve(run)));
  const svc = new TasksService(loop, makeCfg(dir));
  const a = svc.submit({ goal: 'a' }); const b = svc.submit({ goal: 'b' });
  const w = await withTimeout(svc.wait(a.runId));
  assert.strictEqual(w, 'resolved', 'waiter on rejected run must resolve');
  const recA = svc.get(a.runId);
  assert.ok(['error', 'failed'].includes(recA.status), `rejected run status=${recA.status}`);
  assert.ok(await withTimeout(svc.wait(b.runId)) === 'resolved', 'next queued run must proceed');
});

test('restart recovery: disk queued re-queued, running marked interrupted', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tq-'));
  fs.mkdirSync(path.join(dir, 'runs'), { recursive: true });
  const mk = (id, status) => ({ runId: id, task: { id: id, goal: 'g', mode: 'dry', source: 'api', createdAt: '' }, status, iterations: [], startedAt: new Date().toISOString() });
  fs.writeFileSync(path.join(dir, 'runs', 'rb-queued-aa.json'), JSON.stringify(mk('rb-queued-aa', 'queued')));
  fs.writeFileSync(path.join(dir, 'runs', 'rb-running-bb.json'), JSON.stringify(mk('rb-running-bb', 'running')));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60000';
  const loop = makeLoop(dir, (run) => Promise.resolve(run));
  const svc = new TasksService(loop, makeCfg(dir));
  svc.onModuleInit();
  await waitms(100);
  assert.ok(loop.calls.includes('rb-queued-aa'), 'queued disk record must re-enter the queue');
  const rr = JSON.parse(fs.readFileSync(path.join(dir, 'runs', 'rb-running-bb.json'), 'utf8'));
  assert.strictEqual(rr.status, 'error');
  assert.strictEqual(rr.error, 'interrupted');
});

test('secret gate masking: runs JSON on disk never stores raw synthetic key', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tq-'));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60000';
  const svc = new TasksService(makeLoop(dir, () => pending()), makeCfg(dir));
  const run = svc.submit({ goal: 'use key sk-test-aaaabbbbccccdddd1234 to login', context: 'password=hunter2secret' });
  const onDisk = fs.readFileSync(path.join(dir, 'runs', `${run.runId}.json`), 'utf8');
  assert.ok(!onDisk.includes('sk-test-aaaabbbbccccdddd1234'), 'raw key leaked into runs JSON');
  assert.ok(!onDisk.includes('hunter2secret'), 'raw password leaked into runs JSON');
  const viewed = svc.get(run.runId);
  assert.ok(!JSON.stringify(viewed).includes('sk-test-'), 'get() view leaks raw key');
});

test('nested: dedicated slot prevents parent-slot deadlock; overflow -> nested_wait_deadlock', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tq-'));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60000';
  const loop = makeLoop(dir, () => pending());
  const svc = new TasksService(loop, makeCfg(dir));
  svc.submit({ goal: 'parent' }); // occupies the only main slot forever
  const child = svc.submit({ goal: 'child', nested: true });
  assert.strictEqual(child.task.negativeProvider, 'local', 'direct nested submissions must not re-enter SOL');
  await waitms(50);
  assert.ok(loop.calls.includes(child.runId), 'nested run must start on its own slot despite full main slot');
  const child2 = svc.submit({ goal: 'child2', nested: true });
  assert.strictEqual(child2.error, 'nested_wait_deadlock');
  assert.strictEqual(child2.status, 'error');
});

test('queue wait cap: queued entries older than RB_QUEUE_WAIT_MS are evicted, waiters resolved', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-tq-'));
  process.env.RB_CONCURRENCY = '1'; process.env.RB_QUEUE_MAX = '16'; process.env.RB_QUEUE_WAIT_MS = '60';
  const svc = new TasksService(makeLoop(dir, () => pending()), makeCfg(dir));
  svc.submit({ goal: 'blocker' }); // holds main slot
  const stale = svc.submit({ goal: 'stale' });
  const w = await withTimeout(svc.wait(stale.runId), 2000);
  assert.strictEqual(w, 'resolved', 'expired queued run must resolve its waiter');
  const rec = svc.get(stale.runId);
  assert.strictEqual(rec.error, 'queue_wait_timeout');
});
