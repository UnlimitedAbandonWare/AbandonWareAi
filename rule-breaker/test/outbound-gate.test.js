// node --test test/outbound-gate.test.js  (runs against dist/; build first)
// SEC-01: secrets created AFTER the input gate (test output, neutral plan/files, ledger)
// must be re-checked on the completed outbound request before it leaves the PC.
const test = require('node:test');
const assert = require('node:assert');
process.env.RB_ROOT = require('path').resolve(__dirname, '..');
const { BranchesService } = require('../dist/branches/branches.service');

// Synthetic secret that only exists in sandbox test output (never in task.goal).
const SYNTH = 'sk-test-RBDEMO012345678901234567890';

function cfgStub() {
  return {
    cfg: {
      agents: {
        positive: { provider: 'ollama', baseUrl: 'http://127.0.0.1:11437', model: 'm-pos', temperature: 1.0, topP: 0.9, numCtx: 8192, webSearch: true },
        neutral: { provider: 'ollama', baseUrl: 'http://127.0.0.1:11438', model: 'm-neu', temperature: 0.25, topP: 0.9, numCtx: 8192 },
        negative: { provider: 'codex-oauth', model: 'gpt-6.1-sol', reasoningEffort: 'ultra', temperature: 0.2, fallbacks: [{ provider: 'openai-compat', baseUrl: 'http://api.invalid', model: 'm-api', keyEnv: 'RB_FAKE_KEY', temperature: 0.2 }] },
      },
      loop: { positiveCandidates: 3 },
      policy: { secretEnvNames: [] },
      codex: { gateScript: 'nonexistent.ps1', bin: 'codex', timeoutSec: 1 },
    },
    persona: (b) => `persona:${b}`,
    dataPath: (...p) => require('path').join(__dirname, '..', 'var', ...p),
  };
}

function okJson(obj) {
  return { provider: 'mock-local', model: 'm', content: JSON.stringify(obj), usage: { promptTokens: 1, completionTokens: 1, estimated: true }, latencyMs: 1, ok: true };
}

function makeService(calls) {
  const codex = { complete: async (_sys, prompt) => { calls.codex.push(prompt); return okJson({ risks: [] }); } };
  const api = { available: () => true, chat: async (_msgs) => { calls.api.push(_msgs); return okJson({ risks: [] }); } };
  const ollama = { chat: async () => { calls.ollama++; return okJson({ risks: [], blocking: [], candidates: [] }); } };
  const web = { search: async (q) => { calls.web.push(q); return [{ title: 't', url: 'http://x', snippet: 's' }]; } };
  return { br: new BranchesService(cfgStub(), ollama, codex, api, web) };
}

const task = { id: 't1', goal: 'fix parser edge case', mode: 'live', source: 'cli', createdAt: '', testCommand: 'node t.js' };

test('outbound gate: secret appearing in iteration-2 evidence keeps remote providers uncalled', async () => {
  const calls = { codex: [], api: [], ollama: 0, web: [] };
  const { br } = makeService(calls);
  const evidence = `test ok=false exit=1\nstdout: auth failed with ${SYNTH}\nstderr: (none)`;
  const out = await br.negative(task, 'fix parser edge case', [], { plan: 'p', chosen: ['P1'] }, evidence, false);
  assert.strictEqual(calls.codex.length, 0, 'codex.complete must not be called when the completed body carries a new secret');
  assert.strictEqual(calls.api.length, 0, 'api fallback must not be called either');
  assert.ok(/outbound_gate/.test(out.llm.provider), `reason must be recorded on the BranchOutput llm.provider, got: ${out.llm.provider}`);
  assert.strictEqual(calls.ollama, 1, 'localOnly path must serve the negative branch');
});

test('outbound gate: final verification body is re-scanned too', async () => {
  const calls = { codex: [], api: [], ollama: 0, web: [] };
  const { br } = makeService(calls);
  const iters = [{ n: 1, verdict: { decision: 'accept', score: 0.9, confirmedRisks: [], failureCauses: [], evidence: [{ kind: 'test', ok: true, summary: `token=${SYNTH}` }] } }];
  const out = await br.negative(task, 'fix parser edge case', iters, { plan: 'p', chosen: [] }, 'final review', false, true);
  assert.strictEqual(calls.codex.length, 0, 'final verify must not ship ledger-embedded secrets to SOL');
  assert.ok(/outbound_gate/.test(out.llm.provider));
});

test('outbound gate: clean body still reaches the remote negative provider', async () => {
  const calls = { codex: [], api: [], ollama: 0, web: [] };
  const { br } = makeService(calls);
  const out = await br.negative(task, 'fix parser edge case', [], { plan: 'p', chosen: ['P1'] }, 'test ok=true exit=0\nall green', false);
  assert.strictEqual(calls.codex.length, 1, 'clean bodies must keep the normal remote path');
  assert.ok(!/outbound_gate/.test(out.llm.provider));
});

test('outbound gate: web search query never carries a raw secret', async () => {
  const calls = { codex: [], api: [], ollama: 0, web: [] };
  const { br } = makeService(calls);
  const { out } = await br.positive(task, `investigate why ${SYNTH} broke`, [], true);
  for (const q of calls.web) assert.ok(!q.includes(SYNTH), 'raw secret must never reach the web query');
  assert.strictEqual(calls.web.length, 0, 'sensitive query must be held back from remote search');
});

test('S4: inspect full goal before truncating a web query through a secret', async () => {
  const calls = { codex: [], api: [], ollama: 0, web: [] };
  const { br } = makeService(calls);
  const { out } = await br.positive(task, 'x'.repeat(189) + ' ' + SYNTH, [], true);
  assert.strictEqual(calls.web.length, 0, 'truncation must not hide a secret from the gate');
  assert.match(out.llm.provider, /web-gated/);
});

test('S4: clean web query still searches with the existing length bound', async () => {
  const calls = { codex: [], api: [], ollama: 0, web: [] };
  const { br } = makeService(calls);
  await br.positive(task, 'clean '.repeat(50), [], true);
  assert.strictEqual(calls.web.length, 1);
  assert.strictEqual(calls.web[0].length, 200);
});
