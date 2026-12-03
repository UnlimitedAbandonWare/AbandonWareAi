const test = require('node:test');
const assert = require('node:assert/strict');
const { runLiveFixture, testEvidence, plan, file } = require('./eval-ts-node-api.test');

function automationSpec() {
  const python = String.raw`import json
from pathlib import Path

config = json.loads(Path("settings.json").read_text(encoding="utf-8"))
name, timeout = config["name"], config["timeout_ms"]
if name != "fixture" or type(timeout) is not int or timeout <= 0:
    raise ValueError("invalid_config")
print(f"PY:{name}:{timeout}")
`;
  const powershell = String.raw`$ErrorActionPreference = 'Stop'
$values = @{}
foreach ($line in Get-Content -LiteralPath 'settings.yaml') {
    if ($line -notmatch '^([a-z_]+):\s+([a-z0-9]+)$') { throw 'invalid_yaml_config' }
    $values[$Matches[1]] = $Matches[2]
}
if ($values.name -ne 'fixture' -or $values.timeout_ms -notmatch '^[1-9][0-9]*$') {
    throw 'invalid_yaml_config'
}
Write-Output ('PS:{0}:{1}' -f $values.name, $values.timeout_ms)
`;
  return {
    id: 'py-ps1-automation',
    goal: 'Fix automation.py and automation.ps1 plus settings.json and settings.yaml. ' +
      'Python reads JSON and prints PY:fixture:50; PowerShell reads the simple flat YAML mapping and prints PS:fixture:50. ' +
      'Use Windows PowerShell and standard Python only. Validate name and a positive timeout_ms. Preserve verify.cjs.',
    editable: ['automation.py', 'automation.ps1', 'settings.json', 'settings.yaml'],
    initial: {
      'automation.py': 'raise RuntimeError("python_fixture_stub")\n',
      'automation.ps1': "throw 'powershell_fixture_stub'\n",
      'settings.json': '{"name":"fixture","timeout_ms":}\n',
      'settings.yaml': 'name: fixture\ntimeout_ms: !\n',
      'verify.cjs': String.raw`
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const commands = [
  ['python', ['-B', 'automation.py'], 'PY:fixture:50'],
  ['powershell', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', 'automation.ps1'], 'PS:fixture:50'],
];
for (const [bin, args, expected] of commands) {
  const result = spawnSync(bin, args, { encoding: 'utf8' });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    process.stderr.write(result.stderr);
    process.exit(result.status || 1);
  }
  assert.equal(result.stdout.trim(), expected);
  console.log(expected);
}
`,
    },
    proposals: [
      plan([file('automation.py', python), file('automation.ps1', powershell)]),
      plan([file('settings.json', '{"name":"fixture","timeout_ms":50}\n')]),
      plan([file('settings.yaml', 'name: fixture\ntimeout_ms: 50\n')]),
    ],
    testCommand: 'node verify.cjs',
    baselineFailure: /python_fixture_stub/,
  };
}

module.exports = { automationSpec };

if (require.main === module) {
  test('Python and PowerShell: real sandbox runs recover malformed JSON and YAML cumulatively', async () => {
    const { out, proposals } = await runLiveFixture(automationSpec());
    assert.equal(out.status, 'accepted');
    assert.equal(out.task.mode, 'live');
    assert.equal(out.iterations.length, 3);
    assert.equal(testEvidence(out, 1).exitCode, 1);
    assert.equal(testEvidence(out, 2).exitCode, 1);
    assert.equal(testEvidence(out, 3).exitCode, 0);
    assert.match(testEvidence(out, 1).summary, /JSONDecodeError/);
    assert.match(testEvidence(out, 2).summary, /invalid_yaml_config/);
    assert.match(testEvidence(out, 3).summary, /PY:fixture:50[\r\n]+PS:fixture:50/);
    const staticEvidence = out.iterations.map((iteration) => iteration.verdict.evidence.find((event) => event.kind === 'static')?.summary || '');
    assert.match(staticEvidence[0], /applied 2 file\(s\) cumulatively:.*automation\.py.*automation\.ps1/);
    assert.match(staticEvidence[1], /applied 3 file\(s\) cumulatively:.*settings\.json/);
    assert.match(staticEvidence[2], /applied 4 file\(s\) cumulatively:.*settings\.yaml/);
    assert.equal(proposals.length, 3);
    for (const name of ['automation.py', 'automation.ps1', 'settings.json', 'settings.yaml']) {
      assert.ok(proposals[0].context.includes(name), 'missing relevant file: ' + name);
    }
    assert.match(proposals[2].context, /CUMULATIVE PATCH STATE/);
  });
}
