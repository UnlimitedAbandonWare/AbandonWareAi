// node --test test/oa-subagent.test.js (DryRun + synthetic native CLI/gate; zero live codex calls)
const test = require('node:test');
const assert = require('node:assert');
const { execFileSync, spawnSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const rbRoot = path.resolve(__dirname, '..');
const ps1 = path.join(rbRoot, 'ops', 'oa-subagent.ps1');
const promptFile = path.join(os.tmpdir(), 'oa-subagent-test-prompt.md');
fs.writeFileSync(promptFile, 'ping\n');

function dryRun(role, extra) {
  return execFileSync('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ps1,
    '-Role', role, '-Prompt', promptFile, '-Workdir', rbRoot, '-DryRun'].concat(extra || []),
    { encoding: 'utf8', timeout: 60000 });
}

test('dry-run judge emits codex exec command for gpt-6.2-sol read-only', () => {
  const out = dryRun('judge');
  assert.match(out, /-m gpt-6\.2-sol/);
  assert.match(out, /-s read-only/);
  assert.doesNotMatch(out, /auth\.json/i);
});

test('dry-run fixer uses workspace-write sandbox', () => {
  const out = dryRun('fixer');
  assert.match(out, /-m gpt-6\.2-sol/);
  assert.match(out, /-s workspace-write/);
  assert.doesNotMatch(out, /auth\.json/i);
});

test('dry-run reviewer and explorer stay read-only', () => {
  for (const role of ['reviewer', 'explorer']) {
    const out = dryRun(role);
    assert.match(out, /-m gpt-6\.2-sol/);
    assert.match(out, /-s read-only/);
  }
});

test('dry-run accepts -Effort high|ultra and embeds it in the command', () => {
  assert.match(dryRun('judge', ['-Effort', 'high']), /model_reasoning_effort="?high"?/);
  assert.match(dryRun('judge', ['-Effort', 'ultra']), /model_reasoning_effort="?ultra"?/);
});

test('judge persona is bounded: max 3 blockers + self-check + role sections', () => {
  const md = fs.readFileSync(path.join(rbRoot, 'personas', 'judge-sol.md'), 'utf8');
  assert.ok(md.includes('최대 3개'), 'judge-sol.md must bound blocking items to 최대 3개');
  assert.ok(md.includes('과잉 방어 자기점검'), 'judge-sol.md must end with 과잉 방어 자기점검');
  assert.match(md, /PASS.*PARTIAL.*FAIL/s);
  for (const role of ['reviewer', 'fixer', 'explorer']) {
    assert.match(md, new RegExp(`^## ${role}`, 'm'), `missing ## ${role} section`);
  }
});

test('usage doc exists', () => {
  const doc = path.join(rbRoot, 'docs', 'OAUTH_SUBAGENT.md');
  assert.ok(fs.existsSync(doc));
  assert.ok(fs.readFileSync(doc, 'utf8').includes('oa-subagent.ps1'));
});

// Evaluate the real launcher with only its gate and artifact roots redirected to a
// disposable fixture. The codex function invokes Node, never a Codex executable.
function launchFixture(options = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'oa-S5-fixture-'));
  const quote = (s) => "'" + s.replace(/'/g, "''") + "'";
  fs.mkdirSync(path.join(root, 'personas'));
  fs.copyFileSync(path.join(rbRoot, 'personas', 'judge-sol.md'), path.join(root, 'personas', 'judge-sol.md'));
  fs.writeFileSync(path.join(root, 'prompt.md'), 'S5 synthetic prompt');
  const gate = path.join(root, 'gate.ps1');
  if (!options.missingGate) fs.writeFileSync(gate, `function Assert-PcCodexSlot { [pscustomobject]@{ ok=$${options.cap ? 'false' : 'true'}; reason='pc_codex_cap' } }`);
  const mock = path.join(root, 'mock.js');
  fs.writeFileSync(mock, `
const fs = require('fs'); const path = require('path');
const args = process.argv.slice(2);
fs.appendFileSync(path.join(__dirname, 'calls.jsonl'), JSON.stringify(args) + '\\n');
if (args[0] === 'login') {
  const out = process.env.S5_LOGIN === 'denied' ? 'Not logged in using ChatGPT' : 'Logged in using ChatGPT';
  (process.env.S5_LOGIN === 'stderr' ? process.stderr : process.stdout).write(out + '\\n');
  process.exit(process.env.S5_LOGIN === 'denied' ? 1 : 0);
}
let input = ''; process.stdin.setEncoding('utf8'); process.stdin.on('data', d => input += d);
process.stdin.on('end', () => {
  fs.writeFileSync(path.join(__dirname, 'input.txt'), input);
  const mode = process.env.S5_EXEC;
  if (mode === 'stderr-limit') process.stderr.write('HTTP 429 Too Many Requests\\n');
  else if (mode === 'event-limit') process.stdout.write(JSON.stringify({type:'turn.failed',error:{message:'usage limit reached'}}) + '\\n');
  else { fs.writeFileSync(args[args.indexOf('-o')+1], 'S5 mock completion'); process.stdout.write(JSON.stringify({type:'turn.completed'}) + '\\n'); }
  process.exit(mode && mode.endsWith('limit') ? 1 : 0);
});
`);
  let source = fs.readFileSync(ps1, 'utf8')
    .replace('$rbRoot = Split-Path -Parent $PSScriptRoot', `$rbRoot = ${quote(root)}`)
    .replace(/\$gateScript = '[^']*'/, `$gateScript = ${quote(gate)}`);
  const runner = path.join(root, 'runner.ps1');
  fs.writeFileSync(runner, `
$ErrorActionPreference = 'Stop'
function global:codex { if ($MyInvocation.ExpectingInput) { $input | & ${quote(process.execPath)} ${quote(mock)} @args } else { & ${quote(process.execPath)} ${quote(mock)} @args }; $global:LASTEXITCODE = $LASTEXITCODE }
function Get-Date { if ($args[0] -eq '-Format' -and $args[1] -eq 'yyyyMMdd-HHmmss') { return '20301110-000000' }; Microsoft.PowerShell.Utility\\Get-Date @args }
& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${Buffer.from(source).toString('base64')}')))) -Role ${options.role || 'judge'} -Prompt ${quote(path.join(root, 'prompt.md'))} -Workdir ${quote(root)} -GateWaitSec 0
`, 'utf8');
  const run = () => spawnSync('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', runner], {
    encoding: 'utf8', timeout: 20000, env: { ...process.env, S5_LOGIN: options.login || 'stdout', S5_EXEC: options.exec || '' },
  });
  try {
    const results = [run()];
    if (options.twice) results.push(run());
    const runs = path.join(root, 'runs');
    const metas = fs.existsSync(runs) ? fs.readdirSync(runs).flatMap(dir => {
      const file = path.join(runs, dir, 'meta.json');
      return fs.existsSync(file) ? [JSON.parse(fs.readFileSync(file, 'utf8'))] : [];
    }) : [];
    const calls = fs.existsSync(path.join(root, 'calls.jsonl')) ? fs.readFileSync(path.join(root, 'calls.jsonl'), 'utf8').trim().split('\n').map(JSON.parse) : [];
    const input = fs.existsSync(path.join(root, 'input.txt')) ? fs.readFileSync(path.join(root, 'input.txt'), 'utf8') : '';
    return { results, metas, calls, input };
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
}

test('launcher: native login status on stderr succeeds on Windows PowerShell 5.1', () => {
  const f = launchFixture({ login: 'stderr' });
  assert.strictEqual(f.results[0].status, 0, 'native login stderr must not abort the launcher');
  assert.strictEqual(f.metas.length, 1, 'completion must have a receipt');
  assert.strictEqual(f.metas[0].errorClass, 'none');
  assert.ok(f.input.includes('S5 synthetic prompt'));
});

test('launcher: failed login mentioning ChatGPT cannot start exec', () => {
  const f = launchFixture({ login: 'denied' });
  assert.strictEqual(f.results[0].status, 2);
  assert.strictEqual(f.calls.filter(a => a[0] === 'exec').length, 0);
  assert.strictEqual(f.metas[0]?.errorClass, 'codex_not_chatgpt_login');
});

for (const exec of ['stderr-limit', 'event-limit']) {
  test(`launcher: ${exec} classifies usage limits without retry`, () => {
    const f = launchFixture({ exec });
    assert.strictEqual(f.results[0].status, 5, exec);
    assert.strictEqual(f.metas[0]?.errorClass, 'codex_auth_or_rate_limit_no_retry', exec);
    assert.strictEqual(f.calls.filter(a => a[0] === 'exec').length, 1, 'no retry');
  });
}

test('launcher: same-second launches retain separate receipts', () => {
  const f = launchFixture({ twice: true });
  assert.ok(f.results.every(r => r.status === 0));
  assert.strictEqual(f.metas.length, 2, 'a second launch must not overwrite the first receipt');
  assert.notStrictEqual(f.metas[0].runDir, f.metas[1].runDir);
});

test('launcher: full gate times out without exec; missing gate records a failure', () => {
  const cap = launchFixture({ cap: true });
  assert.strictEqual(cap.results[0].status, 4);
  assert.strictEqual(cap.metas[0]?.errorClass, 'GATE_TIMEOUT');
  assert.strictEqual(cap.calls.filter(a => a[0] === 'exec').length, 0);
  const missing = launchFixture({ missingGate: true });
  assert.notStrictEqual(missing.results[0].status, 0);
  assert.strictEqual(missing.metas.length, 1, 'launcher errors must leave a receipt');
  assert.strictEqual(missing.calls.filter(a => a[0] === 'exec').length, 0);
});

test('judge output contract explicitly requires the final over-defense self-check', () => {
  const md = fs.readFileSync(path.join(rbRoot, 'personas', 'judge-sol.md'), 'utf8');
  const format = md.split('\n').find(line => line.includes('출력 형식:'));
  assert.ok(format.includes('과잉 방어 자기점검'));
});
