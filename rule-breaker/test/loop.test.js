// node --test test/loop.test.js  (runs against dist/; `npm run build` first)
// devin-oa-03: sol-01 ARCH-04 (iteration continuity), ARCH-05 (ledger risk-state transitions + compression), ARCH-06 loop-side run budget.
const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const fs = require('fs');
const os = require('os');
process.env.RB_ROOT = path.resolve(__dirname, '..');
const { SelfFixLoopService } = require('../dist/loop/self-fix-loop.service');

const llm = () => ({ provider: 'mock', model: 'm', content: '{}', usage: { promptTokens: 0, completionTokens: 0, estimated: true }, latencyMs: 1, ok: true });
const brOut = (branch, parsed) => ({ branch, llm: llm(), temperature: 0, parsed });
const verdict = (decision, confirmed = []) => ({ iteration: 1, decision, score: 0.5, rationale: [], evidence: [], confirmedRisks: confirmed, discountedRisks: [], failureCauses: [] });

function mkCfg(loop = {}) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-loop-'));
  return {
    cfg: {
      loop: { maxIterations: 4, acceptScore: 0.75, finalVerifyWithSol: false, positiveCandidates: 3, ...loop },
      agents: { positive: {}, negative: {}, neutral: {} },
      policy: { hardDeny: [], needsUserOk: [], secretEnvNames: [] },
    },
    dataPath: (...p) => { const f = path.join(tmp, ...p); fs.mkdirSync(path.dirname(f), { recursive: true }); return f; },
    persona: () => '',
  };
}
const gate = { evaluate: () => ({ sensitive: false, localOnly: false, allowed: true, needsUserOk: false, reasons: [], redactedGoal: 'g' }), checkCommand: () => ({ ok: true }), redact: (t) => ({ text: t }) };
const metrics = () => { const events = []; return { events, emit(e) { events.push(e); } }; };
const gpu = { track: () => ({ stop: async () => ({}) }) };
const mkRun = () => ({ runId: 'r1', task: { id: 't1', goal: 'g', workdir: '/w', testCommand: 'npm test', mode: 'live', source: 'cli', createdAt: '' }, status: 'queued', iterations: [], startedAt: new Date().toISOString() });

test('ARCH-04: iteration N continues on cumulative fixes, not the original workdir', async () => {
  const appliedCalls = []; const neutralFiles = [];
  const sandbox = {
    prepare: (runId, n, wd) => `iter-${n}`,
    apply: (dir, files) => { appliedCalls.push(files.map((f) => f.path).sort()); return files.map((f) => f.path); },
    run: async () => ({ kind: 'test', ok: false, exitCode: 1, summary: 'fail' }),
  };
  const neutrals = [
    { chosen: ['P1'], plan: 'fix A', files: [{ path: 'A.ts', content: 'A1' }] },
    { chosen: ['P1'], plan: 'fix B', files: [{ path: 'B.ts', content: 'B1' }] },
    { chosen: ['P1'], plan: 'done', files: [{ path: 'B.ts', content: 'B2' }] },
  ];
  let ni = 0;
  const br = {
    positive: async () => ({ out: brOut('positive', { candidates: [{ id: 'P1', idea: 'x' }] }), hits: [] }),
    neutral: async (t, g, i, p, neg, files) => { neutralFiles.push(files); return brOut('neutral', neutrals[ni++]); },
    negative: async () => brOut('negative', { risks: [] }),
    failureAnalysis: async () => ({ text: 'analysis', llm: llm() }),
  };
  const decisions = ['revise', 'revise', 'accept']; let di = 0;
  const arb = { judge: () => ({ ...verdict(decisions[di++]), iteration: di }) };
  const svc = new SelfFixLoopService(mkCfg(), br, arb, gate, sandbox, metrics(), gpu);
  const out = await svc.execute(mkRun());
  assert.strictEqual(out.status, 'accepted');
  assert.deepStrictEqual(appliedCalls[0], ['A.ts']);
  assert.deepStrictEqual(appliedCalls[1], ['A.ts', 'B.ts'], 'iter2 must re-apply iter1 fix plus iter2 fix');
  assert.deepStrictEqual(appliedCalls[2], ['A.ts', 'B.ts'], 'iter3 keeps both (B at latest content)');
  assert.ok(neutralFiles[1].includes('A1'), 'iter2 neutral prompt must show cumulative A.ts content');
});

test('ARCH-05: ledger tracks risk states open->addressed->verified and compresses old analyses', () => {
  const { riskStates, compressIters } = require('../dist/loop/ledger');
  const iters = [
    { n: 1, negative: brOut('negative', { risks: [{ id: 'N1', claim: 'c', severity: 'high', evidence: 'e' }] }), verdict: verdict('revise', ['N1']), failureAnalysis: 'A'.repeat(400) },
    { n: 2, neutral: brOut('neutral', { chosen: [], plan: 'p', addressedRisks: ['N1'] }), negative: brOut('negative', { risks: [{ id: 'N2', claim: 'c2', severity: 'med', evidence: 'e2' }] }), verdict: verdict('revise', ['N2']), failureAnalysis: 'A'.repeat(400) },
    { n: 3, neutral: brOut('neutral', { chosen: [], plan: 'p' }), negative: brOut('negative', { risks: [] }), verdict: verdict('revise', []), failureAnalysis: 'C'.repeat(400) },
    { n: 4, neutral: brOut('neutral', { chosen: [], plan: 'p' }), negative: brOut('negative', { risks: [] }), verdict: verdict('revise', []), failureAnalysis: 'D'.repeat(400) },
  ];
  const states = Object.fromEntries(riskStates(iters).map((s) => [s.id, s.state]));
  assert.strictEqual(states.N1, 'verified', 'N1 addressed then not re-confirmed must be verified');
  assert.strictEqual(states.N2, 'open', 'N2 still confirmed must stay open');

  const comp = compressIters(iters, 2);
  assert.ok(comp !== iters && comp[0] !== iters[0], 'compressIters must return copies, never mutate the record');
  assert.strictEqual(iters[0].failureAnalysis.length, 400, 'original record keeps full analysis');
  assert.ok(comp[0].failureAnalysis.length < 200 && comp[0].failureAnalysis.includes('compressed'), 'oldest analysis compressed');
  assert.strictEqual(comp[1].failureAnalysis, '(repeat of iter 1 analysis)', 'identical repeat deduped');
  assert.strictEqual(comp[2].failureAnalysis, 'C'.repeat(400), 'recent analyses kept in full');
  assert.ok(comp[3].failureAnalysis.includes('riskStates:'), 'prompt ledger carries the transition line');
  assert.ok(comp[3].failureAnalysis.includes('N1=verified') && comp[3].failureAnalysis.includes('N2=open'));
});

test('ARCH-06: whole-run wall-clock budget ends the loop with escalate', async () => {
  const slow = (ms, v) => new Promise((r) => setTimeout(() => r(v), ms));
  const br = {
    positive: () => slow(300, { out: brOut('positive', { candidates: [] }), hits: [] }),
    neutral: () => slow(300, brOut('neutral', { chosen: [], plan: 'p' })),
    negative: () => slow(300, brOut('negative', { risks: [] })),
    failureAnalysis: () => slow(300, { text: 'x', llm: llm() }),
  };
  const sandbox = { prepare: () => 'iter-1', apply: () => [], run: async () => ({ kind: 'test', ok: true, exitCode: 0, summary: 'ok' }) };
  const arb = { judge: () => verdict('revise') };
  const svc = new SelfFixLoopService(mkCfg({ runBudgetMs: 80 }), br, arb, gate, sandbox, metrics(), gpu);
  const out = await svc.execute(mkRun());
  assert.strictEqual(out.status, 'escalated');
  assert.match(out.error || '', /budget/i);
});

for (const stage of ['positive', 'final', 'permission']) {
  test(`ARCH-06: ${stage} deadline always escalates with a budget reason`, async () => {
    const pending = () => new Promise(() => {});
    let prepares = 0;
    const br = {
      positive: async () => ({ out: brOut('positive', { candidates: [] }), hits: [] }),
      neutral: async () => brOut('neutral', { chosen: [], plan: 'p' }),
      negative: async () => brOut('negative', { risks: [] }),
      localPermissionOpinion: pending,
    };
    if (stage === 'positive') br.positive = pending;
    if (stage === 'final') br.negative = (...args) => args[6] ? pending() : Promise.resolve(brOut('negative', { risks: [] }));
    const budgetGate = stage === 'permission' ? {
      ...gate, evaluate: () => ({ ...gate.evaluate(), sensitive: true, localOnly: true }),
    } : gate;
    const sandbox = {
      prepare: () => { prepares++; return 'iter-1'; }, apply: () => [],
      run: async () => ({ kind: 'test', ok: true, exitCode: 0, summary: 'ok' }),
    };
    const arb = { judge: () => verdict(stage === 'positive' ? 'escalate' : 'accept') };
    const svc = new SelfFixLoopService(mkCfg({ runBudgetMs: 80, finalVerifyWithSol: stage === 'final' }), br, arb, budgetGate, sandbox, metrics(), gpu);
    const run = mkRun(); run.task.maxIterations = 1;
    const out = await svc.execute(run);
    assert.strictEqual(out.status, 'escalated');
    assert.match(out.error || '', /run_budget_exceeded/);
    if (stage !== 'final') assert.strictEqual(prepares, 0, 'no sandbox work after deadline');
  });
}

test('ARCH-05: missing or failed critique cannot verify an addressed risk', () => {
  const { riskStates } = require('../dist/loop/ledger');
  for (const negative of [undefined, brOut('negative', null), { ...brOut('negative', { risks: [] }), llm: { ...llm(), ok: false } }]) {
    const iters = [
      { n: 1, negative: brOut('negative', { risks: [{ id: 'N1', severity: 'high', evidence: 'file.ts:1' }] }), verdict: verdict('revise', ['N1']) },
      { n: 2, neutral: brOut('neutral', { chosen: [], plan: 'fix', addressedRisks: ['N1'] }), negative, verdict: verdict('escalate') },
    ];
    assert.strictEqual(riskStates(iters)[0].state, 'addressed', 'absence of critique is not verification');
    iters.push({ n: 3, negative: brOut('negative', { risks: [] }), verdict: verdict('accept') });
    assert.strictEqual(riskStates(iters)[0].state, 'verified');
    iters.push({ n: 4, negative: brOut('negative', { risks: [{ id: 'N1', severity: 'high', evidence: 'file.ts:2' }] }), verdict: verdict('revise', ['N1']) });
    assert.strictEqual(riskStates(iters)[0].state, 'open', 'fresh counterevidence reopens the risk');
  }
});

test('ARCH-05: risk transitions survive the actual prompt ledger truncation', () => {
  const { compressIters } = require('../dist/loop/ledger');
  const { ledger } = require('../dist/branches/branches.service');
  const iters = [{ n: 1, negative: brOut('negative', { risks: [{ id: 'N1', severity: 'high', evidence: 'file.ts:1' }] }), verdict: verdict('revise', ['N1']), failureAnalysis: 'A'.repeat(900) }];
  assert.match(ledger(compressIters(iters)), /N1=open/);
  assert.strictEqual(iters[0].failureAnalysis.length, 900, 'persisted analysis is unchanged');
});

for (const result of ['failed', 'unparsed', 'ok']) {
  test(`ARCH-01: configured final verification must complete successfully (${result})`, async () => {
    const final = brOut('negative', result === 'unparsed' ? null : { risks: [] });
    if (result === 'failed') final.llm.ok = false;
    const br = {
      positive: async () => ({ out: brOut('positive', { candidates: [] }), hits: [] }),
      neutral: async () => brOut('neutral', { chosen: [], plan: 'p' }),
      negative: async (...args) => args[6] ? final : brOut('negative', { risks: [] }),
    };
    const run = mkRun(); run.task.mode = 'dry';
    const svc = new SelfFixLoopService(mkCfg({ finalVerifyWithSol: true }), br, { judge: () => verdict('accept') }, gate, {}, metrics(), gpu);
    const out = await svc.execute(run);
    assert.strictEqual(out.status, result === 'ok' ? 'accepted' : 'escalated');
    if (result !== 'ok') assert.strictEqual(out.error, 'final_verify_unavailable');
  });
}

test('NO-RETRY-429: OAuth error followed by local negative fallback HTTP 429 escalates immediately without calling failureAnalysis or iter 2', async () => {
  const { BranchesService } = require('../dist/branches/branches.service');
  let codexCalls = 0;
  let localNegCalls = 0;
  let failureAnalysisCalls = 0;
  let positiveCalls = 0;
  const brCfg = {
    cfg: {
      agents: {
        positive: { provider: 'ollama', baseUrl: 'http://127.0.0.1:11437', model: 'm-pos', temperature: 0.8, topP: 0.9, numCtx: 4096, webSearch: false },
        neutral: { provider: 'ollama', baseUrl: 'http://127.0.0.1:11438', model: 'm-neu', temperature: 0.2, topP: 0.9, numCtx: 4096 },
        negative: { provider: 'codex-oauth', model: 'gpt-6.2-sol', reasoningEffort: 'ultra', temperature: 0.2, fallbacks: [] },
      },
      loop: { positiveCandidates: 1 },
      policy: { secretEnvNames: [] },
    },
    persona: (b) => `persona:${b}`,
    dataPath: (...p) => path.join(os.tmpdir(), ...p),
  };
  const realBranches = new BranchesService(
    brCfg,
    {
      chat: async () => {
        localNegCalls++;
        return { provider: 'ollama', model: 'm-neu', content: '', usage: { promptTokens: 0, completionTokens: 0, estimated: true }, latencyMs: 1, ok: false, error: 'ollama_no_retry:http_429' };
      },
    },
    {
      complete: async () => {
        codexCalls++;
        return { provider: 'codex-oauth', model: 'gpt-6.2-sol@ultra', content: '', usage: { promptTokens: 0, completionTokens: 0, estimated: true }, latencyMs: 1, ok: false, error: 'codex_exec_failed:exit_1' };
      },
    },
    { available: () => false, chat: async () => llm() },
    { search: async () => [] },
  );
  const br = {
    positive: async () => { positiveCalls++; return { out: brOut('positive', { candidates: [{ id: 'P1', idea: 'x' }] }), hits: [] }; },
    neutral: async () => brOut('neutral', { chosen: ['P1'], plan: 'p' }),
    negative: (...args) => realBranches.negative(...args),
    failureAnalysis: async () => { failureAnalysisCalls++; return { text: 'should_not_run', llm: llm() }; },
  };
  const run = mkRun();
  run.task.mode = 'dry';
  run.task.maxIterations = 2;
  const svc = new SelfFixLoopService(mkCfg({ maxIterations: 2, finalVerifyWithSol: true }), br, { judge: () => verdict('revise') }, gate, {}, metrics(), gpu);
  const out = await svc.execute(run);
  assert.strictEqual(out.status, 'escalated');
  assert.match(out.error || '', /\bollama_no_retry:http_429\b/);
  assert.match(out.error || '', /remote_failed:codex_exec_failed:exit_1/);
  assert.strictEqual(codexCalls, 1, 'OAuth called once');
  assert.strictEqual(localNegCalls, 1, 'local negative fallback called once on HTTP 429');
  assert.strictEqual(failureAnalysisCalls, 0, 'failureAnalysis must not be called after HTTP 429');
  assert.strictEqual(positiveCalls, 1, 'iteration 2 must not start after HTTP 429');
  assert.strictEqual(out.failureCategory, 'provider_rate_limited');
});

test('SOL-62-MODEL-GUARD: finalVerify accepts gpt-6.2-sol only and escalates non-6.2 codex-oauth models', async () => {
  for (const [model, expectedStatus, expectedSolVerified] of [
    ['gpt-5.4@ultra', 'escalated', false],
    ['gpt-6.1-sol@ultra', 'escalated', false],
    ['gpt-6.2-sol@ultra', 'accepted', true],
  ]) {
    const final = {
      branch: 'negative',
      temperature: 0.2,
      parsed: { risks: [] },
      llm: { provider: 'codex-oauth', model, content: '{"risks":[]}', usage: { promptTokens: 1, completionTokens: 1, estimated: false }, latencyMs: 1, ok: true },
    };
    const br = {
      positive: async () => ({ out: brOut('positive', { candidates: [] }), hits: [] }),
      neutral: async () => brOut('neutral', { chosen: [], plan: 'p' }),
      negative: async (...args) => args[6] ? final : brOut('negative', { risks: [] }),
    };
    const run = mkRun();
    run.task.mode = 'dry';
    const svc = new SelfFixLoopService(mkCfg({ finalVerifyWithSol: true }), br, { judge: () => verdict('accept') }, gate, {}, metrics(), gpu);
    const out = await svc.execute(run);
    assert.strictEqual(out.status, expectedStatus, `model=${model}`);
    assert.strictEqual(out.solVerified, expectedSolVerified, `model=${model}`);
    if (!expectedSolVerified) assert.strictEqual(out.error, 'final_verify_sol_not_performed', `model=${model}`);
  }
});
