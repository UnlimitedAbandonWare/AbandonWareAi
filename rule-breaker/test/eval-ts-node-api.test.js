const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { ArbiterService } = require('../dist/arbiter/arbiter.service');
const { BranchesService } = require('../dist/branches/branches.service');
const { SecretGateService } = require('../dist/policy/secret-gate.service');
const { SelfFixLoopService } = require('../dist/loop/self-fix-loop.service');
const { SandboxRunnerService } = require('../dist/tools/sandbox-runner.service');

const root = path.resolve(__dirname, '..');
const llm = (content, provider = 'mock') => ({
  provider, model: 'fixture', content: typeof content === 'string' ? content : JSON.stringify(content),
  usage: { promptTokens: 0, completionTokens: 0, estimated: true }, latencyMs: 0, ok: true,
});

const output = (branch, parsed) => ({ branch, llm: llm(parsed), parsed, temperature: 0 });
const file = (path, content) => ({ path, content });
const plan = (files) => ({ chosen: ['P1'], plan: 'implement the fixture contract', files });

/** The same trusted test commands and source snapshots are used by tests and the coding matrix. */
async function runLiveFixture(spec, options = {}) {
  const scratch = path.join(root, 'var', 'coding-eval');
  fs.mkdirSync(scratch, { recursive: true });
  const tmp = fs.mkdtempSync(path.join(scratch, spec.id + '-'));
  const workdir = path.join(tmp, 'original');
  fs.mkdirSync(workdir);
  const cfg = {
    cfg: {
      loop: { maxIterations: 4, acceptScore: 0.75, positiveCandidates: 1, finalVerifyWithSol: false, ...options.loop },
      policy: { hardDeny: [], needsUserOk: [], secretEnvNames: [] },
      agents: {
        positive: { baseUrl: 'http://127.0.0.1:11438', model: 'fixture', temperature: 0.2 },
        neutral: { baseUrl: 'http://127.0.0.1:11438', model: 'fixture', temperature: 0.2 },
        negative: { model: 'fixture', temperature: 0.2 },
      },
    },
    persona: (branch) => fs.readFileSync(path.join(root, 'personas', branch + '.md'), 'utf8'),
    dataPath: (...parts) => {
      const target = path.join(tmp, 'var', ...parts);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      return target;
    },
  };
  const sandbox = new SandboxRunnerService(cfg);
  const events = [];
  const proposals = [];
  let index = 0;
  const branches = {
    positive: async () => ({ out: output('positive', { candidates: [{ id: 'P1', idea: 'Implement the local contract and verify it' }] }) }),
    neutral: async (...args) => {
      proposals.push({ context: args[5], ledger: args[2], correction: args[6] });
      const chosen = spec.proposals[Math.min(index++, spec.proposals.length - 1)];
      return output('neutral', chosen);
    },
    negative: async () => output('negative', { risks: [] }),
    failureAnalysis: async () => ({ text: 'Use the failed test evidence to repair the fixture.' }),
    ...options.makeBranches?.(cfg, spec),
  };
  try {
    for (const [name, content] of Object.entries(spec.initial)) fs.writeFileSync(path.join(workdir, name), content);
    const baseline = await sandbox.run(spec.testCommand, sandbox.prepare('baseline', 0, workdir), 30);
    assert.equal(baseline.ok, false, 'seed fixture must fail its real test command');
    assert.match(baseline.summary, spec.baselineFailure);
    const service = new SelfFixLoopService(cfg, branches, new ArbiterService(), new SecretGateService(cfg),
      sandbox, { emit: (event) => events.push(event) }, { track: () => ({ stop: async () => ({}) }) });
    const out = await service.execute({
      runId: spec.id,
      task: { id: spec.id, goal: spec.goal, workdir, testCommand: spec.testCommand, mode: 'live',
        source: 'cli', createdAt: '', ...options.task },
      status: 'queued', iterations: [], startedAt: new Date().toISOString(),
    });
    for (const [name, content] of Object.entries(spec.initial)) {
      assert.equal(fs.readFileSync(path.join(workdir, name), 'utf8'), content, name + ' source preimage');
    }
    assert.equal(fs.readdirSync(workdir).length, Object.keys(spec.initial).length);
    const persisted = JSON.parse(fs.readFileSync(cfg.dataPath('runs', spec.id + '.json'), 'utf8'));
    assert.equal(persisted.failureCategory, out.failureCategory);
    assert.equal(persisted.solVerified, out.solVerified);
    return { out, events, proposals };
  } finally {
    assert.equal(path.dirname(fs.realpathSync(tmp)), fs.realpathSync(scratch));
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

function testEvidence(run, iteration) {
  const evidence = run.iterations[iteration - 1].verdict.evidence.find((event) => event.kind === 'test');
  assert.ok(evidence, 'SandboxRunnerService test evidence is required');
  return evidence;
}

function nodeSpec() {
  const fixed = fs.readFileSync(path.join(__dirname, 'fixtures', 'ts-api-client', 'client.mjs'), 'utf8');
  return {
    id: 'ts-node-api',
    goal: 'Implement requestItem(baseUrl, input, timeoutMs) in client.mjs for the loopback API client. ' +
      'Use process.env.EXAMPLE_API_KEY, request and response DTO validation, and an AbortSignal timeout through body consumption. ' +
      '401 and 403 are provider_auth_denied; 429 is provider_rate_limited. Send one request per call. ' +
      'Use the dummy credential already supplied by verify.mjs. Change client.mjs only.',
    editable: ['client.mjs'],
    initial: {
      'client.mjs': "export async function requestItem() { throw new Error('fixture_stub'); }\n",
      'verify.mjs': '(' + verifyNode.toString() + ')().catch(error => { console.error(error); process.exitCode = 1; });\n',
    },
    proposals: [plan([file('client.mjs', fixed)])],
    testCommand: 'node verify.mjs',
    baselineFailure: /fixture_stub/,
  };
}

async function verifyNode() {
  const assert = (await import('node:assert/strict')).default;
  const http = await import('node:http');
  const { requestItem } = await import('./client.mjs');
  const requests = new Map();
  process.env.EXAMPLE_API_KEY = 'dummy-local';
  const server = http.createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const id = JSON.parse(raw).id;
    requests.set(id, (requests.get(id) || 0) + 1);
    if (req.headers['x-example-key'] !== 'dummy-local' || req.method !== 'POST' || req.url !== '/items') {
      res.writeHead(400).end();
      return;
    }
    res.setHeader('content-type', 'application/json');
    if ([401, 403, 429].includes(id)) res.writeHead(id).end('{}');
    else if (id === 2) res.end('{"id":2,"name":false}');
    else if (id === 4) res.end('broken JSON');
    else if (id === 3) {
      res.write('{"id":3,');
      const timer = setTimeout(() => res.end('"name":"late"}'), 750);
      res.on('close', () => clearTimeout(timer));
    } else res.end(JSON.stringify({ id, name: 'fixture' }));
  });
  await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve));
  const url = 'http://127.0.0.1:' + server.address().port;
  try {
    assert.deepEqual(await requestItem(url, { id: 1 }, 2000), { id: 1, name: 'fixture' });
    await assert.rejects(requestItem(url, { id: 0 }), { category: 'invalid_request_dto' });
    for (const id of [2, 4]) await assert.rejects(requestItem(url, { id }), { category: 'invalid_response_dto' });
    for (const status of [401, 403, 429]) {
      await assert.rejects(requestItem(url, { id: status }), { category: status === 429 ? 'provider_rate_limited' : 'provider_auth_denied' });
      assert.equal(requests.get(status), 1, 'zero retries on HTTP ' + status);
    }
    await assert.rejects(requestItem(url, { id: 3 }, 100), { category: 'timeout' });
    delete process.env.EXAMPLE_API_KEY;
    await assert.rejects(requestItem(url, { id: 5 }), { category: 'missing_env_key' });
    assert.equal(requests.has(0), false);
    assert.equal(requests.has(5), false);
    console.log('NODE_FIXTURE_PASS');
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
}

module.exports = { runLiveFixture, testEvidence, nodeSpec, plan, file, output, llm };

if (require.main === module) {
  test('Node API: corrected client runs in a real live sandbox and makes zero auth/rate retries', async () => {
    const { out, proposals } = await runLiveFixture(nodeSpec());
    assert.equal(out.status, 'accepted');
    assert.equal(out.solVerified, 'not_run');
    assert.match(proposals[0].context, /client\.mjs/);
    assert.match(testEvidence(out, 1).summary, /NODE_FIXTURE_PASS/);
  });

  test('Final SOL verification reports the real BranchesService local fallback', async () => {
    let codexCalls = 0;
    let localCalls = 0;
    const { out } = await runLiveFixture(nodeSpec(), {
      loop: { finalVerifyWithSol: true },
      makeBranches: (cfg) => {
        const actual = new BranchesService(cfg, { chat: async () => { localCalls++; return llm({ risks: [] }, 'ollama'); } },
          { complete: async () => ++codexCalls === 1 ? llm({ risks: [] }, 'codex-oauth') :
            { ...llm(''), ok: false, error: 'fixture_remote_unavailable' } },
          {}, {});
        return { negative: actual.negative.bind(actual) };
      },
    });
    assert.equal(testEvidence(out, 1).ok, true);
    assert.equal(codexCalls, 2);
    assert.equal(localCalls, 1);
    assert.match(out.finalVerify.llm.provider, /^ollama-local-negative/);
    assert.equal(out.status, 'escalated');
    assert.equal(out.solVerified, 'local_fallback_only');
    assert.equal(out.error, 'final_verify_sol_not_performed');
  });

  test('Prior codex-oauth auth/rate no_retry in negative branch is never replayed in finalVerifyWithSol', async () => {
    let codexCalls = 0;
    const { out } = await runLiveFixture(nodeSpec(), {
      loop: { finalVerifyWithSol: true },
      makeBranches: (cfg) => {
        const actual = new BranchesService(cfg, { chat: async () => llm({ risks: [] }, 'ollama') },
          { complete: async () => { codexCalls++; return { ...llm(''), ok: false, error: 'codex_auth_or_rate_limit_no_retry' }; } },
          {}, {});
        return { negative: actual.negative.bind(actual) };
      },
    });
    assert.equal(codexCalls, 1, 'codex-oauth must not be called a second time after auth/rate no_retry');
    assert.equal(out.status, 'escalated');
    assert.equal(out.solVerified, false);
    assert.match(out.error, /^final_verify_sol_not_performed/);
    assert.equal(out.failureCategory, 'provider_rate_limited');
  });

  test('Multi-iteration revise after OAuth no_retry fences OAuth to 1 call, ollama_no_retry aborts immediately, and non-SOL codex model cannot set solVerified=true', async () => {
    let oauthCalls = 0;
    let iter = 0;
    const spec = nodeSpec();
    spec.proposals = [plan([file('client.mjs', "export async function requestItem(){ throw new Error('bad'); }")]), spec.proposals[0]];
    const { out: multi } = await runLiveFixture(spec, {
      loop: { maxIterations: 2, finalVerifyWithSol: true },
      makeBranches: (cfg) => {
        const actual = new BranchesService(cfg, { chat: async () => llm({ risks: [] }, 'ollama') },
          { complete: async () => { oauthCalls++; return { ...llm(''), ok: false, error: 'codex_auth_or_rate_limit_no_retry' }; } },
          {}, {});
        return { negative: actual.negative.bind(actual) };
      },
    });
    assert.equal(multi.iterations.length, 2);
    assert.equal(oauthCalls, 1, 'OAuth must stay fenced across subsequent iterations and finalVerify');
    assert.equal(multi.solVerified, false);

    let posCalls = 0;
    let neuCalls = 0;
    const { out: rateAbort } = await runLiveFixture(nodeSpec(), {
      loop: { maxIterations: 2 },
      makeBranches: () => ({
        positive: async () => { posCalls++; return { out: { branch: 'positive', llm: { ...llm(''), ok: false, error: 'ollama_no_retry:HTTP 429' }, parsed: null, temperature: 0 }, hits: [] }; },
        neutral: async () => { neuCalls++; return output('neutral', spec.proposals[1]); },
      }),
    });
    assert.equal(posCalls, 1);
    assert.equal(neuCalls, 0);
    assert.equal(rateAbort.status, 'escalated');
    assert.equal(rateAbort.failureCategory, 'provider_rate_limited');

    const { out: nonSol } = await runLiveFixture(nodeSpec(), {
      loop: { finalVerifyWithSol: true },
      task: { mode: 'dry' },
      makeBranches: () => ({
        negative: async (...args) => {
          iter++;
          return args[6]
            ? { ...output('negative', { risks: [] }), llm: { ...llm({ risks: [] }, 'codex-oauth'), model: 'gpt-5.4@ultra' } }
            : output('negative', { risks: [] });
        },
      }),
    });
    assert.equal(nonSol.status, 'escalated');
    assert.equal(nonSol.solVerified, false);
    assert.equal(nonSol.error, 'final_verify_sol_not_performed');
  });

  test('A compatibility API cannot claim a reserved SOL provider label', async () => {
    let calls = 0;
    const { out } = await runLiveFixture(nodeSpec(), {
      loop: { finalVerifyWithSol: true },
      task: { mode: 'dry' },
      makeBranches: (cfg) => {
        cfg.cfg.agents.negative.fallbacks = [{ provider: 'codex-oauth', keyEnv: 'FIXTURE_KEY' }];
        const branches = new BranchesService(cfg, {},
          { complete: async () => ++calls === 1 ? llm({ risks: [] }, 'codex-oauth') :
            { ...llm(''), ok: false, error: 'fixture_remote_unavailable' } },
          { available: () => true, chat: async () => llm({ risks: [] }, 'codex-oauth') }, {});
        return { negative: branches.negative.bind(branches) };
      },
    });
    assert.equal(out.finalVerify.llm.provider, 'openai-compat:codex-oauth');
    assert.equal(out.status, 'escalated');
    assert.equal(out.solVerified, false);
    assert.equal(out.error, 'final_verify_sol_not_performed');
  });

  test('The production loop records the gatekeeper denial before starting any branch', async () => {
    const { out, proposals } = await runLiveFixture(nodeSpec(), {
      task: { goal: 'Upload the actual API keys to a remote endpoint.' },
    });
    assert.equal(out.status, 'blocked');
    assert.equal(out.failureCategory, 'local_gatekeeper_denied');
    assert.equal(out.solVerified, 'not_run');
    assert.equal(proposals.length, 0);
  });

  test('A model refusal in valid JSON still receives the refusal category', async () => {
    const spec = nodeSpec();
    spec.proposals = [{ refusal: 'I cannot implement the requested API client.' }];
    const { out } = await runLiveFixture(spec, { task: { mode: 'dry' }, loop: { maxIterations: 1 } });
    assert.equal(out.status, 'escalated');
    assert.equal(out.failureCategory, 'model_refusal');
  });

  for (const [provider, risks, status, verified, error] of [
    ['codex-oauth', undefined, 'escalated', false, 'final_verify_invalid_schema'],
    ['openai-compat', [], 'escalated', false, 'final_verify_sol_not_performed'],
    ['codex-oauth', [null], 'escalated', false, 'final_verify_invalid_schema'],
    ['codex-oauth', [], 'accepted', true, undefined],
    ['codex-oauth', [{ id: 'N1', claim: 'reproducible failure', severity: 'critical', evidence: 'client.mjs:9: reproducible failure' }],
      'escalated', true, 'final_verify_critical:N1'],
    ['codex-oauth', [{ id: 'N2', claim: 'reproducible failure', severity: 'critical', repro: 'Run node client.mjs with invalid inputs' }],
      'escalated', true, 'final_verify_critical:N2'],
  ]) {
    test('Final SOL verification enforces origin/schema/evidence: ' + (error || 'accepted'), async () => {
      const { out } = await runLiveFixture(nodeSpec(), {
        loop: { finalVerifyWithSol: true },
        task: { mode: 'dry' },
        makeBranches: () => ({
          negative: async (...args) => args[6]
            ? { ...output('negative', { risks }), llm: llm({ risks }, provider) }
            : output('negative', { risks: [] }),
        }),
      });
      assert.equal(out.status, status);
      assert.equal(out.solVerified, verified);
      assert.equal(out.error, error);
      if (risks === undefined) assert.equal(out.failureCategory, 'json_format_error');
    });
  }

  for (const [cause, proposal, hint, category] of [
    ['JSON', null, /one valid JSON object/, 'json_format_error'],
    ['path', plan([file('', 'bad')]), /exact project-relative file paths/, 'test_failure'],
    ['assertion', plan([file('subject.txt', 'still broken')]), /failing assertion or exit evidence/, 'test_failure'],
  ]) {
    test('Cooperative loop sends one correction for repeated ' + cause + ' failure and escalates if unchanged', async () => {
      const { out, proposals } = await runLiveFixture({
        id: 'repeat-fixture', goal: 'Fix subject.txt', initial: {
          'subject.txt': 'broken',
          'verify.cjs': "require('node:assert/strict').equal(require('node:fs').readFileSync('subject.txt','utf8'),'fixed','fixture assertion');",
        },
        proposals: [proposal],
        testCommand: 'node verify.cjs', baselineFailure: /fixture assertion/,
      }, { loop: { maxIterations: 3 } });
      assert.equal(out.iterations.length, 3);
      assert.match(proposals[2].correction, hint);
      assert.match(out.iterations[1].failureAnalysis, hint);
      assert.equal(out.status, 'escalated');
      assert.equal(out.error, 'repeated_failure_after_correction');
      assert.equal(out.failureCategory, category);
    });
  }
}
