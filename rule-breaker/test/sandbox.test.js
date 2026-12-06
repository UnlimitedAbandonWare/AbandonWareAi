// node --test test/sandbox.test.js (runs against dist/; `npm run build` first)
// oa-01: sandbox origin-preservation boundary (sol-01 ARCH-08/ARCH-09/ARCH-10, sol-02 SEC-04)
const test = require('node:test');
const assert = require('node:assert');
const { EventEmitter, once } = require('node:events');
const childProcess = require('node:child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { SandboxRunnerService } = require('../dist/tools/sandbox-runner.service');

function mkTmp() { return fs.mkdtempSync(path.join(os.tmpdir(), 'rb-sbx-')); }
function svc(varDir) {
  const cfg = { dataPath: (...p) => { const d = path.join(varDir, ...p); fs.mkdirSync(path.dirname(d), { recursive: true }); return d; } };
  return new SandboxRunnerService(cfg);
}
function workdirFixture(base) {
  const wd = path.join(base, 'orig');
  fs.mkdirSync(path.join(wd, 'node_modules', 'pkg'), { recursive: true });
  fs.writeFileSync(path.join(wd, 'sentinel.txt'), 'ORIGINAL-BYTES', 'utf8');
  fs.writeFileSync(path.join(wd, 'node_modules', 'pkg', 'keep.txt'), 'KEEP', 'utf8');
  return wd;
}

function mockChild(t) {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.kill = t.mock.fn(() => false);
  t.mock.method(childProcess, 'spawn', () => child);
  return child;
}

test('sandbox timeout settles once and a late successful exit cannot pass', async (t) => {
  const child = mockChild(t);
  child.kill = t.mock.fn(() => { child.emit('termination-requested'); return false; });
  const deadline = once(child, 'termination-requested');
  const result = svc('').run('fixture', '.', 0.01);
  await deadline;
  const beforeClose = await Promise.race([result, new Promise((resolve) => setImmediate(() => resolve(null)))]);
  child.emit('close', 0);
  const evidence = await result;
  assert.equal(child.kill.mock.callCount(), 1);
  assert.equal(evidence.ok, false);
  assert.equal(evidence, beforeClose);
  assert.equal(evidence.exitCode, null);
  assert.match(evidence.summary, /^test_timeout\b/);
});

test('sandbox spawn failure settles without waiting for close', { timeout: 1000 }, async (t) => {
  const child = mockChild(t);
  const result = svc('').run('fixture', '.', 0.5);
  assert.ok(child.listenerCount('error'));
  child.emit('error', new Error('synthetic spawn failure'));
  const evidence = await result;
  assert.equal(evidence.ok, false);
  assert.equal(evidence.exitCode, null);
  assert.equal(evidence.summary, 'test_spawn_failed');
  assert.equal(child.kill.mock.callCount(), 0);
});

test('sandbox: write to ../iter-10/x from iter-1 sandbox is denied', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }));
  const s = svc(path.join(tmp, 'var'));
  const i1 = s.prepare('run-a', 1, workdirFixture(tmp));
  const i10 = s.prepare('run-a', 10, workdirFixture(tmp));
  const written = s.apply(i1, [{ path: '../iter-10/probe.txt', content: 'x' }]);
  assert.deepStrictEqual(written, []);
  assert.strictEqual(fs.existsSync(path.join(i10, 'probe.txt')), false);
});

test('sandbox: write through node_modules junction is denied, origin bytes unchanged (SEC-04)', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }));
  const wd = workdirFixture(tmp);
  const s = svc(path.join(tmp, 'var'));
  const dir = s.prepare('run-b', 1, wd);
  assert.ok(fs.existsSync(path.join(dir, 'node_modules')), 'prepare must link node_modules');
  const written = s.apply(dir, [{ path: 'node_modules/pkg/probe.txt', content: 'MARKER' }]);
  assert.deepStrictEqual(written, []);
  assert.strictEqual(fs.existsSync(path.join(wd, 'node_modules', 'pkg', 'probe.txt')), false);
  assert.strictEqual(fs.readFileSync(path.join(wd, 'sentinel.txt'), 'utf8'), 'ORIGINAL-BYTES');
});

test('sandbox: normal in-sandbox write still works', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }));
  const s = svc(path.join(tmp, 'var'));
  const dir = s.prepare('run-ok', 1, workdirFixture(tmp));
  const written = s.apply(dir, [{ path: 'src/new-file.txt', content: 'hello' }]);
  assert.deepStrictEqual(written, ['src/new-file.txt']);
  assert.strictEqual(fs.readFileSync(path.join(dir, 'src', 'new-file.txt'), 'utf8'), 'hello');
});

test('sandbox: project workdir may contain the excluded var sandbox tree', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }));
  const wd = workdirFixture(tmp);
  const s = svc(path.join(wd, 'var'));
  const dir = s.prepare('run-project', 1, wd);
  assert.strictEqual(fs.readFileSync(path.join(dir, 'sentinel.txt'), 'utf8'), 'ORIGINAL-BYTES');
  assert.strictEqual(fs.existsSync(path.join(dir, 'var')), false, 'excluded var must not recurse');
  assert.deepStrictEqual(s.apply(dir, [{ path: 'sentinel.txt', content: 'SANDBOX' }]), ['sentinel.txt']);
  assert.strictEqual(fs.readFileSync(path.join(wd, 'sentinel.txt'), 'utf8'), 'ORIGINAL-BYTES');
});

test('sandbox: a safe name starting with two dots is not parent traversal', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }));
  const s = svc(path.join(tmp, 'var'));
  const dir = s.prepare('run-dots', 1, workdirFixture(tmp));
  assert.deepStrictEqual(s.apply(dir, [{ path: '..notes/a.txt', content: 'safe' }]), ['..notes/a.txt']);
  assert.strictEqual(fs.readFileSync(path.join(dir, '..notes', 'a.txt'), 'utf8'), 'safe');
});

test('sandbox: prepare() with workdir=var refuses self-recursive copy (ARCH-09)', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5 }));
  const varDir = path.join(tmp, 'var');
  fs.mkdirSync(path.join(varDir, 'sandboxes'), { recursive: true });
  fs.writeFileSync(path.join(varDir, 'sentinel.txt'), 'V', 'utf8');
  // run in a child: pre-fix the recursive copy never returns, so a timeout kill is the RED signal
  const script = `const fs=require('fs'),path=require('path');const {SandboxRunnerService}=require(${JSON.stringify(path.resolve(__dirname, '..', 'dist', 'tools', 'sandbox-runner.service.js'))});const varDir=${JSON.stringify(varDir)};const cfg={dataPath:(...p)=>{const d=path.join(varDir,...p);fs.mkdirSync(path.dirname(d),{recursive:true});return d}};try{new SandboxRunnerService(cfg).prepare('run-c',1,varDir);process.exit(3)}catch(e){process.exit(/inside|within|contain/i.test(e.message)?0:2)}`;
  const r = require('child_process').spawnSync(process.execPath, ['-e', script], { timeout: 8000, windowsHide: true });
  assert.strictEqual(r.status, 0, `prepare must refuse (status=${r.status} signal=${r.signal} err=${r.error && r.error.code})`);
});

test('sandbox: ARCH-10 per-iteration copy bytes/ms (measure only)', (t) => {
  const tmp = mkTmp(); t.after(() => fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }));
  const wd = path.join(tmp, 'big');
  for (let i = 0; i < 30; i++) {
    const sub = path.join(wd, 'd' + (i % 5));
    fs.mkdirSync(sub, { recursive: true });
    fs.writeFileSync(path.join(sub, `f${i}.txt`), 'x'.repeat(2048), 'utf8');
  }
  const s = svc(path.join(tmp, 'var'));
  const du = (p) => fs.readdirSync(p, { withFileTypes: true }).reduce((n, e) => n + (e.isDirectory() ? du(path.join(p, e.name)) : fs.statSync(path.join(p, e.name)).size), 0);
  for (let i = 1; i <= 3; i++) {
    const t0 = Date.now();
    const dir = s.prepare('run-m', i, wd);
    const ms = Date.now() - t0;
    console.log(`ARCH10 iter-${i} copiedBytes=${du(dir)} ms=${ms}`);
    assert.ok(fs.existsSync(dir));
  }
});
