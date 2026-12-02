const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');

process.env.RB_ROOT = path.resolve(__dirname, '..');
const { SecretGateService } = require('../dist/policy/secret-gate.service');
const { LocalGatekeeper } = require('../dist/policy/local-gatekeeper');
const { RbConfigService } = require('../dist/config/rb-config.service');

const cfg = new RbConfigService();
const gate = new SecretGateService(cfg);
const localKeeper = new LocalGatekeeper(gate);

test('policy: (a) wipes database passwords, credentials, and tokens aggressively', () => {
  const sample = [
    'spring.datasource.password=superSecretPassword123',
    'spring.data.neo4j.password="neo4jPass!"',
    'redis://default:mypassword999@localhost:6379',
    'mysql://root:toorPassword@127.0.0.1:3306/lms',
    '{"password": "plainJsonPassword456"}',
    'Bearer ya29.a0ARrdaM-dummy-bearer-token-here',
    'sk-1234567890abcdef1234567890abcdef',
    'AIzaSyDummyGoogleKey1234567890abcdefg',
  ].join('\n');

  const { text, hits } = gate.redact(sample);
  assert.ok(!text.includes('superSecretPassword123'), 'spring datasource password must be wiped');
  assert.ok(!text.includes('neo4jPass!'), 'neo4j password must be wiped');
  assert.ok(!text.includes('mypassword999'), 'redis password must be wiped');
  assert.ok(!text.includes('toorPassword'), 'mysql credentials must be wiped');
  assert.ok(!text.includes('plainJsonPassword456'), 'json password must be wiped');
  assert.ok(!text.includes('ya29.a0ARrdaM-dummy-bearer-token-here'), 'bearer token must be wiped');
  assert.ok(hits.length >= 5, 'must detect multiple credential patterns');
});

test('policy: (b) redacts process.env secret values', () => {
  process.env.DB_PASSWORD = 'verySecretEnvPasswordValue987';
  const sample = 'Connecting using DB password verySecretEnvPasswordValue987 now.';
  const { text, hits } = gate.redact(sample);
  assert.ok(!text.includes('verySecretEnvPasswordValue987'), 'env password must be wiped');
  assert.ok(text.includes('[REDACTED:env:DB_PASSWORD]'), 'env name must be masked in replacement');
  assert.ok(hits.includes('env:DB_PASSWORD'));
  delete process.env.DB_PASSWORD;
});

test('policy: (c) sensitive topic enforces localOnly and sensitive flags even without raw secrets', () => {
  const task = {
    id: 't-topic-1',
    goal: 'DB 비밀번호로 마이그레이션 검증 수행',
    context: 'neo4j database credential check in local workspace',
    mode: 'dry',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const decision = gate.evaluate(task);
  assert.strictEqual(decision.sensitive, true, 'must mark sensitive');
  assert.strictEqual(decision.localOnly, true, 'must force localOnly');
  assert.ok(decision.reasons.includes('sensitive_topic'), 'reason must include sensitive_topic');
});

test('policy: (d) hardDeny blocks destructive commands while needsUserOk flags approval', () => {
  const denyTask = {
    id: 't-deny',
    goal: 'Run maintenance then git push to origin main',
    mode: 'live',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const denyDecision = gate.evaluate(denyTask);
  assert.strictEqual(denyDecision.allowed, false, 'git push must be blocked');
  assert.ok(denyDecision.reasons.some((r) => r.startsWith('hard_deny')));

  const askTask = {
    id: 't-ask',
    goal: 'clean records using DELETE FROM audit_logs where old=1',
    mode: 'live',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const askDecision = gate.evaluate(askTask);
  assert.strictEqual(askDecision.needsUserOk, true, 'DELETE FROM requires user ok');
  assert.ok(askDecision.reasons.some((r) => r.startsWith('needs_user_ok')));
});

test('policy: (e) blocks whitespace and casing bypass attempts for hardDeny', () => {
  const bypassCmds = [
    'git   PUSH origin',
    'GIT   push',
    'Drop   TABLE users',
    'STOP-process -Id 1234',
    'taskkill   /F /PID 1234',
  ];
  for (const cmd of bypassCmds) {
    const res = gate.checkCommand(cmd);
    assert.strictEqual(res.ok, false, `Command "${cmd}" must be denied`);
  }
});

test('policy: (f) LocalGatekeeper enforces safe local boundary and wipes passwords', () => {
  const wiped = localKeeper.wipeSecrets('DB password: mySuperSecretPassword123');
  assert.ok(!wiped.includes('mySuperSecretPassword123'));
  assert.ok(wiped.includes('[REDACTED:password_assignment]'));

  const safeTask = {
    id: 't-safe',
    goal: 'DB 비밀번호 마스킹 및 로컬 회귀 테스트',
    context: 'Run local test harness',
    testCommand: 'npm test',
    mode: 'dry',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const { decision, safeForLocal } = localKeeper.evaluateTask(safeTask);
  assert.strictEqual(safeForLocal, true, 'safe local task must be allowed');
  assert.strictEqual(decision.localOnly, true, 'sensitive local task must be localOnly');
});

test('policy: (g) testCommand is scanned for secret patterns (SEC-02)', () => {
  const task = {
    id: 't-tc-secret',
    goal: 'Verify widget render',
    testCommand: 'node -e "console.log(\'sk-RBDEMO012345678901234567890\')"',
    mode: 'dry',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const d = gate.evaluate(task);
  assert.strictEqual(d.sensitive, true, 'secret inside testCommand must mark task sensitive');
  assert.strictEqual(d.localOnly, true, 'secret inside testCommand must force localOnly');
  assert.ok(d.reasons.some((r) => r.startsWith('secret_values_detected')), 'reason must include secret_values_detected');
});

test('policy: (h) bearer token is detected case-insensitively (SEC-03)', () => {
  for (const kw of ['bearer', 'BEARER', 'Bearer']) {
    const { text, hits } = gate.redact(`authorization: ${kw} RBDEMO012345678901234567890`);
    assert.ok(hits.includes('bearer'), `${kw} keyword must be detected`);
    assert.ok(!text.includes('RBDEMO012345678901234567890'), `${kw} token must be wiped`);
  }
});

test('policy: (i) tokenized argv deny covers wrappers, git options, and aliases (SEC-05)', () => {
  const denied = [
    'git.exe push origin main',
    'git -C . push',
    'git -C C:\\repo push --force',
    'spps -Id 1234',
    'kill -Id 1234',
    'cmd /c git push',
    'cmd /c "git -C . push"',
    'powershell -NoProfile -Command "spps -Id 999999"',
  ];
  for (const cmd of denied) {
    const res = gate.checkCommand(cmd);
    assert.strictEqual(res.ok, false, `Command "${cmd}" must be denied`);
  }

  const denyTask = {
    id: 't-deny-argv',
    goal: 'Run checks',
    testCommand: 'git -C . push',
    mode: 'live',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const d = gate.evaluate(denyTask);
  assert.strictEqual(d.allowed, false, 'git -C push in testCommand must be blocked');

  const askTask = {
    id: 't-ask-argv',
    goal: 'Publish package',
    testCommand: 'npm.cmd publish',
    mode: 'live',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const a = gate.evaluate(askTask);
  assert.strictEqual(a.needsUserOk, true, 'npm.cmd publish must flag needsUserOk like npm publish');
});

test('policy: (j) normal test commands stay allowed', () => {
  for (const cmd of ['npm test', 'node --test test\\policy.test.js', 'npx tsc --noEmit']) {
    const res = gate.checkCommand(cmd);
    assert.strictEqual(res.ok, true, `Command "${cmd}" must be allowed`);
  }
  const task = {
    id: 't-safe-cmd',
    goal: 'Run unit tests',
    testCommand: 'npm test',
    mode: 'dry',
    source: 'cli',
    createdAt: new Date().toISOString(),
  };
  const d = gate.evaluate(task);
  assert.strictEqual(d.allowed, true, 'npm test task must be allowed');
  assert.strictEqual(d.needsUserOk, false, 'npm test must not need user ok');
});

test('policy S3: command names require whole tokens rather than prefixes', () => {
  for (const cmd of ['Format-Table', 'git clean-room', 'git pushback', 'spps-report']) {
    assert.strictEqual(gate.checkCommand(cmd).ok, true, `benign distinct command: ${cmd}`);
  }
  const d = gate.evaluate({ id: 'prefix', goal: 'Run checks', testCommand: 'npm publish-report',
    mode: 'dry', source: 'cli', createdAt: '' });
  assert.strictEqual(d.needsUserOk, false);
  for (const cmd of ['format C:', 'git clean -fd', 'spps -Id 999999', 'rm -rf /tmp/fixture']) {
    assert.strictEqual(gate.checkCommand(cmd).ok, false, `configured deny remains: ${cmd}`);
  }
});

test('policy S3: quoted git option values do not hide the subcommand', () => {
  for (const cmd of [
    'git -C "C:\\fixture repo" push',
    'cmd /c git -C "C:\\fixture repo" push',
    'powershell -NoProfile -Command git -C "C:\\fixture repo" push',
    'cmd /c "git -C \'C:\\fixture repo\' push"',
    'powershell -NoProfile -Command "git -C \'C:\\fixture repo\' push"',
  ]) {
    assert.strictEqual(gate.checkCommand(cmd).ok, false, 'quoted option must preserve git push deny');
  }
});

test('policy S3: quoted ordinary arguments are not interpreted as commands', () => {
  for (const cmd of ['node --test "test/Stop-Process fixture.js"', 'node -e "console.log(\'git push\')"']) {
    assert.strictEqual(gate.checkCommand(cmd).ok, true, 'ordinary quoted argument is data');
  }
});
