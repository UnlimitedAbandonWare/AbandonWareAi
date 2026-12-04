const test = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const path = require('node:path');
const { HealthController } = require('../dist/health/health.controller');

const positiveUrl = 'http://127.0.0.1:11437';
const neutralUrl = 'http://127.0.0.1:11438';
const queue = { active: 0, pending: 0 };
const idle = { models: [] };
const failure = { error: 'probe failed' };

for (const [label, positive, neutral, positiveReady, neutralReady, reason] of [
  ['both Ollama probes succeed', idle, { models: [{ name: 'fixture' }] }, true, true],
  ['positive returns an error object', failure, idle, false, true, /^positive /],
  ['neutral returns an error object', idle, failure, true, false, /^neutral /],
  ['both probes fail', failure, failure, false, false, /^positive, neutral /],
  ['a malformed probe response fails closed', {}, idle, false, true, /^positive /],
  ['an error field overrides a models array', { models: [], error: '' }, idle, false, true, /^positive /],
]) {
  test('health readiness when ' + label, async () => {
    const calls = [];
    const controller = new HealthController({
      cfg: { name: 'fixture', agents: { positive: { baseUrl: positiveUrl }, neutral: { baseUrl: neutralUrl } } },
    }, {
      ps: async (url) => {
        calls.push(url);
        return url === positiveUrl ? positive : neutral;
      },
    }, { stats: () => queue });

    const actual = await controller.health();
    assert.deepEqual(calls, [positiveUrl, neutralUrl]);
    assert.equal(actual.ok, true);
    assert.equal(actual.name, 'fixture');
    assert.equal(new Date(actual.time).toISOString(), actual.time);
    assert.deepEqual(actual.queue, queue);
    assert.deepEqual(actual.ollama, {
      positive: { url: positiveUrl, ps: positive },
      neutral: { url: neutralUrl, ps: neutral },
    });
    assert.equal(actual.positiveReady, positiveReady);
    assert.equal(actual.neutralReady, neutralReady);
    assert.equal(actual.ready, positiveReady && neutralReady);
    if (reason) assert.match(actual.reason, reason);
    else assert.equal(Object.hasOwn(actual, 'reason'), false);
  });
}

for (const script of ['sync-deploy.ps1', 'start-ollama-gpu.ps1']) {
  test('PowerShell parses ' + script, (t) => {
    const windows = process.platform === 'win32';
    const file = path.join(__dirname, '..', 'ops', script).replaceAll("'", "''");
    const command = [
      "$ErrorActionPreference = 'Stop'",
      '$tokens = $null',
      '$errors = $null',
      "[void][System.Management.Automation.Language.Parser]::ParseFile('" + file + "', [ref]$tokens, [ref]$errors)",
      'if ($errors.Count) { $errors | ForEach-Object { [Console]::Error.WriteLine($_.Message) }; exit 1 }',
    ].join('; ');
    const result = spawnSync(windows ? 'powershell.exe' : 'pwsh',
      ['-NoProfile', '-NonInteractive', '-Command', command], { encoding: 'utf8', timeout: 15000 });
    if (!windows && result.error?.code === 'ENOENT') {
      t.skip('PowerShell is unavailable on this platform');
      return;
    }
    assert.ifError(result.error);
    assert.equal(result.status, 0, result.stderr || result.stdout);
  });
}
