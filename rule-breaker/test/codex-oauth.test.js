// node --test test/codex-oauth.test.js  (runs against dist/; `npm run build` first)
// oa-06: gate-missing refuse, gate stderr redaction, pc_codex_cap bounded wait,
// error-line-only auth/rate-limit classification, ChatGPT-login precheck.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { EventEmitter } = require('events');
const { PassThrough } = require('stream');
process.env.RB_ROOT = path.resolve(__dirname, '..');
const { CodexOAuthProvider } = require('../dist/llm/codex-oauth.provider');

const gateScript = path.join(os.tmpdir(), `rb-oa06-gate-${process.pid}.ps1`);
fs.writeFileSync(gateScript, '# test fixture: mocked by spawnSyncFn\n');
const MISSING_GATE = path.join(os.tmpdir(), `rb-oa06-gate-absent-${process.pid}.ps1`);
if (fs.existsSync(MISSING_GATE)) fs.unlinkSync(MISSING_GATE);

const CAP = JSON.stringify({ ok: false, reason: 'pc_codex_cap', live: 5, exec: 5, threads: 3, cap: 5 });
const OKGATE = JSON.stringify({ ok: true, live: 1, exec: 1, threads: 1, cap: 5 });
const CHATGPT = 'Logged in using ChatGPT\n';

function makeCfg(over = {}) {
  return { cfg: { codex: { bin: 'codex', gateScript, timeoutSec: 30, gateWaitSec: 600, ...over } } };
}
function fakeChild() {
  const c = new EventEmitter();
  c.stderr = new PassThrough();
  c.stdout = new PassThrough();
  c.stdin = new PassThrough();
  c.kill = () => undefined;
  return c;
}
/** deps whose spawnSyncFn serves gate JSON lines from gateSeq then login status; spawnFn serves execSeq children. */
function makeDeps({ gateSeq = [OKGATE], loginOut = CHATGPT, loginStderr = '', loginExit = 0, gateStderr = '', execSeq = [] } = {}) {
  const calls = { gate: 0, login: 0, exec: 0 };
  const gi = { n: 0 };
  const deps = {
    sleep: async () => undefined, // virtual poll clock: real 30s interval would stall tests
    spawnSyncFn: (cmd) => {
      if (cmd === 'powershell') { calls.gate++; return { stdout: gateSeq[Math.min(gi.n++, gateSeq.length - 1)], stderr: gateStderr, status: 0 }; }
      calls.login++; return { stdout: loginOut, stderr: loginStderr, status: loginExit };
    },
    spawnFn: (cmd, args) => {
      calls.exec++;
      const spec = execSeq[Math.min(calls.exec - 1, execSeq.length - 1)] || { code: 0, stderr: '', outContent: '{}' };
      const c = fakeChild();
      process.nextTick(() => {
        if (spec.outContent != null) {
          const i = args.indexOf('--output-last-message');
          if (i >= 0) fs.writeFileSync(args[i + 1], spec.outContent);
        }
        if (spec.stderr) c.stderr.write(spec.stderr);
        c.stderr.end();
        c.emit('close', spec.code);
      });
      return c;
    },
  };
  return { deps, calls };
}
const run = (p) => p.complete('SYS', 'PROMPT', 'gpt-6.1-sol', 'ultra');

test('S4: codex child receives nested marker for CLI/MCP recursion prevention', async () => {
  const { deps } = makeDeps();
  const original = deps.spawnFn;
  let marked = false;
  deps.spawnFn = (cmd, args, options) => { marked = options?.env?.RB_NESTED === '1'; return original(cmd, args, options); };
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, true);
  assert.strictEqual(marked, true, 'provider child must propagate the request-level nested contract');
});

test('S4: Nest resolves provider without requiring a mock-dependencies Object provider', async () => {
  const { Module } = require('@nestjs/common');
  const { NestFactory } = require('@nestjs/core');
  const { RbConfigService } = require('../dist/config/rb-config.service');
  class FixtureModule {}
  Module({ providers: [{ provide: RbConfigService, useValue: makeCfg() }, CodexOAuthProvider] })(FixtureModule);
  const app = await NestFactory.createApplicationContext(FixtureModule, { logger: false, abortOnError: false });
  try { assert.ok(app.get(CodexOAuthProvider)); } finally { await app.close(); }
});

test('S4: failed gate process cannot authorize a codex start using valid stdout', async () => {
  const { deps, calls } = makeDeps();
  const original = deps.spawnSyncFn;
  deps.spawnSyncFn = (cmd, ...args) => { const r = original(cmd, ...args); return cmd === 'powershell' ? { ...r, status: 1 } : r; };
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, false, 'nonzero gate exit must refuse');
  assert.strictEqual(calls.exec, 0);
});

test('S4: gate diagnostics contain classification codes, never arbitrary JSON fields', async () => {
  const synthetic = 'S4_SYNTHETIC_DIAGNOSTIC';
  const { deps } = makeDeps({ gateSeq: [JSON.stringify({ ok: false, reason: 'other', detail: synthetic })] });
  const p = new CodexOAuthProvider(makeCfg(), deps);
  const g = p.gate();
  assert.strictEqual(g.info.includes(synthetic), false, 'gate JSON details must not reach errors/logs');
  const r = await run(p);
  assert.strictEqual(r.error.includes(synthetic), false);
});

test('gate script missing => refused, codex never spawned (SEC-08)', async () => {
  const { deps, calls } = makeDeps();
  const p = new CodexOAuthProvider(makeCfg({ gateScript: MISSING_GATE }), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /gate_not_present/);
  assert.strictEqual(calls.exec, 0);
  assert.strictEqual(calls.login, 0);
});

test('cap twice then slot frees => success after bounded wait', async () => {
  const { deps, calls } = makeDeps({ gateSeq: [CAP, CAP, OKGATE], execSeq: [{ code: 0, stderr: '', outContent: '{"risks":[]}' }] });
  const p = new CodexOAuthProvider(makeCfg(), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, true, r.error);
  assert.strictEqual(r.content, '{"risks":[]}');
  assert.strictEqual(calls.gate, 3);
  assert.strictEqual(calls.exec, 1);
});

test('cap persists past gateWaitSec => codex_gate_timeout, no spawn', async () => {
  const { deps, calls } = makeDeps({ gateSeq: [CAP] });
  const p = new CodexOAuthProvider(makeCfg({ gateWaitSec: 40 }), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_gate_timeout');
  assert.strictEqual(calls.exec, 0);
  assert.strictEqual(calls.login, 0);
});

test('error line with 429 => codex_auth_or_rate_limit_no_retry, zero retries', async () => {
  const stderr = 'OpenAI Codex v0.55.0\nERROR codex_core::codex: stream error: unexpected status 429 Too Many Requests\n';
  const { deps, calls } = makeDeps({ execSeq: [{ code: 1, stderr, outContent: null }] });
  const p = new CodexOAuthProvider(makeCfg(), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_auth_or_rate_limit_no_retry');
  assert.strictEqual(calls.exec, 1);
});

test('non-error line containing 429 (tokens used) is not auth-classified', async () => {
  const { deps } = makeDeps({ execSeq: [{ code: 1, stderr: 'tokens used: 4291\n', outContent: null }] });
  const p = new CodexOAuthProvider(makeCfg(), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_exit_1');
});

test('partial output from a failed 429 is unusable and carries the no-retry marker', async () => {
  const { deps, calls } = makeDeps({ execSeq: [{ code: 1, stderr: 'ERROR HTTP 429 Too Many Requests\n', outContent: '{' }] });
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_auth_or_rate_limit_no_retry');
  assert.strictEqual(calls.exec, 1);
});

test('an expired correction cannot start the Codex gate or CLI', async () => {
  const { deps, calls } = makeDeps();
  const r = await new CodexOAuthProvider(makeCfg(), deps).complete('system', 'prompt', 'gpt-6.2-sol', 'ultra', undefined, Date.now() - 10);
  assert.strictEqual(r.error, 'run_budget_exceeded');
  assert.strictEqual(calls.gate, 0);
  assert.strictEqual(calls.exec, 0);
});

test('login status API key (not ChatGPT) => codex_not_chatgpt_login', async () => {
  const { deps, calls } = makeDeps({ loginOut: 'Logged in using an API key\n' });
  const p = new CodexOAuthProvider(makeCfg(), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_not_chatgpt_login');
  assert.strictEqual(calls.exec, 0);
});

test('the native subscription guard rejects negative wording and nonzero login status', async () => {
  for (const [loginStderr, loginExit] of [['Not logged in using ChatGPT', 0], [CHATGPT, 1]]) {
    const { deps, calls } = makeDeps({ loginOut: '', loginStderr, loginExit });
    const result = await run(new CodexOAuthProvider(makeCfg(), deps));
    assert.strictEqual(result.error, 'codex_not_chatgpt_login');
    assert.strictEqual(calls.exec, 0);
  }
  const { deps, calls } = makeDeps({ loginOut: '', loginStderr: 'Logged in using ChatGPT\r\n' });
  assert.strictEqual((await run(new CodexOAuthProvider(makeCfg(), deps))).ok, true);
  assert.strictEqual(calls.exec, 1);
});

test('gate stdout unparseable => gate_unreadable, stderr never leaks (SEC-07)', async () => {
  const { deps } = makeDeps({ gateSeq: ['this is not json'], gateStderr: 'password=RBDEMO_GATE_123456' });
  const p = new CodexOAuthProvider(makeCfg(), deps);
  const r = await run(p);
  assert.strictEqual(r.ok, false);
  assert.match(r.error, /gate_unreadable/);
  assert.ok(!r.error.includes('RBDEMO_GATE_123456'));
  const g = p.gate();
  assert.strictEqual(g.ok, false);
  assert.ok(!g.info.includes('RBDEMO_GATE_123456'), `gate info leaked stderr: ${g.info}`);
});

test('Codex timeout rejects a late success and discards its output file', async () => {
  const { deps } = makeDeps();
  let file;
  let stopRequests = 0;
  deps.spawnFn = (_cmd, args) => {
    const child = fakeChild();
    file = args[args.indexOf('--output-last-message') + 1];
    child.kill = () => {
      stopRequests++;
      fs.writeFileSync(file, '{"decision":"accept"}');
      child.emit('close', 0);
    };
    return child;
  };
  const result = await run(new CodexOAuthProvider(makeCfg({ timeoutSec: 0.015 }), deps));
  assert.strictEqual(stopRequests, 1);
  assert.strictEqual(result.ok, false);
  assert.strictEqual(result.error, 'codex_exec_timeout');
  assert.strictEqual(result.content, '');
  assert.strictEqual(fs.existsSync(file), false);
});

test('prompt echo mentioning 429 rate limit error on a clean exit-0 run preserves the valid JSON answer', async () => {
  const echoedStderr = 'user prompt:\n- 중단조건: HTTP 429 rate limit error 발생 시 즉시 중단\ntokens used: 1820\n';
  const validJson = '{"answer":"서울 리전 기준 2문장 요약입니다.","review":"정상"}';
  const { deps, calls } = makeDeps({ execSeq: [{ code: 0, stderr: echoedStderr, outContent: validJson }] });
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, true);
  assert.strictEqual(r.content, validJson);
  assert.strictEqual(calls.exec, 1);
});
