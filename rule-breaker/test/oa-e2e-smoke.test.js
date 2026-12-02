// node --test test/oa-e2e-smoke.test.js  (oa-11 lane e2e smoke; mock/fixture only, zero live codex/powershell calls)
// Part 1: ops\oa-subagent.ps1 -DryRun command-line contract for all 4 roles.
// Part 2: dist\llm\codex-oauth.provider.js end-edge results (LlmResult) via injected spawn/gate/sleep mocks:
//         gate cap -> wait -> success; a 429 error line fails without retry; non-ChatGPT login is refused.
const test = require('node:test');
const assert = require('node:assert');
const { execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');
const { EventEmitter } = require('events');
const { PassThrough } = require('stream');

const rbRoot = path.resolve(__dirname, '..');
const ps1 = path.join(rbRoot, 'ops', 'oa-subagent.ps1');
const promptFile = path.join(__dirname, 'fixtures', 'oa-e2e', 'prompt.md');
const gateFixture = path.join(__dirname, 'fixtures', 'oa-e2e', 'gate-ok.ps1');
process.env.RB_ROOT = rbRoot;
const { CodexOAuthProvider } = require('../dist/llm/codex-oauth.provider');

// ---------- Part 1: launcher DryRun contract ----------
function dryRun(role) {
  return execFileSync('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ps1,
    '-Role', role, '-Prompt', promptFile, '-Workdir', rbRoot, '-DryRun'],
    { encoding: 'utf8', timeout: 60000 });
}

for (const role of ['judge', 'reviewer', 'explorer']) {
  test(`e2e dry-run ${role}: gpt-6.2-sol read-only exec line, no auth.json`, () => {
    const out = dryRun(role);
    assert.match(out, /^codex exec --skip-git-repo-check /);
    assert.match(out, / -m gpt-6\.2-sol /);
    assert.match(out, /-c model_reasoning_effort="?(ultra|high)"? /);
    assert.match(out, / -s read-only /);
    assert.match(out, /--json -o /);
    assert.doesNotMatch(out, /auth\.json/i);
  });
}

test('e2e dry-run fixer: same contract but -s workspace-write', () => {
  const out = dryRun('fixer');
  assert.match(out, /^codex exec --skip-git-repo-check /);
  assert.match(out, / -m gpt-6\.2-sol /);
  assert.match(out, / -s workspace-write /);
  assert.doesNotMatch(out, / -s read-only /);
  assert.doesNotMatch(out, /auth\.json/i);
});

// ---------- Part 2: provider edge results with injected mocks ----------
const CAP = JSON.stringify({ ok: false, reason: 'pc_codex_cap', live: 5, exec: 5, threads: 3, cap: 5 });
const OKGATE = JSON.stringify({ ok: true, live: 1, exec: 1, threads: 1, cap: 5 });
const CHATGPT = 'Logged in using ChatGPT\n';

const makeCfg = (over = {}) =>
  ({ cfg: { codex: { bin: 'codex', gateScript: gateFixture, timeoutSec: 30, gateWaitSec: 120, ...over } } });

function fakeChild() {
  const c = new EventEmitter();
  c.stderr = new PassThrough();
  c.stdout = new PassThrough();
  c.stdin = new PassThrough();
  c.kill = () => undefined;
  return c;
}

/** spawnSyncFn serves gate JSON then login status; spawnFn records argv/stdin and answers from execSeq. */
function makeDeps({ gateSeq = [OKGATE], loginOut = CHATGPT, execSeq = [{}] } = {}) {
  const calls = { gate: 0, login: 0, exec: 0, execArgs: null, execEnv: null, stdin: '' };
  const gi = { n: 0 };
  const deps = {
    sleep: async () => undefined, // virtual poll clock — a real 30s interval would stall the test
    spawnSyncFn: (cmd) => {
      if (cmd === 'powershell') { calls.gate++; return { stdout: gateSeq[Math.min(gi.n++, gateSeq.length - 1)], stderr: '', status: 0 }; }
      calls.login++; return { stdout: loginOut, stderr: '', status: 0 };
    },
    spawnFn: (cmd, args, options) => {
      calls.exec++;
      calls.execArgs = args;
      calls.execEnv = options && options.env;
      const spec = execSeq[Math.min(calls.exec - 1, execSeq.length - 1)];
      const c = fakeChild();
      c.stdin.on('data', (d) => { calls.stdin += d.toString(); });
      process.nextTick(() => {
        if (spec.outContent != null) {
          const i = args.indexOf('--output-last-message');
          if (i >= 0) fs.writeFileSync(args[i + 1], spec.outContent);
        }
        if (spec.stderr) c.stderr.write(spec.stderr);
        c.stderr.end();
        c.emit('close', spec.code || 0);
      });
      return c;
    },
  };
  return { deps, calls };
}

const run = (p) => p.complete('E2E_SYS', 'E2E_PROMPT', 'gpt-6.1-sol', 'ultra', rbRoot);

test('e2e provider: gate cap then slot frees => waited, then ok LlmResult', async () => {
  const { deps, calls } = makeDeps({ gateSeq: [CAP, OKGATE], execSeq: [{ code: 0, outContent: '{"e2e":"ok"}' }] });
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, true, r.error);
  assert.strictEqual(r.provider, 'codex-oauth');
  assert.strictEqual(r.model, 'gpt-6.1-sol@ultra');
  assert.strictEqual(r.content, '{"e2e":"ok"}');
  assert.strictEqual(calls.gate, 2, 'gate must be polled again after cap');
  assert.strictEqual(calls.login, 1);
  assert.strictEqual(calls.exec, 1);
  const a = calls.execArgs;
  assert.strictEqual(a[0], 'exec');
  assert.ok(a.includes('--skip-git-repo-check'));
  assert.ok(a.includes('-C') && a[a.indexOf('-C') + 1] === rbRoot);
  assert.ok(a.includes('-m') && a[a.indexOf('-m') + 1] === 'gpt-6.1-sol');
  assert.ok(a.includes('-s') && a[a.indexOf('-s') + 1] === 'read-only');
  assert.ok(a.includes('--output-last-message'));
  assert.strictEqual(calls.execEnv.RB_NESTED, '1');
  assert.ok(calls.stdin.includes('E2E_SYS') && calls.stdin.includes('E2E_PROMPT'), 'stdin must carry system+prompt');
});

test('e2e provider: one 429 error line => codex_auth_or_rate_limit_no_retry, spawn called once', async () => {
  const stderr = 'OpenAI Codex v0.55.0\nERROR codex_core::codex: stream error: unexpected status 429 Too Many Requests\n';
  const { deps, calls } = makeDeps({ execSeq: [{ code: 1, stderr, outContent: null }] });
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_auth_or_rate_limit_no_retry');
  assert.strictEqual(calls.exec, 1, '401/403/429 must never be retried');
});

test('e2e provider: login not ChatGPT => codex_not_chatgpt_login, exec never spawned', async () => {
  const { deps, calls } = makeDeps({ loginOut: 'Logged in using an API key\n' });
  const r = await run(new CodexOAuthProvider(makeCfg(), deps));
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.error, 'codex_not_chatgpt_login');
  assert.strictEqual(calls.exec, 0);
  assert.strictEqual(calls.gate, 1, 'gate passed before login precheck refused');
});
